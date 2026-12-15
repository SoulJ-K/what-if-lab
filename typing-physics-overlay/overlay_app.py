#!/usr/bin/env python3
"""
macOS 2D 물리 엔진 기반 투명 데스크톱 오버레이 미니 앱
테마: 타자 연동 함박눈 + 작은 크리스탈 눈꽃 + 실제 눈더미 쌓임 + 미니 눈사람

[조작 방법]
- 아무 앱에서나 타자를 치면 작고 포근한 함박눈과 작은 크리스탈 눈꽃이 섞여서 살랑살랑 떨어집니다.
- 떨어진 눈은 맥북 하단 Dock 위에서 동그란 공이 아니라 실제 부드러운 눈더미로 소복이 쌓입니다.
- 엔터(Enter) 키를 누르면 빨간 목도리를 두른 3D 클레이 미니 눈사람이 눈더미 위로 떨어집니다.
- 쌓인 눈더미나 눈사람 위로 마우스 커서를 휙 지나가면 바람이 불어 눈가루가 흩날립니다.
- 빈 투명 영역을 클릭하면 뒤쪽 앱으로 클릭이 그대로 통과(Click-through)됩니다.
- 미니 눈사람에 마우스를 올리고 드래그하면 집어서 던질 수 있습니다.
- 화면 오른쪽 아래 눈사람 버튼:
  * 좌클릭: 눈송이 살짝 뿌리기
  * 더블클릭: 미니 눈사람 1개 떨어뜨리기
  * 드래그: 버튼 위치 이동
  * 우클릭: 쌓인 눈더미와 눈사람 깔끔하게 비우기
- 종료: Ctrl + Option + Q (전역 단축키) 또는 터미널에서 Ctrl + C
"""

import ctypes
import math
import os
import random
import signal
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
    NSBitmapImageRep,
    NSCalibratedRGBColorSpace,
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
    NSMakeSize,
    NSScreen,
    NSString,
    NSTimer,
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
    "snowflake_1": os.path.join(ASSETS_DIR, "snowflake_1.png"),
    "snowflake_2": os.path.join(ASSETS_DIR, "snowflake_2.png"),
    "snowman_special": os.path.join(ASSETS_DIR, "snowman_special.png"),
}

FPS = 60.0
GRAVITY = -420.0            # 미니 눈사람용 부드러운 중력
TRIGGER_RADIUS = 20.0       # 화면 구석 버튼 반지름
MAX_SNOWMEN = 45            # 미니 눈사람 최대 개수 (초과 시 가장 오래된 1개씩 교체)

# 실제 눈더미(설원) 설정
SNOW_BIN_WIDTH = 10.0       # 눈더미 높이 곡선 해상도 (10px 간격)
MAX_SNOW_HEIGHT = 135.0     # 눈더미 최대 높이 (화면 작업 방해 방지)

# 마우스 바람 효과 설정
WIND_MIN_SPEED = 360.0      # 이 속도 이상으로 마우스를 휙 움직이면 바람 발생
WIND_RADIUS = 110.0         # 마우스 커서 주변 바람 영향 반경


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


def create_soft_snow_image(size=48):
    """스티로폼 같은 딱딱한 원 대신, 가장자리가 보드랍게 퍼지는 진짜 눈송이 텍스처를 생성합니다."""
    rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
        None, size, size, 8, 4, True, False, NSCalibratedRGBColorSpace, 0, 0
    )
    buf = rep.bitmapData()
    bpr = rep.bytesPerRow()
    half = (size - 1) / 2.0

    for y in range(size):
        row_off = y * bpr
        dy = (y - half) / half
        for x in range(size):
            dx = (x - half) / half
            d2 = dx * dx + dy * dy
            if d2 >= 1.0:
                a = 0
            else:
                # 중심은 폭신하고 가장자리는 안개처럼 자연스럽게 투명해지는 가우시안 감쇠
                falloff = math.exp(-4.2 * d2) * (1.0 - d2)
                a = int(max(0.0, min(255.0, falloff * 245.0)))
            i = row_off + x * 4
            # 아주 살짝 차가운 눈빛 (RGB 245, 250, 255) 프리멀티플라이
            af = a / 255.0
            buf[i] = int(244 * af)
            buf[i + 1] = int(250 * af)
            buf[i + 2] = int(255 * af)
            buf[i + 3] = a

    img = NSImage.alloc().initWithSize_(NSMakeSize(size, size))
    img.addRepresentation_(rep)
    return img


def load_assets() -> dict:
    """assets 폴더에서 투명 PNG 이미지를 불러오고 부드러운 눈송이 텍스처를 준비합니다."""
    loaded = {
        "soft_snow": create_soft_snow_image(48),
    }
    for key, path in IMAGE_PATHS.items():
        if os.path.exists(path):
            img = NSImage.alloc().initWithContentsOfFile_(path)
            if img is not None:
                loaded[key] = img
    return loaded


class SnowParticle:
    """공중에서 살랑살랑 떨어지다가 바닥 눈더미에 녹아드는 개별 눈송이/눈꽃"""

    __slots__ = (
        "x",
        "y",
        "vx",
        "vy",
        "radius",
        "angle",
        "v_angle",
        "kind",
        "sway_phase",
        "sway_freq",
        "sway_amp",
        "deposit",
        "alpha",
        "fade_rate",
    )

    def __init__(self, x, y, kind, radius, deposit, vx=0.0, vy=-45.0, fade_rate=0.0):
        self.x = x
        self.y = y
        self.vx = vx
        self.vy = vy
        self.radius = radius
        self.angle = random.uniform(0.0, math.tau)
        self.v_angle = random.uniform(-1.8, 1.8)
        self.kind = kind  # "fluffy", "snowflake_1", "snowflake_2"
        self.sway_phase = random.uniform(0.0, math.tau)
        self.sway_freq = random.uniform(1.5, 2.8)
        self.sway_amp = random.uniform(22.0, 48.0)
        self.deposit = deposit  # 바닥에 닿았을 때 눈더미를 높이는 양
        self.alpha = random.uniform(0.62, 0.90)
        self.fade_rate = fade_rate  # 바람에 날리는 눈가루용 서서히 사라짐 속도


class SnowmanItem:
    """실제 눈더미 위에 톡 올라앉는 3D 클레이 미니 눈사람 (pymunk 물리 객체)"""

    def __init__(self, body, shape, radius):
        self.body = body
        self.shape = shape
        self.radius = radius


class OverlayView(NSView):
    """투명 화면 위에 눈송이, 실제 눈더미 곡선, 미니 눈사람을 그리는 뷰"""

    def initWithFrame_window_(self, frame, window):
        self = objc.super(OverlayView, self).initWithFrame_(frame)
        if self is None:
            return None

        self.overlay_window = window
        self.screen_frame = frame
        self.assets = load_assets()

        self.particles = []
        self.snowmen = []
        self.is_clearing = False
        self.clear_alpha = 1.0
        self.clear_timer = 0.0
        self.elapsed_time = 0.0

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

        # 실제 눈더미 높이 배열 (가로 전체를 10px 간격으로 관리)
        self.snow_width = self.wall_right - self.wall_left
        self.num_bins = max(20, int(math.ceil(self.snow_width / SNOW_BIN_WIDTH)) + 1)
        self.snow_heights = [0.0] * self.num_bins
        self.snow_dirty = False
        self.last_floor_sync = 0.0
        self.floor_segments = []

        # 트리거 버튼 초기 위치 (오른쪽 아래 Dock 위)
        self.trigger_x = self.wall_right - 46.0
        self.trigger_y = self.dock_bottom + 46.0
        self.trigger_hover = False
        self.dragging_trigger = False
        self.trigger_drag_start = None
        self.trigger_moved = False

        # 물리 엔진(pymunk) 초기화 (미니 눈사람용)
        self._init_physics()

        # 마우스 드래그로 눈사람 잡기용 상태
        self.mouse_body = pymunk.Body(body_type=pymunk.Body.KINEMATIC)
        self.drag_joint = None
        self.dragged_snowman = None
        self.last_drag_pos = None
        self.drag_velocity = (0.0, 0.0)

        # 전역 마우스 바람 계산용 이전 좌표
        self.prev_global_mouse = None

        # 클릭 투과 상태 캐시
        self._ignoring_mouse = True
        self.overlay_window.setIgnoresMouseEvents_(True)

        # 전역 키보드 권한 여부
        self.has_accessibility = check_accessibility_permission()

        return self

    def _init_physics(self):
        self.space = pymunk.Space()
        self.space.gravity = (0.0, GRAVITY)
        self.space.damping = 0.965

        static_body = self.space.static_body
        w_left = self.wall_left
        w_right = self.wall_right
        floor_y = self.dock_bottom
        top_y = self.screen_top + 400.0

        # 양옆 벽 경계선
        side_walls = [
            pymunk.Segment(static_body, (w_left, floor_y), (w_left, top_y), 4.0),
            pymunk.Segment(static_body, (w_right, floor_y), (w_right, top_y), 4.0),
        ]
        for wall in side_walls:
            wall.elasticity = 0.45
            wall.friction = 0.75
            self.space.add(wall)

        # 눈더미 곡선에 맞춘 바닥 충돌 선분 생성
        self._rebuild_snow_floor()

    def _rebuild_snow_floor(self):
        """현재 눈더미 곡선에 맞춰 미니 눈사람이 밟고 설 수 있는 바닥 선분을 갱신합니다."""
        for seg in self.floor_segments:
            self.space.remove(seg)
        self.floor_segments.clear()

        static_body = self.space.static_body
        step = 4  # 40px 간격으로 부드러운 눈 언덕 충돌선 구성
        indices = list(range(0, self.num_bins - 1, step))
        if indices[-1] != self.num_bins - 1:
            indices.append(self.num_bins - 1)

        for i in range(len(indices) - 1):
            b0 = indices[i]
            b1 = indices[i + 1]
            x0 = self.wall_left + b0 * SNOW_BIN_WIDTH
            x1 = min(self.wall_right, self.wall_left + b1 * SNOW_BIN_WIDTH)
            # 눈사람이 눈더미에 살짝(3px) 폭신하게 파묻히도록 높이 보정
            y0 = self.dock_bottom + max(0.0, self.snow_heights[b0] - 3.0)
            y1 = self.dock_bottom + max(0.0, self.snow_heights[b1] - 3.0)
            seg = pymunk.Segment(static_body, (x0, y0), (x1, y1), 3.0)
            seg.elasticity = 0.32
            seg.friction = 0.85
            self.space.add(seg)
            self.floor_segments.append(seg)

        self.snow_dirty = False
        self.last_floor_sync = self.elapsed_time

    def _snow_surface_y(self, x):
        """특정 x 좌표에서의 실제 눈더미 표면 y 좌표를 반환합니다."""
        rel = (x - self.wall_left) / SNOW_BIN_WIDTH
        idx = int(rel)
        if idx < 0:
            return self.dock_bottom + self.snow_heights[0]
        if idx >= self.num_bins - 1:
            return self.dock_bottom + self.snow_heights[-1]
        frac = rel - idx
        h = self.snow_heights[idx] * (1.0 - frac) + self.snow_heights[idx + 1] * frac
        return self.dock_bottom + h

    def _deposit_snow(self, x, amount):
        """눈송이가 바닥에 닿은 자리에 부드러운 종 모양으로 눈을 쌓습니다."""
        center_bin = int((x - self.wall_left) / SNOW_BIN_WIDTH)
        spread = 4  # 좌우 약 40px 범위로 자연스럽게 퍼지며 쌓임
        sigma = 2.0

        for offset in range(-spread, spread + 1):
            b = center_bin + offset
            if 0 <= b < self.num_bins:
                weight = math.exp(-(offset * offset) / (2.0 * sigma * sigma))
                new_h = self.snow_heights[b] + amount * weight
                self.snow_heights[b] = min(MAX_SNOW_HEIGHT, new_h)

        # 주변 칸과 살짝 평탄화하여 뾰족하지 않고 포근한 언덕 유지
        self._relax_snow(max(1, center_bin - spread - 1), min(self.num_bins - 2, center_bin + spread + 1))
        self.snow_dirty = True

    def _relax_snow(self, start_b, end_b):
        """눈더미 경사가 너무 가파르지 않도록 자연스럽게 흘러내리게 합니다."""
        max_slope = 3.2
        for _ in range(2):
            for b in range(start_b, end_b + 1):
                for nb in (b - 1, b + 1):
                    diff = self.snow_heights[b] - self.snow_heights[nb]
                    if diff > max_slope:
                        transfer = (diff - max_slope) * 0.35
                        self.snow_heights[b] -= transfer
                        self.snow_heights[nb] += transfer

    def spawn_snow(self, count=1, x=None, y=None):
        """작은 함박눈(약 78%)과 작은 크리스탈 눈꽃(약 22%)을 섞어 떨어뜨립니다."""
        if self.is_clearing:
            return

        for _ in range(count):
            # 24% 확률로 작은 크리스탈 눈꽃, 나머지는 가장자리가 보드라운 진짜 함박눈
            if random.random() < 0.24:
                kind = random.choice(["snowflake_1", "snowflake_2"])
                radius = random.uniform(6.0, 9.0)
                deposit = random.uniform(2.4, 3.6)
                vy = random.uniform(-58.0, -35.0)
            else:
                kind = "fluffy"
                # 블러 텍스처이므로 시각적 중심 크기가 자연스럽게 보이도록 반경 설정
                radius = random.uniform(4.5, 8.5)
                deposit = random.uniform(2.0, 3.2)
                vy = random.uniform(-70.0, -38.0)

            px = (
                x + random.uniform(-22.0, 22.0)
                if x is not None
                else random.uniform(self.wall_left + 12.0, self.wall_right - 12.0)
            )
            py = (
                y + random.uniform(-8.0, 14.0)
                if y is not None
                else self.screen_top - random.uniform(4.0, 20.0)
            )
            vx = random.uniform(-22.0, 22.0)

            self.particles.append(SnowParticle(px, py, kind, radius, deposit, vx, vy))

        # 공중 입자가 너무 과도하게 쌓이지 않게 보호
        if len(self.particles) > 260:
            self.particles = self.particles[-260:]

    def spawn_snowman(self, x=None, y=None):
        """빨간 목도리 미니 눈사람을 생성합니다 (엔터 키 / 버튼 더블클릭)."""
        if self.is_clearing:
            return

        if len(self.snowmen) >= MAX_SNOWMEN:
            oldest = self.snowmen.pop(0)
            if oldest == self.dragged_snowman:
                self._release_drag()
            self.space.remove(oldest.shape, oldest.body)

        radius = random.uniform(16.0, 20.0)
        mass = 2.0

        if x is None:
            margin = radius + 30.0
            x = random.uniform(self.wall_left + margin, self.wall_right - margin)
        if y is None:
            y = self.screen_top - 12.0

        moment = pymunk.moment_for_circle(mass, 0, radius)
        body = pymunk.Body(mass, moment)
        body.position = (x, y)
        body.velocity = (random.uniform(-45.0, 45.0), random.uniform(-40.0, 0.0))
        body.angular_velocity = random.uniform(-2.0, 2.0)

        shape = pymunk.Circle(body, radius * 0.86)
        shape.elasticity = 0.42
        shape.friction = 0.78
        self.space.add(body, shape)

        self.snowmen.append(SnowmanItem(body, shape, radius))

    def trigger_clear(self):
        """우클릭 시 쌓인 눈더미와 눈사람이 눈보라처럼 흩날리며 깔끔히 비워집니다."""
        has_snow = any(h > 0.5 for h in self.snow_heights)
        if not self.snowmen and not self.particles and not has_snow:
            return
        if self.is_clearing:
            return

        self._release_drag()
        self.is_clearing = True
        self.clear_alpha = 1.0
        self.clear_timer = 0.0

        # 쌓여 있던 눈더미에서 눈송이 가루가 피어오르도록 연출
        for b in range(0, self.num_bins, 3):
            if self.snow_heights[b] > 2.0:
                px = self.wall_left + b * SNOW_BIN_WIDTH
                py = self.dock_bottom + self.snow_heights[b] * 0.6
                p = SnowParticle(
                    px,
                    py,
                    "fluffy",
                    random.uniform(3.0, 5.5),
                    0.0,
                    vx=random.uniform(-220.0, 220.0),
                    vy=random.uniform(160.0, 420.0),
                )
                self.particles.append(p)

        center_x = (self.wall_left + self.wall_right) / 2.0
        for sm in self.snowmen:
            dx = sm.body.position.x - center_x
            sm.body.velocity = (
                dx * 1.1 + random.uniform(-200.0, 200.0),
                random.uniform(280.0, 620.0),
            )
            sm.body.angular_velocity = random.uniform(-9.0, 9.0)

    def _finish_clear(self):
        for sm in self.snowmen:
            self.space.remove(sm.shape, sm.body)
        self.snowmen.clear()
        self.particles.clear()
        self.snow_heights = [0.0] * self.num_bins
        self._rebuild_snow_floor()
        self.is_clearing = False
        self.clear_alpha = 1.0
        self.clear_timer = 0.0

    def _window_point_from_screen(self, screen_point):
        return (
            screen_point.x - self.screen_frame.origin.x,
            screen_point.y - self.screen_frame.origin.y,
        )

    def _is_point_in_trigger(self, x, y, padding=4.0):
        return math.hypot(x - self.trigger_x, y - self.trigger_y) <= (TRIGGER_RADIUS + padding)

    def _find_snowman_at(self, x, y, radius=6.0):
        info = self.space.point_query_nearest((x, y), radius, pymunk.ShapeFilter())
        if info is None or info.shape is None:
            return None
        for sm in self.snowmen:
            if sm.shape == info.shape:
                return sm
        return None

    def _update_particles(self, dt):
        """공중의 함박눈·눈꽃을 살랑살랑 움직이고 바닥 눈더미에 닿으면 쌓이게 합니다."""
        t = self.elapsed_time
        alive = []

        for p in self.particles:
            if p.fade_rate > 0.0:
                p.alpha -= p.fade_rate * dt
                if p.alpha <= 0.02:
                    continue

            # 좌우 살랑거림 + 부드러운 공기 저항
            sway = math.sin(t * p.sway_freq + p.sway_phase) * p.sway_amp
            p.vx = p.vx * 0.95 + sway * dt * 2.0
            if not self.is_clearing:
                p.vy = max(-105.0, p.vy - 82.0 * dt)
            else:
                p.vy -= 160.0 * dt

            p.x += p.vx * dt
            p.y += p.vy * dt
            p.angle += p.v_angle * dt

            # 화면 좌우 경계 안쪽으로 유지
            if p.x < self.wall_left + 4.0:
                p.x = self.wall_left + 4.0
                p.vx = abs(p.vx) * 0.5
            elif p.x > self.wall_right - 4.0:
                p.x = self.wall_right - 4.0
                p.vx = -abs(p.vx) * 0.5

            # 바닥 눈더미 표면에 닿으면 부드럽게 녹아들며 눈더미 높이 증가!
            if not self.is_clearing:
                surface_y = self._snow_surface_y(p.x)
                if p.y <= surface_y + p.radius * 0.3:
                    if p.deposit > 0.0:
                        self._deposit_snow(p.x, p.deposit)
                    continue

            if p.y > self.dock_bottom - 30.0:
                alive.append(p)

        self.particles = alive

    def _apply_mouse_wind(self, mx, my):
        """마우스 커서가 빠르게 지나가면 공중 눈, 쌓인 눈더미, 눈사람이 바람에 흩날립니다."""
        if self.prev_global_mouse is None:
            self.prev_global_mouse = (mx, my)
            return

        dx = mx - self.prev_global_mouse[0]
        dy = my - self.prev_global_mouse[1]
        self.prev_global_mouse = (mx, my)

        if self.drag_joint is not None or self.dragging_trigger or self.is_clearing:
            return

        speed = math.hypot(dx, dy) * FPS
        if speed < WIND_MIN_SPEED:
            return

        vx_wind = max(-750.0, min(750.0, dx * FPS * 0.42))
        vy_wind = max(-180.0, min(520.0, dy * FPS * 0.42))

        # 1) 공중의 눈송이 흩날리기
        for p in self.particles:
            dist = math.hypot(p.x - mx, p.y - my)
            if dist < WIND_RADIUS:
                falloff = 1.0 - (dist / WIND_RADIUS)
                p.vx += vx_wind * falloff * 0.35
                p.vy += (vy_wind * 0.3 + 180.0) * falloff * 0.45
                p.v_angle += random.uniform(-4.0, 4.0) * falloff

        # 2) 미니 눈사람 밀어내기
        for sm in self.snowmen:
            sx, sy = sm.body.position
            dist = math.hypot(sx - mx, sy - my)
            if dist < WIND_RADIUS:
                falloff = 1.0 - (dist / WIND_RADIUS)
                imp_x = vx_wind * falloff * sm.body.mass * 0.35
                imp_y = (vy_wind * 0.35 + 190.0) * falloff * sm.body.mass * 0.35
                sm.body.apply_impulse_at_local_point((imp_x, imp_y), (0.0, 0.0))

        # 3) 바닥에 쌓인 눈더미 위를 스치면 눈가루가 파이며 공중으로 흩날림!
        surface_y = self._snow_surface_y(mx)
        if my <= surface_y + 42.0 and my >= self.dock_bottom - 10.0:
            center_bin = int((mx - self.wall_left) / SNOW_BIN_WIDTH)
            scooped = 0.0
            for offset in range(-3, 4):
                b = center_bin + offset
                if 0 <= b < self.num_bins and self.snow_heights[b] > 1.5:
                    take = min(self.snow_heights[b] * 0.32, 4.2)
                    self.snow_heights[b] -= take
                    scooped += take

            if scooped > 0.8:
                self.snow_dirty = True
                # 눈더미를 스치면 스티로폼이 아니라 보드라운 눈가루 안개처럼 흩날리며 서서히 사라짐
                puff_count = min(7, max(3, int(scooped / 1.8)))
                for _ in range(puff_count):
                    kind = "snowflake_1" if random.random() < 0.16 else "fluffy"
                    rad = random.uniform(5.0, 7.5) if kind != "fluffy" else random.uniform(5.0, 11.0)
                    p = SnowParticle(
                        mx + random.uniform(-22.0, 22.0),
                        max(self.dock_bottom + 4.0, surface_y),
                        kind,
                        rad,
                        deposit=0.8,
                        vx=vx_wind * random.uniform(0.30, 0.70) + random.uniform(-45, 45),
                        vy=random.uniform(75.0, 195.0),
                        fade_rate=random.uniform(0.75, 1.35),
                    )
                    p.alpha = random.uniform(0.45, 0.75)
                    self.particles.append(p)

    def _update_click_through(self, mx, my):
        """마우스가 눈사람이나 버튼 위에 있을 때만 클릭을 받고, 빈 공간과 눈더미는 통과시킵니다."""
        self.trigger_hover = self._is_point_in_trigger(mx, my)

        should_capture = (
            self.dragging_trigger
            or self.drag_joint is not None
            or self.trigger_hover
            or (self._find_snowman_at(mx, my, radius=5.0) is not None)
        )

        ignore = not should_capture
        if ignore != self._ignoring_mouse:
            self._ignoring_mouse = ignore
            self.overlay_window.setIgnoresMouseEvents_(ignore)

    def tick_(self, timer):
        """초당 60회 실행"""
        dt = 1.0 / FPS
        self.elapsed_time += dt

        if not self.has_accessibility and int(time.time() * 2) % 6 == 0:
            self.has_accessibility = check_accessibility_permission()

        mouse_screen = NSEvent.mouseLocation()
        mx, my = self._window_point_from_screen(mouse_screen)

        # 1) 눈송이 낙하 및 눈더미 쌓임 + 마우스 바람
        self._update_particles(dt)
        self._apply_mouse_wind(mx, my)

        # 2) 눈더미가 바뀌었으면 미니 눈사람 바닥 선분 갱신 (초당 최대 8회로 부드럽게)
        if self.snow_dirty and (self.elapsed_time - self.last_floor_sync >= 0.12):
            self._rebuild_snow_floor()

        # 3) 드래그 중인 눈사람 속도 갱신
        if self.drag_joint is not None and self.last_drag_pos is not None:
            self.mouse_body.velocity = (
                self.drag_velocity[0] * 0.6,
                self.drag_velocity[1] * 0.6,
            )

        # 4) 미니 눈사람 물리 연산
        self.space.step(dt)

        # 5) 우클릭 비우기 연출
        if self.is_clearing:
            self.clear_timer += dt
            self.clear_alpha = max(0.0, 1.0 - (self.clear_timer / 0.55))
            # 눈더미도 부드럽게 스르륵 녹아내림
            self.snow_heights = [h * 0.88 for h in self.snow_heights]
            if self.clear_timer >= 0.55:
                self._finish_clear()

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
                self.spawn_snowman(
                    x=self.trigger_x + random.uniform(-24, 24),
                    y=self.trigger_y + 46,
                )
                self.dragging_trigger = False
                return
            self.dragging_trigger = True
            self.trigger_drag_start = (mx, my)
            self.trigger_moved = False
            return

        sm = self._find_snowman_at(mx, my, radius=8.0)
        if sm is not None:
            self.mouse_body.position = (mx, my)
            self.mouse_body.velocity = (0.0, 0.0)
            self.drag_joint = pymunk.PivotJoint(
                self.mouse_body, sm.body, (0, 0), sm.body.world_to_local((mx, my))
            )
            self.drag_joint.max_force = 35000.0
            self.drag_joint.error_bias = (1.0 - 0.15) ** 60
            self.space.add(self.drag_joint)
            self.dragged_snowman = sm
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
                self.spawn_snow(count=5)
            self.dragging_trigger = False
            self.trigger_drag_start = None
            return

        self._release_drag()

    def rightMouseDown_(self, event):
        pt = self.convertPoint_fromView_(event.locationInWindow(), None)
        if self._is_point_in_trigger(pt.x, pt.y) or self._find_snowman_at(pt.x, pt.y) is not None:
            self.trigger_clear()

    def _release_drag(self):
        if self.drag_joint is not None:
            if self.dragged_snowman is not None:
                self.dragged_snowman.body.velocity = (
                    self.drag_velocity[0] * 0.8,
                    self.drag_velocity[1] * 0.8,
                )
            self.space.remove(self.drag_joint)
            self.drag_joint = None
            self.dragged_snowman = None
            self.last_drag_pos = None

    # ------------------------------------------------------------------------
    # 화면 그리기: 실제 눈더미 곡선 -> 미니 눈사람 -> 떨어지는 함박눈·눈꽃 -> 버튼
    # ------------------------------------------------------------------------
    def drawRect_(self, rect):
        NSColor.clearColor().set()
        NSBezierPath.fillRect_(rect)

        alpha = self.clear_alpha if self.is_clearing else 1.0

        # 1) Dock 위 실제 쌓인 눈더미(부드러운 설원 곡선)
        self._draw_snowdrift(alpha)

        # 2) 눈더미 위의 미니 눈사람들
        for sm in self.snowmen:
            self._draw_snowman(sm, alpha)

        # 3) 공중에서 떨어지는 작은 함박눈 & 크리스탈 눈꽃
        for p in self.particles:
            self._draw_particle(p, alpha)

        # 4) 오른쪽 아래 버튼
        self._draw_trigger_button()

    def _draw_snowdrift(self, alpha):
        """바닥(Dock 위)에 각지지 않고 매끄럽고 포근한 설원 언덕을 그립니다."""
        max_h = max(self.snow_heights) if self.snow_heights else 0.0
        if max_h <= 0.4:
            return

        # 그리기용 부드러운 스무딩 (뾰족한 모서리 제거)
        smooth_h = list(self.snow_heights)
        for _ in range(3):
            nxt = list(smooth_h)
            for b in range(1, self.num_bins - 1):
                nxt[b] = smooth_h[b - 1] * 0.25 + smooth_h[b] * 0.50 + smooth_h[b + 1] * 0.25
            smooth_h = nxt

        base_y = self.dock_bottom
        pts = [
            (min(self.wall_right, self.wall_left + b * SNOW_BIN_WIDTH), base_y + smooth_h[b])
            for b in range(self.num_bins)
        ]

        # 매끄러운 베지어 곡선 경로 생성
        fill_path = NSBezierPath.bezierPath()
        fill_path.moveToPoint_(NSMakePoint(self.wall_left, base_y))
        fill_path.lineToPoint_(NSMakePoint(pts[0][0], pts[0][1]))
        for i in range(1, len(pts) - 1):
            mid_x = (pts[i][0] + pts[i + 1][0]) * 0.5
            mid_y = (pts[i][1] + pts[i + 1][1]) * 0.5
            fill_path.curveToPoint_controlPoint1_controlPoint2_(
                NSMakePoint(mid_x, mid_y),
                NSMakePoint(pts[i][0], pts[i][1]),
                NSMakePoint(pts[i][0], pts[i][1]),
            )
        fill_path.lineToPoint_(NSMakePoint(pts[-1][0], pts[-1][1]))
        fill_path.lineToPoint_(NSMakePoint(self.wall_right, base_y))
        fill_path.closePath()

        # 위는 포근한 순백, 아래는 은은한 겨울 하늘빛 그라데이션 채우기
        top_color = NSColor.colorWithCalibratedRed_green_blue_alpha_(
            0.98, 0.99, 1.0, 0.92 * alpha
        )
        bottom_color = NSColor.colorWithCalibratedRed_green_blue_alpha_(
            0.84, 0.90, 0.97, 0.90 * alpha
        )
        grad = NSGradient.alloc().initWithStartingColor_endingColor_(bottom_color, top_color)
        grad.drawInBezierPath_angle_(fill_path, 90.0)

        # 아주 은은한 상단 빛 테두리 (직선 대신 부드러운 곡선으로)
        ridge_path = NSBezierPath.bezierPath()
        ridge_path.moveToPoint_(NSMakePoint(pts[0][0], pts[0][1]))
        for i in range(1, len(pts) - 1):
            mid_x = (pts[i][0] + pts[i + 1][0]) * 0.5
            mid_y = (pts[i][1] + pts[i + 1][1]) * 0.5
            ridge_path.curveToPoint_controlPoint1_controlPoint2_(
                NSMakePoint(mid_x, mid_y),
                NSMakePoint(pts[i][0], pts[i][1]),
                NSMakePoint(pts[i][0], pts[i][1]),
            )
        ridge_path.lineToPoint_(NSMakePoint(pts[-1][0], pts[-1][1]))

        NSColor.colorWithCalibratedRed_green_blue_alpha_(
            0.74, 0.85, 0.98, 0.35 * alpha
        ).setStroke()
        ridge_path.setLineWidth_(1.5)
        ridge_path.stroke()

    def _draw_snowman(self, sm: SnowmanItem, alpha: float):
        x, y = sm.body.position
        r = sm.radius
        angle = sm.body.angle

        ctx = NSGraphicsContext.currentContext()
        ctx.saveGraphicsState()

        transform = NSAffineTransform.transform()
        transform.translateXBy_yBy_(x, y)
        transform.rotateByRadians_(angle)
        transform.concat()

        img = self.assets.get("snowman_special")
        if img is not None:
            img.drawInRect_fromRect_operation_fraction_(
                NSMakeRect(-r, -r, r * 2, r * 2), NSZeroRect, 2, alpha
            )

        ctx.restoreGraphicsState()

    def _draw_particle(self, p: SnowParticle, global_alpha: float):
        a = p.alpha * global_alpha
        r = p.radius

        if p.kind == "fluffy":
            # 가장자리가 부드럽게 퍼지는 진짜 눈송이 블러 텍스처
            soft_img = self.assets.get("soft_snow")
            if soft_img is not None:
                soft_img.drawInRect_fromRect_operation_fraction_(
                    NSMakeRect(p.x - r, p.y - r, r * 2, r * 2),
                    NSZeroRect,
                    2,
                    a,
                )
            return

        # 작은 크리스탈 눈꽃 (살짝 회전하며 반짝임)
        img = self.assets.get(p.kind)
        if img is None:
            return

        ctx = NSGraphicsContext.currentContext()
        ctx.saveGraphicsState()

        transform = NSAffineTransform.transform()
        transform.translateXBy_yBy_(p.x, p.y)
        transform.rotateByRadians_(p.angle)
        transform.concat()

        img.drawInRect_fromRect_operation_fraction_(
            NSMakeRect(-r, -r, r * 2, r * 2), NSZeroRect, 2, a * 0.92
        )

        ctx.restoreGraphicsState()

    def _draw_trigger_button(self):
        bx, by = self.trigger_x, self.trigger_y
        r = TRIGGER_RADIUS + (2.0 if self.trigger_hover else 0.0)

        bg_alpha = 0.90 if self.trigger_hover else 0.72
        NSColor.colorWithCalibratedRed_green_blue_alpha_(0.13, 0.17, 0.25, bg_alpha).setFill()
        btn_path = NSBezierPath.bezierPathWithOvalInRect_(
            NSMakeRect(bx - r, by - r, r * 2, r * 2)
        )
        btn_path.fill()

        NSColor.colorWithCalibratedRed_green_blue_alpha_(0.78, 0.90, 1.0, 0.45).setStroke()
        btn_path.setLineWidth_(1.5)
        btn_path.stroke()

        btn_img = self.assets.get("snowman_special")
        if btn_img is not None:
            ir = r * 0.76
            btn_img.drawInRect_fromRect_operation_fraction_(
                NSMakeRect(bx - ir, by - ir, ir * 2, ir * 2),
                NSZeroRect,
                2,
                1.0,
            )

        if self.trigger_hover:
            if self.has_accessibility:
                peak = int(max(self.snow_heights)) if self.snow_heights else 0
                tip = f"적설 {peak}px · 눈사람 {len(self.snowmen)} · 더블클릭:눈사람 · 우클릭:비우기"
            else:
                tip = "타자 감지 권한 필요 (설정>손쉬운 사용) · 클릭:눈 뿌리기"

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

            NSColor.colorWithCalibratedRed_green_blue_alpha_(0.10, 0.13, 0.20, 0.88).setFill()
            tip_rect = NSMakeRect(box_x, box_y, box_w, box_h)
            NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(tip_rect, 8.0, 8.0).fill()

            ns_tip.drawAtPoint_withAttributes_(
                NSMakePoint(box_x + pad_x, box_y + pad_y),
                tip_attrs,
            )


class OverlayApp:
    """macOS 투명 오버레이 앱 전체 실행 관리"""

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

        self.view = OverlayView.alloc().initWithFrame_window_(frame, self.window)
        self.window.setContentView_(self.view)
        self.window.orderFrontRegardless()

        self._register_keyboard_monitors()

        self.timer = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            1.0 / FPS, self.view, "tick:", None, True
        )

        signal.signal(signal.SIGINT, lambda *_: NSApp.terminate_(None))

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

        # Enter(Return=36, NumPad Enter=76) -> 미니 눈사람!
        if key_code in (36, 76):
            self.view.spawn_snowman()
        else:
            # 일반 타자 -> 여린 함박눈 + 작은 크리스탈 눈꽃 1~2개
            self.view.spawn_snow(count=random.choice([1, 1, 2]))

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
        print("❄️ 타자 연동 겨울 눈더미 & 미니 눈사람 오버레이 실행 중!")
        print("=" * 64)
        if not self.view.has_accessibility:
            print("⚠️  [권한 안내] macOS [시스템 설정 > 개인정보 보호 및 보안 > 손쉬운 사용]에서")
            print("   터미널 권한을 허용해 주세요.")
        else:
            print("✅ 전역 키보드 감지 권한 확인 완료! 아무 곳에서나 타자를 쳐 보세요.")
        print("")
        print("• 일반 타자: 작은 함박눈 + 작은 크리스탈 눈꽃이 떨어져 실제 눈더미로 쌓임")
        print("• 엔터(Enter) 키: 빨간 목도리 미니 눈사람이 눈더미 위로 톡!")
        print("• 마우스로 눈더미를 휙 스치기: 눈가루가 파이며 공중으로 흩날림")
        print("• 버튼 좌클릭: 눈 뿌리기 / 더블클릭: 눈사람 추가 / 우클릭: 눈더미 비우기")
        print("• 종료: Ctrl + Option + Q 또는 터미널에서 Ctrl + C")
        print("=" * 64)

        # 시작 직후 살포시 눈 몇 송이 + 눈사람 1개 먼저 내려오기
        self.view.spawn_snow(count=8)
        self.view.spawn_snowman()

        self.app.run()


if __name__ == "__main__":
    overlay = OverlayApp()
    overlay.run()
