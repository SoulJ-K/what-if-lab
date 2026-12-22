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
    AppState,
    Entry,
    FireflyConfig,
    FireflyState,
    Jar,
    JarLayout,
    create_default_first_jar,
    create_jar,
)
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


class TestSyncConfigAndPermissions(unittest.TestCase):
    def test_save_and_load_sync_config_0600(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "prod" / "sync_config.json"
            # Missing config returns disabled default
            empty = load_sync_config(cfg_path)
            self.assertFalse(empty.enabled)
            self.assertFalse(empty.is_configured())

            cfg = SyncConfig(
                enabled=True,
                gist_id="abc123gist",
                token="ghp_secret_test_token_999",
                last_synced_at="2026-12-22T06:00:00Z",
            )
            ok, err = save_sync_config(cfg, cfg_path)
            self.assertTrue(ok, err)
            self.assertTrue(cfg_path.is_file())

            # Verify strict owner-only 0o600 permissions
            mode = stat.S_IMODE(os.stat(cfg_path).st_mode)
            self.assertEqual(mode, 0o600)

            reloaded = load_sync_config(cfg_path)
            self.assertTrue(reloaded.enabled)
            self.assertEqual(reloaded.gist_id, "abc123gist")
            self.assertEqual(reloaded.token, "ghp_secret_test_token_999")
            self.assertEqual(reloaded.last_synced_at, "2026-12-22T06:00:00Z")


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


if __name__ == "__main__":
    unittest.main()
