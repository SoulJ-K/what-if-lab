#!/usr/bin/env python3
"""Entrypoint for Day in a Jar (하루유리병) macOS desktop mini-app."""

from __future__ import annotations

import argparse
import atexit
import os
import signal
import sys

from Cocoa import NSApp, NSApplication, NSApplicationActivationPolicyAccessory

from app.controller import DayInAJarController


PID_FILE = "/tmp/day_in_a_jar.pid"


def acquire_single_instance_lock() -> bool:
    """Prevent launching duplicate instances."""
    if os.path.exists(PID_FILE):
        try:
            with open(PID_FILE, "r", encoding="utf-8") as f:
                old_pid = int(f.read().strip())
            os.kill(old_pid, 0)
            return False
        except (ValueError, ProcessLookupError, PermissionError, OSError):
            pass

    try:
        with open(PID_FILE, "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
    except OSError:
        pass

    def _cleanup() -> None:
        try:
            if os.path.exists(PID_FILE):
                with open(PID_FILE, "r", encoding="utf-8") as f:
                    if f.read().strip() == str(os.getpid()):
                        os.remove(PID_FILE)
        except OSError:
            pass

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


def main(argv: list[str] | None = None) -> int:
    global _CONTROLLER
    args = parse_args(sys.argv[1:] if argv is None else argv)

    if not acquire_single_instance_lock():
        print("🫙 하루유리병이 이미 실행 중입니다! 상단 메뉴바의 🫙 아이콘을 확인해 주세요.")
        return 0

    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)

    controller = DayInAJarController.alloc().initWithTestPreset_(args.test_preset)
    # Retain strong reference at module level (NSApplication does not allow custom Python attributes)
    _CONTROLLER = controller

    signal.signal(signal.SIGINT, lambda *_: NSApp.terminate_(None))
    signal.signal(signal.SIGTERM, lambda *_: os._exit(0))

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
