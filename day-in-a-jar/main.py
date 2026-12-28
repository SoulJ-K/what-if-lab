#!/usr/bin/env python3
"""Entrypoint for Day in a Jar (하루유리병) macOS desktop mini-app."""

from __future__ import annotations

import argparse
import atexit
import fcntl
import os
import signal
import sys
from pathlib import Path
from typing import Optional

from Cocoa import NSApp, NSApplication, NSApplicationActivationPolicyAccessory

from app.controller import DayInAJarController


LOCK_FILE = Path.home() / "Library" / "Application Support" / "DayInAJar" / "day_in_a_jar.lock"
_LOCK_FD: Optional[int] = None


def acquire_single_instance_lock(lock_path: Optional[Path] = None) -> bool:
    """Prevent launching duplicate instances using kernel-managed fcntl.flock."""
    global _LOCK_FD
    target = Path(lock_path) if lock_path is not None else LOCK_FILE
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(target), os.O_CREAT | os.O_RDWR, 0o600)
    except OSError:
        return True

    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return False
    except OSError:
        os.close(fd)
        return False

    try:
        os.ftruncate(fd, 0)
        os.write(fd, str(os.getpid()).encode("utf-8"))
    except OSError:
        pass

    _LOCK_FD = fd

    def _cleanup() -> None:
        global _LOCK_FD
        if _LOCK_FD is not None:
            try:
                fcntl.flock(_LOCK_FD, fcntl.LOCK_UN)
                os.close(_LOCK_FD)
            except OSError:
                pass
            _LOCK_FD = None

    atexit.register(_cleanup)
    return True


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Day in a Jar (하루유리병) macOS desktop mini-app")
    parser.add_argument(
        "--test-preset",
        choices=["2", "10", "50", "108", "multi_jar"],
        default=None,
        help="Start directly in isolated developer test mode with the given preset.",
    )
    return parser.parse_args(argv)


_CONTROLLER = None


def _request_graceful_shutdown(_signum=None, _frame=None) -> None:
    """Gracefully terminate via AppKit so pending firefly positions are flushed before exit."""
    ctrl = _CONTROLLER
    if ctrl is not None:
        try:
            ctrl._flush_dirty_positions()
        except Exception:
            pass
    try:
        NSApp.performSelectorOnMainThread_withObject_waitUntilDone_("terminate:", None, False)
    except Exception:
        sys.exit(0)


def main(argv: list[str] | None = None) -> int:
    global _CONTROLLER
    args = parse_args(sys.argv[1:] if argv is None else argv)

    if not acquire_single_instance_lock():
        print("🫙 하루유리병이 이미 실행 중입니다! 상단 메뉴바의 🫙 아이콘을 확인해 주세요.", flush=True)
        return 0

    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)

    controller = DayInAJarController.alloc().initWithTestPreset_(args.test_preset)
    # Retain strong reference at module level (NSApplication does not allow custom Python attributes)
    _CONTROLLER = controller

    signal.signal(signal.SIGINT, _request_graceful_shutdown)
    signal.signal(signal.SIGTERM, _request_graceful_shutdown)

    frames = [
        f"{jw.jar.name}@({int(jw.window.frame().origin.x)},{int(jw.window.frame().origin.y)}) level={jw.window.level()}"
        for jw in controller.jar_windows.values()
    ]
    print(
        f"✨ 하루유리병(Day in a Jar) 실행 중 (PID={os.getpid()}, jars={len(controller.jar_windows)}: {', '.join(frames)})",
        flush=True,
    )
    app.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
