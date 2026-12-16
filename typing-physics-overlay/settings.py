#!/usr/bin/env python3
"""
설정(AppSettings), 화면 기하 정보(ScreenGeometry), 원자적 JSON 저장,
macOS LaunchAgent(로그인 시 자동 실행) 동기화를 담당하는 공유 모듈입니다.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import math
import os
import plistlib
import tempfile
from typing import Any


SETTINGS_DIR = os.path.expanduser(
    "~/Library/Application Support/TypingPhysicsOverlay"
)
SETTINGS_PATH = os.path.join(SETTINGS_DIR, "settings.json")

LAUNCH_AGENT_LABEL = "com.whatiflab.oceanoverlay"
LAUNCH_AGENT_PATH = os.path.expanduser(
    f"~/Library/LaunchAgents/{LAUNCH_AGENT_LABEL}.plist"
)

VALID_THEMES = ("ocean", "snow")
MIN_OPACITY = 0.3
MAX_OPACITY = 1.0
MIN_MAX_HEIGHT = 60.0
MAX_MAX_HEIGHT = 125.0
MIN_IDLE_DRAIN_SECONDS = 0
MAX_IDLE_DRAIN_SECONDS = 3600
MIN_MAX_CREATURES = 1
MAX_MAX_CREATURES = 35
DEFAULT_MAX_CREATURES = 12


@dataclass
class ScreenGeometry:
    """오버레이 윈도우와 Dock·작업영역 경계를 담는 공유 화면 좌표 구조체입니다."""

    frame_x: float
    frame_y: float
    width: float
    height: float
    dock_bottom: float
    wall_left: float
    wall_right: float
    screen_top: float


def _clamp_float(value: Any, default: float, low: float, high: float) -> float:
    try:
        if isinstance(value, bool):
            return default
        num = float(value)
        if not math.isfinite(num):
            return default
    except (TypeError, ValueError):
        return default
    return max(low, min(high, num))


def _clamp_int(value: Any, default: int, low: int, high: int) -> int:
    try:
        if isinstance(value, bool):
            return default
        num = float(value)
        if not math.isfinite(num):
            return default
        ival = int(round(num))
    except (TypeError, ValueError):
        return default
    return max(low, min(high, ival))


def _coerce_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        lower = value.strip().lower()
        if lower in ("true", "1", "yes", "on"):
            return True
        if lower in ("false", "0", "no", "off"):
            return False
    return default


@dataclass
class AppSettings:
    """사용자 설정 값 (항상 안전한 범위로 자동 보정됩니다)."""

    theme: str = "ocean"
    opacity: float = 1.0
    max_height: float = 125.0
    idle_drain_seconds: int = 600
    max_creatures: int = DEFAULT_MAX_CREATURES
    focus_mode: bool = False
    launch_at_login: bool = False

    def __post_init__(self) -> None:
        self.clamp()

    def clamp(self) -> "AppSettings":
        """모든 필드를 허용 범위 안으로 안전하게 보정합니다."""
        if not isinstance(self.theme, str) or self.theme not in VALID_THEMES:
            self.theme = "ocean"
        self.opacity = round(
            _clamp_float(self.opacity, 1.0, MIN_OPACITY, MAX_OPACITY), 3
        )
        self.max_height = round(
            _clamp_float(self.max_height, 125.0, MIN_MAX_HEIGHT, MAX_MAX_HEIGHT), 1
        )
        self.idle_drain_seconds = _clamp_int(
            self.idle_drain_seconds,
            600,
            MIN_IDLE_DRAIN_SECONDS,
            MAX_IDLE_DRAIN_SECONDS,
        )
        self.max_creatures = _clamp_int(
            self.max_creatures,
            DEFAULT_MAX_CREATURES,
            MIN_MAX_CREATURES,
            MAX_MAX_CREATURES,
        )
        self.focus_mode = _coerce_bool(self.focus_mode, False)
        self.launch_at_login = _coerce_bool(self.launch_at_login, False)
        return self

    def to_dict(self) -> dict[str, Any]:
        self.clamp()
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Any) -> "AppSettings":
        if not isinstance(data, dict):
            return cls()
        defaults = cls()
        return cls(
            theme=data.get("theme", defaults.theme),
            opacity=data.get("opacity", defaults.opacity),
            max_height=data.get("max_height", defaults.max_height),
            idle_drain_seconds=data.get(
                "idle_drain_seconds", defaults.idle_drain_seconds
            ),
            max_creatures=data.get("max_creatures", defaults.max_creatures),
            focus_mode=data.get("focus_mode", defaults.focus_mode),
            launch_at_login=data.get("launch_at_login", defaults.launch_at_login),
        )


def load_settings(path: str = SETTINGS_PATH) -> AppSettings:
    """JSON 설정 파일을 안전하게 읽습니다. 손상되거나 없으면 기본값을 반환합니다."""
    if not os.path.exists(path):
        return AppSettings()
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        return AppSettings.from_dict(raw)
    except (OSError, ValueError, TypeError):
        return AppSettings()


def save_settings(settings: AppSettings, path: str = SETTINGS_PATH) -> bool:
    """설정을 임시 파일에 쓴 뒤 os.replace로 원자적으로 저장합니다."""
    settings.clamp()
    target_dir = os.path.dirname(os.path.abspath(path))
    tmp_path = None
    try:
        os.makedirs(target_dir, exist_ok=True)
        payload = json.dumps(settings.to_dict(), ensure_ascii=False, indent=2) + "\n"
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=target_dir,
            prefix=".settings_",
            suffix=".tmp",
            delete=False,
        ) as tf:
            tmp_path = tf.name
            tf.write(payload)
            tf.flush()
            os.fsync(tf.fileno())
        os.replace(tmp_path, path)
        return True
    except OSError:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        return False


def sync_launch_agent(
    enabled: bool,
    program_args: list[str],
    plist_path: str = LAUNCH_AGENT_PATH,
) -> tuple[bool, str]:
    """
    ~/Library/LaunchAgents/com.whatiflab.oceanoverlay.plist 파일을 생성하거나 삭제해
    macOS 로그인 시 자동 실행 상태를 동기화합니다.
    """
    if not enabled:
        try:
            if os.path.exists(plist_path):
                os.remove(plist_path)
            return True, "로그인 시 자동 실행을 해제했습니다."
        except OSError as exc:
            return False, f"자동 실행 해제 실패: {exc}"

    clean_args = [str(a) for a in (program_args or []) if str(a).strip()]
    if not clean_args:
        return False, "실행 경로(program_args)가 비어 있어 자동 실행을 등록할 수 없습니다."

    plist_data = {
        "Label": LAUNCH_AGENT_LABEL,
        "ProgramArguments": clean_args,
        "RunAtLoad": True,
        "KeepAlive": False,
        "ProcessType": "Interactive",
        "StandardOutPath": "/tmp/typing_physics_overlay.log",
        "StandardErrorPath": "/tmp/typing_physics_overlay.log",
    }

    target_dir = os.path.dirname(os.path.abspath(plist_path))
    tmp_path = None
    try:
        os.makedirs(target_dir, exist_ok=True)
        raw_bytes = plistlib.dumps(plist_data, fmt=plistlib.FMT_XML)
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=target_dir,
            prefix=".launchagent_",
            suffix=".tmp",
            delete=False,
        ) as tf:
            tmp_path = tf.name
            tf.write(raw_bytes)
            tf.flush()
            os.fsync(tf.fileno())
        os.replace(tmp_path, plist_path)
        return True, "로그인 시 자동 실행을 등록했습니다."
    except OSError as exc:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        return False, f"자동 실행 등록 실패: {exc}"
