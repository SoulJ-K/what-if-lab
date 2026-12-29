"""Optional Private GitHub Gist Sync for day-in-a-jar (stdlib only, zero external deps)."""

from __future__ import annotations

import copy
import json
import os
import subprocess
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, Protocol

from .models import SCHEMA_VERSION, AppState, Entry, FireflyConfig, Jar, normalize_iso_utc, utc_now_iso
from .storage import StorageManager


DEFAULT_CONFIG_PATH = (
    Path.home() / "Library" / "Application Support" / "DayInAJar" / "prod" / "sync_config.json"
)
KEYCHAIN_SERVICE = "com.whatiflab.dayinajar.gist"
KEYCHAIN_ACCOUNT = "github-token"
GIST_FILENAME = "day-in-a-jar-store.json"
GITHUB_API_BASE = "https://api.github.com"


class TokenStore(Protocol):
    """Minimal secret storage interface (real macOS Keychain or fake in tests)."""

    def get(self) -> Optional[str]: ...
    def set(self, token: str) -> tuple[bool, Optional[str]]: ...
    def delete(self) -> tuple[bool, Optional[str]]: ...


class MacOSKeychainStore:
    """Stores the GitHub Gist token in the native macOS Keychain via `security` CLI."""

    def __init__(self, service: str = KEYCHAIN_SERVICE, account: str = KEYCHAIN_ACCOUNT) -> None:
        self.service = service
        self.account = account

    def get(self) -> Optional[str]:
        try:
            proc = subprocess.run(
                ["security", "find-generic-password", "-s", self.service, "-a", self.account, "-w"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if proc.returncode != 0:
                return None
            val = proc.stdout.strip()
            return val or None
        except Exception:
            return None

    def set(self, token: str) -> tuple[bool, Optional[str]]:
        tok = token.strip()
        if not tok:
            return self.delete()
        try:
            proc = subprocess.run(
                [
                    "security",
                    "add-generic-password",
                    "-U",
                    "-s",
                    self.service,
                    "-a",
                    self.account,
                    "-w",
                    tok,
                ],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if proc.returncode != 0:
                return (False, "macOS 키체인에 토큰을 저장하지 못했어요.")
            return (True, None)
        except Exception:
            return (False, "macOS 키체인에 접근하지 못했어요.")

    def delete(self) -> tuple[bool, Optional[str]]:
        try:
            subprocess.run(
                ["security", "delete-generic-password", "-s", self.service, "-a", self.account],
                capture_output=True,
                text=True,
                timeout=5,
            )
            return (True, None)
        except Exception:
            return (False, "macOS 키체인에서 토큰을 삭제하지 못했어요.")


DEFAULT_KEYCHAIN = MacOSKeychainStore()


@dataclass
class SyncConfig:
    """Private GitHub Gist synchronization settings (stored locally with 0o600)."""

    enabled: bool = False
    gist_id: str = ""
    token: str = ""
    last_synced_at: Optional[str] = None

    def is_configured(self) -> bool:
        return bool(self.gist_id.strip() and self.token.strip())

    def to_dict(self, include_token: bool = False) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "enabled": bool(self.enabled),
            "gistId": self.gist_id.strip(),
            "lastSyncedAt": self.last_synced_at,
        }
        if include_token and self.token.strip():
            payload["token"] = self.token.strip()
        return payload

    @classmethod
    def from_dict(cls, data: Optional[dict[str, Any]]) -> "SyncConfig":
        if not isinstance(data, dict):
            return cls()
        return cls(
            enabled=bool(data.get("enabled", False)),
            gist_id=str(data.get("gistId", "") or "").strip(),
            token=str(data.get("token", "") or "").strip(),
            last_synced_at=data.get("lastSyncedAt"),
        )


def _write_sync_config_json(cfg: SyncConfig, path: Path) -> tuple[bool, Optional[str]]:
    """Atomically write sync_config.json (0o600) WITHOUT plaintext token."""
    tmp_path: Optional[Path] = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(cfg.to_dict(include_token=False), ensure_ascii=False, indent=2)
        fd, tmp_name = tempfile.mkstemp(prefix=".sync_cfg.", suffix=".tmp", dir=str(path.parent))
        tmp_path = Path(tmp_name)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as tmp_file:
                tmp_file.write(payload)
                tmp_file.flush()
                os.fsync(tmp_file.fileno())
        except Exception:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise
        os.replace(tmp_path, path)
        os.chmod(path, 0o600)
        return (True, None)
    except Exception as exc:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        return (False, f"동기화 설정 저장에 실패했어요: {exc}")


def load_sync_config(
    config_path: Optional[Path] = None,
    keychain_store: Optional[TokenStore] = None,
) -> SyncConfig:
    """Load SyncConfig; migrates any legacy plaintext token into macOS Keychain and strips it from JSON."""
    path = Path(config_path) if config_path is not None else DEFAULT_CONFIG_PATH
    kc = keychain_store if keychain_store is not None else DEFAULT_KEYCHAIN
    if not path.is_file():
        return SyncConfig()
    try:
        with path.open("r", encoding="utf-8") as f:
            raw = json.load(f)
        cfg = SyncConfig.from_dict(raw)
    except Exception:
        return SyncConfig()

    legacy_token = cfg.token.strip()
    if legacy_token:
        ok_kc, _ = kc.set(legacy_token)
        if ok_kc:
            # Remove plaintext token from sync_config.json after Keychain migration succeeds
            _write_sync_config_json(cfg, path)
        return cfg

    if cfg.enabled or cfg.gist_id:
        stored_tok = kc.get()
        if stored_tok:
            cfg.token = stored_tok
    return cfg


def save_sync_config(
    cfg: SyncConfig,
    config_path: Optional[Path] = None,
    keychain_store: Optional[TokenStore] = None,
) -> tuple[bool, Optional[str]]:
    """Save token to macOS Keychain and persist non-secret sync metadata atomically (0o600)."""
    path = Path(config_path) if config_path is not None else DEFAULT_CONFIG_PATH
    kc = keychain_store if keychain_store is not None else DEFAULT_KEYCHAIN

    tok = cfg.token.strip()
    if tok:
        ok_kc, kc_err = kc.set(tok)
        if not ok_kc:
            return (False, kc_err or "macOS 키체인에 토큰을 저장하지 못했어요.")
    else:
        kc.delete()

    return _write_sync_config_json(cfg, path)


def _entry_timestamp(entry: Entry) -> str:
    return (
        normalize_iso_utc(entry.updated_at)
        or normalize_iso_utc(entry.deleted_at)
        or normalize_iso_utc(entry.created_at)
        or ""
    )


def _jar_meta_timestamp(jar: Jar) -> str:
    return (
        normalize_iso_utc(jar.updated_at)
        or max(
            normalize_iso_utc(jar.deleted_at) or "",
            normalize_iso_utc(jar.archived_at) or "",
            normalize_iso_utc(jar.created_at) or "",
        )
    )


def _merge_jar(local_jar: Jar, remote_jar: Jar) -> Jar:
    """Merge two versions of the same jar deterministically (per-date LWW with tombstones, keep Mac layout)."""
    local_meta_ts = _jar_meta_timestamp(local_jar)
    remote_meta_ts = _jar_meta_timestamp(remote_jar)
    use_remote_meta = remote_meta_ts > local_meta_ts
    meta_src = remote_jar if use_remote_meta else local_jar

    merged_entries: dict[str, Entry] = {}
    all_dates = sorted(set(local_jar.entries.keys()) | set(remote_jar.entries.keys()))
    for d in all_dates:
        l_entry = local_jar.entries.get(d)
        r_entry = remote_jar.entries.get(d)
        if l_entry is not None and r_entry is None:
            merged_entries[d] = copy.deepcopy(l_entry)
        elif r_entry is not None and l_entry is None:
            merged_entries[d] = copy.deepcopy(r_entry)
        elif l_entry is not None and r_entry is not None:
            if _entry_timestamp(r_entry) > _entry_timestamp(l_entry):
                winner = copy.deepcopy(r_entry)
                # Preserve Mac desktop firefly anchor for live entries so desktop jar doesn't jump unnecessarily
                if not winner.is_deleted and not l_entry.is_deleted:
                    winner.firefly = copy.deepcopy(l_entry.firefly)
                merged_entries[d] = winner
            else:
                merged_entries[d] = copy.deepcopy(l_entry)

    # Keep local visibility except: deleted/archived jars stay hidden, and
    # a jar that was archived locally but restored to active remotely becomes visible.
    merged_status = meta_src.status
    merged_archived_at = meta_src.archived_at
    merged_deleted_at = meta_src.deleted_at
    if merged_deleted_at or merged_status == "archived":
        merged_visible = False
    elif local_jar.status == "archived" and merged_status == "active":
        merged_visible = True
    else:
        merged_visible = local_jar.is_visible
    merged_updated_at = max(local_meta_ts, remote_meta_ts) or utc_now_iso()

    return Jar(
        id=local_jar.id,
        name=meta_src.name,
        start_date=meta_src.start_date,
        end_date=meta_src.end_date,
        status=merged_status,
        is_visible=merged_visible,
        glass_tone=meta_src.glass_tone,
        skin_id=local_jar.skin_id,
        layout=copy.deepcopy(local_jar.layout),
        entries=merged_entries,
        created_at=min(local_jar.created_at, remote_jar.created_at)
        if (local_jar.created_at and remote_jar.created_at)
        else (local_jar.created_at or remote_jar.created_at),
        archived_at=merged_archived_at,
        updated_at=merged_updated_at,
        deleted_at=merged_deleted_at,
    )


def _merge_firefly_config(
    local_cfg: Optional[FireflyConfig],
    remote_cfg: Optional[FireflyConfig],
) -> FireflyConfig:
    """Merge FireflyConfig by updatedAt LWW, preferring non-default values when both lack updatedAt."""
    if local_cfg is None and remote_cfg is None:
        return FireflyConfig()
    if local_cfg is None:
        return copy.deepcopy(remote_cfg)  # type: ignore[arg-type]
    if remote_cfg is None:
        return copy.deepcopy(local_cfg)

    l_ts = normalize_iso_utc(local_cfg.updated_at) or ""
    r_ts = normalize_iso_utc(remote_cfg.updated_at) or ""
    if r_ts > l_ts:
        return copy.deepcopy(remote_cfg)
    if l_ts > r_ts:
        return copy.deepcopy(local_cfg)

    default_vals = FireflyConfig().values_tuple()
    if local_cfg.values_tuple() == default_vals and remote_cfg.values_tuple() != default_vals:
        return copy.deepcopy(remote_cfg)
    return copy.deepcopy(local_cfg)


def merge_app_states(local: AppState, remote: AppState) -> AppState:
    """Deterministic per-jar & per-date last-write-wins merge preserving Mac desktop layouts."""
    remote_by_id = {j.id: j for j in remote.jars}
    merged_jars: list[Jar] = []
    seen_ids: set[str] = set()

    for l_jar in local.jars:
        seen_ids.add(l_jar.id)
        r_jar = remote_by_id.get(l_jar.id)
        if r_jar is None:
            merged_jars.append(copy.deepcopy(l_jar))
        else:
            merged_jars.append(_merge_jar(l_jar, r_jar))

    for r_jar in remote.jars:
        if r_jar.id not in seen_ids:
            merged_jars.append(copy.deepcopy(r_jar))

    cfg = _merge_firefly_config(local.firefly_config, remote.firefly_config)
    return AppState(
        schema_version=max(local.schema_version, remote.schema_version, SCHEMA_VERSION),
        firefly_config=cfg,
        jars=merged_jars,
        show_menubar_icon=local.show_menubar_icon,
    )


def _normalize_for_canonical(value: Any) -> Any:
    """Normalize whole-number floats (e.g. 120.0 -> 120) so Python and JS JSON match identically."""
    if isinstance(value, dict):
        return {str(k): _normalize_for_canonical(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_normalize_for_canonical(v) for v in value]
    if isinstance(value, float) and not isinstance(value, bool) and value.is_integer():
        return int(value)
    return value


def canonical_state_json(data: dict[str, Any]) -> str:
    """Return deterministic key-sorted JSON string for remote equality comparison."""
    return json.dumps(
        _normalize_for_canonical(data),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _sanitize_error_message(msg: str, token: str) -> str:
    """Ensure the secret GitHub token is never leaked in any error message."""
    clean = str(msg)
    tok = token.strip()
    if tok and tok in clean:
        clean = clean.replace(tok, "***")
    return clean


def _format_http_error(code: int) -> str:
    if code == 401:
        return "GitHub 토큰이 올바르지 않거나 만료되었어요. 토큰을 다시 확인해 주세요."
    if code == 403:
        return "GitHub 접근 권한이 부족해요. 토큰에 gist 권한이 켜져 있는지 확인해 주세요."
    if code == 404:
        return "지정한 Gist ID를 찾을 수 없어요. Gist ID와 토큰 권한을 확인해 주세요."
    if code == 422:
        return "Gist 요청 형식을 처리하지 못했어요. 잠시 후 다시 시도해 주세요."
    return f"GitHub 동기화 중 오류가 발생했어요 (HTTP {code})."


class GitHubGistSync:
    """Private GitHub Gist sync client using Python stdlib urllib.request only."""

    def __init__(self, api_base: str = GITHUB_API_BASE, timeout_sec: float = 12.0) -> None:
        self.api_base = api_base.rstrip("/")
        self.timeout_sec = timeout_sec
        self.last_skipped_remote: list[dict[str, Any]] = []
        self.last_remote_raw_dict: Optional[dict[str, Any]] = None
        self.last_push_skipped: bool = False

    def _is_same_as_remote(self, merged: AppState) -> bool:
        if self.last_remote_raw_dict is None:
            return False
        return canonical_state_json(merged.to_dict()) == canonical_state_json(self.last_remote_raw_dict)

    def _headers(self, token: str) -> dict[str, str]:
        return {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token.strip()}",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "DayInAJar-Mac/1.0",
            "Content-Type": "application/json; charset=utf-8",
        }

    def _request_json(
        self,
        method: str,
        url: str,
        token: str,
        body: Optional[dict[str, Any]] = None,
    ) -> tuple[bool, Optional[dict[str, Any]], Optional[str]]:
        data_bytes = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data_bytes, headers=self._headers(token), method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                raw_text = resp.read().decode("utf-8")
                return (True, json.loads(raw_text) if raw_text.strip() else {}, None)
        except urllib.error.HTTPError as exc:
            return (False, None, _format_http_error(exc.code))
        except (urllib.error.URLError, TimeoutError, OSError):
            return (
                False,
                None,
                "네트워크 연결을 확인해 주세요. 오프라인 상태에서도 로컬 기록은 안전하게 유지돼요.",
            )
        except Exception as exc:
            return (False, None, _sanitize_error_message(f"동기화 처리 중 오류가 발생했어요: {exc}", token))

    def create_private_gist(
        self,
        token: str,
        state: AppState,
    ) -> tuple[bool, Optional[str], Optional[str]]:
        """Create a new private (`public: false`) GitHub Gist containing GIST_FILENAME."""
        tok = token.strip()
        if not tok:
            return (False, None, "GitHub 토큰을 입력해 주세요.")

        content = json.dumps(state.to_dict(), ensure_ascii=False, indent=2)
        payload = {
            "description": "Day in a Jar (하루유리병) 비공개 동기화 데이터",
            "public": False,
            "files": {
                GIST_FILENAME: {"content": content},
            },
        }
        ok, data, err = self._request_json("POST", f"{self.api_base}/gists", tok, body=payload)
        if not ok or not isinstance(data, dict):
            return (False, None, err or "비공개 Gist 생성에 실패했어요.")
        gist_id = str(data.get("id") or "").strip()
        if not gist_id:
            return (False, None, "생성된 Gist ID를 확인할 수 없어요.")
        return (True, gist_id, None)

    def fetch_remote_state(
        self,
        cfg: SyncConfig,
    ) -> tuple[bool, Optional[AppState], Optional[str]]:
        """Fetch and parse AppState from the configured private GitHub Gist."""
        self.last_skipped_remote = []
        self.last_remote_raw_dict = None
        if not cfg.is_configured():
            return (False, None, "Gist ID와 GitHub 토큰을 먼저 설정해 주세요.")

        url = f"{self.api_base}/gists/{cfg.gist_id.strip()}"
        ok, data, err = self._request_json("GET", url, cfg.token)
        if not ok or not isinstance(data, dict):
            return (False, None, err or "원격 데이터를 불러오지 못했어요.")

        files = data.get("files", {})
        if not isinstance(files, dict) or GIST_FILENAME not in files:
            # Gist exists but doesn't have our store file yet -> treat as empty remote state
            return (True, AppState(), None)

        file_info = files[GIST_FILENAME]
        content = file_info.get("content") if isinstance(file_info, dict) else None
        if isinstance(file_info, dict) and file_info.get("truncated") and file_info.get("raw_url"):
            req = urllib.request.Request(
                str(file_info["raw_url"]),
                headers=self._headers(cfg.token),
                method="GET",
            )
            try:
                with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                    content = resp.read().decode("utf-8")
            except urllib.error.HTTPError as exc:
                return (False, None, _format_http_error(exc.code))
            except Exception:
                return (False, None, "원격 동기화 파일을 읽지 못했어요.")

        if not isinstance(content, str) or not content.strip():
            return (True, AppState(), None)

        try:
            parsed = json.loads(content)
            if not isinstance(parsed, dict):
                raise ValueError("최상위 형식이 객체(dict)가 아닙니다.")
            if "jars" in parsed and not isinstance(parsed.get("jars"), list):
                raise ValueError("jars 필드가 배열(list)이 아닙니다.")
            skipped_remote: list[dict[str, Any]] = []
            state = AppState.from_dict(parsed, skipped_out=skipped_remote)
            self.last_remote_raw_dict = parsed
            self.last_skipped_remote = skipped_remote
            return (True, state, None)
        except Exception as exc:
            return (False, None, _sanitize_error_message(f"원격 데이터 형식이 올바르지 않아요: {exc}", cfg.token))

    def push_state(self, cfg: SyncConfig, state: AppState) -> tuple[bool, Optional[str]]:
        """Push AppState JSON to the configured private GitHub Gist."""
        if not cfg.is_configured():
            return (False, "Gist ID와 GitHub 토큰을 먼저 설정해 주세요.")

        url = f"{self.api_base}/gists/{cfg.gist_id.strip()}"
        content = json.dumps(state.to_dict(), ensure_ascii=False, indent=2)
        payload = {
            "files": {
                GIST_FILENAME: {"content": content},
            }
        }
        ok, _, err = self._request_json("PATCH", url, cfg.token, body=payload)
        if not ok:
            return (False, err or "원격 저장에 실패했어요.")
        return (True, None)

    def sync_roundtrip(
        self,
        cfg: SyncConfig,
        local_state: AppState,
    ) -> tuple[bool, Optional[AppState], Optional[str]]:
        """Background-safe sync: fetch -> merge with snapshot -> push merged (if changed).

        Does NOT write to local StorageManager so disk writes stay strictly on the main thread.
        """
        if not cfg.is_configured():
            return (False, None, "Gist ID와 GitHub 토큰을 먼저 설정해 주세요.")

        ok_fetch, remote_state, fetch_err = self.fetch_remote_state(cfg)
        if not ok_fetch or remote_state is None:
            return (False, None, fetch_err)

        merged = merge_app_states(local_state, remote_state)

        if self._is_same_as_remote(merged):
            self.last_push_skipped = True
            cfg.last_synced_at = utc_now_iso()
            return (True, merged, None)

        self.last_push_skipped = False
        ok_push, push_err = self.push_state(cfg, merged)
        if not ok_push:
            return (False, merged, push_err)

        cfg.last_synced_at = utc_now_iso()
        return (True, merged, None)

    def sync_now(
        self,
        cfg: SyncConfig,
        storage: StorageManager,
        local_state: AppState,
    ) -> tuple[bool, Optional[AppState], Optional[str]]:
        """Run full sync cycle: fetch -> merge -> atomic local save -> push (if changed) -> update last_synced_at."""
        if storage.mode != "prod":
            return (False, None, "테스트 모드에서는 동기화를 실행하지 않아요.")
        if not cfg.is_configured():
            return (False, None, "Gist ID와 GitHub 토큰을 먼저 설정해 주세요.")

        ok_fetch, remote_state, fetch_err = self.fetch_remote_state(cfg)
        if not ok_fetch or remote_state is None:
            return (False, None, fetch_err)

        if self.last_skipped_remote:
            storage.archive_skipped_items(self.last_skipped_remote, source="remote")

        merged = merge_app_states(local_state, remote_state)

        ok_save, save_err = storage.save(merged)
        if not ok_save:
            return (False, None, save_err or "병합된 데이터를 로컬에 저장하지 못했어요.")

        if self._is_same_as_remote(merged):
            self.last_push_skipped = True
            cfg.last_synced_at = utc_now_iso()
            return (True, merged, None)

        self.last_push_skipped = False
        ok_push, push_err = self.push_state(cfg, merged)
        if not ok_push:
            return (False, merged, push_err)

        cfg.last_synced_at = utc_now_iso()
        return (True, merged, None)
