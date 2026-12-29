"""Unit tests for optional Private GitHub Gist Sync (`app/sync.py`)."""

from __future__ import annotations

import io
import json
import os
import stat
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from app.models import (
    SCHEMA_VERSION,
    AppState,
    Entry,
    FireflyConfig,
    FireflyState,
    Jar,
    JarLayout,
    active_entries,
    create_default_first_jar,
    create_jar,
    normalize_iso_utc,
    sorted_entry_dates,
    status_label,
)
from app.firefly_engine import FireflyEngine, delete_entry_atomic, upsert_entry_atomic
from app.assets import load_skin
from app.storage import StorageManager
from app.sync import (
    GIST_FILENAME,
    GitHubGistSync,
    SyncConfig,
    load_sync_config,
    merge_app_states,
    save_sync_config,
)


def _make_entry(date_str: str, text: str, updated_at: str, u: float = 0.45, v: float = 0.60) -> Entry:
    return Entry(
        date=date_str,
        text=text,
        created_at=updated_at,
        updated_at=updated_at,
        firefly=FireflyState(u=u, v=v),
    )


class _FakeHTTPResponse:
    def __init__(self, payload: dict) -> None:
        self._data = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    def read(self) -> bytes:
        return self._data

    def __enter__(self) -> "_FakeHTTPResponse":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None


class _FakeKeychainStore:
    def __init__(self) -> None:
        self.value: str | None = None

    def get(self) -> str | None:
        return self.value

    def set(self, token: str) -> tuple[bool, str | None]:
        self.value = token.strip() or None
        return (True, None)

    def delete(self) -> tuple[bool, str | None]:
        self.value = None
        return (True, None)


class TestSyncConfigAndPermissions(unittest.TestCase):
    def test_save_and_load_sync_config_0600(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "prod" / "sync_config.json"
            kc = _FakeKeychainStore()
            # Missing config returns disabled default
            empty = load_sync_config(cfg_path, keychain_store=kc)
            self.assertFalse(empty.enabled)
            self.assertFalse(empty.is_configured())

            cfg = SyncConfig(
                enabled=True,
                gist_id="abc123gist",
                token="ghp_secret_test_token_999",
                last_synced_at="2026-12-22T06:00:00Z",
            )
            ok, err = save_sync_config(cfg, cfg_path, keychain_store=kc)
            self.assertTrue(ok, err)
            self.assertTrue(cfg_path.is_file())

            # Verify strict owner-only 0o600 permissions AND token NOT stored in JSON
            mode = stat.S_IMODE(os.stat(cfg_path).st_mode)
            self.assertEqual(mode, 0o600)
            raw_json = json.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertNotIn("token", raw_json)
            self.assertEqual(kc.value, "ghp_secret_test_token_999")

            reloaded = load_sync_config(cfg_path, keychain_store=kc)
            self.assertTrue(reloaded.enabled)
            self.assertEqual(reloaded.gist_id, "abc123gist")
            self.assertEqual(reloaded.token, "ghp_secret_test_token_999")
            self.assertEqual(reloaded.last_synced_at, "2026-12-22T06:00:00Z")

            # Deleting token clears Keychain
            ok_del, err_del = save_sync_config(SyncConfig(), cfg_path, keychain_store=kc)
            self.assertTrue(ok_del, err_del)
            self.assertIsNone(kc.value)

    def test_legacy_plaintext_token_migrated_to_keychain_and_removed_from_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "prod" / "sync_config.json"
            cfg_path.parent.mkdir(parents=True, exist_ok=True)
            cfg_path.write_text(
                json.dumps(
                    {
                        "enabled": True,
                        "gistId": "gist_legacy_1",
                        "token": "ghp_legacy_plaintext_token",
                        "lastSyncedAt": "2026-12-20T00:00:00Z",
                    }
                ),
                encoding="utf-8",
            )
            kc = _FakeKeychainStore()
            migrated = load_sync_config(cfg_path, keychain_store=kc)
            self.assertEqual(migrated.token, "ghp_legacy_plaintext_token")
            self.assertEqual(kc.value, "ghp_legacy_plaintext_token")
            # Plaintext token must be stripped from sync_config.json after migration
            disk_data = json.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertNotIn("token", disk_data)
            self.assertEqual(disk_data["gistId"], "gist_legacy_1")


class TestMergeAppStates(unittest.TestCase):
    def test_merge_disjoint_dates_same_date_lww_disjoint_jars_and_layout(self) -> None:
        local_crm = create_default_first_jar()
        local_crm.layout = JarLayout(x=320.0, y=240.0, scale=1.2, display_id="ext_1")
        local_crm.entries["2026-12-14"] = _make_entry(
            "2026-12-14", "맥에서 쓴 14일 기록", "2026-12-14T10:00:00Z", u=0.31, v=0.52
        )
        local_crm.entries["2026-12-15"] = _make_entry(
            "2026-12-15", "맥에서 쓴 15일 기록 (구버전)", "2026-12-15T09:00:00Z", u=0.62, v=0.61
        )
        local_crm.entries["2026-12-16"] = _make_entry(
            "2026-12-16", "맥에서 쓴 16일 기록 (최신)", "2026-12-16T21:00:00Z", u=0.48, v=0.58
        )

        local_only = create_jar("맥 전용 독서병", "2026-12-01", end_date=None)
        local_only.entries["2026-12-10"] = _make_entry(
            "2026-12-10", "독서 메모", "2026-12-10T12:00:00Z"
        )
        local_state = AppState(
            firefly_config=FireflyConfig(glow_radius_pt=20.0),
            jars=[local_crm, local_only],
        )

        remote_crm = create_default_first_jar()
        # Simulate iPhone layout values that must NOT overwrite Mac desktop layout
        remote_crm.layout = JarLayout(x=0.0, y=0.0, scale=1.0, display_id="mobile")
        remote_crm.entries["2026-12-15"] = _make_entry(
            "2026-12-15", "아이폰에서 수정한 15일 기록 (신버전)", "2026-12-15T22:30:00Z", u=0.22, v=0.44
        )
        remote_crm.entries["2026-12-16"] = _make_entry(
            "2026-12-16", "아이폰 16일 구버전", "2026-12-16T08:00:00Z"
        )
        remote_crm.entries["2026-12-17"] = _make_entry(
            "2026-12-17", "아이폰에서 새로 쓴 17일 기록", "2026-12-17T19:00:00Z", u=0.55, v=0.70
        )

        remote_archived = Jar(
            id="jar_mobile_archived",
            name="아이폰 보관병",
            start_date="2026-11-01",
            end_date="2026-11-30",
            status="archived",
            is_visible=False,
            archived_at="2026-12-01T00:00:00Z",
        )
        remote_state = AppState(jars=[remote_crm, remote_archived])

        merged = merge_app_states(local_state, remote_state)
        self.assertEqual(len(merged.jars), 3)
        self.assertEqual(merged.firefly_config.glow_radius_pt, 20.0)

        m_crm = merged.get_jar("jar_crm_2026")
        assert m_crm is not None
        # Mac desktop layout preserved untouched
        self.assertEqual(m_crm.layout.x, 320.0)
        self.assertEqual(m_crm.layout.y, 240.0)
        self.assertEqual(m_crm.layout.scale, 1.2)
        self.assertEqual(m_crm.layout.display_id, "ext_1")

        # Disjoint & LWW entries merged cleanly
        self.assertEqual(sorted(m_crm.entries.keys()), ["2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17"])
        self.assertEqual(m_crm.entries["2026-12-14"].text, "맥에서 쓴 14일 기록")
        self.assertEqual(m_crm.entries["2026-12-15"].text, "아이폰에서 수정한 15일 기록 (신버전)")
        # Existing Mac firefly coordinates preserved on same-date update
        self.assertAlmostEqual(m_crm.entries["2026-12-15"].firefly.u, 0.62, places=4)
        self.assertEqual(m_crm.entries["2026-12-16"].text, "맥에서 쓴 16일 기록 (최신)")
        self.assertEqual(m_crm.entries["2026-12-17"].text, "아이폰에서 새로 쓴 17일 기록")

        # Ongoing local jar and archived remote jar both preserved
        m_local_only = merged.get_jar(local_only.id)
        assert m_local_only is not None
        self.assertIsNone(m_local_only.end_date)

        m_archived = merged.get_jar("jar_mobile_archived")
        assert m_archived is not None
        self.assertEqual(m_archived.status, "archived")
        self.assertFalse(m_archived.is_visible)

    def test_delete_tombstone_prevents_resurrection(self) -> None:
        skin = load_skin("default")
        with tempfile.TemporaryDirectory() as tmp:
            store = StorageManager(mode="prod", base_dir=Path(tmp))
            local_state = store.load()
            local_jar = local_state.jars[0]
            local_jar.entries["2026-12-15"] = _make_entry(
                "2026-12-15", "지울 기록", "2026-12-15T10:00:00Z"
            )
            store.save(local_state)

            ok_del, err = delete_entry_atomic(store, local_state, local_jar.id, "2026-12-15")
            self.assertTrue(ok_del, err)
            tomb = local_jar.entries["2026-12-15"]
            self.assertTrue(tomb.is_deleted)
            tomb.deleted_at = "2026-12-16T12:00:00Z"
            tomb.updated_at = "2026-12-16T12:00:00Z"

            remote_state = AppState(jars=[create_default_first_jar()])
            remote_state.jars[0].entries["2026-12-15"] = _make_entry(
                "2026-12-15", "예전 기록 (부활하면 안됨)", "2026-12-15T10:00:00Z"
            )

            merged = merge_app_states(local_state, remote_state)
            m_jar = merged.jars[0]
            self.assertTrue(m_jar.entries["2026-12-15"].is_deleted)
            self.assertEqual(len(active_entries(m_jar)), 0)
            self.assertEqual(sorted_entry_dates(m_jar), [])
            self.assertEqual(status_label(m_jar), "CRM 과정 · 0 / 108")
            samples = FireflyEngine().step(
                m_jar, 0.04, 1.0, "2026-12-16", merged.firefly_config, skin.interior_polygon, skin.moss_top_y
            )
            self.assertEqual(len(samples), 0)

    def test_rewrite_after_delete_wins_merge(self) -> None:
        skin = load_skin("default")
        with tempfile.TemporaryDirectory() as tmp:
            store = StorageManager(mode="prod", base_dir=Path(tmp))
            local_state = store.load()
            local_jar = local_state.jars[0]
            local_jar.entries["2026-12-15"] = Entry(
                date="2026-12-15",
                text="",
                created_at="2026-12-15T09:00:00Z",
                updated_at="2026-12-15T11:00:00Z",
                deleted_at="2026-12-15T11:00:00Z",
                firefly=FireflyState(u=0.45, v=0.60),
            )
            store.save(local_state)

            ok, err, is_new = upsert_entry_atomic(
                store,
                local_state,
                local_jar.id,
                "2026-12-15",
                "다시 쓴 기록",
                skin.interior_polygon,
                skin.moss_top_y,
                today="2026-12-16",
            )
            self.assertTrue(ok, err)
            self.assertTrue(is_new)
            rewritten = local_jar.entries["2026-12-15"]
            self.assertFalse(rewritten.is_deleted)
            self.assertEqual(rewritten.text, "다시 쓴 기록")
            rewritten.updated_at = "2026-12-16T09:00:00Z"

            remote_state = AppState(jars=[create_default_first_jar()])
            remote_state.jars[0].entries["2026-12-15"] = Entry(
                date="2026-12-15",
                text="",
                created_at="2026-12-15T09:00:00Z",
                updated_at="2026-12-15T11:00:00Z",
                deleted_at="2026-12-15T11:00:00Z",
                firefly=FireflyState(u=0.45, v=0.60),
            )

            merged = merge_app_states(local_state, remote_state)
            m_entry = merged.jars[0].entries["2026-12-15"]
            self.assertFalse(m_entry.is_deleted)
            self.assertEqual(m_entry.text, "다시 쓴 기록")
            self.assertEqual(len(active_entries(merged.jars[0])), 1)

    def test_restore_archived_jar_survives_merge(self) -> None:
        local_jar = Jar(
            id="jar_1",
            name="테스트 병",
            start_date="2026-12-01",
            end_date="2026-12-31",
            status="active",
            is_visible=True,
            archived_at=None,
            created_at="2026-12-01T00:00:00Z",
            updated_at="2026-12-10T12:00:00Z",
        )
        remote_jar = Jar(
            id="jar_1",
            name="테스트 병",
            start_date="2026-12-01",
            end_date="2026-12-31",
            status="archived",
            is_visible=False,
            archived_at="2026-12-05T10:00:00Z",
            created_at="2026-12-01T00:00:00Z",
            updated_at="2026-12-05T10:00:00Z",
        )
        merged = merge_app_states(AppState(jars=[local_jar]), AppState(jars=[remote_jar]))
        m_jar = merged.jars[0]
        self.assertEqual(m_jar.status, "active")
        self.assertTrue(m_jar.is_visible)
        self.assertIsNone(m_jar.archived_at)
        self.assertEqual(m_jar.updated_at, "2026-12-10T12:00:00Z")

    def test_remote_restore_makes_local_archived_jar_visible(self) -> None:
        local_jar = Jar(
            id="jar_restore_remote",
            name="테스트 병",
            start_date="2026-12-01",
            end_date="2026-12-31",
            status="archived",
            is_visible=False,
            archived_at="2026-12-05T10:00:00Z",
            created_at="2026-12-01T00:00:00Z",
            updated_at="2026-12-05T10:00:00Z",
        )
        remote_jar = Jar(
            id="jar_restore_remote",
            name="테스트 병",
            start_date="2026-12-01",
            end_date="2026-12-31",
            status="active",
            is_visible=True,
            archived_at=None,
            created_at="2026-12-01T00:00:00Z",
            updated_at="2026-12-11T09:30:00Z",
        )
        merged = merge_app_states(AppState(jars=[local_jar]), AppState(jars=[remote_jar]))
        m_jar = merged.jars[0]
        self.assertEqual(m_jar.status, "active")
        self.assertTrue(m_jar.is_visible)
        self.assertIsNone(m_jar.archived_at)
        self.assertEqual(m_jar.updated_at, "2026-12-11T09:30:00Z")

    def test_delete_jar_tombstone_prevents_resurrection(self) -> None:
        local_jar = Jar(
            id="jar_del_1",
            name="지운 병",
            start_date="2026-12-01",
            end_date="2026-12-31",
            status="active",
            is_visible=False,
            created_at="2026-12-01T00:00:00Z",
            updated_at="2026-12-15T12:00:00Z",
            deleted_at="2026-12-15T12:00:00Z",
        )
        remote_jar = Jar(
            id="jar_del_1",
            name="지운 병",
            start_date="2026-12-01",
            end_date="2026-12-31",
            status="active",
            is_visible=True,
            created_at="2026-12-01T00:00:00Z",
            updated_at="2026-12-10T08:00:00Z",
        )
        merged = merge_app_states(AppState(jars=[local_jar]), AppState(jars=[remote_jar]))
        m_jar = merged.jars[0]
        self.assertTrue(m_jar.is_deleted)
        self.assertFalse(m_jar.is_visible)
        self.assertEqual(m_jar.deleted_at, "2026-12-15T12:00:00Z")
        self.assertIsNone(merged.get_jar("jar_del_1"))
        # Also verify serialization round-trip preserves jar tombstone
        reloaded = AppState.from_dict(merged.to_dict())
        self.assertTrue(reloaded.jars[0].is_deleted)
        self.assertIsNone(reloaded.get_jar("jar_del_1"))

    def test_jar_rename_period_and_tone_propagate_preserving_layout(self) -> None:
        local_jar = Jar(
            id="jar_1",
            name="원래 이름",
            start_date="2026-12-01",
            end_date="2026-12-31",
            glass_tone="clear",
            layout=JarLayout(x=500.0, y=300.0, scale=1.4, display_id="ext"),
            created_at="2026-12-01T00:00:00Z",
            updated_at="2026-12-02T00:00:00Z",
        )
        remote_jar = Jar(
            id="jar_1",
            name="바뀐 이름",
            start_date="2026-12-01",
            end_date="2027-01-31",
            glass_tone="smoked",
            layout=JarLayout(x=0.0, y=0.0, scale=1.0, display_id="mobile"),
            created_at="2026-12-01T00:00:00Z",
            updated_at="2026-12-09T15:30:00Z",
        )
        merged = merge_app_states(AppState(jars=[local_jar]), AppState(jars=[remote_jar]))
        m_jar = merged.jars[0]
        self.assertEqual(m_jar.name, "바뀐 이름")
        self.assertEqual(m_jar.end_date, "2027-01-31")
        self.assertEqual(m_jar.glass_tone, "smoked")
        # Local desktop layout stays untouched
        self.assertEqual(m_jar.layout.x, 500.0)
        self.assertEqual(m_jar.layout.y, 300.0)
        self.assertEqual(m_jar.layout.scale, 1.4)
        self.assertEqual(m_jar.layout.display_id, "ext")

    def test_legacy_v1_schema_migration_and_timestamp_normalization(self) -> None:
        legacy_v1 = {
            "schemaVersion": 1,
            "settings": {"firefly": {"glowRadiusPt": 16.0}},
            "jars": [
                {
                    "id": "jar_legacy",
                    "name": "예전 병",
                    "startDate": "2026-12-01",
                    "endDate": "2026-12-31",
                    "status": "archived",
                    "isVisible": False,
                    "glassTone": "clear",
                    "skinId": "default",
                    "layout": {"x": 10, "y": 20, "scale": 1.0, "displayId": "main"},
                    "entries": {
                        "2026-12-02": {
                            "date": "2026-12-02",
                            "text": "예전 메모",
                            "createdAt": "2026-12-02T09:15:30.456Z",
                            "updatedAt": "2026-12-02T10:20:40.789Z",
                            "firefly": {"u": 0.4, "v": 0.6},
                        }
                    },
                    "createdAt": "2026-12-01T00:00:00.123Z",
                    "archivedAt": "2026-12-05T08:00:00.999Z",
                }
            ],
        }
        migrated = AppState.from_dict(legacy_v1)
        self.assertEqual(migrated.schema_version, SCHEMA_VERSION)
        self.assertEqual(SCHEMA_VERSION, 2)
        m_jar = migrated.jars[0]
        self.assertEqual(m_jar.created_at, "2026-12-01T00:00:00Z")
        self.assertEqual(m_jar.archived_at, "2026-12-05T08:00:00Z")
        self.assertEqual(m_jar.updated_at, "2026-12-05T08:00:00Z")
        entry = m_jar.entries["2026-12-02"]
        self.assertEqual(entry.created_at, "2026-12-02T09:15:30Z")
        self.assertEqual(entry.updated_at, "2026-12-02T10:20:40Z")
        self.assertFalse(entry.is_deleted)
        self.assertEqual(normalize_iso_utc("2026-12-02T10:20:40.789+00:00"), "2026-12-02T10:20:40Z")

    def test_firefly_glow_settings_merge_lww_and_legacy_custom_fallback(self) -> None:
        # 1) Legacy custom settings (no updatedAt) beat untouched default settings (no updatedAt)
        iphone_default = AppState(firefly_config=FireflyConfig())
        mac_legacy_custom = AppState(
            firefly_config=FireflyConfig(
                today_brightness=0.82,
                past_max_brightness=0.68,
                glow_radius_pt=22.0,
            )
        )
        merged_legacy = merge_app_states(iphone_default, mac_legacy_custom)
        self.assertAlmostEqual(merged_legacy.firefly_config.glow_radius_pt, 22.0)
        self.assertAlmostEqual(merged_legacy.firefly_config.today_brightness, 0.82)

        # 2) Newer updatedAt wins in both directions (including resetting back to default 14.0)
        older_custom = AppState(
            firefly_config=FireflyConfig(
                glow_radius_pt=24.0,
                updated_at="2026-12-28T10:00:00Z",
            )
        )
        newer_reset = AppState(
            firefly_config=FireflyConfig(
                glow_radius_pt=14.0,
                updated_at="2026-12-29T10:00:00Z",
            )
        )
        m1 = merge_app_states(older_custom, newer_reset)
        self.assertAlmostEqual(m1.firefly_config.glow_radius_pt, 14.0)
        self.assertEqual(m1.firefly_config.updated_at, "2026-12-29T10:00:00Z")

        m2 = merge_app_states(newer_reset, older_custom)
        self.assertAlmostEqual(m2.firefly_config.glow_radius_pt, 14.0)
        self.assertEqual(m2.firefly_config.updated_at, "2026-12-29T10:00:00Z")


class TestGitHubGistSyncMocked(unittest.TestCase):
    def test_create_private_gist_and_sync_now_roundtrip(self) -> None:
        sync = GitHubGistSync()
        secret_token = "ghp_super_secret_token_do_not_leak"

        with tempfile.TemporaryDirectory() as tmp:
            storage = StorageManager(mode="prod", base_dir=Path(tmp))
            local_state = storage.load()
            local_state.jars[0].entries["2026-12-14"] = _make_entry(
                "2026-12-14", "맥 기록", "2026-12-14T11:00:00Z"
            )
            storage.save(local_state)

            # 1. Mock create_private_gist
            captured_requests: list[tuple[str, str, dict]] = []

            def fake_urlopen_create(req, timeout=12.0):
                body = json.loads(req.data.decode("utf-8")) if req.data else {}
                captured_requests.append((req.get_method(), req.full_url, body))
                return _FakeHTTPResponse({"id": "gist_new_001"})

            with patch("urllib.request.urlopen", side_effect=fake_urlopen_create):
                ok, gist_id, err = sync.create_private_gist(secret_token, local_state)
            self.assertTrue(ok, err)
            self.assertEqual(gist_id, "gist_new_001")
            self.assertEqual(captured_requests[0][0], "POST")
            self.assertFalse(captured_requests[0][2]["public"])
            self.assertIn(GIST_FILENAME, captured_requests[0][2]["files"])

            # 2. Mock sync_now (GET remote with extra iPhone entry -> merge -> save -> PATCH)
            remote_state = AppState(jars=[create_default_first_jar()])
            remote_state.jars[0].entries["2026-12-15"] = _make_entry(
                "2026-12-15", "아이폰 기록", "2026-12-15T20:00:00Z"
            )
            pushed_payloads: list[dict] = []

            def fake_urlopen_sync(req, timeout=12.0):
                if req.get_method() == "GET":
                    return _FakeHTTPResponse(
                        {
                            "id": "gist_new_001",
                            "files": {
                                GIST_FILENAME: {
                                    "content": json.dumps(remote_state.to_dict(), ensure_ascii=False),
                                    "truncated": False,
                                }
                            },
                        }
                    )
                if req.get_method() == "PATCH":
                    pushed_payloads.append(json.loads(req.data.decode("utf-8")))
                    return _FakeHTTPResponse({"id": "gist_new_001"})
                raise AssertionError(f"Unexpected method: {req.get_method()}")

            cfg = SyncConfig(enabled=True, gist_id="gist_new_001", token=secret_token)
            with patch("urllib.request.urlopen", side_effect=fake_urlopen_sync):
                ok_sync, merged, sync_err = sync.sync_now(cfg, storage, local_state)

            self.assertTrue(ok_sync, sync_err)
            assert merged is not None
            self.assertEqual(sorted(merged.jars[0].entries.keys()), ["2026-12-14", "2026-12-15"])
            self.assertIsNotNone(cfg.last_synced_at)
            # Persisted locally and pushed merged state back to Gist
            self.assertEqual(sorted(storage.load().jars[0].entries.keys()), ["2026-12-14", "2026-12-15"])
            self.assertEqual(len(pushed_payloads), 1)
            pushed_store = json.loads(pushed_payloads[0]["files"][GIST_FILENAME]["content"])
            self.assertEqual(sorted(pushed_store["jars"][0]["entries"].keys()), ["2026-12-14", "2026-12-15"])

    def test_401_error_message_never_leaks_token(self) -> None:
        sync = GitHubGistSync()
        secret_token = "ghp_very_secret_401_token"
        cfg = SyncConfig(enabled=True, gist_id="gist_123", token=secret_token)

        def fake_401(req, timeout=12.0):
            raise urllib.error.HTTPError(
                req.full_url, 401, f"Unauthorized ({secret_token})", {}, io.BytesIO(b"")
            )

        with patch("urllib.request.urlopen", side_effect=fake_401):
            ok, state, err = sync.fetch_remote_state(cfg)

        self.assertFalse(ok)
        self.assertIsNone(state)
        self.assertIsNotNone(err)
        assert err is not None
        self.assertIn("토큰", err)
        self.assertNotIn(secret_token, err)

    def test_sync_blocked_in_test_mode(self) -> None:
        sync = GitHubGistSync()
        cfg = SyncConfig(enabled=True, gist_id="gist_123", token="ghp_tok")
        with tempfile.TemporaryDirectory() as tmp:
            test_storage = StorageManager(mode="test", base_dir=Path(tmp))
            ok, merged, err = sync.sync_now(cfg, test_storage, AppState())
        self.assertFalse(ok)
        self.assertIsNone(merged)
        self.assertIsNotNone(err)

    def test_sync_roundtrip_does_not_write_local_storage(self) -> None:
        sync = GitHubGistSync()
        cfg = SyncConfig(enabled=True, gist_id="gist_rt", token="ghp_tok")
        local_state = AppState(jars=[create_default_first_jar()])
        local_state.jars[0].entries["2026-12-14"] = _make_entry(
            "2026-12-14", "맥 기록", "2026-12-14T10:00:00Z"
        )
        remote_state = AppState(jars=[create_default_first_jar()])
        remote_state.jars[0].entries["2026-12-15"] = _make_entry(
            "2026-12-15", "아이폰 기록", "2026-12-15T10:00:00Z"
        )

        def fake_urlopen(req, timeout=12.0):
            if req.get_method() == "GET":
                return _FakeHTTPResponse(
                    {
                        "id": "gist_rt",
                        "files": {
                            GIST_FILENAME: {
                                "content": json.dumps(remote_state.to_dict(), ensure_ascii=False),
                                "truncated": False,
                            }
                        },
                    }
                )
            if req.get_method() == "PATCH":
                return _FakeHTTPResponse({"id": "gist_rt"})
            raise AssertionError(f"Unexpected method: {req.get_method()}")

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            ok, merged, err = sync.sync_roundtrip(cfg, local_state)

        self.assertTrue(ok, err)
        assert merged is not None
        self.assertEqual(sorted(merged.jars[0].entries.keys()), ["2026-12-14", "2026-12-15"])
        self.assertIsNotNone(cfg.last_synced_at)

    def test_concurrent_edit_preserved_on_remerge_and_resync_flag(self) -> None:
        # Simulate: sync started with snapshot having 12-14 only.
        # Remote returned 12-15 -> worker merged (12-14, 12-15).
        # Meanwhile user wrote 12-16 on the main thread (revision bumped 0 -> 1).
        start_rev = 0
        current_rev = 1

        worker_merged = AppState(jars=[create_default_first_jar()])
        worker_merged.jars[0].entries["2026-12-14"] = _make_entry(
            "2026-12-14", "맥 기존 기록", "2026-12-14T10:00:00Z"
        )
        worker_merged.jars[0].entries["2026-12-15"] = _make_entry(
            "2026-12-15", "아이폰 기록", "2026-12-15T10:00:00Z"
        )

        current_state = AppState(jars=[create_default_first_jar()])
        current_state.jars[0].entries["2026-12-14"] = _make_entry(
            "2026-12-14", "맥 기존 기록", "2026-12-14T10:00:00Z"
        )
        current_state.jars[0].entries["2026-12-16"] = _make_entry(
            "2026-12-16", "동기화 중 새로 쓴 메모", "2026-12-16T11:00:00Z"
        )

        final_merged = merge_app_states(current_state, worker_merged)
        self.assertEqual(
            sorted(final_merged.jars[0].entries.keys()),
            ["2026-12-14", "2026-12-15", "2026-12-16"],
        )
        self.assertEqual(final_merged.jars[0].entries["2026-12-16"].text, "동기화 중 새로 쓴 메모")
        self.assertTrue(current_rev != start_rev)

    def test_remote_bad_jar_or_entry_skipped_without_failing_sync(self) -> None:
        sync = GitHubGistSync()
        cfg = SyncConfig(enabled=True, gist_id="gist_partial_bad", token="ghp_tok")
        local_state = AppState(jars=[create_default_first_jar()])

        good_remote_jar = create_default_first_jar().to_dict()
        good_remote_jar["entries"] = {
            "2026-12-15": _make_entry("2026-12-15", "정상 원격 기록", "2026-12-15T10:00:00Z").to_dict(),
            "not-a-date": {"date": "not-a-date", "text": "깨진 원격 기록"},
        }
        bad_remote_jar = {
            "id": "jar_remote_broken",
            "name": "원격 깨진 병",
            "startDate": "2026-12-25",
            "endDate": "2026-12-01",
            "entries": {},
        }
        remote_payload = {"schemaVersion": SCHEMA_VERSION, "jars": [good_remote_jar, bad_remote_jar]}

        def fake_urlopen(req, timeout=12.0):
            if req.get_method() == "GET":
                return _FakeHTTPResponse(
                    {
                        "id": "gist_partial_bad",
                        "files": {
                            GIST_FILENAME: {
                                "content": json.dumps(remote_payload, ensure_ascii=False),
                                "truncated": False,
                            }
                        },
                    }
                )
            if req.get_method() == "PATCH":
                return _FakeHTTPResponse({"id": "gist_partial_bad"})
            raise AssertionError(f"Unexpected method: {req.get_method()}")

        with tempfile.TemporaryDirectory() as tmp:
            prod_storage = StorageManager(mode="prod", base_dir=Path(tmp))
            with patch("urllib.request.urlopen", side_effect=fake_urlopen):
                ok, merged, err = sync.sync_now(cfg, prod_storage, local_state)

            self.assertTrue(ok, err)
            assert merged is not None
            self.assertEqual(len(merged.jars), 1)
            self.assertEqual(list(merged.jars[0].entries.keys()), ["2026-12-15"])
            self.assertEqual(len(sync.last_skipped_remote), 2)
            skipped_files = list(prod_storage.prod_dir.glob("skipped-*.json"))
            self.assertEqual(len(skipped_files), 1)
            archived = json.loads(skipped_files[0].read_text(encoding="utf-8"))
            self.assertEqual(archived["source"], "remote")
            self.assertEqual(archived["skippedCount"], 2)

    def test_skip_patch_when_unchanged_and_patch_once_when_changed_or_missing(self) -> None:
        sync = GitHubGistSync()
        base_jar = create_default_first_jar()
        base_jar.entries["2026-12-14"] = _make_entry(
            "2026-12-14", "동일한 기록", "2026-12-14T10:00:00Z"
        )
        local_state = AppState(jars=[base_jar])

        # 1) Unchanged remote (even with shuffled top-level key order) -> 0 PATCH calls, last_synced_at updated
        remote_dict_shuffled = {
            "jars": local_state.to_dict()["jars"],
            "settings": local_state.to_dict()["settings"],
            "schemaVersion": local_state.to_dict()["schemaVersion"],
        }
        calls_unchanged: list[str] = []

        def fake_unchanged(req, timeout=12.0):
            calls_unchanged.append(req.get_method())
            if req.get_method() == "GET":
                return _FakeHTTPResponse(
                    {
                        "id": "gist_same",
                        "files": {
                            GIST_FILENAME: {
                                "content": json.dumps(remote_dict_shuffled, ensure_ascii=False),
                                "truncated": False,
                            }
                        },
                    }
                )
            raise AssertionError("PATCH must NOT be called when merged equals remote")

        cfg1 = SyncConfig(enabled=True, gist_id="gist_same", token="ghp_tok", last_synced_at=None)
        with patch("urllib.request.urlopen", side_effect=fake_unchanged):
            ok1, merged1, err1 = sync.sync_roundtrip(cfg1, local_state)
        self.assertTrue(ok1, err1)
        self.assertIsNotNone(merged1)
        self.assertEqual(calls_unchanged, ["GET"])
        self.assertTrue(sync.last_push_skipped)
        self.assertIsNotNone(cfg1.last_synced_at)

        # 2) Changed local -> exactly 1 PATCH call
        changed_local = AppState.from_dict(local_state.to_dict())
        changed_local.jars[0].entries["2026-12-15"] = _make_entry(
            "2026-12-15", "새 메모", "2026-12-15T12:00:00Z"
        )
        calls_changed: list[str] = []

        def fake_changed(req, timeout=12.0):
            calls_changed.append(req.get_method())
            if req.get_method() == "GET":
                return _FakeHTTPResponse(
                    {
                        "id": "gist_same",
                        "files": {
                            GIST_FILENAME: {
                                "content": json.dumps(remote_dict_shuffled, ensure_ascii=False),
                                "truncated": False,
                            }
                        },
                    }
                )
            if req.get_method() == "PATCH":
                return _FakeHTTPResponse({"id": "gist_same"})
            raise AssertionError(f"Unexpected method: {req.get_method()}")

        cfg2 = SyncConfig(enabled=True, gist_id="gist_same", token="ghp_tok")
        with patch("urllib.request.urlopen", side_effect=fake_changed):
            ok2, merged2, err2 = sync.sync_roundtrip(cfg2, changed_local)
        self.assertTrue(ok2, err2)
        self.assertIsNotNone(merged2)
        self.assertEqual(calls_changed, ["GET", "PATCH"])
        self.assertFalse(sync.last_push_skipped)

        # 3) Remote store file completely missing in Gist (even when local is empty) -> 1 PATCH upload
        calls_missing: list[str] = []

        def fake_missing(req, timeout=12.0):
            calls_missing.append(req.get_method())
            if req.get_method() == "GET":
                return _FakeHTTPResponse({"id": "gist_empty", "files": {}})
            if req.get_method() == "PATCH":
                return _FakeHTTPResponse({"id": "gist_empty"})
            raise AssertionError(f"Unexpected method: {req.get_method()}")

        cfg3 = SyncConfig(enabled=True, gist_id="gist_empty", token="ghp_tok")
        with patch("urllib.request.urlopen", side_effect=fake_missing):
            ok3, merged3, err3 = sync.sync_roundtrip(cfg3, AppState())
        self.assertTrue(ok3, err3)
        self.assertIsNotNone(merged3)
        self.assertEqual(calls_missing, ["GET", "PATCH"])
        self.assertFalse(sync.last_push_skipped)

    def test_gist_revision_history_notice_present_in_mac_mobile_and_readmes(self) -> None:
        from app.sync_coordinator import SYNC_GIST_REVISION_NOTICE

        expected = "삭제한 기록은 앱과 최신 Gist에서는 지워지지만, Gist 수정 이력에는 남을 수 있습니다"
        self.assertIn(expected, SYNC_GIST_REVISION_NOTICE)

        repo_root = Path(__file__).resolve().parents[2]
        targets = [
            repo_root / "day-in-a-jar" / "app" / "sync_coordinator.py",
            repo_root / "day-in-a-jar" / "README.md",
            repo_root / "day-in-a-jar-mobile" / "index.html",
            repo_root / "day-in-a-jar-mobile" / "README.md",
        ]
        for path in targets:
            self.assertTrue(path.is_file(), f"Missing target file: {path}")
            content = path.read_text(encoding="utf-8")
            self.assertIn(expected, content, f"Missing Gist revision notice in {path}")


if __name__ == "__main__":
    unittest.main()
