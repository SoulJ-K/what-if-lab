#!/usr/bin/env python3
"""
macOS 2D 물리 엔진 기반 통합 투명 데스크톱 오버레이 앱
지원 테마: 🌊 바다(거북이·돌고래) / ❄️ 눈(눈더미·미니 눈사람) — 재시작 없이 실시간 전환

[핵심 원칙]
- 키보드 입력 내용(문자)은 절대 읽거나 저장·전송하지 않습니다 (keyCode / modifierFlags만 확인).
- 작업 집중 모드(Focus Mode)에서는 모든 오버레이 영역(생물/눈사람 포함)이 클릭 투과됩니다.
- 적응형 타이머(60FPS / 30FPS / 2Hz 정적 무재그리기) + 변경 영역(Dirty-Rect) 부분 렌더링으로 CPU를 절약합니다.
- 화면 해상도/모니터/Dock 변경, 잠자기/깨우기, 화면 잠금/해제 시 자동으로 안전하게 대응합니다.
"""

from __future__ import annotations

import argparse
import ctypes
import fcntl
import math
import os
import signal
import subprocess
import sys
import time
import traceback
from typing import Any

import objc
from Cocoa import (
    NSApp,
    NSApplication,
    NSApplicationActivationPolicyAccessory,
    NSApplicationDidChangeScreenParametersNotification,
    NSBackingStoreBuffered,
    NSBezierPath,
    NSColor,
    NSControlStateValueOff,
    NSControlStateValueOn,
    NSDistributedNotificationCenter,
    NSEvent,
    NSEventMaskKeyDown,
    NSFloatingWindowLevel,
    NSFont,
    NSFontAttributeName,
    NSForegroundColorAttributeName,
    NSIntersectsRect,
    NSMakePoint,
    NSMakeRect,
    NSMenu,
    NSMenuItem,
    NSNotificationCenter,
    NSObject,
    NSScreen,
    NSStatusBar,
    NSString,
    NSTimer,
    NSVariableStatusItemLength,
    NSView,
    NSWindow,
    NSWindowCollectionBehaviorCanJoinAllSpaces,
    NSWindowCollectionBehaviorIgnoresCycle,
    NSWindowCollectionBehaviorStationary,
    NSWindowStyleMaskBorderless,
    NSWorkspace,
    NSWorkspaceDidWakeNotification,
    NSWorkspaceWillSleepNotification,
    NSZeroRect,
)

from settings import (
    AppSettings,
    ScreenGeometry,
    load_settings,
    save_settings,
    sync_launch_agent,
)


# ============================================================================
# 1. 기본 상수 및 경로
# ============================================================================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ASSETS_DIR = os.path.join(BASE_DIR, "assets")
LOCK_FILE = "/tmp/typing_physics_overlay.lock"

FIXED_DT = 1.0 / 60.0
MAX_ACCUMULATOR = 0.08
MAX_SUBSTEPS = 5

CADENCE_INTERVALS = {
    "active": 1.0 / 60.0,
    "calm": 1.0 / 30.0,
    "static": 0.5,  # 2 Hz housekeeping (ZERO redraws when truly static)
}

TRIGGER_RADIUS = 19.0

OPACITY_PRESETS = [
    ("100% (기본)", 1.0),
    ("85%", 0.85),
    ("70%", 0.70),
    ("50%", 0.50),
    ("35% (매우 은은하게)", 0.35),
]

MAX_HEIGHT_PRESETS = [
    ("125px (기본)", 125.0),
    ("100px", 100.0),
    ("80px", 80.0),
    ("60px (낮게)", 60.0),
]

IDLE_DRAIN_PRESETS = [
    ("끄기", 0),
    ("3분", 180),
    ("5분", 300),
    ("10분 (기본)", 600),
    ("30분", 1800),
]

MAX_CREATURES_PRESETS = [
    ("6마리", 6),
    ("12마리 (기본)", 12),
    ("20마리", 20),
]


# ============================================================================
# 2. 크래시 안전 단일 인스턴스 락 (fcntl.flock)
# ============================================================================
class SingleInstanceLock:
    """Ocean/Snow 테마 공통 단일 인스턴스 파일 락 (비정상 종료 시 OS가 자동 해제)."""

    def __init__(self, lock_path: str = LOCK_FILE) -> None:
        self.lock_path = lock_path
        self._fd: int | None = None

    def acquire(self) -> bool:
        if self._fd is not None:
            return True
        fd = os.open(self.lock_path, os.O_CREAT | os.O_RDWR, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            return False
        try:
            os.ftruncate(fd, 0)
            os.lseek(fd, 0, os.SEEK_SET)
            os.write(fd, f"{os.getpid()}\n".encode("utf-8"))
        except OSError:
            pass
        self._fd = fd
        return True

    def release(self) -> None:
        if self._fd is None:
            return
        fd = self._fd
        self._fd = None
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        try:
            os.close(fd)
        except OSError:
            pass

    @property
    def is_locked(self) -> bool:
        return self._fd is not None


def acquire_single_instance_lock(lock_path: str = LOCK_FILE) -> SingleInstanceLock | None:
    lock = SingleInstanceLock(lock_path)
    return lock if lock.acquire() else None


# ============================================================================
# 3. 시스템 유틸리티 (권한, 화면 좌표, 테마 생성, 자동 실행 경로)
# ============================================================================
def check_accessibility_permission() -> bool:
    """macOS 손쉬운 사용(Accessibility) 권한 허용 여부를 확인합니다."""
    try:
        app_services = ctypes.cdll.LoadLibrary(
            "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
        )
        app_services.AXIsProcessTrusted.restype = ctypes.c_bool
        return bool(app_services.AXIsProcessTrusted())
    except Exception:
        return False


def compute_screen_geometry(screen: Any = None) -> tuple[Any, ScreenGeometry]:
    """주 모니터의 전체 프레임과 Dock을 제외한 작업 영역 좌표를 계산합니다."""
    if screen is None:
        screens = NSScreen.screens()
        if screens and len(screens) > 0:
            screen = screens[0]
        else:
            screen = NSScreen.mainScreen()
    frame = screen.frame()
    visible = screen.visibleFrame()

    dock_bottom = max(2.0, float(visible.origin.y - frame.origin.y))
    wall_left = max(0.0, float(visible.origin.x - frame.origin.x))
    wall_right = min(
        float(frame.size.width),
        float((visible.origin.x + visible.size.width) - frame.origin.x),
    )
    screen_top = float(frame.size.height)

    geometry = ScreenGeometry(
        frame_x=float(frame.origin.x),
        frame_y=float(frame.origin.y),
        width=float(frame.size.width),
        height=float(frame.size.height),
        dock_bottom=dock_bottom,
        wall_left=wall_left,
        wall_right=wall_right,
        screen_top=screen_top,
    )
    return frame, geometry


def create_theme(
    theme_name: str,
    geometry: ScreenGeometry,
    assets_dir: str,
    settings: AppSettings,
) -> Any:
    """테마 이름('ocean' | 'snow')에 맞는 테마 인스턴스를 지연 임포트 후 생성합니다."""
    if theme_name == "snow":
        from theme_snow import SnowTheme

        return SnowTheme(geometry, assets_dir, settings)
    from theme_ocean import OceanTheme

    return OceanTheme(geometry, assets_dir, settings)


def resolve_launch_program_args() -> list[str]:
    """LaunchAgent에 등록할 실행 명령을 계산합니다 (.app 번들 내부 실행 우선)."""
    # 번들 구조: <App>.app/Contents/Resources/app/ocean_app.py
    bundle_launcher = os.path.abspath(
        os.path.join(BASE_DIR, "..", "..", "MacOS", "OceanOverlay")
    )
    if os.path.isfile(bundle_launcher) and os.access(bundle_launcher, os.X_OK):
        return [bundle_launcher]
    return [sys.executable, os.path.abspath(__file__)]


def _union_rects(
    rects: list[tuple[float, float, float, float]],
    max_w: float,
    max_h: float,
) -> tuple[float, float, float, float] | None:
    """여러 (x, y, w, h) 사각형을 하나의 클램핑된 합집합 사각형으로 합칩니다."""
    min_x = float("inf")
    min_y = float("inf")
    max_x = float("-inf")
    max_y = float("-inf")
    found = False

    for x, y, w, h in rects:
        if w <= 0.0 or h <= 0.0:
            continue
        x0 = max(0.0, float(x))
        y0 = max(0.0, float(y))
        x1 = min(max_w, float(x + w))
        y1 = min(max_h, float(y + h))
        if x1 <= x0 or y1 <= y0:
            continue
        if x0 < min_x:
            min_x = x0
        if y0 < min_y:
            min_y = y0
        if x1 > max_x:
            max_x = x1
        if y1 > max_y:
            max_y = y1
        found = True

    if not found:
        return None
    return (min_x, min_y, max_x - min_x, max_y - min_y)


# ============================================================================
# 4. 통합 오버레이 호스트 뷰 (적응형 루프 + Dirty-Rect + 포커스 모드)
# ============================================================================
class OverlayHostView(NSView):
    """활성 테마(Ocean/Snow)를 호스팅하고 입력·물리 루프·부분 그리기를 조율하는 뷰입니다."""

    def initWithFrame_window_geometry_settings_theme_controller_(
        self, frame, window, geometry, settings, theme, controller
    ):
        self = objc.super(OverlayHostView, self).initWithFrame_(frame)
        if self is None:
            return None

        self.overlay_window = window
        self.screen_frame = frame
        self.geometry = geometry
        self.settings = settings
        self.theme = theme
        self.controller = controller

        # 실행 상태
        self.paused = False
        self.system_paused = False
        self.has_accessibility = check_accessibility_permission()
        self._last_ax_check = time.monotonic()

        # 고정 타임스텝 물리 누적기(monotonic) 및 무입력 판정용 벽시계(time.time: 잠자기 중에도 경과)
        now = time.monotonic()
        self.last_activity_wall_time = time.time()
        self.last_tick_time = now
        self.accumulator = 0.0
        self._current_cadence = "active"

        # Dirty-rect 추적
        self._prev_dirty_rects: list[tuple[float, float, float, float]] = []
        self._prev_trigger_rect: tuple[float, float, float, float] | None = None
        self._force_full_redraw = True
        self._needs_static_draw = True

        # 트리거 버튼 상태
        self.trigger_x = geometry.wall_right - 44.0
        self.trigger_y = geometry.dock_bottom + 44.0
        self.trigger_hover = False
        self.dragging_trigger = False
        self.trigger_drag_start = None
        self.trigger_moved = False

        # 드래그 속도 계산 상태
        self.last_drag_pos = None
        self.last_drag_time = None
        self.drag_velocity = (0.0, 0.0)

        # 클릭 투과 상태 캐시
        self._ignoring_mouse = True
        self.overlay_window.setIgnoresMouseEvents_(True)

        # 툴팁 폰트 속성 캐시
        self._tip_attrs = {
            NSFontAttributeName: NSFont.systemFontOfSize_(11.5),
            NSForegroundColorAttributeName: NSColor.whiteColor(),
        }
        self._tip_bg_color = NSColor.colorWithCalibratedRed_green_blue_alpha_(
            0.05, 0.16, 0.24, 0.88
        )

        return self

    def is_effectively_paused(self) -> bool:
        return bool(self.paused or self.system_paused)

    def set_theme(self, new_theme) -> None:
        self.theme = new_theme
        self.theme.reset_mouse_tracking()
        self._prev_dirty_rects = []
        self._force_full_redraw = True
        self._needs_static_draw = True
        self.last_tick_time = time.monotonic()
        self.accumulator = 0.0
        self.wake("active")

    def apply_screen_geometry(self, frame, geometry: ScreenGeometry) -> None:
        self.screen_frame = frame
        self.geometry = geometry
        self.setFrame_(NSMakeRect(0.0, 0.0, geometry.width, geometry.height))
        self._clamp_trigger_position()
        self.theme.resize(geometry)
        self._prev_dirty_rects = []
        self._force_full_redraw = True
        self._needs_static_draw = True
        self.setNeedsDisplay_(True)

    def _clamp_trigger_position(self) -> None:
        g = self.geometry
        self.trigger_x = max(
            g.wall_left + TRIGGER_RADIUS,
            min(g.wall_right - TRIGGER_RADIUS, self.trigger_x),
        )
        self.trigger_y = max(
            g.dock_bottom + TRIGGER_RADIUS,
            min(g.screen_top - TRIGGER_RADIUS - 30.0, self.trigger_y),
        )

    def set_user_paused(self, paused: bool) -> None:
        paused = bool(paused)
        if self.paused == paused:
            return
        self.paused = paused
        if paused:
            if self.theme.is_dragging():
                self.theme.end_drag()
            self.accumulator = 0.0
        else:
            self.last_tick_time = time.monotonic()
            self.accumulator = 0.0
            self.theme.reset_mouse_tracking()
        self._needs_static_draw = True
        self._update_cadence("static" if self.is_effectively_paused() else "active")
        self.setNeedsDisplayInRect_(NSMakeRect(*self._current_trigger_rect()))

    def set_system_paused(self, paused: bool) -> None:
        paused = bool(paused)
        if self.system_paused == paused:
            return
        self.system_paused = paused
        if paused:
            if self.theme.is_dragging():
                self.theme.end_drag()
            self.theme.reset_mouse_tracking()
            self.accumulator = 0.0
            self._update_cadence("static")
        else:
            self.last_tick_time = time.monotonic()
            self.accumulator = 0.0
            self.theme.reset_mouse_tracking()
            if not self.paused:
                activity = self.theme.activity_level()
                self._update_cadence(activity)
                if activity != "static":
                    self._needs_static_draw = True

    def on_settings_changed(self, force_redraw: bool = True) -> None:
        if self.settings.focus_mode and self.theme.is_dragging():
            self.theme.end_drag()
        self.theme.apply_settings(self.settings)
        if force_redraw:
            self._force_full_redraw = True
            self._needs_static_draw = True
            self.setNeedsDisplay_(True)
        else:
            self._needs_static_draw = True

    def wake(self, cadence: str = "active") -> None:
        """정적/저속 상태에서 입력·메뉴 이벤트 발생 시 즉시 깨웁니다."""
        if self._current_cadence == "static":
            self.last_tick_time = time.monotonic()
            self.accumulator = 0.0
        self._needs_static_draw = True
        if not self.is_effectively_paused():
            self._update_cadence(cadence)

    def mark_activity(self) -> None:
        self.last_activity_wall_time = time.time()
        self.theme.cancel_idle_clear()
        self.wake("active")

    def _update_cadence(self, target: str) -> None:
        if target not in CADENCE_INTERVALS:
            target = "active"
        if target != self._current_cadence:
            self._current_cadence = target
            if self.controller is not None:
                self.controller.set_timer_cadence(target)

    def _window_point_from_screen(self, screen_point) -> tuple[float, float]:
        return (
            float(screen_point.x - self.geometry.frame_x),
            float(screen_point.y - self.geometry.frame_y),
        )

    def _is_point_in_trigger(self, x: float, y: float, padding: float = 4.0) -> bool:
        return math.hypot(x - self.trigger_x, y - self.trigger_y) <= (
            TRIGGER_RADIUS + padding
        )

    def _tooltip_box_rect(self) -> tuple[float, float, float, float]:
        tip = self.theme.get_tooltip(
            self.has_accessibility, self.paused, self.settings.focus_mode
        )
        ns_tip = NSString.stringWithString_(tip)
        tsize = ns_tip.sizeWithAttributes_(self._tip_attrs)
        pad_x, pad_y = 10.0, 5.0
        box_w = float(tsize.width) + pad_x * 2.0
        box_h = float(tsize.height) + pad_y * 2.0
        r = TRIGGER_RADIUS + (1.5 if self.trigger_hover else 0.0)
        box_x = min(
            self.geometry.wall_right - box_w - 10.0,
            max(self.geometry.wall_left + 10.0, self.trigger_x - box_w * 0.5),
        )
        box_y = self.trigger_y + r + 10.0
        return (box_x - 2.0, box_y - 2.0, box_w + 4.0, box_h + 4.0)

    def _current_trigger_rect(self) -> tuple[float, float, float, float]:
        pad = TRIGGER_RADIUS + 6.0
        btn_rect = (
            self.trigger_x - pad,
            self.trigger_y - pad,
            pad * 2.0,
            pad * 2.0,
        )
        if self.trigger_hover:
            tip_rect = self._tooltip_box_rect()
            merged = _union_rects(
                [btn_rect, tip_rect], self.geometry.width, self.geometry.height
            )
            if merged is not None:
                return merged
        return btn_rect

    def _update_click_through(self, mx: float, my: float) -> bool:
        """
        마우스 클릭 투과 상태를 갱신합니다.
        Focus Mode가 켜져 있으면 테마 오브젝트 hit_test를 건너뛰어 항상 클릭이 통과됩니다.
        반환값: 트리거 hover 상태가 바뀌었는지 여부.
        """
        old_hover = self.trigger_hover
        self.trigger_hover = self._is_point_in_trigger(mx, my)
        hover_changed = self.trigger_hover != old_hover

        if self.settings.focus_mode:
            should_capture = self.dragging_trigger or self.trigger_hover
        else:
            should_capture = (
                self.dragging_trigger
                or self.trigger_hover
                or self.theme.is_dragging()
                or (
                    not self.is_effectively_paused()
                    and self.theme.hit_test(mx, my, radius=6.0)
                )
            )

        ignore = not should_capture
        if ignore != self._ignoring_mouse:
            self._ignoring_mouse = ignore
            self.overlay_window.setIgnoresMouseEvents_(ignore)

        return hover_changed

    def _invalidate_display(self, curr_dirty, trigger_changed: bool) -> bool:
        """
        이전 dirty-rect + 현재 dirty-rect + 트리거 rect를 합쳐 부분 재그리기를 요청합니다.
        반환값: 실제로 redraw를 예약했는지 여부.
        """
        curr_trigger_rect = self._current_trigger_rect()
        full_w = self.geometry.width
        full_h = self.geometry.height
        full_area = max(1.0, full_w * full_h)

        if self._force_full_redraw:
            self._force_full_redraw = False
            self._needs_static_draw = False
            self._prev_dirty_rects = list(curr_dirty) if curr_dirty is not None else []
            self._prev_trigger_rect = curr_trigger_rect
            self.setNeedsDisplay_(True)
            return True

        if curr_dirty is None:
            self._needs_static_draw = False
            self._prev_dirty_rects = []
            self._prev_trigger_rect = curr_trigger_rect
            self.setNeedsDisplay_(True)
            return True

        rects: list[tuple[float, float, float, float]] = []
        if self._prev_dirty_rects:
            rects.extend(self._prev_dirty_rects)
        if curr_dirty:
            rects.extend(curr_dirty)
        if trigger_changed or self._needs_static_draw or self.dragging_trigger:
            if self._prev_trigger_rect is not None:
                rects.append(self._prev_trigger_rect)
            rects.append(curr_trigger_rect)

        self._prev_dirty_rects = list(curr_dirty)
        self._prev_trigger_rect = curr_trigger_rect
        self._needs_static_draw = False

        if not rects:
            return False

        union_r = _union_rects(rects, full_w, full_h)
        if union_r is None:
            return False

        ux, uy, uw, uh = union_r
        if (uw * uh) >= full_area * 0.65:
            self.setNeedsDisplay_(True)
        else:
            self.setNeedsDisplayInRect_(NSMakeRect(ux, uy, uw, uh))
        return True

    def step_simulation(self, now: float | None = None, mouse_pos: tuple[float, float] | None = None) -> bool:
        """
        한 틱의 입력·물리·타이머 주기·부분 재그리기를 실행합니다.
        반환값: 이번 틱에서 화면 재그리기가 예약되었는지 여부.
        """
        if now is None:
            now = time.monotonic()
        raw_dt = max(0.0, now - self.last_tick_time)
        self.last_tick_time = now

        # 손쉬운 사용 권한 주기적 확인 (False -> True 전환 시 모니터 자동 재등록)
        if not self.has_accessibility and (now - self._last_ax_check >= 2.0):
            self._last_ax_check = now
            if check_accessibility_permission():
                self.has_accessibility = True
                self._needs_static_draw = True
                if self.controller is not None:
                    self.controller.on_accessibility_granted()

        if mouse_pos is None:
            mouse_screen = NSEvent.mouseLocation()
            mx, my = self._window_point_from_screen(mouse_screen)
        else:
            mx, my = mouse_pos

        hover_changed = self._update_click_through(mx, my)
        if hover_changed:
            self._needs_static_draw = True

        # 사용자 일시정지 또는 잠자기/잠금 상태: 물리 중단 + 정적 주기 유지
        if self.is_effectively_paused():
            self.accumulator = 0.0
            self._update_cadence("static")
            if self._force_full_redraw or self._needs_static_draw:
                return self._invalidate_display([], hover_changed)
            return False

        # 무입력 자동 비우기(Idle Drain) 확인 (잠자기 중에도 흐르는 벽시계 time.time() 기준)
        idle_limit = self.settings.idle_drain_seconds
        if (
            idle_limit > 0
            and self.theme.has_content()
            and (time.time() - self.last_activity_wall_time >= idle_limit)
        ):
            self.theme.trigger_clear(idle=True)
            self.wake("active")

        # 마우스 이동 전달 (드래그 중이 아닐 때)
        if not self.dragging_trigger and not self.theme.is_dragging():
            move_dt = min(raw_dt, MAX_ACCUMULATOR) if raw_dt > 0.0 else FIXED_DT
            self.theme.on_mouse_move(mx, my, move_dt)

        # 고정 타임스텝(1/60s) 물리 누적 실행 (스파이크 방지를 위해 0.08s 상한)
        activity = self.theme.activity_level()
        if activity != "static" or self.theme.is_dragging():
            clamped_dt = min(raw_dt, MAX_ACCUMULATOR)
            self.accumulator = min(MAX_ACCUMULATOR, self.accumulator + clamped_dt)
            substeps = 0
            while self.accumulator >= FIXED_DT and substeps < MAX_SUBSTEPS:
                self.theme.step(FIXED_DT)
                self.accumulator -= FIXED_DT
                substeps += 1
            activity = self.theme.activity_level()
        else:
            self.accumulator = 0.0

        # 적응형 타이머 주기 전환
        if self.theme.is_dragging() or self.dragging_trigger or activity == "active":
            target_cadence = "active"
        elif activity == "calm":
            target_cadence = "calm"
        else:
            target_cadence = "static"
        self._update_cadence(target_cadence)

        # 정적(static) 상태: 잔상 정리나 트리거 변화가 없으면 ZERO redraw!
        if target_cadence == "static":
            if (
                self._force_full_redraw
                or self._needs_static_draw
                or hover_changed
                or self._prev_dirty_rects
            ):
                curr_dirty = self.theme.dirty_rects()
                did_draw = self._invalidate_display(curr_dirty, hover_changed)
                # 정적 상태 확정 후 이전 dirty 기록을 비워 다음 틱부터 0 redraw 보장
                if not curr_dirty:
                    self._prev_dirty_rects = []
                return did_draw
            return False

        curr_dirty = self.theme.dirty_rects()
        return self._invalidate_display(curr_dirty, hover_changed)

    def tick_(self, timer):
        self.step_simulation()

    # ------------------------------------------------------------------------
    # 마우스 이벤트 처리
    # ------------------------------------------------------------------------
    def acceptsFirstMouse_(self, event):
        return True

    def mouseDown_(self, event):
        pt = self.convertPoint_fromView_(event.locationInWindow(), None)
        mx, my = float(pt.x), float(pt.y)

        if self._is_point_in_trigger(mx, my):
            self.mark_activity()
            if event.clickCount() == 2:
                self.theme.on_trigger_double_click(self.trigger_x, self.trigger_y)
                self.dragging_trigger = False
                return
            self.dragging_trigger = True
            self.trigger_drag_start = (mx, my)
            self.trigger_moved = False
            return

        if self.settings.focus_mode or self.is_effectively_paused():
            return

        if self.theme.begin_drag(mx, my):
            self.mark_activity()
            self.last_drag_pos = (mx, my)
            self.last_drag_time = time.monotonic()
            self.drag_velocity = (0.0, 0.0)

    def mouseDragged_(self, event):
        pt = self.convertPoint_fromView_(event.locationInWindow(), None)
        mx, my = float(pt.x), float(pt.y)

        if self.dragging_trigger:
            if self.trigger_drag_start is not None:
                if (
                    math.hypot(
                        mx - self.trigger_drag_start[0],
                        my - self.trigger_drag_start[1],
                    )
                    > 6.0
                ):
                    self.trigger_moved = True
            self.trigger_x = mx
            self.trigger_y = my
            self._clamp_trigger_position()
            self._needs_static_draw = True
            self.wake("active")
            return

        if self.theme.is_dragging():
            now = time.monotonic()
            if self.last_drag_pos is not None:
                dt = max(1.0 / 120.0, (now - self.last_drag_time) if self.last_drag_time else FIXED_DT)
                vx = max(-1600.0, min(1600.0, (mx - self.last_drag_pos[0]) / dt))
                vy = max(-1600.0, min(1600.0, (my - self.last_drag_pos[1]) / dt))
                self.drag_velocity = (vx, vy)
            self.theme.update_drag(mx, my, self.drag_velocity[0], self.drag_velocity[1])
            self.last_drag_pos = (mx, my)
            self.last_drag_time = now
            self.wake("active")

    def mouseUp_(self, event):
        if self.dragging_trigger:
            if not self.trigger_moved:
                self.mark_activity()
                self.theme.on_trigger_click()
            self.dragging_trigger = False
            self.trigger_drag_start = None
            self._needs_static_draw = True
            return

        if self.theme.is_dragging():
            self.theme.end_drag()
            self.last_drag_pos = None
            self.last_drag_time = None

    def rightMouseDown_(self, event):
        pt = self.convertPoint_fromView_(event.locationInWindow(), None)
        mx, my = float(pt.x), float(pt.y)

        if self._is_point_in_trigger(mx, my):
            if self.controller is not None:
                menu = self.controller.build_menu()
                NSMenu.popUpContextMenu_withEvent_forView_(menu, event, self)
            return

        if not self.settings.focus_mode and self.theme.hit_test(mx, my):
            self.theme.trigger_clear(idle=False)
            self.wake("active")

    # ------------------------------------------------------------------------
    # 화면 그리기 (Dirty-Rect 클리어 + 테마 위임 + 트리거 버튼)
    # ------------------------------------------------------------------------
    def drawRect_(self, rect):
        NSColor.clearColor().set()
        NSBezierPath.fillRect_(rect)

        self.theme.draw(rect, self.settings.opacity)

        trig_r = self._current_trigger_rect()
        trig_nsrect = NSMakeRect(*trig_r)
        if NSIntersectsRect(rect, trig_nsrect):
            self._draw_trigger_button()

    def _draw_trigger_button(self):
        bx, by = self.trigger_x, self.trigger_y
        r = TRIGGER_RADIUS + (1.5 if self.trigger_hover else 0.0)

        style = self.theme.trigger_style or {}
        bg_r, bg_g, bg_b = style.get("bg_rgb", (0.05, 0.22, 0.30))
        bd_r, bd_g, bd_b = style.get("border_rgb", (0.62, 0.90, 0.96))

        bg_alpha = 0.84 if self.trigger_hover else 0.56
        if self.paused:
            bg_alpha *= 0.65

        NSColor.colorWithCalibratedRed_green_blue_alpha_(
            bg_r, bg_g, bg_b, bg_alpha
        ).setFill()
        btn_path = NSBezierPath.bezierPathWithOvalInRect_(
            NSMakeRect(bx - r, by - r, r * 2.0, r * 2.0)
        )
        btn_path.fill()

        # 작업 집중 모드 활성화 시 따뜻한 주황 테두리로 은은하게 표시
        if self.settings.focus_mode:
            NSColor.colorWithCalibratedRed_green_blue_alpha_(
                1.0, 0.78, 0.32, 0.78
            ).setStroke()
            btn_path.setLineWidth_(1.8)
        else:
            NSColor.colorWithCalibratedRed_green_blue_alpha_(
                bd_r, bd_g, bd_b, 0.45
            ).setStroke()
            btn_path.setLineWidth_(1.2)
        btn_path.stroke()

        btn_img = self.theme.get_trigger_icon()
        if btn_img is not None:
            ir = r * 0.82
            btn_img.drawInRect_fromRect_operation_fraction_(
                NSMakeRect(bx - ir, by - ir, ir * 2.0, ir * 2.0),
                NSZeroRect,
                2,
                0.70 if self.paused else 0.95,
            )

        if self.trigger_hover:
            tip = self.theme.get_tooltip(
                self.has_accessibility, self.paused, self.settings.focus_mode
            )
            ns_tip = NSString.stringWithString_(tip)
            tsize = ns_tip.sizeWithAttributes_(self._tip_attrs)
            pad_x, pad_y = 10.0, 5.0
            box_w = float(tsize.width) + pad_x * 2.0
            box_h = float(tsize.height) + pad_y * 2.0

            box_x = min(
                self.geometry.wall_right - box_w - 10.0,
                max(self.geometry.wall_left + 10.0, bx - box_w * 0.5),
            )
            box_y = by + r + 10.0

            self._tip_bg_color.setFill()
            tip_rect = NSMakeRect(box_x, box_y, box_w, box_h)
            NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                tip_rect, 8.0, 8.0
            ).fill()

            ns_tip.drawAtPoint_withAttributes_(
                NSMakePoint(box_x + pad_x, box_y + pad_y),
                self._tip_attrs,
            )


# ============================================================================
# 5. 앱 델리게이트 & 컨트롤러 (메뉴바, 모니터, 라이프사이클, 정리)
# ============================================================================
class OverlayAppDelegate(NSObject):
    """NSApplicationDelegate + NSMenuDelegate + 시스템 알림 수신자입니다."""

    def initWithInitialTheme_lock_(self, initial_theme, lock):
        self = objc.super(OverlayAppDelegate, self).init()
        if self is None:
            return None

        self.initial_theme = initial_theme
        self.lock = lock
        self.settings = load_settings()
        if initial_theme in ("ocean", "snow"):
            self.settings.theme = initial_theme

        self.window = None
        self.view = None
        self.status_item = None
        self.status_menu = None
        self.timer = None
        self.global_monitor = None
        self.local_monitor = None
        self._current_cadence = "active"
        self._observers_registered = False
        self._torn_down = False
        return self

    # ------------------------------------------------------------------------
    # 앱 시작 및 종료 라이프사이클
    # ------------------------------------------------------------------------
    def applicationDidFinishLaunching_(self, notification):
        try:
            frame, geometry = compute_screen_geometry()

            self.window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
                frame,
                NSWindowStyleMaskBorderless,
                NSBackingStoreBuffered,
                False,
            )
            self.window.setOpaque_(False)
            self.window.setBackgroundColor_(NSColor.clearColor())
            self.window.setHasShadow_(False)
            self.window.setLevel_(NSFloatingWindowLevel)
            self.window.setCollectionBehavior_(
                NSWindowCollectionBehaviorCanJoinAllSpaces
                | NSWindowCollectionBehaviorStationary
                | NSWindowCollectionBehaviorIgnoresCycle
            )

            theme = create_theme(
                self.settings.theme, geometry, ASSETS_DIR, self.settings
            )
            view_frame = NSMakeRect(0.0, 0.0, geometry.width, geometry.height)
            self.view = OverlayHostView.alloc().initWithFrame_window_geometry_settings_theme_controller_(
                view_frame, self.window, geometry, self.settings, theme, self
            )
            self.window.setContentView_(self.view)
            self.window.orderFrontRegardless()
            self.view.setNeedsDisplay_(True)

            self._setup_status_bar()
            self._register_keyboard_monitors()
            self._register_system_observers()
            self._schedule_timer("active")

            print("=" * 64, flush=True)
            print(
                f"{theme.status_icon} 통합 물리 오버레이 실행 중! (현재 테마: {theme.name})",
                flush=True,
            )
            print("=" * 64, flush=True)
            if not self.view.has_accessibility:
                print(
                    "⚠️  [권한 안내] macOS [시스템 설정 > 개인정보 보호 및 보안 > 손쉬운 사용]에서",
                    flush=True,
                )
                print(
                    "   바다오버레이 및 Python 권한을 허용해 주세요.",
                    flush=True,
                )
        except Exception:
            print("[오류] 앱 초기화 중 예외가 발생해 종료합니다:", file=sys.stderr, flush=True)
            traceback.print_exc()
            sys.stderr.flush()
            self.teardown()
            NSApp.terminate_(None)

    def applicationWillTerminate_(self, notification):
        self.teardown()

    def teardown(self):
        """타이머, 이벤트 모니터, 알림 옵저버, 테마 리소스, 메뉴바, 락을 깨끗이 해제합니다."""
        if self._torn_down:
            return
        self._torn_down = True

        if self.timer is not None:
            try:
                self.timer.invalidate()
            except Exception:
                pass
            self.timer = None

        self._unregister_keyboard_monitors()
        self._unregister_system_observers()

        if self.view is not None and self.view.theme is not None:
            try:
                self.view.theme.teardown()
            except Exception:
                pass

        if self.status_item is not None:
            try:
                NSStatusBar.systemStatusBar().removeStatusItem_(self.status_item)
            except Exception:
                pass
            self.status_item = None

        if self.window is not None:
            try:
                self.window.orderOut_(None)
            except Exception:
                pass

        if self.lock is not None:
            self.lock.release()

    # ------------------------------------------------------------------------
    # 적응형 타이머 관리
    # ------------------------------------------------------------------------
    def _schedule_timer(self, cadence: str) -> None:
        if self.timer is not None:
            self.timer.invalidate()
            self.timer = None
        self._current_cadence = cadence
        interval = CADENCE_INTERVALS.get(cadence, FIXED_DT)
        self.timer = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            interval, self.view, "tick:", None, True
        )

    def set_timer_cadence(self, cadence: str) -> None:
        if cadence == self._current_cadence and self.timer is not None:
            return
        if self.view is None or self._torn_down:
            return
        self._schedule_timer(cadence)

    # ------------------------------------------------------------------------
    # 전역/로컬 키보드 모니터 (문자 내용 절대 미조회)
    # ------------------------------------------------------------------------
    def _handle_key_event(self, event) -> None:
        if self.view is None:
            return
        key_code = int(event.keyCode())
        flags = int(event.modifierFlags())

        # 전역 종료 단축키: Ctrl + Option + Q (keyCode 12 = Q)
        ctrl_pressed = bool(flags & (1 << 18))
        opt_pressed = bool(flags & (1 << 19))
        if ctrl_pressed and opt_pressed and key_code == 12:
            print("\n[안내] 종료 단축키(Ctrl + Option + Q)가 눌려 앱을 종료합니다.")
            NSApp.terminate_(None)
            return

        if self.view.is_effectively_paused():
            return

        self.view.mark_activity()
        # Enter (Return=36, NumPad Enter=76)
        if key_code in (36, 76):
            self.view.theme.on_key_enter()
        else:
            self.view.theme.on_key_normal()

    def _register_keyboard_monitors(self) -> None:
        self._unregister_keyboard_monitors()

        def global_handler(event):
            self._handle_key_event(event)

        def local_handler(event):
            self._handle_key_event(event)
            return event

        self.global_monitor = NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(
            NSEventMaskKeyDown, global_handler
        )
        self.local_monitor = NSEvent.addLocalMonitorForEventsMatchingMask_handler_(
            NSEventMaskKeyDown, local_handler
        )

    def _unregister_keyboard_monitors(self) -> None:
        if self.global_monitor is not None:
            try:
                NSEvent.removeMonitor_(self.global_monitor)
            except Exception:
                pass
            self.global_monitor = None
        if self.local_monitor is not None:
            try:
                NSEvent.removeMonitor_(self.local_monitor)
            except Exception:
                pass
            self.local_monitor = None

    def on_accessibility_granted(self) -> None:
        """권한이 False -> True로 바뀌었을 때 키보드 모니터를 즉시 재등록합니다."""
        self._register_keyboard_monitors()
        if self.status_menu is not None:
            self._populate_menu(self.status_menu)

    # ------------------------------------------------------------------------
    # 시스템 옵저버 (화면/Dock 변경, 잠자기/깨우기, 화면 잠금/해제)
    # ------------------------------------------------------------------------
    def _register_system_observers(self) -> None:
        if self._observers_registered:
            return
        self._observers_registered = True

        nc = NSNotificationCenter.defaultCenter()
        nc.addObserver_selector_name_object_(
            self,
            "onScreenParametersChanged:",
            NSApplicationDidChangeScreenParametersNotification,
            None,
        )

        ws_nc = NSWorkspace.sharedWorkspace().notificationCenter()
        ws_nc.addObserver_selector_name_object_(
            self,
            "onSystemPause:",
            NSWorkspaceWillSleepNotification,
            None,
        )
        ws_nc.addObserver_selector_name_object_(
            self,
            "onSystemResume:",
            NSWorkspaceDidWakeNotification,
            None,
        )

        dist_nc = NSDistributedNotificationCenter.defaultCenter()
        dist_nc.addObserver_selector_name_object_(
            self,
            "onSystemPause:",
            "com.apple.screenIsLocked",
            None,
        )
        dist_nc.addObserver_selector_name_object_(
            self,
            "onSystemResume:",
            "com.apple.screenIsUnlocked",
            None,
        )

    def _unregister_system_observers(self) -> None:
        if not self._observers_registered:
            return
        self._observers_registered = False
        for center in (
            NSNotificationCenter.defaultCenter(),
            NSWorkspace.sharedWorkspace().notificationCenter(),
            NSDistributedNotificationCenter.defaultCenter(),
        ):
            try:
                center.removeObserver_(self)
            except Exception:
                pass

    def onScreenParametersChanged_(self, notification):
        if self.window is None or self.view is None:
            return
        frame, geometry = compute_screen_geometry()
        self.window.setFrame_display_(frame, True)
        self.view.apply_screen_geometry(frame, geometry)

    def onSystemPause_(self, notification):
        if self.view is not None:
            self.view.set_system_paused(True)
        if self.window is not None:
            self.window.orderOut_(None)

    def onSystemResume_(self, notification):
        if self.window is not None:
            self.window.orderFrontRegardless()
        if self.view is not None:
            self.view.set_system_paused(False)
            idle_limit = self.settings.idle_drain_seconds
            if (
                idle_limit > 0
                and not self.view.paused
                and (time.time() - self.view.last_activity_wall_time >= idle_limit)
                and self.view.theme.has_content()
            ):
                self.view.theme.trigger_clear(idle=True)
                self.view.wake("active")

    # ------------------------------------------------------------------------
    # 통합 메뉴바 & 우클릭 팝업 메뉴
    # ------------------------------------------------------------------------
    def _setup_status_bar(self) -> None:
        self.status_item = NSStatusBar.systemStatusBar().statusItemWithLength_(
            NSVariableStatusItemLength
        )
        btn = self.status_item.button()
        if btn is not None:
            btn.setTitle_(self.view.theme.status_icon)
        self.status_menu = NSMenu.alloc().init()
        self.status_menu.setDelegate_(self)
        self._populate_menu(self.status_menu)
        self.status_item.setMenu_(self.status_menu)

    def menuNeedsUpdate_(self, menu):
        self._populate_menu(menu)

    def build_menu(self):
        menu = NSMenu.alloc().init()
        self._populate_menu(menu)
        return menu

    def _add_item(
        self,
        menu,
        title: str,
        action: str | None = None,
        key_equiv: str = "",
        checked: bool = False,
        represented: Any = None,
        enabled: bool = True,
    ):
        item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            title, action or "", key_equiv
        )
        if action:
            item.setTarget_(self)
        item.setEnabled_(enabled)
        if checked:
            item.setState_(NSControlStateValueOn)
        else:
            item.setState_(NSControlStateValueOff)
        if represented is not None:
            item.setRepresentedObject_(represented)
        menu.addItem_(item)
        return item

    def _populate_menu(self, menu) -> None:
        menu.removeAllItems()
        if self.view is None:
            return

        theme = self.view.theme
        labels = theme.menu_labels or {}

        # 1) 테마 액션 (기본 / 보조 / 비우기)
        self._add_item(
            menu,
            labels.get("primary", "효과 추가"),
            "actionPrimary:",
        )
        self._add_item(
            menu,
            labels.get("secondary", "오브젝트 추가"),
            "actionSecondary:",
        )
        self._add_item(
            menu,
            labels.get("clear", "화면 비우기"),
            "actionClear:",
        )

        menu.addItem_(NSMenuItem.separatorItem())

        # 2) 일시정지 / 작업 집중 모드
        pause_title = "▶️ 다시 시작" if self.view.paused else "⏸️ 일시정지"
        self._add_item(menu, pause_title, "togglePause:")
        self._add_item(
            menu,
            "🎯 작업 집중 모드 (모든 영역 클릭 통과)",
            "toggleFocusMode:",
            checked=self.settings.focus_mode,
        )

        menu.addItem_(NSMenuItem.separatorItem())

        # 3) 테마 실시간 전환
        self._add_item(
            menu,
            "🌊 바다 테마 (거북이·돌고래)",
            "selectTheme:",
            checked=(self.settings.theme == "ocean"),
            represented="ocean",
        )
        self._add_item(
            menu,
            "❄️ 눈 테마 (눈더미·눈사람)",
            "selectTheme:",
            checked=(self.settings.theme == "snow"),
            represented="snow",
        )

        menu.addItem_(NSMenuItem.separatorItem())

        # 4) 설정 서브메뉴 (투명도 / 최대 높이 / 자동 비우기 / 로그인 시 자동 실행)
        settings_root = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            "⚙️ 설정", "", ""
        )
        settings_sub = NSMenu.alloc().init()

        # 투명도
        opacity_root = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            f"투명도 ({int(round(self.settings.opacity * 100))}%)", "", ""
        )
        opacity_sub = NSMenu.alloc().init()
        for label, val in OPACITY_PRESETS:
            self._add_item(
                opacity_sub,
                label,
                "selectOpacity:",
                checked=(abs(self.settings.opacity - val) < 0.02),
                represented=val,
            )
        opacity_root.setSubmenu_(opacity_sub)
        settings_sub.addItem_(opacity_root)

        # 최대 높이
        height_root = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            f"최대 높이 ({int(round(self.settings.max_height))}px)", "", ""
        )
        height_sub = NSMenu.alloc().init()
        for label, val in MAX_HEIGHT_PRESETS:
            self._add_item(
                height_sub,
                label,
                "selectMaxHeight:",
                checked=(abs(self.settings.max_height - val) < 1.0),
                represented=val,
            )
        height_root.setSubmenu_(height_sub)
        settings_sub.addItem_(height_root)

        # 자동 비우기(무입력)
        idle_label = (
            "끄기"
            if self.settings.idle_drain_seconds == 0
            else f"{self.settings.idle_drain_seconds // 60}분"
        )
        idle_root = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            f"자동 비우기 ({idle_label})", "", ""
        )
        idle_sub = NSMenu.alloc().init()
        for label, val in IDLE_DRAIN_PRESETS:
            self._add_item(
                idle_sub,
                label,
                "selectIdleDrain:",
                checked=(self.settings.idle_drain_seconds == val),
                represented=val,
            )
        idle_root.setSubmenu_(idle_sub)
        settings_sub.addItem_(idle_root)

        # 최대 생물 수
        creatures_root = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            f"최대 생물 수 ({self.settings.max_creatures}마리)", "", ""
        )
        creatures_sub = NSMenu.alloc().init()
        for label, val in MAX_CREATURES_PRESETS:
            self._add_item(
                creatures_sub,
                label,
                "selectMaxCreatures:",
                checked=(self.settings.max_creatures == val),
                represented=val,
            )
        creatures_root.setSubmenu_(creatures_sub)
        settings_sub.addItem_(creatures_root)

        settings_sub.addItem_(NSMenuItem.separatorItem())

        # 로그인 시 자동 실행
        self._add_item(
            settings_sub,
            "🚀 로그인 시 자동 실행",
            "toggleLaunchAtLogin:",
            checked=self.settings.launch_at_login,
        )

        settings_root.setSubmenu_(settings_sub)
        menu.addItem_(settings_root)

        menu.addItem_(NSMenuItem.separatorItem())

        # 5) 손쉬운 사용(타자 감지) 권한 상태 & 설정 바로가기
        if self.view.has_accessibility:
            self._add_item(
                menu,
                "✅ 타자 감지 권한 허용됨",
                None,
                enabled=False,
            )
        else:
            self._add_item(
                menu,
                "⚠️ 타자 감지 권한 설정 열기",
                "openAccessibility:",
            )

        menu.addItem_(NSMenuItem.separatorItem())

        # 6) 종료
        self._add_item(menu, "❌ 오버레이 종료", "quitApp:", key_equiv="q")

    # ------------------------------------------------------------------------
    # 메뉴 액션 핸들러
    # ------------------------------------------------------------------------
    def actionPrimary_(self, sender):
        if self.view is not None:
            self.view.mark_activity()
            self.view.theme.on_menu_primary()

    def actionSecondary_(self, sender):
        if self.view is not None:
            self.view.mark_activity()
            self.view.theme.on_menu_secondary()

    def actionClear_(self, sender):
        if self.view is not None:
            self.view.theme.trigger_clear(idle=False)
            self.view.wake("active")

    def togglePause_(self, sender):
        if self.view is not None:
            self.view.set_user_paused(not self.view.paused)

    def toggleFocusMode_(self, sender):
        self.settings.focus_mode = not self.settings.focus_mode
        save_settings(self.settings)
        if self.view is not None:
            self.view.on_settings_changed(force_redraw=False)
            self.view.setNeedsDisplayInRect_(
                NSMakeRect(*self.view._current_trigger_rect())
            )

    def selectTheme_(self, sender):
        target = sender.representedObject()
        if target:
            self.switch_theme(str(target))

    def switch_theme(self, theme_name: str) -> None:
        if theme_name not in ("ocean", "snow") or self.view is None:
            return
        if self.settings.theme == theme_name and self.view.theme.name == theme_name:
            return

        old_theme = self.view.theme
        if old_theme is not None:
            old_theme.teardown()

        self.settings.theme = theme_name
        save_settings(self.settings)

        new_theme = create_theme(
            theme_name, self.view.geometry, ASSETS_DIR, self.settings
        )
        self.view.set_theme(new_theme)

        if self.status_item is not None and self.status_item.button() is not None:
            self.status_item.button().setTitle_(new_theme.status_icon)

    def selectOpacity_(self, sender):
        val = sender.representedObject()
        if val is None:
            return
        self.settings.opacity = float(val)
        self.settings.clamp()
        save_settings(self.settings)
        if self.view is not None:
            self.view.on_settings_changed(force_redraw=True)

    def selectMaxHeight_(self, sender):
        val = sender.representedObject()
        if val is None:
            return
        self.settings.max_height = float(val)
        self.settings.clamp()
        save_settings(self.settings)
        if self.view is not None:
            self.view.on_settings_changed(force_redraw=True)

    def selectIdleDrain_(self, sender):
        val = sender.representedObject()
        if val is None:
            return
        self.settings.idle_drain_seconds = int(val)
        self.settings.clamp()
        save_settings(self.settings)
        if self.view is not None:
            self.view.on_settings_changed(force_redraw=False)

    def selectMaxCreatures_(self, sender):
        val = sender.representedObject()
        if val is None:
            return
        self.settings.max_creatures = int(val)
        self.settings.clamp()
        save_settings(self.settings)
        if self.view is not None:
            self.view.on_settings_changed(force_redraw=True)

    def toggleLaunchAtLogin_(self, sender):
        desired = not self.settings.launch_at_login
        ok, msg = sync_launch_agent(desired, resolve_launch_program_args())
        if ok:
            self.settings.launch_at_login = desired
            save_settings(self.settings)
        print(f"[자동 실행] {msg}")

    def openAccessibility_(self, sender):
        subprocess.Popen(
            [
                "open",
                "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
            ]
        )

    def quitApp_(self, sender):
        NSApp.terminate_(None)


# ============================================================================
# 6. 진입점
# ============================================================================
def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--theme", choices=("ocean", "snow"), default=None)
    args, _ = parser.parse_known_args(argv)
    return args


def main(initial_theme: str | None = None, argv: list[str] | None = None) -> None:
    if initial_theme is None:
        parsed = _parse_args(argv)
        initial_theme = parsed.theme

    lock = acquire_single_instance_lock(LOCK_FILE)
    if lock is None:
        print("🌊 오버레이가 이미 실행 중입니다. 중복 실행을 건너뜁니다.")
        sys.exit(0)

    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)

    delegate = OverlayAppDelegate.alloc().initWithInitialTheme_lock_(
        initial_theme, lock
    )
    app.setDelegate_(delegate)

    signal.signal(signal.SIGINT, lambda *_: NSApp.terminate_(None))
    signal.signal(signal.SIGTERM, lambda *_: NSApp.terminate_(None))

    try:
        app.run()
    finally:
        delegate.teardown()


if __name__ == "__main__":
    main()
