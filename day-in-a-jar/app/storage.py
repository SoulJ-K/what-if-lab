"""Atomic local JSON persistence, rolling backups, and strictly isolated test-mode presets."""

from __future__ import annotations

import json
import os
import random
import shutil
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from .assets import SkinManifest
from .firefly_engine import create_firefly_state
from .models import (
    AppState,
    Entry,
    FireflyConfig,
    Jar,
    JarLayout,
    create_default_first_jar,
    format_date,
    parse_date,
    today_str,
    utc_now_iso,
)


DEFAULT_APP_SUPPORT_DIR = Path.home() / "Library" / "Application Support" / "DayInAJar"
MAX_ROLLING_BACKUPS = 5
VALID_MODES = ("prod", "test")

SAMPLE_NOTES = [
    "고객 여정 지도를 직접 그려 보니 놓쳤던 접점이 보였다.",
    "작은 자동화 하나를 정리했는데 마음이 훨씬 가벼워졌다.",
    "데이터를 볼 때 숫자보다 맥락을 먼저 묻기로 했다.",
    "오늘은 조용히 복습만 했는데도 흐름이 또렷해졌다.",
    "동료와 사례를 나누며 새로운 관점을 얻었다.",
    "복잡한 퍼널을 세 단계로 줄여 보니 핵심이 드러났다.",
    "조금 피곤했지만 오늘의 기록 한 줄은 남기고 싶었다.",
    "사용자 인터뷰 문장을 다시 읽으며 진짜 고민을 메모했다.",
    "어제 막혔던 지표를 오늘 다시 보니 의외로 단순했다.",
    "천천히 쌓이는 기록이 생각보다 큰 힘이 된다.",
]


class StorageIsolationError(RuntimeError):
    """Raised if test mode ever attempts to touch production storage."""


class StorageManager:
    """Manages atomic local JSON storage with strict prod/test isolation."""

    def __init__(
        self,
        mode: str = "prod",
        base_dir: Optional[Path] = None,
        in_memory: bool = False,
    ) -> None:
        if mode not in VALID_MODES:
            raise ValueError(f"Invalid storage mode: {mode!r} (expected 'prod' or 'test')")
        self.mode = mode
        self.base_dir = Path(base_dir) if base_dir is not None else DEFAULT_APP_SUPPORT_DIR
        self.in_memory = in_memory
        self._memory_payload: Optional[str] = None

        self.prod_dir = self.base_dir / "prod"
        self.test_dir = self.base_dir / "test-sandbox"
        self.active_dir = self.prod_dir if mode == "prod" else self.test_dir
        self.store_path = self.active_dir / "store.json"
        self.backup_dir = self.prod_dir / "backups"
        self.last_recovery_notice: Optional[str] = None
        self.last_corrupt_path: Optional[Path] = None
        self.last_skipped_notice: Optional[str] = None
        self.last_skipped_path: Optional[Path] = None
        self.needs_first_jar_setup: bool = False

        self._assert_isolation()

    def _assert_isolation(self) -> None:
        if self.mode == "test":
            resolved_store = self.store_path.resolve()
            resolved_prod = self.prod_dir.resolve()
            if resolved_store == resolved_prod or resolved_prod in resolved_store.parents:
                raise StorageIsolationError("Test mode is forbidden from accessing prod storage.")

    def _archive_corrupt_store(self) -> Optional[Path]:
        """Move corrupt store.json to store.corrupt-<timestamp>.json without ever deleting it."""
        if not self.store_path.is_file():
            return None
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        candidate = self.active_dir / f"store.corrupt-{stamp}.json"
        idx = 1
        while candidate.exists():
            candidate = self.active_dir / f"store.corrupt-{stamp}-{idx}.json"
            idx += 1
        shutil.move(str(self.store_path), str(candidate))
        return candidate

    def archive_skipped_items(
        self,
        skipped_items: list[dict[str, Any]],
        source: str = "local",
    ) -> Optional[Path]:
        """Atomically persist skipped jars/entries to skipped-<timestamp>.json without deleting anything."""
        if not skipped_items or self.in_memory:
            return None
        self._assert_isolation()
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        self.active_dir.mkdir(parents=True, exist_ok=True)
        candidate = self.active_dir / f"skipped-{stamp}.json"
        idx = 1
        while candidate.exists():
            candidate = self.active_dir / f"skipped-{stamp}-{idx}.json"
            idx += 1

        payload = json.dumps(
            {
                "archivedAt": utc_now_iso(),
                "source": source,
                "skippedCount": len(skipped_items),
                "items": skipped_items,
            },
            ensure_ascii=False,
            indent=2,
        )
        tmp_path: Optional[Path] = None
        try:
            fd, tmp_name = tempfile.mkstemp(
                prefix=".skipped.",
                suffix=".tmp",
                dir=str(self.active_dir),
            )
            tmp_path = Path(tmp_name)
            with os.fdopen(fd, "w", encoding="utf-8") as tmp_file:
                tmp_file.write(payload)
                tmp_file.flush()
                os.fsync(tmp_file.fileno())
            os.replace(tmp_path, candidate)
            return candidate
        except OSError:
            if tmp_path is not None and tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            return None

    def _restore_from_latest_backup(self) -> tuple[Optional[AppState], Optional[Path]]:
        """Try loading rolling backups newest-first; return (state, backup_path) on first valid one."""
        if self.mode != "prod" or not self.backup_dir.is_dir():
            return (None, None)
        backups = sorted(self.backup_dir.glob("store-*.json"), reverse=True)
        for bp in backups:
            try:
                with bp.open("r", encoding="utf-8") as f:
                    raw = json.load(f)
                if not isinstance(raw, dict):
                    continue
                return (AppState.from_dict(raw), bp)
            except (json.JSONDecodeError, UnicodeDecodeError, ValueError, KeyError, TypeError, OSError):
                continue
        return (None, None)

    def load(self, seed_default_if_empty: bool = True) -> AppState:
        """Load persisted AppState, recovering safely from corrupt JSON without deleting it.

        When seed_default_if_empty=False and prod store.json does not exist yet,
        sets needs_first_jar_setup=True and returns an empty AppState so the UI can
        prompt the user for their first jar name and period (no hardcoded CRM jar).
        """
        self._assert_isolation()
        self.last_recovery_notice = None
        self.last_corrupt_path = None
        self.last_skipped_notice = None
        self.last_skipped_path = None
        self.needs_first_jar_setup = False

        if self.in_memory:
            if self._memory_payload is None:
                return AppState(jars=[create_default_first_jar()] if (self.mode == "prod" and seed_default_if_empty) else [])
            return AppState.from_dict(json.loads(self._memory_payload))

        if not self.store_path.is_file():
            if self.mode == "prod":
                if seed_default_if_empty:
                    state = AppState(jars=[create_default_first_jar()])
                    self.save(state)
                    return state
                self.needs_first_jar_setup = True
                return AppState(jars=[])
            return AppState()

        try:
            with self.store_path.open("r", encoding="utf-8") as f:
                raw = json.load(f)
            if not isinstance(raw, dict):
                raise ValueError("store.json 최상위 형식이 객체(dict)가 아닙니다.")
            if "jars" in raw and not isinstance(raw.get("jars"), list):
                raise ValueError("store.json의 jars 필드가 배열(list)이 아닙니다.")
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError, OSError):
            corrupt_path = self._archive_corrupt_store()
            self.last_corrupt_path = corrupt_path
            corrupt_name = corrupt_path.name if corrupt_path is not None else "store.corrupt.json"

            restored, backup_path = self._restore_from_latest_backup()
            if restored is not None and backup_path is not None:
                self.save(restored)
                self.last_recovery_notice = (
                    f"저장 파일(store.json)이 손상되어 '{corrupt_name}'으로 안전하게 보관하고, "
                    f"최근 정상 백업('{backup_path.name}')에서 복구했습니다."
                )
                return restored

            fallback = AppState(jars=[create_default_first_jar()] if self.mode == "prod" else [])
            self.save(fallback)
            self.last_recovery_notice = (
                f"저장 파일(store.json)이 손상되어 '{corrupt_name}'으로 안전하게 보관했습니다. "
                "복구할 정상 백업이 없어 새 상태로 시작했습니다."
            )
            return fallback

        skipped_items: list[dict[str, Any]] = []
        state = AppState.from_dict(raw, skipped_out=skipped_items)
        if skipped_items:
            skipped_path = self.archive_skipped_items(skipped_items, source="local")
            self.last_skipped_path = skipped_path
            if skipped_path is not None:
                # Only rewrite store.json AFTER skipped-<timestamp>.json is safely persisted on disk
                self.save(state)
                self.last_skipped_notice = (
                    f"일부 항목({len(skipped_items)}개)을 읽지 못해 '{skipped_path.name}' 파일로 따로 보관하고, "
                    "나머지 기록은 정상적으로 불러왔습니다. 같이 확인하면 됩니다."
                )
            else:
                self.last_skipped_notice = (
                    f"일부 항목({len(skipped_items)}개)을 읽지 못해 건너뛰고 나머지 기록을 불러왔습니다."
                )

        if self.mode == "prod":
            self._write_daily_backup()
        return state

    def save(self, state: AppState) -> tuple[bool, Optional[str]]:
        """Persist AppState atomically via temp file + fsync + os.replace.

        Returns (True, None) on success, or (False, error_message) on failure
        without corrupting the existing store file.
        """
        self._assert_isolation()

        try:
            payload = json.dumps(state.to_dict(), ensure_ascii=False, indent=2)
        except Exception as exc:
            return (False, f"데이터 직렬화에 실패했어요: {exc}")

        if self.in_memory:
            self._memory_payload = payload
            return (True, None)

        tmp_path: Optional[Path] = None
        try:
            self.active_dir.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                prefix=".store.",
                suffix=".tmp",
                dir=str(self.active_dir),
            )
            tmp_path = Path(tmp_name)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as tmp_file:
                    tmp_file.write(payload)
                    tmp_file.flush()
                    os.fsync(tmp_file.fileno())
            except Exception:
                if tmp_path.exists():
                    tmp_path.unlink(missing_ok=True)
                raise

            os.replace(tmp_path, self.store_path)
            if self.mode == "prod":
                self._write_daily_backup()
            return (True, None)
        except Exception as exc:
            if tmp_path is not None and tmp_path.exists():
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
            return (False, f"저장에 실패했어요: {exc}")

    def ensure_daily_backup(self, date_str: Optional[str] = None) -> None:
        """Create today's rolling backup if missing (no-op in test/in-memory modes)."""
        self._write_daily_backup(date_str=date_str)

    def _write_daily_backup(self, date_str: Optional[str] = None) -> None:
        """Keep rolling daily backups (up to MAX_ROLLING_BACKUPS) for prod store."""
        if self.mode != "prod" or self.in_memory or not self.store_path.is_file():
            return
        try:
            self.backup_dir.mkdir(parents=True, exist_ok=True)
            backup_file = self.backup_dir / f"store-{date_str or today_str()}.json"
            if not backup_file.exists():
                shutil.copy2(self.store_path, backup_file)
            backups = sorted(self.backup_dir.glob("store-*.json"))
            while len(backups) > MAX_ROLLING_BACKUPS:
                oldest = backups.pop(0)
                oldest.unlink(missing_ok=True)
        except OSError:
            # Backup failure should never crash app startup or save
            pass


def _populate_jar_entries(
    jar: Jar,
    count: int,
    end_date_str: str,
    skin: SkinManifest,
    config: FireflyConfig,
    rng: random.Random,
) -> None:
    """Fill a test jar with `count` entries up to end_date_str using D1 placement."""
    end_d = parse_date(end_date_str)
    placed_pts: list[tuple[float, float]] = []
    now_iso = utc_now_iso()

    for idx in range(count):
        # Spread backwards from end_d so today (end_d) is included as the newest entry
        day_offset = count - 1 - idx
        d_str = format_date(end_d - timedelta(days=day_offset))
        ff = create_firefly_state(
            existing_points=placed_pts,
            polygon=skin.interior_polygon,
            moss_top_y=skin.moss_top_y,
            config=config,
            rng=rng,
        )
        placed_pts.append((ff.u, ff.v))
        note = f"[테스트 #{idx + 1}] {SAMPLE_NOTES[idx % len(SAMPLE_NOTES)]}"
        jar.entries[d_str] = Entry(
            date=d_str,
            text=note,
            created_at=now_iso,
            updated_at=now_iso,
            firefly=ff,
        )


def build_test_preset(
    preset_name: str,
    skin: SkinManifest,
    today: Optional[str] = None,
    seed: int = 42,
) -> AppState:
    """Build an isolated test-mode AppState for presets: '2', '10', '50', '108', 'multi_jar'."""
    rng = random.Random(seed)
    cur_today = today or today_str()
    today_d = parse_date(cur_today)
    cfg = FireflyConfig()

    if preset_name in ("2", "10", "50", "108"):
        count = int(preset_name)
        start_d = today_d - timedelta(days=max(count - 1, 107))
        end_d = start_d + timedelta(days=107)
        if end_d < today_d:
            end_d = today_d
        jar = Jar(
            id=f"test_jar_{count}",
            name=f"테스트 유리병 ({count}마리)",
            start_date=format_date(start_d),
            end_date=format_date(end_d),
            status="active",
            is_visible=True,
            glass_tone="clear",
            skin_id=skin.id,
            layout=JarLayout(x=140.0, y=140.0, scale=1.0, display_id="main"),
        )
        _populate_jar_entries(jar, count, cur_today, skin, cfg, rng)
        return AppState(firefly_config=cfg, jars=[jar])

    if preset_name == "multi_jar":
        # Jar 1: Active bounded jar (18 entries / 108 days)
        j1_start = today_d - timedelta(days=20)
        j1_end = j1_start + timedelta(days=107)
        jar1 = Jar(
            id="test_multi_crm",
            name="CRM 과정 (테스트)",
            start_date=format_date(j1_start),
            end_date=format_date(j1_end),
            status="active",
            is_visible=True,
            glass_tone="clear",
            skin_id=skin.id,
            layout=JarLayout(x=110.0, y=140.0, scale=1.0, display_id="main"),
        )
        _populate_jar_entries(jar1, 18, cur_today, skin, cfg, rng)

        # Jar 2: Ongoing active jar (no end date, 9 entries)
        j2_start = today_d - timedelta(days=15)
        jar2 = Jar(
            id="test_multi_reading",
            name="독서 노트 (테스트)",
            start_date=format_date(j2_start),
            end_date=None,
            status="active",
            is_visible=True,
            glass_tone="clear",
            skin_id=skin.id,
            layout=JarLayout(x=210.0, y=140.0, scale=1.0, display_id="main"),
        )
        _populate_jar_entries(jar2, 9, cur_today, skin, cfg, rng)

        # Jar 3: Active bounded jar with smoked glass tone (6 entries / 30 days)
        j3_start = today_d - timedelta(days=9)
        j3_end = j3_start + timedelta(days=29)
        jar3 = Jar(
            id="test_multi_walk",
            name="산책 기록 (테스트)",
            start_date=format_date(j3_start),
            end_date=format_date(j3_end),
            status="active",
            is_visible=True,
            glass_tone="smoked",
            skin_id=skin.id,
            layout=JarLayout(x=310.0, y=140.0, scale=1.0, display_id="main"),
        )
        _populate_jar_entries(jar3, 6, cur_today, skin, cfg, rng)

        # Jar 4: Archived finished jar (hidden by default, can be brought back from 보관한 병)
        j4_end = today_d - timedelta(days=10)
        j4_start = j4_end - timedelta(days=29)
        jar4 = Jar(
            id="test_multi_archived",
            name="지난 30일 챌린지 (보관)",
            start_date=format_date(j4_start),
            end_date=format_date(j4_end),
            status="archived",
            is_visible=False,
            glass_tone="clear",
            skin_id=skin.id,
            layout=JarLayout(x=410.0, y=140.0, scale=1.0, display_id="main"),
            archived_at=utc_now_iso(),
        )
        _populate_jar_entries(jar4, 24, format_date(j4_end), skin, cfg, rng)

        return AppState(firefly_config=cfg, jars=[jar1, jar2, jar3, jar4])

    raise ValueError(f"Unknown test preset: {preset_name!r}")
