"""Comprehensive unit tests for day-in-a-jar core models, storage, firefly engine, and assets."""

from __future__ import annotations

import random
import tempfile
import unittest
from pathlib import Path

from app.assets import SkinAssetBundle, hit_test_cork, hit_test_jar_body, load_skin
from app.firefly_engine import (
    FireflyEngine,
    compute_firefly_brightness,
    delete_entry_atomic,
    point_in_polygon,
    upsert_entry_atomic,
)
from app.models import (
    AppState,
    FireflyConfig,
    JarLayout,
    active_entries,
    allowed_date_bounds,
    can_record_date,
    create_default_first_jar,
    create_jar,
    is_past_end_date,
    sorted_entry_dates,
    status_label,
    total_days,
)
from app.storage import StorageManager, build_test_preset


class _FailingStorage:
    """Mock storage whose save always fails to verify atomic rollback."""

    def save(self, state: AppState) -> tuple[bool, str]:
        return (False, "디스크 쓰기 권한 오류 (시뮬레이션)")


class TestModelsAndDateRules(unittest.TestCase):
    def test_default_first_jar_crm_108_days(self) -> None:
        jar = create_default_first_jar()
        self.assertEqual(jar.name, "CRM 과정")
        self.assertEqual(jar.start_date, "2026-12-14")
        self.assertEqual(jar.end_date, "2027-03-31")
        self.assertEqual(total_days(jar), 108)
        self.assertEqual(status_label(jar), "CRM 과정 · 0 / 108")

    def test_ongoing_jar_status_label(self) -> None:
        jar = create_jar(name="독서 노트", start_date="2026-12-01", end_date=None)
        self.assertIsNone(total_days(jar))
        self.assertEqual(status_label(jar), "독서 노트 · 0일")
        self.assertFalse(is_past_end_date(jar, today="2030-01-01"))

    def test_date_validation_boundaries(self) -> None:
        jar = create_default_first_jar()
        today = "2026-12-20"

        # Today & retroactive past within range -> allowed
        self.assertEqual(can_record_date(jar, "2026-12-20", today=today)[0], True)
        self.assertEqual(can_record_date(jar, "2026-12-14", today=today)[0], True)
        self.assertEqual(can_record_date(jar, "2026-12-16", today=today)[0], True)

        # Future date -> blocked
        ok_future, _ = can_record_date(jar, "2026-12-21", today=today)
        self.assertFalse(ok_future)

        # Before start_date -> blocked
        ok_before, _ = can_record_date(jar, "2026-12-13", today=today)
        self.assertFalse(ok_before)

        # After end_date -> blocked, but retroactive inside period still allowed
        after_end_today = "2027-04-05"
        self.assertTrue(is_past_end_date(jar, today=after_end_today))
        self.assertFalse(can_record_date(jar, "2027-04-01", today=after_end_today)[0])
        self.assertTrue(can_record_date(jar, "2027-03-31", today=after_end_today)[0])
        self.assertEqual(
            allowed_date_bounds(jar, today=after_end_today),
            ("2026-12-14", "2027-03-31"),
        )


class TestStorageAndIsolation(unittest.TestCase):
    def setUp(self) -> None:
        self.skin = load_skin("default")

    def test_prod_seed_and_restart_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            prod = StorageManager(mode="prod", base_dir=base)
            state = prod.load()
            self.assertEqual(len(state.jars), 1)
            jar = state.jars[0]
            self.assertEqual(jar.name, "CRM 과정")
            self.assertEqual(total_days(jar), 108)

            # Add two entries (skipping a day — missed days must NOT be force-created)
            engine = FireflyEngine(rng=random.Random(101))
            ok1, _, is_new1 = upsert_entry_atomic(
                prod,
                state,
                jar.id,
                "2026-12-14",
                "첫날 기록",
                self.skin.interior_polygon,
                self.skin.moss_top_y,
                engine=engine,
                today="2026-12-16",
            )
            ok2, _, is_new2 = upsert_entry_atomic(
                prod,
                state,
                jar.id,
                "2026-12-16",
                "셋째날 기록",
                self.skin.interior_polygon,
                self.skin.moss_top_y,
                engine=engine,
                today="2026-12-16",
            )
            self.assertTrue(ok1 and is_new1 and ok2 and is_new2)
            self.assertEqual(len(jar.entries), 2)
            self.assertNotIn("2026-12-15", jar.entries)
            self.assertEqual(status_label(jar), "CRM 과정 · 2 / 108")

            # Editing same date must NOT duplicate firefly
            ok_edit, _, is_new_edit = upsert_entry_atomic(
                prod,
                state,
                jar.id,
                "2026-12-16",
                "셋째날 기록 수정본",
                self.skin.interior_polygon,
                self.skin.moss_top_y,
                engine=engine,
                today="2026-12-16",
            )
            self.assertTrue(ok_edit)
            self.assertFalse(is_new_edit)
            self.assertEqual(len(jar.entries), 2)

            saved_u = jar.entries["2026-12-14"].firefly.u
            saved_v = jar.entries["2026-12-14"].firefly.v

            # Simulate restart by reloading from disk
            reloaded = StorageManager(mode="prod", base_dir=base).load()
            r_jar = reloaded.jars[0]
            self.assertEqual(len(r_jar.entries), 2)
            self.assertEqual(r_jar.entries["2026-12-16"].text, "셋째날 기록 수정본")
            self.assertAlmostEqual(r_jar.entries["2026-12-14"].firefly.u, saved_u, places=4)
            self.assertAlmostEqual(r_jar.entries["2026-12-14"].firefly.v, saved_v, places=4)

    def test_failed_save_never_creates_phantom_firefly(self) -> None:
        state = AppState(jars=[create_default_first_jar()])
        jar = state.jars[0]
        failing = _FailingStorage()
        engine = FireflyEngine(rng=random.Random(7))

        ok, err, is_new = upsert_entry_atomic(
            failing,
            state,
            jar.id,
            "2026-12-16",
            "저장 실패 테스트",
            self.skin.interior_polygon,
            self.skin.moss_top_y,
            engine=engine,
            today="2026-12-16",
        )
        self.assertFalse(ok)
        self.assertFalse(is_new)
        self.assertIsNotNone(err)
        self.assertEqual(len(jar.entries), 0)

    def test_empty_text_rejected_and_delete_atomic(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = StorageManager(mode="prod", base_dir=Path(tmp))
            state = store.load()
            jar = state.jars[0]
            ok_empty, _, _ = upsert_entry_atomic(
                store,
                state,
                jar.id,
                "2026-12-16",
                "   \n  ",
                self.skin.interior_polygon,
                self.skin.moss_top_y,
                today="2026-12-16",
            )
            self.assertFalse(ok_empty)
            self.assertEqual(len(jar.entries), 0)

            ok_add, _, _ = upsert_entry_atomic(
                store,
                state,
                jar.id,
                "2026-12-16",
                "삭제 테스트",
                self.skin.interior_polygon,
                self.skin.moss_top_y,
                today="2026-12-16",
            )
            self.assertTrue(ok_add)
            self.assertEqual(len(jar.entries), 1)

            # Failing delete rolls back
            ok_fail_del, _ = delete_entry_atomic(_FailingStorage(), state, jar.id, "2026-12-16")
            self.assertFalse(ok_fail_del)
            self.assertEqual(len(jar.entries), 1)

            # Successful delete persists as a tombstone (hidden from active views)
            ok_del, _ = delete_entry_atomic(store, state, jar.id, "2026-12-16")
            self.assertTrue(ok_del)
            self.assertEqual(len(active_entries(jar)), 0)
            self.assertIn("2026-12-16", jar.entries)
            self.assertTrue(jar.entries["2026-12-16"].is_deleted)
            self.assertEqual(status_label(jar), "CRM 과정 · 0 / 108")
            self.assertEqual(sorted_entry_dates(jar), [])

    def test_test_mode_strictly_isolated_from_prod(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            prod = StorageManager(mode="prod", base_dir=base)
            prod_state = prod.load()
            prod_snapshot = prod.store_path.read_text(encoding="utf-8")

            test_store = StorageManager(mode="test", base_dir=base)
            for preset in ("2", "10", "50", "108", "multi_jar"):
                t_state = build_test_preset(preset, self.skin, today="2026-12-16")
                ok, err = test_store.save(t_state)
                self.assertTrue(ok, err)
                if preset != "multi_jar":
                    self.assertEqual(len(t_state.jars[0].entries), int(preset))
                    # Verify every firefly sits cleanly inside jar interior above moss
                    for e in t_state.jars[0].entries.values():
                        self.assertTrue(
                            point_in_polygon(e.firefly.u, e.firefly.v, self.skin.interior_polygon)
                        )
                        self.assertLessEqual(e.firefly.v, self.skin.moss_top_y)
                else:
                    self.assertEqual(len(t_state.jars), 4)
                    visible_active = [
                        j for j in t_state.jars if j.status == "active" and j.is_visible
                    ]
                    self.assertEqual(len(visible_active), 3)
                    self.assertIsNone(t_state.jars[1].end_date)
                    self.assertEqual(t_state.jars[2].glass_tone, "smoked")
                    self.assertEqual(t_state.jars[3].status, "archived")
                    self.assertFalse(t_state.jars[3].is_visible)

            # Production store must be byte-for-byte untouched
            self.assertEqual(prod.store_path.read_text(encoding="utf-8"), prod_snapshot)
            self.assertEqual(len(prod.load().jars[0].entries), len(prod_state.jars[0].entries))

    def test_corrupt_store_archived_and_restored_from_latest_backup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = StorageManager(mode="prod", base_dir=Path(tmp))
            state = store.load()
            jar = state.jars[0]
            ok, err, _ = upsert_entry_atomic(
                store,
                state,
                jar.id,
                "2026-12-16",
                "백업에서 살아날 기록",
                self.skin.interior_polygon,
                self.skin.moss_top_y,
                today="2026-12-16",
            )
            self.assertTrue(ok, err)

            # Create an older valid backup and a newer corrupt backup
            if store.backup_dir.exists():
                for existing_bp in store.backup_dir.glob("store-*.json"):
                    existing_bp.unlink()
            store.backup_dir.mkdir(parents=True, exist_ok=True)
            valid_backup = store.backup_dir / "store-2026-12-16.json"
            valid_backup.write_text(store.store_path.read_text(encoding="utf-8"), encoding="utf-8")
            bad_backup = store.backup_dir / "store-2026-12-20.json"
            bad_backup.write_text("{broken backup", encoding="utf-8")

            # Corrupt live store.json
            corrupt_raw = "{not valid json!!!"
            store.store_path.write_text(corrupt_raw, encoding="utf-8")

            reloaded = store.load()
            self.assertIsNotNone(store.last_corrupt_path)
            assert store.last_corrupt_path is not None
            self.assertTrue(store.last_corrupt_path.name.startswith("store.corrupt-"))
            self.assertTrue(store.last_corrupt_path.is_file())
            self.assertEqual(store.last_corrupt_path.read_text(encoding="utf-8"), corrupt_raw)
            self.assertIsNotNone(store.last_recovery_notice)
            assert store.last_recovery_notice is not None
            self.assertIn("store-2026-12-16.json", store.last_recovery_notice)
            # Restored entry matches valid backup
            self.assertEqual(reloaded.jars[0].entries["2026-12-16"].text, "백업에서 살아날 기록")
            # Live store.json is now valid JSON again
            self.assertEqual(store.load().jars[0].entries["2026-12-16"].text, "백업에서 살아날 기록")

    def test_corrupt_store_without_backup_starts_cleanly_and_preserves_corrupt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = StorageManager(mode="prod", base_dir=Path(tmp))
            store.prod_dir.mkdir(parents=True, exist_ok=True)
            corrupt_raw = "<<<completely broken>>>"
            store.store_path.write_text(corrupt_raw, encoding="utf-8")

            reloaded = store.load()
            self.assertIsNotNone(store.last_corrupt_path)
            assert store.last_corrupt_path is not None
            self.assertTrue(store.last_corrupt_path.is_file())
            self.assertEqual(store.last_corrupt_path.read_text(encoding="utf-8"), corrupt_raw)
            self.assertIsNotNone(store.last_recovery_notice)
            assert store.last_recovery_notice is not None
            self.assertIn("복구할 정상 백업이 없어", store.last_recovery_notice)
            self.assertEqual(len(reloaded.jars), 1)
            self.assertTrue(store.store_path.is_file())

    def test_corrupt_non_dict_json_handled_safely(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = StorageManager(mode="prod", base_dir=Path(tmp))
            store.prod_dir.mkdir(parents=True, exist_ok=True)
            store.store_path.write_text("[1, 2, 3]", encoding="utf-8")

            reloaded = store.load()
            self.assertIsNotNone(store.last_corrupt_path)
            assert store.last_corrupt_path is not None
            self.assertEqual(store.last_corrupt_path.read_text(encoding="utf-8"), "[1, 2, 3]")
            self.assertEqual(len(reloaded.jars), 1)

    def test_first_run_without_seed_sets_setup_flag_and_keeps_existing_users_safe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = StorageManager(mode="prod", base_dir=Path(tmp))
            # Brand-new empty store with seed_default_if_empty=False -> no hardcoded CRM jar
            first = store.load(seed_default_if_empty=False)
            self.assertTrue(store.needs_first_jar_setup)
            self.assertEqual(first.jars, [])

            # Existing user store is completely unaffected
            existing = AppState(jars=[create_jar("내 병", "2026-12-01", end_date=None)])
            store.save(existing)
            reloaded = store.load(seed_default_if_empty=False)
            self.assertFalse(store.needs_first_jar_setup)
            self.assertEqual(len(reloaded.jars), 1)
            self.assertEqual(reloaded.jars[0].name, "내 병")

    def test_daily_backup_on_save_and_day_change_keeps_max_five(self) -> None:
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            store = StorageManager(mode="prod", base_dir=Path(tmp))
            jar = create_jar("백업 테스트", "2026-12-01", end_date=None)
            state = AppState(jars=[jar])

            # Day 1: multiple saves produce only 1 backup (keeping first snapshot of the day)
            with mock.patch("app.storage.today_str", return_value="2026-12-01"):
                ok, err = store.save(state)
                self.assertTrue(ok, err)
                day1_backup = store.backup_dir / "store-2026-12-01.json"
                self.assertTrue(day1_backup.is_file())
                first_snapshot = day1_backup.read_text(encoding="utf-8")

                jar.name = "백업 테스트 수정"
                ok2, err2 = store.save(state)
                self.assertTrue(ok2, err2)
                self.assertEqual(len(list(store.backup_dir.glob("store-*.json"))), 1)
                self.assertEqual(day1_backup.read_text(encoding="utf-8"), first_snapshot)

            # Days 2..6 without restarting app: new backup per day, max 5 retained
            for d in ("2026-12-02", "2026-12-03", "2026-12-04", "2026-12-05", "2026-12-06"):
                with mock.patch("app.storage.today_str", return_value=d):
                    jar.name = f"백업 {d}"
                    ok, err = store.save(state)
                    self.assertTrue(ok, err)

            backups = sorted(p.name for p in store.backup_dir.glob("store-*.json"))
            self.assertEqual(
                backups,
                [
                    "store-2026-12-02.json",
                    "store-2026-12-03.json",
                    "store-2026-12-04.json",
                    "store-2026-12-05.json",
                    "store-2026-12-06.json",
                ],
            )

            # Midnight rollover helper creates next day's backup even without saving
            store.ensure_daily_backup(date_str="2026-12-07")
            backups_after_midnight = sorted(p.name for p in store.backup_dir.glob("store-*.json"))
            self.assertEqual(len(backups_after_midnight), 5)
            self.assertNotIn("store-2026-12-02.json", backups_after_midnight)
            self.assertIn("store-2026-12-07.json", backups_after_midnight)

    def test_daily_backup_never_created_in_test_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            test_store = StorageManager(mode="test", base_dir=base)
            state = AppState(jars=[create_jar("테스트 병", "2026-12-01", end_date=None)])
            ok, err = test_store.save(state)
            self.assertTrue(ok, err)
            test_store.ensure_daily_backup(date_str="2026-12-29")
            self.assertFalse(test_store.backup_dir.exists())

    def test_daily_backup_failure_does_not_break_save(self) -> None:
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            store = StorageManager(mode="prod", base_dir=Path(tmp))
            state = AppState(jars=[create_jar("안전 저장", "2026-12-01", end_date=None)])
            with mock.patch("app.storage.shutil.copy2", side_effect=OSError("disk full")):
                ok, err = store.save(state)
            self.assertTrue(ok, err)
            self.assertTrue(store.store_path.is_file())

    def test_partial_bad_jar_skips_only_bad_jar_and_preserves_skipped_file_across_saves(self) -> None:
        import json

        with tempfile.TemporaryDirectory() as tmp:
            store = StorageManager(mode="prod", base_dir=Path(tmp))
            good_jar = create_jar("살아남을 병", "2026-12-01", end_date="2026-12-31")
            state = AppState(jars=[good_jar])
            ok, err, _ = upsert_entry_atomic(
                store,
                state,
                good_jar.id,
                "2026-12-16",
                "백업 이후 새로 쓴 소중한 기록",
                self.skin.interior_polygon,
                self.skin.moss_top_y,
                today="2026-12-16",
            )
            self.assertTrue(ok, err)

            # Inject a malformed second jar (endDate < startDate) directly into store.json
            raw_payload = json.loads(store.store_path.read_text(encoding="utf-8"))
            bad_jar_raw = {
                "id": "jar_bad_period",
                "name": "기간이 꼬인 병",
                "startDate": "2026-12-20",
                "endDate": "2026-12-01",
                "status": "active",
                "entries": {"2026-12-10": {"date": "2026-12-10", "text": "잘못된 병 안의 메모"}},
            }
            raw_payload["jars"].append(bad_jar_raw)
            store.store_path.write_text(json.dumps(raw_payload, ensure_ascii=False), encoding="utf-8")

            reloaded = store.load()
            # Must NOT trigger full corrupt rollback
            self.assertIsNone(store.last_corrupt_path)
            self.assertIsNone(store.last_recovery_notice)
            # Good jar & its entry survive intact!
            self.assertEqual(len(reloaded.jars), 1)
            self.assertEqual(reloaded.jars[0].id, good_jar.id)
            self.assertEqual(reloaded.jars[0].entries["2026-12-16"].text, "백업 이후 새로 쓴 소중한 기록")

            # Skipped jar archived to skipped-<timestamp>.json with user-facing calm notice
            self.assertIsNotNone(store.last_skipped_path)
            self.assertIsNotNone(store.last_skipped_notice)
            assert store.last_skipped_path is not None
            assert store.last_skipped_notice is not None
            self.assertTrue(store.last_skipped_path.name.startswith("skipped-"))
            self.assertIn("따로 보관", store.last_skipped_notice)
            archived_data = json.loads(store.last_skipped_path.read_text(encoding="utf-8"))
            self.assertEqual(archived_data["skippedCount"], 1)
            self.assertEqual(archived_data["items"][0]["kind"], "jar")
            self.assertEqual(archived_data["items"][0]["raw"]["id"], "jar_bad_period")

            # Subsequent save MUST NOT erase or overwrite the archived skipped-<timestamp>.json
            ok2, err2, _ = upsert_entry_atomic(
                store,
                reloaded,
                good_jar.id,
                "2026-12-17",
                "다음 저장 테스트",
                self.skin.interior_polygon,
                self.skin.moss_top_y,
                today="2026-12-17",
            )
            self.assertTrue(ok2, err2)
            self.assertTrue(store.last_skipped_path.is_file())
            archived_after_save = json.loads(store.last_skipped_path.read_text(encoding="utf-8"))
            self.assertEqual(
                archived_after_save["items"][0]["raw"]["entries"]["2026-12-10"]["text"],
                "잘못된 병 안의 메모",
            )

    def test_partial_bad_entry_skips_only_bad_entry_and_keeps_siblings(self) -> None:
        import json

        with tempfile.TemporaryDirectory() as tmp:
            store = StorageManager(mode="prod", base_dir=Path(tmp))
            jar = create_jar("기록 부분 복구 병", "2026-12-01", end_date=None)
            state = AppState(jars=[jar])
            upsert_entry_atomic(
                store,
                state,
                jar.id,
                "2026-12-10",
                "정상 기록 1",
                self.skin.interior_polygon,
                self.skin.moss_top_y,
                today="2026-12-16",
            )
            upsert_entry_atomic(
                store,
                state,
                jar.id,
                "2026-12-12",
                "정상 기록 2",
                self.skin.interior_polygon,
                self.skin.moss_top_y,
                today="2026-12-16",
            )

            raw_payload = json.loads(store.store_path.read_text(encoding="utf-8"))
            raw_payload["jars"][0]["entries"]["2026-99-99"] = {
                "date": "2026-99-99",
                "text": "날짜가 깨진 기록",
                "firefly": {"u": 0.5, "v": 0.5},
            }
            store.store_path.write_text(json.dumps(raw_payload, ensure_ascii=False), encoding="utf-8")

            reloaded = store.load()
            self.assertIsNone(store.last_corrupt_path)
            self.assertEqual(sorted(reloaded.jars[0].entries.keys()), ["2026-12-10", "2026-12-12"])
            assert store.last_skipped_path is not None
            archived = json.loads(store.last_skipped_path.read_text(encoding="utf-8"))
            self.assertEqual(archived["skippedCount"], 1)
            self.assertEqual(archived["items"][0]["kind"], "entry")
            self.assertEqual(archived["items"][0]["date"], "2026-99-99")
            self.assertEqual(archived["items"][0]["raw"]["text"], "날짜가 깨진 기록")

    def test_flock_single_instance_lock_prevents_duplicate(self) -> None:
        import fcntl
        import os
        import subprocess
        import sys

        with tempfile.TemporaryDirectory() as tmp:
            lock_path = Path(tmp) / "day_in_a_jar.lock"
            fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                # Child process must fail to acquire lock while held
                code = (
                    f"from pathlib import Path; import main; "
                    f"print(main.acquire_single_instance_lock(Path({str(lock_path)!r})))"
                )
                proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(proc.stdout.strip(), "False")
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
                os.close(fd)

            # After release, lock can be acquired again cleanly
            code = (
                f"from pathlib import Path; import main; "
                f"print(main.acquire_single_instance_lock(Path({str(lock_path)!r})))"
            )
            proc2 = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
            self.assertEqual(proc2.returncode, 0, proc2.stderr)
            self.assertEqual(proc2.stdout.strip(), "True")


class TestFireflyGlowAndLivingMovement(unittest.TestCase):
    def setUp(self) -> None:
        self.skin = load_skin("default")

    def test_today_steady_upper_bound_and_past_blinking(self) -> None:
        cfg = FireflyConfig(
            today_brightness=1.0,
            past_max_brightness=0.92,
            past_min_brightness=0.34,
            glow_radius_pt=18.0,
            glow_intensity=0.72,
        )
        t_state = build_test_preset("10", self.skin, today="2026-12-16")
        jar = t_state.jars[0]

        today_ff = jar.entries["2026-12-16"].firefly
        past_ff = jar.entries["2026-12-15"].firefly

        # Today's firefly does NOT blink (steady upper bound)
        today_samples = [
            compute_firefly_brightness("2026-12-16", "2026-12-16", today_ff, cfg, t)
            for t in (0.0, 1.3, 3.7, 8.2, 15.0)
        ]
        self.assertTrue(all(b == cfg.today_brightness for b in today_samples))

        # Past firefly blinks strictly below today_brightness and never goes dark (> 0)
        past_samples = [
            compute_firefly_brightness("2026-12-15", "2026-12-16", past_ff, cfg, t * 0.5)
            for t in range(40)
        ]
        self.assertGreater(max(past_samples) - min(past_samples), 0.25)
        self.assertLessEqual(max(past_samples), cfg.past_max_brightness + 1e-6)
        self.assertLess(max(past_samples), cfg.today_brightness)
        self.assertGreaterEqual(min(past_samples), cfg.past_min_brightness - 1e-6)
        self.assertGreater(min(past_samples), 0.0)

        # Independent glow radius configuration does not alter brightness
        cfg_big_glow = FireflyConfig(today_brightness=1.0, glow_radius_pt=30.0)
        self.assertEqual(
            compute_firefly_brightness("2026-12-16", "2026-12-16", today_ff, cfg_big_glow, 2.0),
            1.0,
        )

    def test_midnight_rollover_smooth_transition(self) -> None:
        cfg = FireflyConfig(today_brightness=1.0, past_max_brightness=0.92, past_min_brightness=0.34)
        t_state = build_test_preset("2", self.skin, today="2026-12-16")
        jar = t_state.jars[0]
        engine = FireflyEngine(rng=random.Random(5))

        # Before midnight: 2026-12-16 is today (steady 1.0)
        samples_before = engine.step(
            jar, 0.03, 1.0, "2026-12-16", cfg, self.skin.interior_polygon, self.skin.moss_top_y
        )
        b_before = {s.date: s.brightness for s in samples_before}["2026-12-16"]
        self.assertEqual(b_before, 1.0)

        # Midnight rollover to 2026-12-17
        engine.trigger_midnight_rollover(jar.id, "2026-12-16", "2026-12-17")
        # Early in cross-fade: still close to 1.0, then transitions below past_max_brightness
        s_mid = engine.step(
            jar, 0.2, 1.2, "2026-12-17", cfg, self.skin.interior_polygon, self.skin.moss_top_y
        )
        self.assertFalse({s.date: s.is_today for s in s_mid}["2026-12-16"])

        # After cross-fade finishes (> 1.8s), brightness stays <= past_max_brightness
        for step_i in range(12):
            s_after = engine.step(
                jar,
                0.2,
                1.4 + step_i * 0.2,
                "2026-12-17",
                cfg,
                self.skin.interior_polygon,
                self.skin.moss_top_y,
            )
        b_after = {s.date: s.brightness for s in s_after}["2026-12-16"]
        self.assertLessEqual(b_after, cfg.past_max_brightness + 1e-6)

    def test_random_repositioning_on_add_and_hover_freeze(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = StorageManager(mode="prod", base_dir=Path(tmp))
            state = store.load()
            jar = state.jars[0]
            engine = FireflyEngine(rng=random.Random(99), wander_interval_range=(10.0, 12.0))

            # Add 1st entry
            upsert_entry_atomic(
                store,
                state,
                jar.id,
                "2026-12-14",
                "첫 기록",
                self.skin.interior_polygon,
                self.skin.moss_top_y,
                engine=engine,
                today="2026-12-16",
            )
            orig_pos = (jar.entries["2026-12-14"].firefly.u, jar.entries["2026-12-14"].firefly.v)

            # Add 2nd entry -> 1st firefly should randomly reposition to a new D1 spot
            upsert_entry_atomic(
                store,
                state,
                jar.id,
                "2026-12-15",
                "둘째 기록",
                self.skin.interior_polygon,
                self.skin.moss_top_y,
                engine=engine,
                mouth_point=self.skin.mouth_entry_point,
                today="2026-12-16",
                reposition_existing=True,
            )
            new_pos = (jar.entries["2026-12-14"].firefly.u, jar.entries["2026-12-14"].firefly.v)
            self.assertNotEqual(orig_pos, new_pos)
            self.assertTrue(point_in_polygon(new_pos[0], new_pos[1], self.skin.interior_polygon))

            # Step simulation & verify hover freezes hovered firefly
            s1 = engine.step(
                jar,
                0.05,
                5.0,
                "2026-12-16",
                state.firefly_config,
                self.skin.interior_polygon,
                self.skin.moss_top_y,
                hovered_date="2026-12-14",
            )
            pos1 = {s.date: (s.u, s.v) for s in s1}["2026-12-14"]
            s2 = engine.step(
                jar,
                0.05,
                6.5,
                "2026-12-16",
                state.firefly_config,
                self.skin.interior_polygon,
                self.skin.moss_top_y,
                hovered_date="2026-12-14",
            )
            pos2 = {s.date: (s.u, s.v) for s in s2}["2026-12-14"]
            self.assertEqual(pos1, pos2)

            # Hit-test finds hovered firefly accurately
            hit = engine.find_nearest_firefly(jar, pos2[0], pos2[1], max_dist=0.05)
            self.assertEqual(hit, "2026-12-14")


class TestAssetsAndHitTesting(unittest.TestCase):
    def test_skin_manifest_and_hit_zones(self) -> None:
        skin = load_skin("default")
        self.assertEqual(skin.id, "default")
        self.assertEqual(skin.version, 3)
        self.assertEqual(skin.canvas_width, 900)
        self.assertEqual(skin.canvas_height, 1500)
        self.assertEqual(skin.default_display_width, 50.0)
        self.assertEqual(JarLayout(scale=4.4).scale, 4.4)
        self.assertIsNotNone(skin.layer_path("jarFront"))
        self.assertIsNotNone(skin.layer_path("moss"))
        self.assertIsNotNone(skin.layer_path("cork"))
        self.assertIsNotNone(skin.layer_path("fireflyCore"))
        self.assertIsNotNone(skin.layer_path("fireflyHalo"))
        self.assertTrue(hit_test_cork(skin, 0.50, 0.22))
        self.assertFalse(hit_test_cork(skin, 0.50, 0.60))
        self.assertTrue(hit_test_jar_body(skin, 0.50, 0.60))
        self.assertFalse(hit_test_jar_body(skin, 0.02, 0.02))

        bundle = SkinAssetBundle(skin)
        self.assertIsInstance(bundle.loaded_layers(), list)


class TestFireflyReleaseAndReturn(unittest.TestCase):
    def setUp(self) -> None:
        self.skin = load_skin("default")

    def _run_release_lifecycle(self, count: int) -> float:
        today = "2026-12-16"
        if count == 0:
            state = AppState(jars=[create_default_first_jar()])
        else:
            state = build_test_preset(str(count), self.skin, today=today, seed=42)
        jar = state.jars[0]
        changed_jars: list[str] = []
        engine = FireflyEngine(rng=random.Random(123), on_positions_changed=changed_jars.append)
        roam_bounds = (-0.9, 1.9, -0.75, 1.35)
        pre_anchors = {d: (e.firefly.u, e.firefly.v) for d, e in jar.entries.items()}

        # Prime initial live positions
        dt = 1.0 / 24.0
        sim_t = 0.0
        prev_samples = engine.step(
            jar, dt, sim_t, today, state.firefly_config, self.skin.interior_polygon, self.skin.moss_top_y
        )
        prev_pos = {s.date: (s.u, s.v) for s in prev_samples}

        self.assertFalse(engine.is_releasing(jar.id))
        self.assertEqual(engine.get_release_phase(jar.id), "idle")
        self.assertIsNone(engine.get_release_cork_lift(jar.id))

        started = engine.start_release(jar, self.skin.mouth_entry_point, sim_t, roam_bounds=roam_bounds)
        self.assertTrue(started)
        self.assertTrue(engine.is_releasing(jar.id))
        self.assertEqual(engine.get_release_phase(jar.id), "opening")
        # Duplicate start_release while active must be rejected
        self.assertFalse(engine.start_release(jar, self.skin.mouth_entry_point, sim_t, roam_bounds=roam_bounds))

        seen_outside: set[str] = set()
        seen_phases: set[str] = set()
        max_step_dist = 0.0

        # Simulate up to 42 seconds at 24fps (108 fireflies linger leisurely ~14-21s + staggered exit/return)
        for _ in range(int(42.0 / dt)):
            sim_t += dt
            phase = engine.get_release_phase(jar.id)
            seen_phases.add(phase)
            samples = engine.step(
                jar, dt, sim_t, today, state.firefly_config, self.skin.interior_polygon, self.skin.moss_top_y
            )
            for s in samples:
                # Stay inside roam_bounds when outside
                if s.is_outside:
                    seen_outside.add(s.date)
                    self.assertGreaterEqual(s.u, roam_bounds[0] - 1e-6)
                    self.assertLessEqual(s.u, roam_bounds[1] + 1e-6)
                    self.assertGreaterEqual(s.v, roam_bounds[2] - 1e-6)
                    self.assertLessEqual(s.v, roam_bounds[3] + 1e-6)
                # Glow rules preserved during flight: today steady at upper bound, past strictly below
                if s.is_today:
                    self.assertEqual(s.brightness, state.firefly_config.today_brightness)
                else:
                    self.assertLess(s.brightness, state.firefly_config.today_brightness)
                    self.assertGreater(s.brightness, 0.0)
                # Smooth continuity: no teleportation jump between consecutive frames
                if s.date in prev_pos:
                    du = s.u - prev_pos[s.date][0]
                    dv = s.v - prev_pos[s.date][1]
                    step_d = (du * du + dv * dv) ** 0.5
                    if step_d > max_step_dist:
                        max_step_dist = step_d
                prev_pos[s.date] = (s.u, s.v)

            if not engine.is_releasing(jar.id):
                break

        self.assertFalse(engine.is_releasing(jar.id))
        self.assertEqual(engine.get_release_phase(jar.id), "idle")
        self.assertIsNone(engine.get_release_cork_lift(jar.id))
        self.assertIn("opening", seen_phases)
        self.assertIn("active", seen_phases)
        self.assertIn("closing", seen_phases)
        # Every single firefly must have exited & returned inside
        self.assertEqual(len(seen_outside), count)
        final_samples = engine.step(
            jar, dt, sim_t + dt, today, state.firefly_config, self.skin.interior_polygon, self.skin.moss_top_y
        )
        self.assertTrue(all(not s.is_outside for s in final_samples))
        if count > 0:
            # No teleportation jump (max single-frame step at 24fps stays smooth & small)
            self.assertLess(max_step_dist, 0.09)
            # Returning fireflies must land in fresh random interior spots (not old seats)
            self.assertIn(jar.id, changed_jars)
            moved_count = 0
            for d, entry in jar.entries.items():
                self.assertTrue(point_in_polygon(entry.firefly.u, entry.firefly.v, self.skin.interior_polygon))
                self.assertLessEqual(entry.firefly.v, self.skin.moss_top_y)
                old_u, old_v = pre_anchors[d]
                if ((entry.firefly.u - old_u) ** 2 + (entry.firefly.v - old_v) ** 2) ** 0.5 > 0.01:
                    moved_count += 1
            self.assertEqual(moved_count, count)
        return sim_t

    def test_release_lifecycle_0_2_50_108(self) -> None:
        self._run_release_lifecycle(0)
        dur_2 = self._run_release_lifecycle(2)
        dur_50 = self._run_release_lifecycle(50)
        dur_108 = self._run_release_lifecycle(108)
        # Larger swarms linger noticeably longer than 2 fireflies
        self.assertGreater(dur_50, dur_2 + 5.0)
        self.assertGreater(dur_108, dur_50 + 2.0)

    def test_multi_jar_independent_releases(self) -> None:
        today = "2026-12-16"
        state = build_test_preset("multi_jar", self.skin, today=today, seed=7)
        jar1, jar2 = state.jars[0], state.jars[1]
        engine = FireflyEngine(rng=random.Random(77))
        dt = 0.05
        sim_t = 0.0

        self.assertTrue(engine.start_release(jar1, self.skin.mouth_entry_point, sim_t))
        self.assertFalse(engine.is_releasing(jar2.id))

        # Advance 1.5s, then start jar2 independently
        for _ in range(30):
            sim_t += dt
            engine.step(jar1, dt, sim_t, today, state.firefly_config, self.skin.interior_polygon, self.skin.moss_top_y)
            engine.step(jar2, dt, sim_t, today, state.firefly_config, self.skin.interior_polygon, self.skin.moss_top_y)

        self.assertEqual(engine.get_release_phase(jar1.id), "active")
        self.assertTrue(engine.start_release(jar2, self.skin.mouth_entry_point, sim_t))
        self.assertEqual(engine.get_release_phase(jar2.id), "opening")

        # Cancel jar2 without disturbing jar1
        engine.cancel_release(jar2.id)
        self.assertFalse(engine.is_releasing(jar2.id))
        self.assertTrue(engine.is_releasing(jar1.id))


if __name__ == "__main__":
    unittest.main()
