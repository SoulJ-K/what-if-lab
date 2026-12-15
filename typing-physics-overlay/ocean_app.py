#!/usr/bin/env python3
"""
macOS 2D 물리 엔진 기반 투명 데스크톱 오버레이 미니 앱
테마: 🌧️ 빗방울 -> 🌊 출렁이는 바다 -> 🐠 아기 물고기 & 🪼 해파리

[조작 방법]
- 아무 앱에서나 타자를 치면 맑은 하늘색 빗방울이 떨어져 맥북 Dock 위로 출렁이는 바다가 차오릅니다.
- 엔터(Enter) 키를 누르면 3D 클레이 아기 물고기(니모) 또는 아기 해파리가 바닷속에 퐁당! 생겨나 헤엄칩니다.
- 수면 위로 마우스 커서를 휙 지나가면 실제 파도가 출렁이고 물보라가 튑니다.
- 빈 투명 영역과 바닷물은 클릭이 뒤쪽 앱으로 그대로 통과(Click-through)됩니다.
- 바닷속 물고기/해파리에 마우스를 올리고 드래그하면 잡아서 물 위로 던질 수 있습니다.
- 화면 오른쪽 아래 물고기 버튼:
  * 좌클릭: 빗방울 소나기 살짝 뿌리기
  * 더블클릭: 바다생물(물고기/해파리) 1마리 퐁당 추가
  * 드래그: 버튼 위치 이동
  * 우클릭: 바닷물이 썰물처럼 쫙 빠지며 깔끔하게 비우기
- 종료: Ctrl + Option + Q (전역 단축키) 또는 터미널에서 Ctrl + C
"""

import atexit
import ctypes
import math
import os
import random
import signal
import subprocess
import sys
import time

import objc
import pymunk
from Cocoa import (
    NSAffineTransform,
    NSApp,
    NSApplication,
    NSApplicationActivationPolicyAccessory,
    NSBackingStoreBuffered,
    NSBezierPath,
    NSColor,
    NSEvent,
    NSEventMaskKeyDown,
    NSFloatingWindowLevel,
    NSFont,
    NSFontAttributeName,
    NSForegroundColorAttributeName,
    NSGradient,
    NSGraphicsContext,
    NSImage,
    NSMakePoint,
    NSMakeRect,
    NSMenu,
    NSMenuItem,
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
    NSZeroRect,
)


# ============================================================================
# 1. 기본 설정
# ============================================================================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ASSETS_DIR = os.path.join(BASE_DIR, "assets")

IMAGE_PATHS = {
    "sea_turtle": os.path.join(ASSETS_DIR, "sea_turtle.png"),
    "sea_whale": os.path.join(ASSETS_DIR, "sea_whale.png"),
}

FPS = 60.0
GRAVITY = -620.0            # 물 밖(공중)에서의 중력
TRIGGER_RADIUS = 20.0       # 화면 구석 버튼 반지름
MAX_CREATURES = 35          # 바다생물 최대 마리 수

# 바다 수위 및 파도 물리 설정
WAVE_BIN_WIDTH = 16.0       # 파도 시뮬레이션 간격 (px)
MAX_WATER_HEIGHT = 125.0    # 바다 최대 수위 (화면 작업 방해 방지)
RAIN_RISE_PER_DROP = 0.04   # 빗방울 1개당 올라가는 수위 (1,000타 ≈ 40px)
IDLE_DRAIN_SECONDS = 600.0  # 이 시간(초) 동안 타자가 없으면 썰물처럼 천천히 사라짐 (600초 = 10분)

# 마우스 파도 효과 설정
WIND_MIN_SPEED = 320.0

PID_FILE = "/tmp/ocean_overlay_app.pid"


def acquire_single_instance_lock() -> bool:
    """앱이 이미 실행 중이면 중복 실행을 막습니다."""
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

    def _cleanup():
        try:
            if os.path.exists(PID_FILE):
                with open(PID_FILE, "r", encoding="utf-8") as f:
                    if f.read().strip() == str(os.getpid()):
                        os.remove(PID_FILE)
        except OSError:
            pass

    atexit.register(_cleanup)
    return True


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


def load_assets() -> dict:
    """assets 폴더에서 바다생물 투명 PNG 이미지를 불러옵니다."""
    loaded = {}
    for key, path in IMAGE_PATHS.items():
        if os.path.exists(path):
            img = NSImage.alloc().initWithContentsOfFile_(path)
            if img is not None:
                loaded[key] = img
    return loaded


class Raindrop:
    """하늘에서 떨어지는 맑은 하늘색 빗방울"""

    __slots__ = ("x", "y", "vx", "vy", "scale")

    def __init__(self, x, y):
        self.x = x
        self.y = y
        self.vx = random.uniform(-18.0, 18.0)
        self.vy = random.uniform(-420.0, -320.0)
        self.scale = random.uniform(0.75, 1.15)


class SplashDrop:
    """빗방울이나 생물이 수면에 닿을 때 튀어 오르는 작은 물보라"""

    __slots__ = ("x", "y", "vx", "vy", "radius", "alpha")

    def __init__(self, x, y, vx, vy, radius=2.5):
        self.x = x
        self.y = y
        self.vx = vx
        self.vy = vy
        self.radius = radius
        self.alpha = random.uniform(0.65, 0.90)


class Bubble:
    """바닷속에서 보글보글 올라오는 작은 물방울"""

    __slots__ = ("x", "y", "vy", "radius", "wobble_phase", "alpha")

    def __init__(self, x, y):
        self.x = x
        self.y = y
        self.vy = random.uniform(22.0, 48.0)
        self.radius = random.uniform(2.0, 4.2)
        self.wobble_phase = random.uniform(0.0, math.tau)
        self.alpha = random.uniform(0.45, 0.78)


class SeaCreature:
    """바닷속을 헤엄치고 둥둥 떠다니는 3D 클레이 바다생물 (pymunk 물리 객체)"""

    def __init__(self, body, shape, radius, kind):
        self.body = body
        self.shape = shape
        self.radius = radius
        self.kind = kind  # "sea_turtle" (추후 "sea_whale" 추가)
        self.facing_right = random.choice([True, False])
        self.swim_dir = 1.0 if self.facing_right else -1.0
        self.swim_speed = random.uniform(24.0, 46.0)
        self.phase = random.uniform(0.0, math.tau)
        self.depth_ratio = random.uniform(0.30, 0.72)  # 수심 어느 높이를 선호할지
        self.in_water = False
        self.next_bubble_time = time.time() + random.uniform(1.0, 3.8)


class OceanOverlayView(NSView):
    """투명 화면 위에 빗방울, 출렁이는 2중 파도 바다, 바다생물을 그리는 뷰"""

    def initWithFrame_window_(self, frame, window):
        self = objc.super(OceanOverlayView, self).initWithFrame_(frame)
        if self is None:
            return None

        self.overlay_window = window
        self.screen_frame = frame
        self.assets = load_assets()

        self.raindrops = []
        self.splashes = []
        self.bubbles = []
        self.creatures = []

        self.elapsed_time = 0.0
        self.is_draining = False
        self.drain_speed = 180.0        # 수동 우클릭은 빠르게(180), 자동 썰물은 천천히(28)
        self.is_idle_drain = False
        self.last_activity_time = time.time()

        # 하단 Dock 및 메뉴바를 제외한 실제 작업 영역 계산
        screen = NSScreen.mainScreen()
        visible = screen.visibleFrame()
        self.dock_bottom = max(2.0, visible.origin.y - frame.origin.y)
        self.wall_left = max(0.0, visible.origin.x - frame.origin.x)
        self.wall_right = min(
            frame.size.width,
            (visible.origin.x + visible.size.width) - frame.origin.x,
        )
        self.screen_top = frame.size.height

        # 출렁이는 1D 스프링 파도 시뮬레이션 배열
        self.ocean_width = self.wall_right - self.wall_left
        self.num_cols = max(24, int(math.ceil(self.ocean_width / WAVE_BIN_WIDTH)) + 1)
        self.water_level = 0.0          # 현재 실제 바다 수위 (px)
        self.target_water_level = 0.0   # 목표 바다 수위 (부드럽게 차오름)
        self.wave_y = [0.0] * self.num_cols
        self.wave_vy = [0.0] * self.num_cols

        # 트리거 버튼 초기 위치 (오른쪽 아래 Dock 위)
        self.trigger_x = self.wall_right - 46.0
        self.trigger_y = self.dock_bottom + 46.0
        self.trigger_hover = False
        self.dragging_trigger = False
        self.trigger_drag_start = None
        self.trigger_moved = False

        # 물리 엔진(pymunk) 초기화
        self._init_physics()

        # 마우스 드래그로 바다생물 잡기용 상태
        self.mouse_body = pymunk.Body(body_type=pymunk.Body.KINEMATIC)
        self.drag_joint = None
        self.dragged_creature = None
        self.last_drag_pos = None
        self.drag_velocity = (0.0, 0.0)

        # 마우스 파도 계산용 이전 좌표
        self.prev_global_mouse = None

        # 클릭 투과 상태 캐시
        self._ignoring_mouse = True
        self.overlay_window.setIgnoresMouseEvents_(True)

        # 전역 키보드 권한 여부
        self.has_accessibility = check_accessibility_permission()

        # 거북이 버튼 우클릭 메뉴 핸들러
        self.menu_delegate = StatusMenuDelegate.alloc().initWithView_(self)

        return self

    def _init_physics(self):
        self.space = pymunk.Space()
        self.space.gravity = (0.0, GRAVITY)
        self.space.damping = 0.985

        static_body = self.space.static_body
        w_left = self.wall_left
        w_right = self.wall_right
        floor_y = self.dock_bottom
        top_y = self.screen_top + 400.0

        walls = [
            pymunk.Segment(static_body, (w_left, floor_y), (w_right, floor_y), 4.0),
            pymunk.Segment(static_body, (w_left, floor_y), (w_left, top_y), 4.0),
            pymunk.Segment(static_body, (w_right, floor_y), (w_right, top_y), 4.0),
        ]
        for wall in walls:
            wall.elasticity = 0.55
            wall.friction = 0.35
            self.space.add(wall)

    def _col_index(self, x):
        idx = int((x - self.wall_left) / WAVE_BIN_WIDTH)
        return max(0, min(self.num_cols - 1, idx))

    def _surface_y_at(self, x):
        """특정 x 좌표에서의 실시간 파도 수면 y 좌표를 반환합니다."""
        if self.water_level <= 0.5:
            return self.dock_bottom
        idx = self._col_index(x)
        ambient = 4.2 * math.sin(idx * 0.24 + self.elapsed_time * 1.9) + 1.8 * math.cos(
            idx * 0.48 - self.elapsed_time * 1.3
        )
        return self.dock_bottom + self.water_level + self.wave_y[idx] + ambient

    def _splash_wave(self, x, velocity_impulse, splash_count=3):
        """수면에 충격을 주어 실제 파도가 퍼져 나가고 물보라가 튀게 합니다."""
        idx = self._col_index(x)
        self.wave_vy[idx] += velocity_impulse
        if idx > 0:
            self.wave_vy[idx - 1] += velocity_impulse * 0.5
        if idx < self.num_cols - 1:
            self.wave_vy[idx + 1] += velocity_impulse * 0.5

        sy = self._surface_y_at(x)
        for _ in range(splash_count):
            self.splashes.append(
                SplashDrop(
                    x + random.uniform(-6.0, 6.0),
                    sy + 2.0,
                    vx=random.uniform(-95.0, 95.0),
                    vy=random.uniform(75.0, 185.0),
                    radius=random.uniform(1.8, 3.2),
                )
            )

    def spawn_rain(self, count=1, x=None, y=None):
        """맑은 하늘색 빗방울을 떨어뜨립니다."""
        if self.is_draining:
            return

        for _ in range(count):
            rx = (
                x + random.uniform(-35.0, 35.0)
                if x is not None
                else random.uniform(self.wall_left + 16.0, self.wall_right - 16.0)
            )
            ry = (
                y + random.uniform(-10.0, 18.0)
                if y is not None
                else self.screen_top - random.uniform(4.0, 22.0)
            )
            self.raindrops.append(Raindrop(rx, ry))

        if len(self.raindrops) > 180:
            self.raindrops = self.raindrops[-180:]

    def spawn_creature(self, x=None, y=None):
        """아기 거북이 또는 아기 고래를 바닷속으로 퐁당 떨어뜨립니다."""
        if self.is_draining:
            return

        if len(self.creatures) >= MAX_CREATURES:
            oldest = self.creatures.pop(0)
            if oldest == self.dragged_creature:
                self._release_drag()
            self.space.remove(oldest.shape, oldest.body)

        kind = random.choice(["sea_turtle", "sea_whale"])
        radius = random.uniform(14.0, 18.0) if kind == "sea_turtle" else random.uniform(17.5, 22.0)
        mass = 1.4 if kind == "sea_turtle" else 1.8

        if x is None:
            margin = radius + 40.0
            x = random.uniform(self.wall_left + margin, self.wall_right - margin)
        if y is None:
            y = min(self.screen_top - 40.0, self.dock_bottom + self.target_water_level + random.uniform(120.0, 220.0))

        # 생물이 공처럼 뒤집어지지 않도록 회전 관성을 무한대(inf)로 고정
        body = pymunk.Body(mass, float("inf"))
        body.position = (x, y)
        body.velocity = (random.uniform(-40.0, 40.0), random.uniform(-60.0, -10.0))

        shape = pymunk.Circle(body, radius * 0.78)
        shape.elasticity = 0.55
        shape.friction = 0.25
        self.space.add(body, shape)

        self.creatures.append(SeaCreature(body, shape, radius, kind))

    def mark_activity(self):
        """타자 입력 등 활동이 감지되면 썰물 타이머를 초기화합니다."""
        self.last_activity_time = time.time()
        # 자동 썰물로 빠지던 중 다시 타자를 치면 썰물을 멈추고 이어서 진행
        if self.is_draining and self.is_idle_drain:
            self.is_draining = False
            self.is_idle_drain = False
            self.target_water_level = self.water_level

    def trigger_drain_clear(self, idle=False):
        """우클릭(빠른 썰물) 또는 무입력 10분 경과(느린 썰물) 시 바닷물이 빠지며 비워집니다."""
        if self.water_level <= 0.5 and not self.creatures and not self.raindrops:
            return
        if self.is_draining:
            return

        self._release_drag()
        self.is_draining = True
        self.is_idle_drain = idle
        self.drain_speed = 28.0 if idle else 180.0
        self.target_water_level = 0.0
        self.raindrops.clear()

    def _finish_drain(self):
        for c in self.creatures:
            self.space.remove(c.shape, c.body)
        self.creatures.clear()
        self.bubbles.clear()
        self.splashes.clear()
        self.water_level = 0.0
        self.target_water_level = 0.0
        self.wave_y = [0.0] * self.num_cols
        self.wave_vy = [0.0] * self.num_cols
        self.is_draining = False
        self.is_idle_drain = False

    def _window_point_from_screen(self, screen_point):
        return (
            screen_point.x - self.screen_frame.origin.x,
            screen_point.y - self.screen_frame.origin.y,
        )

    def _is_point_in_trigger(self, x, y, padding=4.0):
        return math.hypot(x - self.trigger_x, y - self.trigger_y) <= (TRIGGER_RADIUS + padding)

    def _find_creature_at(self, x, y, radius=6.0):
        info = self.space.point_query_nearest((x, y), radius, pymunk.ShapeFilter())
        if info is None or info.shape is None:
            return None
        for c in self.creatures:
            if c.shape == info.shape:
                return c
        return None

    def _update_waves(self, dt):
        """1D 스프링-질량 파도 물리 연산으로 실제 물결을 만듭니다."""
        # 수위를 목표치로 부드럽게 이동
        if self.is_draining:
            self.water_level = max(0.0, self.water_level - self.drain_speed * dt)
            if self.water_level <= 0.5:
                self._finish_drain()
                return
        else:
            self.water_level += (self.target_water_level - self.water_level) * min(1.0, dt * 4.5)

        if self.water_level <= 0.5:
            return

        tension = 120.0
        damping = 4.2
        spread = 0.24

        for i in range(self.num_cols):
            acc = -tension * self.wave_y[i] - damping * self.wave_vy[i]
            self.wave_vy[i] += acc * dt
            self.wave_y[i] += self.wave_vy[i] * dt

        # 양옆 칸으로 파도 전파 (2회 반복으로 매끄럽게 확산)
        for _ in range(2):
            left_deltas = [0.0] * self.num_cols
            right_deltas = [0.0] * self.num_cols
            for i in range(self.num_cols):
                if i > 0:
                    left_deltas[i] = spread * (self.wave_y[i] - self.wave_y[i - 1])
                    self.wave_vy[i - 1] += left_deltas[i] * 12.0
                if i < self.num_cols - 1:
                    right_deltas[i] = spread * (self.wave_y[i] - self.wave_y[i + 1])
                    self.wave_vy[i + 1] += right_deltas[i] * 12.0
            for i in range(self.num_cols):
                if i > 0:
                    self.wave_y[i - 1] += left_deltas[i]
                if i < self.num_cols - 1:
                    self.wave_y[i + 1] += right_deltas[i]

        # 과도한 파도 튀는 현상 방지
        for i in range(self.num_cols):
            self.wave_y[i] = max(-24.0, min(24.0, self.wave_y[i]))

    def _update_rain_and_effects(self, dt):
        """빗방울 낙하, 수면 충돌(수위 상승+파도), 물보라 및 물방울 업데이트"""
        alive_rain = []
        for r in self.raindrops:
            r.x += r.vx * dt
            r.vy -= 520.0 * dt
            r.y += r.vy * dt

            sy = self._surface_y_at(r.x)
            if r.y <= sy + 2.0:
                if not self.is_draining:
                    self.target_water_level = min(
                        MAX_WATER_HEIGHT,
                        self.target_water_level + RAIN_RISE_PER_DROP,
                    )
                    self._splash_wave(r.x, -75.0, splash_count=2)
                continue

            if r.y > self.dock_bottom - 20.0:
                alive_rain.append(r)
        self.raindrops = alive_rain

        # 물보라 업데이트
        alive_splashes = []
        for s in self.splashes:
            s.x += s.vx * dt
            s.vy -= 480.0 * dt
            s.y += s.vy * dt
            s.alpha -= 1.8 * dt
            if s.alpha > 0.05 and s.y > self.dock_bottom:
                alive_splashes.append(s)
        self.splashes = alive_splashes

        # 바닷속 기포(물방울) 업데이트
        alive_bubbles = []
        for b in self.bubbles:
            b.y += b.vy * dt
            b.x += math.sin(self.elapsed_time * 4.5 + b.wobble_phase) * 14.0 * dt
            if b.y < self._surface_y_at(b.x) - 3.0:
                alive_bubbles.append(b)
        self.bubbles = alive_bubbles

    def _update_creatures(self, dt):
        """바닷속 부력, 자연스러운 헤엄치기, 퐁당 입수 파도를 처리합니다."""
        now = time.time()
        t = self.elapsed_time

        for c in self.creatures:
            if c == self.dragged_creature:
                continue

            body = c.body
            cx, cy = body.position
            sy = self._surface_y_at(cx)

            is_submerged = (self.water_level > 12.0) and (cy < sy - c.radius * 0.15)

            # 공중에서 수면으로 퐁당! 입수하는 순간 큰 물결
            if is_submerged and not c.in_water and body.velocity.y < -80.0:
                self._splash_wave(cx, -190.0, splash_count=5)
            c.in_water = is_submerged

            if is_submerged:
                # 물속에서는 중력을 상쇄하고 선호 수심으로 부드럽게 부력 작용
                target_y = self.dock_bottom + max(
                    c.radius * 0.9,
                    min(self.water_level - c.radius * 0.85, self.water_level * c.depth_ratio),
                )
                bob = math.sin(t * 2.2 + c.phase) * 7.0
                buoyancy_force = (-GRAVITY + (target_y + bob - cy) * 14.0) * body.mass
                body.apply_force_at_local_point((0.0, buoyancy_force), (0.0, 0.0))

                # 물속 저항 (부드럽게 유영)
                body.velocity = (body.velocity.x * 0.94, body.velocity.y * 0.92)
                body.angular_velocity *= 0.85
                # 똑바로 세워지도록 각도 복원
                body.angle *= 0.90

                # 좌우 벽 근처에서 자연스럽게 방향 전환하며 헤엄침
                if cx < self.wall_left + 70.0:
                    c.swim_dir = 1.0
                elif cx > self.wall_right - 70.0:
                    c.swim_dir = -1.0
                elif random.random() < 0.004:
                    c.swim_dir *= -1.0

                c.facing_right = c.swim_dir > 0
                body.apply_force_at_local_point((c.swim_dir * c.swim_speed * body.mass * 2.2, 0.0), (0.0, 0.0))

                # 가끔씩 귀여운 작은 물방울(기포) 보글보글
                if now >= c.next_bubble_time:
                    c.next_bubble_time = now + random.uniform(2.0, 5.5)
                    self.bubbles.append(Bubble(cx + random.uniform(-8, 8), cy + c.radius * 0.4))

    def _apply_mouse_wave(self, mx, my):
        """마우스 커서가 수면을 휙 지나가면 실제 파도가 출렁입니다."""
        if self.prev_global_mouse is None:
            self.prev_global_mouse = (mx, my)
            return

        dx = mx - self.prev_global_mouse[0]
        dy = my - self.prev_global_mouse[1]
        self.prev_global_mouse = (mx, my)

        if self.drag_joint is not None or self.dragging_trigger or self.water_level <= 4.0:
            return

        speed = math.hypot(dx, dy) * FPS
        if speed < WIND_MIN_SPEED:
            return

        sy = self._surface_y_at(mx)
        if self.dock_bottom - 8.0 <= my <= sy + 35.0:
            impulse = max(-220.0, min(220.0, (dy * 3.5) - (abs(dx) * 2.2)))
            self._splash_wave(mx, impulse, splash_count=2)

            # 근처 바다생물도 물살에 살짝 흔들림
            for c in self.creatures:
                cx, cy = c.body.position
                dist = math.hypot(cx - mx, cy - my)
                if dist < 110.0:
                    falloff = 1.0 - (dist / 110.0)
                    c.body.apply_impulse_at_local_point(
                        (dx * 12.0 * falloff, dy * 8.0 * falloff), (0.0, 0.0)
                    )

    def _update_click_through(self, mx, my):
        """마우스가 바다생물이나 버튼 위에 있을 때만 클릭을 받고, 빈 공간과 바닷물은 통과시킵니다."""
        self.trigger_hover = self._is_point_in_trigger(mx, my)

        should_capture = (
            self.dragging_trigger
            or self.drag_joint is not None
            or self.trigger_hover
            or (self._find_creature_at(mx, my, radius=6.0) is not None)
        )

        ignore = not should_capture
        if ignore != self._ignoring_mouse:
            self._ignoring_mouse = ignore
            self.overlay_window.setIgnoresMouseEvents_(ignore)

    def tick_(self, timer):
        dt = 1.0 / FPS
        self.elapsed_time += dt

        if not self.has_accessibility and int(time.time() * 2) % 6 == 0:
            self.has_accessibility = check_accessibility_permission()

        # 일정 시간(10분) 이상 타자가 없으면 자연스러운 썰물 시작
        if (
            not self.is_draining
            and (self.water_level > 0.5 or self.creatures)
            and (time.time() - self.last_activity_time >= IDLE_DRAIN_SECONDS)
        ):
            self.trigger_drain_clear(idle=True)

        mouse_screen = NSEvent.mouseLocation()
        mx, my = self._window_point_from_screen(mouse_screen)

        self._update_waves(dt)
        self._update_rain_and_effects(dt)
        self._apply_mouse_wave(mx, my)
        self._update_creatures(dt)

        if self.drag_joint is not None and self.last_drag_pos is not None:
            self.mouse_body.velocity = (
                self.drag_velocity[0] * 0.6,
                self.drag_velocity[1] * 0.6,
            )

        self.space.step(dt)
        self._update_click_through(mx, my)
        self.setNeedsDisplay_(True)

    # ------------------------------------------------------------------------
    # 마우스 이벤트 처리
    # ------------------------------------------------------------------------
    def acceptsFirstMouse_(self, event):
        return True

    def mouseDown_(self, event):
        pt = self.convertPoint_fromView_(event.locationInWindow(), None)
        mx, my = pt.x, pt.y

        if self._is_point_in_trigger(mx, my):
            if event.clickCount() == 2:
                self.spawn_creature()
                self.dragging_trigger = False
                return
            self.dragging_trigger = True
            self.trigger_drag_start = (mx, my)
            self.trigger_moved = False
            return

        c = self._find_creature_at(mx, my, radius=8.0)
        if c is not None:
            self.mouse_body.position = (mx, my)
            self.mouse_body.velocity = (0.0, 0.0)
            self.drag_joint = pymunk.PivotJoint(
                self.mouse_body, c.body, (0, 0), c.body.world_to_local((mx, my))
            )
            self.drag_joint.max_force = 35000.0
            self.drag_joint.error_bias = (1.0 - 0.15) ** 60
            self.space.add(self.drag_joint)
            self.dragged_creature = c
            self.last_drag_pos = (mx, my)
            self.drag_velocity = (0.0, 0.0)

    def mouseDragged_(self, event):
        pt = self.convertPoint_fromView_(event.locationInWindow(), None)
        mx, my = pt.x, pt.y

        if self.dragging_trigger:
            if self.trigger_drag_start is not None:
                if math.hypot(mx - self.trigger_drag_start[0], my - self.trigger_drag_start[1]) > 6.0:
                    self.trigger_moved = True
            self.trigger_x = max(
                self.wall_left + TRIGGER_RADIUS,
                min(self.wall_right - TRIGGER_RADIUS, mx),
            )
            self.trigger_y = max(
                self.dock_bottom + TRIGGER_RADIUS,
                min(self.screen_top - TRIGGER_RADIUS - 30, my),
            )
            return

        if self.drag_joint is not None:
            if self.last_drag_pos is not None:
                vx = max(-1600.0, min(1600.0, (mx - self.last_drag_pos[0]) * FPS))
                vy = max(-1600.0, min(1600.0, (my - self.last_drag_pos[1]) * FPS))
                self.drag_velocity = (vx, vy)
            self.mouse_body.position = (mx, my)
            self.last_drag_pos = (mx, my)

    def mouseUp_(self, event):
        if self.dragging_trigger:
            if not self.trigger_moved:
                self.spawn_rain(count=6)
            self.dragging_trigger = False
            self.trigger_drag_start = None
            return

        self._release_drag()

    def _build_popup_menu(self):
        """거북이 버튼 우클릭 시 뜨는 팝업 메뉴를 만듭니다."""
        menu = NSMenu.alloc().init()

        item_rain = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            "🌧️ 빗방울 뿌리기", "spawnRain:", ""
        )
        item_rain.setTarget_(self.menu_delegate)
        menu.addItem_(item_rain)

        item_creature = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            "🐢 거북이 · 고래 퐁당", "spawnCreature:", ""
        )
        item_creature.setTarget_(self.menu_delegate)
        menu.addItem_(item_creature)

        item_drain = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            "🌊 썰물로 비우기", "drainOcean:", ""
        )
        item_drain.setTarget_(self.menu_delegate)
        menu.addItem_(item_drain)

        menu.addItem_(NSMenuItem.separatorItem())

        if not self.has_accessibility:
            item_perm = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                "⚙️ 타자 감지 권한 설정 열기", "openAccessibility:", ""
            )
            item_perm.setTarget_(self.menu_delegate)
            menu.addItem_(item_perm)
            menu.addItem_(NSMenuItem.separatorItem())

        item_quit = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            "❌ 바다 오버레이 종료", "quitApp:", ""
        )
        item_quit.setTarget_(self.menu_delegate)
        menu.addItem_(item_quit)

        return menu

    def rightMouseDown_(self, event):
        pt = self.convertPoint_fromView_(event.locationInWindow(), None)
        if self._is_point_in_trigger(pt.x, pt.y):
            menu = self._build_popup_menu()
            NSMenu.popUpContextMenu_withEvent_forView_(menu, event, self)
            return
        if self._find_creature_at(pt.x, pt.y) is not None:
            self.trigger_drain_clear()

    def _release_drag(self):
        if self.drag_joint is not None:
            if self.dragged_creature is not None:
                self.dragged_creature.body.velocity = (
                    self.drag_velocity[0] * 0.78,
                    self.drag_velocity[1] * 0.78,
                )
            self.space.remove(self.drag_joint)
            self.drag_joint = None
            self.dragged_creature = None
            self.last_drag_pos = None

    # ------------------------------------------------------------------------
    # 화면 그리기: 뒷파도 -> 바다생물 & 기포 -> 앞 투명 파도 -> 빗방울 & 물보라 -> 버튼
    # ------------------------------------------------------------------------
    def drawRect_(self, rect):
        NSColor.clearColor().set()
        NSBezierPath.fillRect_(rect)

        # 1) 뒷쪽 파도 레이어
        self._draw_back_ocean()

        # 2) 바닷속 기포 & 바다생물
        self._draw_bubbles()
        for c in self.creatures:
            self._draw_creature(c)

        # 3) 앞쪽 투명 아쿠아 파도 레이어 (생물이 진짜 물속에 잠긴 느낌!)
        self._draw_front_ocean()

        # 4) 빗방울 & 수면 물보라
        self._draw_raindrops()
        self._draw_splashes()

        # 5) 오른쪽 아래 물고기 버튼
        self._draw_trigger_button()

    def _draw_back_ocean(self):
        if self.water_level <= 0.5:
            return
        base_y = self.dock_bottom
        t = self.elapsed_time

        path = NSBezierPath.bezierPath()
        path.moveToPoint_(NSMakePoint(self.wall_left, base_y))
        for i in range(self.num_cols):
            x = min(self.wall_right, self.wall_left + i * WAVE_BIN_WIDTH)
            wy = (
                base_y
                + self.water_level
                + 4.0
                + self.wave_y[i] * 0.55
                + 5.0 * math.sin(i * 0.22 - t * 1.4 + 1.5)
            )
            path.lineToPoint_(NSMakePoint(x, wy))
        path.lineToPoint_(NSMakePoint(self.wall_right, base_y))
        path.closePath()

        NSColor.colorWithCalibratedRed_green_blue_alpha_(0.14, 0.64, 0.92, 0.28).setFill()
        path.fill()

    def _draw_front_ocean(self):
        if self.water_level <= 0.5:
            return
        base_y = self.dock_bottom
        pts = [
            (
                min(self.wall_right, self.wall_left + i * WAVE_BIN_WIDTH),
                self._surface_y_at(self.wall_left + i * WAVE_BIN_WIDTH),
            )
            for i in range(self.num_cols)
        ]

        fill_path = NSBezierPath.bezierPath()
        fill_path.moveToPoint_(NSMakePoint(self.wall_left, base_y))
        fill_path.lineToPoint_(NSMakePoint(pts[0][0], pts[0][1]))
        for i in range(1, len(pts) - 1):
            mx = (pts[i][0] + pts[i + 1][0]) * 0.5
            my = (pts[i][1] + pts[i + 1][1]) * 0.5
            fill_path.curveToPoint_controlPoint1_controlPoint2_(
                NSMakePoint(mx, my),
                NSMakePoint(pts[i][0], pts[i][1]),
                NSMakePoint(pts[i][0], pts[i][1]),
            )
        fill_path.lineToPoint_(NSMakePoint(pts[-1][0], pts[-1][1]))
        fill_path.lineToPoint_(NSMakePoint(self.wall_right, base_y))
        fill_path.closePath()

        top_c = NSColor.colorWithCalibratedRed_green_blue_alpha_(0.20, 0.77, 0.98, 0.36)
        bot_c = NSColor.colorWithCalibratedRed_green_blue_alpha_(0.05, 0.48, 0.82, 0.56)
        grad = NSGradient.alloc().initWithStartingColor_endingColor_(bot_c, top_c)
        grad.drawInBezierPath_angle_(fill_path, 90.0)

        # 수면 반짝임 하이라이트 선
        surf_path = NSBezierPath.bezierPath()
        surf_path.moveToPoint_(NSMakePoint(pts[0][0], pts[0][1]))
        for i in range(1, len(pts) - 1):
            mx = (pts[i][0] + pts[i + 1][0]) * 0.5
            my = (pts[i][1] + pts[i + 1][1]) * 0.5
            surf_path.curveToPoint_controlPoint1_controlPoint2_(
                NSMakePoint(mx, my),
                NSMakePoint(pts[i][0], pts[i][1]),
                NSMakePoint(pts[i][0], pts[i][1]),
            )
        surf_path.lineToPoint_(NSMakePoint(pts[-1][0], pts[-1][1]))
        NSColor.colorWithCalibratedRed_green_blue_alpha_(0.78, 0.96, 1.0, 0.82).setStroke()
        surf_path.setLineWidth_(2.0)
        surf_path.stroke()

    def _draw_creature(self, c: SeaCreature):
        x, y = c.body.position
        r = c.radius
        img = self.assets.get(c.kind)
        if img is None:
            return

        ctx = NSGraphicsContext.currentContext()
        ctx.saveGraphicsState()

        tf = NSAffineTransform.transform()
        tf.translateXBy_yBy_(x, y)
        # 뒤집어지지 않고, 헤엄치는 방향에 맞춰 ±12도 이내로만 자연스럽게 고개 기울기
        vy = c.body.velocity.y
        swim_tilt = max(-0.22, min(0.22, vy * 0.0018))
        if not c.facing_right:
            tf.scaleXBy_yBy_(-1.0, 1.0)
        tf.rotateByRadians_(swim_tilt)
        tf.concat()

        alpha = min(1.0, self.water_level / 20.0) if self.is_draining else 1.0
        img.drawInRect_fromRect_operation_fraction_(
            NSMakeRect(-r, -r, r * 2, r * 2), NSZeroRect, 2, alpha
        )
        ctx.restoreGraphicsState()

    def _draw_raindrops(self):
        for r in self.raindrops:
            px, py = r.x, r.y
            s = r.scale
            drop = NSBezierPath.bezierPath()
            drop.moveToPoint_(NSMakePoint(px, py + 11.0 * s))
            drop.curveToPoint_controlPoint1_controlPoint2_(
                NSMakePoint(px, py - 5.0 * s),
                NSMakePoint(px + 5.5 * s, py + 1.5 * s),
                NSMakePoint(px + 5.0 * s, py - 5.0 * s),
            )
            drop.curveToPoint_controlPoint1_controlPoint2_(
                NSMakePoint(px, py + 11.0 * s),
                NSMakePoint(px - 5.0 * s, py - 5.0 * s),
                NSMakePoint(px - 5.5 * s, py + 1.5 * s),
            )
            drop.closePath()
            NSColor.colorWithCalibratedRed_green_blue_alpha_(0.22, 0.68, 0.98, 0.78).setFill()
            drop.fill()

            NSColor.colorWithCalibratedRed_green_blue_alpha_(1.0, 1.0, 1.0, 0.78).setFill()
            NSBezierPath.bezierPathWithOvalInRect_(
                NSMakeRect(px - 1.8 * s, py - 1.2 * s, 1.8 * s, 3.2 * s)
            ).fill()

    def _draw_splashes(self):
        for s in self.splashes:
            NSColor.colorWithCalibratedRed_green_blue_alpha_(
                0.45, 0.85, 1.0, s.alpha
            ).setFill()
            NSBezierPath.bezierPathWithOvalInRect_(
                NSMakeRect(s.x - s.radius, s.y - s.radius, s.radius * 2, s.radius * 2)
            ).fill()

    def _draw_bubbles(self):
        for b in self.bubbles:
            NSColor.colorWithCalibratedRed_green_blue_alpha_(
                1.0, 1.0, 1.0, b.alpha
            ).setStroke()
            bp = NSBezierPath.bezierPathWithOvalInRect_(
                NSMakeRect(b.x - b.radius, b.y - b.radius, b.radius * 2, b.radius * 2)
            )
            bp.setLineWidth_(1.1)
            bp.stroke()

    def _draw_trigger_button(self):
        bx, by = self.trigger_x, self.trigger_y
        r = TRIGGER_RADIUS + (2.0 if self.trigger_hover else 0.0)

        bg_alpha = 0.92 if self.trigger_hover else 0.76
        NSColor.colorWithCalibratedRed_green_blue_alpha_(0.08, 0.25, 0.42, bg_alpha).setFill()
        btn_path = NSBezierPath.bezierPathWithOvalInRect_(
            NSMakeRect(bx - r, by - r, r * 2, r * 2)
        )
        btn_path.fill()

        NSColor.colorWithCalibratedRed_green_blue_alpha_(0.65, 0.92, 1.0, 0.55).setStroke()
        btn_path.setLineWidth_(1.5)
        btn_path.stroke()

        btn_img = self.assets.get("sea_turtle")
        if btn_img is not None:
            ir = r * 0.78
            btn_img.drawInRect_fromRect_operation_fraction_(
                NSMakeRect(bx - ir, by - ir, ir * 2, ir * 2),
                NSZeroRect,
                2,
                1.0,
            )

        if self.trigger_hover:
            if self.has_accessibility:
                tip = f"수위 {int(self.water_level)}px · 바다생물 {len(self.creatures)} · 우클릭:메뉴(비우기/종료)"
            else:
                tip = "타자 권한 필요 · 우클릭:메뉴(권한설정/종료)"

            tip_attrs = {
                NSFontAttributeName: NSFont.systemFontOfSize_(11.5),
                NSForegroundColorAttributeName: NSColor.whiteColor(),
            }
            ns_tip = NSString.stringWithString_(tip)
            tsize = ns_tip.sizeWithAttributes_(tip_attrs)
            pad_x, pad_y = 10.0, 5.0
            box_w = tsize.width + pad_x * 2
            box_h = tsize.height + pad_y * 2

            box_x = min(self.wall_right - box_w - 10.0, max(self.wall_left + 10.0, bx - box_w / 2.0))
            box_y = by + r + 10.0

            NSColor.colorWithCalibratedRed_green_blue_alpha_(0.06, 0.16, 0.28, 0.90).setFill()
            tip_rect = NSMakeRect(box_x, box_y, box_w, box_h)
            NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(tip_rect, 8.0, 8.0).fill()

            ns_tip.drawAtPoint_withAttributes_(
                NSMakePoint(box_x + pad_x, box_y + pad_y),
                tip_attrs,
            )


class StatusMenuDelegate(NSObject):
    """맥북 상단 메뉴바(시계 옆) 🌊 아이콘 클릭 시 동작을 처리합니다."""

    def initWithView_(self, view):
        self = objc.super(StatusMenuDelegate, self).init()
        if self is None:
            return None
        self.view = view
        return self

    def spawnRain_(self, sender):
        self.view.mark_activity()
        self.view.spawn_rain(count=12)

    def spawnCreature_(self, sender):
        self.view.mark_activity()
        self.view.spawn_creature()

    def drainOcean_(self, sender):
        self.view.trigger_drain_clear(idle=False)

    def openAccessibility_(self, sender):
        subprocess.Popen(
            ["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"]
        )

    def quitApp_(self, sender):
        NSApp.terminate_(None)


class OceanOverlayApp:
    """macOS 투명 오버레이 바다 앱 전체 실행 관리"""

    def __init__(self):
        self.app = NSApplication.sharedApplication()
        self.app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)

        screen = NSScreen.mainScreen()
        frame = screen.frame()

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

        self.view = OceanOverlayView.alloc().initWithFrame_window_(frame, self.window)
        self.window.setContentView_(self.view)
        self.window.orderFrontRegardless()

        # 맥북 상단 메뉴바 아이콘 및 드롭다운 메뉴 등록
        self._setup_status_bar()

        self._register_keyboard_monitors()

        self.timer = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            1.0 / FPS, self.view, "tick:", None, True
        )

        signal.signal(signal.SIGINT, lambda *_: NSApp.terminate_(None))

    def _setup_status_bar(self):
        self.menu_delegate = StatusMenuDelegate.alloc().initWithView_(self.view)
        self.status_item = NSStatusBar.systemStatusBar().statusItemWithLength_(
            NSVariableStatusItemLength
        )
        self.status_item.button().setTitle_("🌊")

        menu = NSMenu.alloc().init()

        item_rain = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            "🌧️ 빗방울 뿌리기", "spawnRain:", ""
        )
        item_rain.setTarget_(self.menu_delegate)
        menu.addItem_(item_rain)

        item_creature = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            "🐢 거북이 · 고래 퐁당", "spawnCreature:", ""
        )
        item_creature.setTarget_(self.menu_delegate)
        menu.addItem_(item_creature)

        item_drain = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            "🌊 썰물로 비우기", "drainOcean:", ""
        )
        item_drain.setTarget_(self.menu_delegate)
        menu.addItem_(item_drain)

        menu.addItem_(NSMenuItem.separatorItem())

        if not self.view.has_accessibility:
            item_perm = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                "⚙️ 타자 감지 권한 설정 열기", "openAccessibility:", ""
            )
            item_perm.setTarget_(self.menu_delegate)
            menu.addItem_(item_perm)
            menu.addItem_(NSMenuItem.separatorItem())

        item_quit = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            "❌ 바다 오버레이 종료", "quitApp:", "q"
        )
        item_quit.setTarget_(self.menu_delegate)
        menu.addItem_(item_quit)

        self.status_item.setMenu_(menu)

    def _handle_key_event(self, event):
        key_code = event.keyCode()
        flags = event.modifierFlags()

        # 전역 종료 단축키: Ctrl + Option + Q (keyCode 12 = Q)
        ctrl_pressed = bool(flags & (1 << 18))
        opt_pressed = bool(flags & (1 << 19))
        if ctrl_pressed and opt_pressed and key_code == 12:
            print("\n[안내] 종료 단축키(Ctrl + Option + Q)가 눌려 앱을 종료합니다.")
            NSApp.terminate_(None)
            return

        # 활동 시각 갱신 (10분 무입력 썰물 타이머 리셋)
        self.view.mark_activity()

        # Enter(Return=36, NumPad Enter=76) -> 아기 거북이 퐁당!
        if key_code in (36, 76):
            self.view.spawn_creature()
        else:
            self.view.spawn_rain(count=1)

    def _register_keyboard_monitors(self):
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

    def run(self):
        print("=" * 64)
        print("🌊 타자 연동 빗방울 -> 출렁이는 바다 -> 바다생물 오버레이 실행 중!")
        print("=" * 64)
        if not self.view.has_accessibility:
            print("⚠️  [권한 안내] macOS [시스템 설정 > 개인정보 보호 및 보안 > 손쉬운 사용]에서")
            print("   터미널 권한을 허용해 주세요.")
        else:
            print("✅ 전역 키보드 감지 권한 확인 완료! 아무 곳에서나 타자를 쳐 보세요.")
        print("")
        print("• 일반 타자: 맑은 하늘색 빗방울이 떨어지며 바다 수위가 차오름")
        print("• 엔터(Enter) 키: 아기 물고기(니모) / 해파리가 바닷속에 퐁당!")
        print("• 마우스로 수면을 휙 스치기: 실제 파도가 출렁이고 물보라가 튐")
        print("• 물고기/해파리 드래그: 잡아서 물 위로 던질 수 있음")
        print("• 버튼 좌클릭: 빗방울 / 더블클릭: 바다생물 / 우클릭: 썰물 비우기")
        print("• 종료: Ctrl + Option + Q 또는 터미널에서 Ctrl + C")
        print("=" * 64)

        # 시작 시 빗방울 4방울만 살포시 내려오며 낮은 물결부터 시작
        self.view.spawn_rain(count=4)

        self.app.run()


if __name__ == "__main__":
    if not acquire_single_instance_lock():
        print("🌊 바다 오버레이가 이미 실행 중입니다! 상단 메뉴바의 🌊 아이콘을 확인해 주세요.")
        sys.exit(0)
    overlay = OceanOverlayApp()
    overlay.run()
