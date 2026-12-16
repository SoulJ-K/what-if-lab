#!/usr/bin/env python3
"""
macOS 2D 물리 엔진 기반 투명 데스크톱 오버레이 미니 앱
테마: 🌧️ 빗방울 -> 🌊 맑고 투명한 청록색 바다 -> 🐢 바다거북 & 🐬 돌고래

[디자인 원칙]
- 작업 화면 가독성 최우선: 수면 85~90% 투명, 깊은 곳 70~80% 투명 (라이트·다크 모드 모두 선명)
- 파도 최고점 포함 최대 수위 125px 엄수, Dock 위 형성, 뒤쪽 화면 왜곡 없음
- 물결 각도 기반 자연스러운 윤슬, 은은한 수중 카우스틱, 투명 빗방울·잔물결
- 60FPS 유지, 별도 화면 캡처 권한 불필요

[조작 방법]
- 일반 타자: 투명한 빗방울 1개가 떨어져 잔물결·물보라와 함께 수위가 서서히 상승
- Enter 키: 사실적인 바다거북 또는 돌고래가 등장해 물속을 헤엄침
- 마우스 커서 휙: 수면을 스치면 자연스러운 물결 발생
- 드래그: 거북이·돌고래를 잡아서 던질 수 있음
- 10분간 입력 없음: 썰물처럼 부드럽게 물이 빠짐
- 화면 오른쪽 아래 거북이 버튼: 좌클릭(빗방울) / 더블클릭(생물 추가) / 우클릭(메뉴: 썰물·권한·종료)
- 종료: 거북이 버튼 우클릭 > 종료, Ctrl + Option + Q, 또는 터미널 Ctrl + C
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
    NSBitmapImageRep,
    NSCalibratedRGBColorSpace,
    NSColor,
    NSCompositeCopy,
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
    "sea_dolphin": os.path.join(ASSETS_DIR, "sea_dolphin.png"),
}

FPS = 60.0
GRAVITY = -620.0            # 물 밖(공중)에서의 중력
TRIGGER_RADIUS = 19.0       # 화면 구석 버튼 반지름
MAX_CREATURES = 35          # 바다생물 최대 마리 수

# 바다 수위 및 파도 물리 설정 (파도 최고점 포함 최대 125px 엄수)
WAVE_BIN_WIDTH = 16.0       # 파도 시뮬레이션 간격 (px)
MAX_WATER_HEIGHT = 125.0    # 파도 최고점 절대 상한 (px)
MAX_MEAN_LEVEL = 112.0      # 평균 수위 상한 (파도 진폭 여유 확보)
RAIN_RISE_PER_DROP = 0.04   # 빗방울 1개당 올라가는 수위 (1,000타 ≈ 40px)
IDLE_DRAIN_SECONDS = 600.0  # 10분 무입력 시 자동 썰물 시작

# 마우스 파도 효과 설정
WIND_MIN_SPEED = 140.0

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


def build_swim_frames(img, kind, num_frames=12, size=128):
    """정지 PNG 1장에서 꼬리·지느러미가 실제로 움직이는 부드러운 애니메이션 프레임을 생성합니다."""
    if img is None:
        return []

    src_rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
        None, size, size, 8, 4, True, False, NSCalibratedRGBColorSpace, 0, 0
    )
    ctx = NSGraphicsContext.graphicsContextWithBitmapImageRep_(src_rep)
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.setCurrentContext_(ctx)
    img.drawInRect_fromRect_operation_fraction_(
        NSMakeRect(0, 0, size, size), NSZeroRect, NSCompositeCopy, 1.0
    )
    NSGraphicsContext.restoreGraphicsState()

    src_bpr = src_rep.bytesPerRow()
    src_bytes = bytes(src_rep.bitmapData()[: src_bpr * size])
    inv_s = 1.0 / (size - 1)
    frames = []

    for f in range(num_frames):
        phase = (math.tau * f) / num_frames
        sin_p = math.sin(phase)
        cos_p = math.cos(phase)

        out_rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
            None, size, size, 8, 4, True, False, NSCalibratedRGBColorSpace, 0, 0
        )
        out_buf = out_rep.bitmapData()
        out_bpr = out_rep.bytesPerRow()

        for y in range(size):
            v = y * inv_s  # 0.0(위) ~ 1.0(아래)
            row_off = y * out_bpr
            for x in range(size):
                u = x * inv_s  # 0.0(꼬리·왼쪽) ~ 1.0(머리·오른쪽)
                dx = 0.0
                dy = 0.0

                if kind == "sea_dolphin":
                    # 머리·앞몸통(u >= 0.56)은 고정, 뒤쪽 몸통~꼬리지느러미가 위아래로 부드럽게 웨이브
                    if u < 0.58:
                        w = ((0.58 - u) / 0.58) ** 1.75
                        dy = w * 11.5 * math.sin(phase - u * 4.5)
                        dx = w * 2.0 * cos_p
                else:
                    # 바다거북: 등껍질·머리는 고정, 아래쪽 앞지느러미가 8자 젓기 + 뒷지느러미 살랑임
                    if v > 0.48 and u > 0.30:
                        wf = min(1.0, (v - 0.48) / 0.34) * min(1.0, (u - 0.30) / 0.25)
                        wf = wf * wf
                        dy = wf * 8.5 * sin_p
                        dx = wf * 4.2 * cos_p
                    elif u < 0.34 and v > 0.36:
                        wr = ((0.34 - u) / 0.34) ** 1.5
                        dy = wr * 5.0 * math.sin(phase - 1.6)

                sx = x - dx
                sy = y - dy
                ix = int(sx)
                iy = int(sy)
                oi = row_off + x * 4

                if 0 <= ix < size - 1 and 0 <= iy < size - 1:
                    fx = sx - ix
                    fy = sy - iy
                    w00 = (1.0 - fx) * (1.0 - fy)
                    w10 = fx * (1.0 - fy)
                    w01 = (1.0 - fx) * fy
                    w11 = fx * fy

                    p00 = iy * src_bpr + ix * 4
                    p10 = p00 + 4
                    p01 = p00 + src_bpr
                    p11 = p01 + 4

                    out_buf[oi] = int(
                        src_bytes[p00] * w00 + src_bytes[p10] * w10 + src_bytes[p01] * w01 + src_bytes[p11] * w11
                    )
                    out_buf[oi + 1] = int(
                        src_bytes[p00 + 1] * w00 + src_bytes[p10 + 1] * w10 + src_bytes[p01 + 1] * w01 + src_bytes[p11 + 1] * w11
                    )
                    out_buf[oi + 2] = int(
                        src_bytes[p00 + 2] * w00 + src_bytes[p10 + 2] * w10 + src_bytes[p01 + 2] * w01 + src_bytes[p11 + 2] * w11
                    )
                    out_buf[oi + 3] = int(
                        src_bytes[p00 + 3] * w00 + src_bytes[p10 + 3] * w10 + src_bytes[p01 + 3] * w01 + src_bytes[p11 + 3] * w11
                    )
                else:
                    out_buf[oi] = 0
                    out_buf[oi + 1] = 0
                    out_buf[oi + 2] = 0
                    out_buf[oi + 3] = 0

        frame_img = NSImage.alloc().initWithSize_(NSMakeSize(size, size))
        frame_img.addRepresentation_(out_rep)
        frames.append(frame_img)

    return frames


def load_assets() -> dict:
    """assets 폴더에서 바다거북·돌고래 PNG를 불러오고 꼬리·지느러미 애니메이션 프레임을 미리 생성합니다."""
    loaded = {}
    for key, path in IMAGE_PATHS.items():
        if os.path.exists(path):
            img = NSImage.alloc().initWithContentsOfFile_(path)
            if img is not None:
                loaded[key] = img
                loaded[f"{key}_frames"] = build_swim_frames(img, key, num_frames=12, size=128)
    return loaded


class Raindrop:
    """실제 물방울처럼 투명한 내부와 작은 반사광을 가진 빗방울"""

    __slots__ = ("x", "y", "vx", "vy", "scale")

    def __init__(self, x, y):
        self.x = x
        self.y = y
        self.vx = random.uniform(-14.0, 14.0)
        self.vy = random.uniform(-430.0, -330.0)
        self.scale = random.uniform(0.75, 1.08)


class SplashDrop:
    """착수 순간 튀어 오르는 작고 투명한 물보라"""

    __slots__ = ("x", "y", "vx", "vy", "radius", "alpha")

    def __init__(self, x, y, vx, vy, radius=1.9):
        self.x = x
        self.y = y
        self.vx = vx
        self.vy = vy
        self.radius = radius
        self.alpha = random.uniform(0.32, 0.55)


class SurfaceRipple:
    """빗방울 착수 시 수면에 은은하게 퍼지는 타원형 잔물결"""

    __slots__ = ("x", "age", "duration", "max_rx", "alpha")

    def __init__(self, x, max_rx=26.0):
        self.x = x
        self.age = 0.0
        self.duration = random.uniform(0.38, 0.54)
        self.max_rx = max_rx
        self.alpha = 0.30


class Bubble:
    """바닷속에서 조용히 올라오는 작고 투명한 기포"""

    __slots__ = ("x", "y", "vy", "radius", "wobble_phase", "alpha")

    def __init__(self, x, y):
        self.x = x
        self.y = y
        self.vy = random.uniform(18.0, 38.0)
        self.radius = random.uniform(1.5, 3.0)
        self.wobble_phase = random.uniform(0.0, math.tau)
        self.alpha = random.uniform(0.22, 0.42)


class SeaCreature:
    """꼬리·지느러미 움직임과 자연스러운 곡선 유영을 하는 사실적인 바다거북·돌고래"""

    def __init__(self, body, shape, radius, kind):
        self.body = body
        self.shape = shape
        self.radius = radius
        self.kind = kind  # "sea_turtle" 또는 "sea_dolphin"
        init_dir = random.choice([1.0, -1.0])
        self.swim_dir = init_dir            # +1.0 오른쪽, -1.0 왼쪽 (화면 밖에서 자연스럽게 전환)
        self.facing_right = init_dir > 0
        self.visual_tilt = 0.0              # 진행 벡터에 맞춘 부드러운 헤엄 기울기 (라디안)
        self.anim_phase = random.uniform(0.0, math.tau)
        self.swim_speed = (
            random.uniform(18.0, 30.0)      # 거북이: 느긋하고 평화로운 유영
            if kind == "sea_turtle"
            else random.uniform(36.0, 54.0) # 돌고래: 경쾌하고 유려한 유영
        )
        self.stroke_freq = (
            random.uniform(1.6, 2.2)        # 거북이 앞지느러미 젓기 속도
            if kind == "sea_turtle"
            else random.uniform(4.2, 5.4)   # 돌고래 꼬리 차기 속도
        )
        self.phase = random.uniform(0.0, math.tau)
        self.depth_ratio = random.uniform(0.26, 0.72)
        self.in_water = False
        self.submersion = 0.0               # 0.0(공중) ~ 1.0(완전 잠김)
        self.next_breach_time = time.time() + random.uniform(10.0, 22.0)
        self.next_bubble_time = time.time() + random.uniform(1.6, 4.8)


class OceanOverlayView(NSView):
    """투명 화면 위에 사실적인 청록색 바다, 윤슬, 카우스틱, 빗방울, 거북이·돌고래를 그리는 뷰"""

    def initWithFrame_window_(self, frame, window):
        self = objc.super(OceanOverlayView, self).initWithFrame_(frame)
        if self is None:
            return None

        self.overlay_window = window
        self.screen_frame = frame
        self.assets = load_assets()

        self.raindrops = []
        self.splashes = []
        self.ripples = []
        self.bubbles = []
        self.creatures = []

        self.elapsed_time = 0.0
        self.is_draining = False
        self.drain_speed = 180.0
        self.is_idle_drain = False
        self.last_activity_time = time.time()

        # 하단 Dock 및 메뉴바를 제외한 실제 작업 영역 계산 (Dock을 절대 덮지 않음)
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
        self.water_level = 0.0
        self.target_water_level = 0.0
        self.wave_y = [0.0] * self.num_cols
        self.wave_vy = [0.0] * self.num_cols

        # 트리거 버튼 초기 위치 (오른쪽 아래 Dock 위)
        self.trigger_x = self.wall_right - 44.0
        self.trigger_y = self.dock_bottom + 44.0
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

        # 마우스 파도 계산용 이전 좌표 및 수면 진입 상태
        self.prev_global_mouse = None
        self.mouse_in_water = False
        self.last_ripple_time = 0.0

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

        # 좌우 벽을 화면 밖 여유 위치(±70px)에 두어, 생물이 화면 밖으로 자연스럽게 나갔다 방향을 바꿔 돌아오게 함
        walls = [
            pymunk.Segment(static_body, (w_left - 80.0, floor_y), (w_right + 80.0, floor_y), 4.0),
            pymunk.Segment(static_body, (w_left - 75.0, floor_y), (w_left - 75.0, top_y), 4.0),
            pymunk.Segment(static_body, (w_right + 75.0, floor_y), (w_right + 75.0, top_y), 4.0),
        ]
        for wall in walls:
            wall.elasticity = 0.50
            wall.friction = 0.35
            self.space.add(wall)

    def _col_index(self, x):
        idx = int((x - self.wall_left) / WAVE_BIN_WIDTH)
        return max(0, min(self.num_cols - 1, idx))

    def _clamp_ocean_y(self, raw_y):
        """파도 최고점 포함 최대 수위(dock_bottom + 125px)와 바닥(dock_bottom)을 엄수합니다."""
        return max(self.dock_bottom, min(self.dock_bottom + MAX_WATER_HEIGHT, raw_y))

    def _surface_y_at_col(self, idx):
        """특정 열 인덱스의 자연스럽고 불규칙한 실시간 파도 수면 y 좌표를 반환합니다."""
        if self.water_level <= 0.5:
            return self.dock_bottom
        t = self.elapsed_time
        # 다중 주파수 합성으로 인공적이지 않고 부드러운 불규칙 물결 표현
        ambient = (
            3.2 * math.sin(idx * 0.21 + t * 1.45)
            + 1.6 * math.cos(idx * 0.43 - t * 1.05)
            + 0.8 * math.sin(idx * 0.77 + t * 2.15)
        )
        # 수위가 아주 낮을 때는 물결 진폭도 비례해서 부드럽게 축소
        amp_scale = min(1.0, self.water_level / 18.0)
        raw_y = self.dock_bottom + self.water_level + (self.wave_y[idx] + ambient) * amp_scale
        return self._clamp_ocean_y(raw_y)

    def _surface_y_at(self, x):
        return self._surface_y_at_col(self._col_index(x))

    def _back_wave_y_at_col(self, idx):
        """뒷쪽 깊이감 레이어의 위상차 물결 y 좌표 (최고점 125px 이하 엄수)."""
        if self.water_level <= 0.5:
            return self.dock_bottom
        t = self.elapsed_time
        amp_scale = min(1.0, self.water_level / 18.0)
        swell = (
            3.6 * math.sin(idx * 0.18 - t * 1.15 + 1.4)
            + 1.4 * math.cos(idx * 0.39 + t * 0.85)
        )
        raw_y = (
            self.dock_bottom
            + self.water_level
            + (2.5 + self.wave_y[idx] * 0.45 + swell) * amp_scale
        )
        return self._clamp_ocean_y(raw_y)

    def _splash_wave(self, x, velocity_impulse, splash_count=2, ripple_size=22.0):
        """수면에 충격을 주어 잔물결과 절제된 물보라를 만듭니다."""
        idx = self._col_index(x)
        self.wave_vy[idx] += velocity_impulse
        if idx > 0:
            self.wave_vy[idx - 1] += velocity_impulse * 0.48
        if idx < self.num_cols - 1:
            self.wave_vy[idx + 1] += velocity_impulse * 0.48

        if self.water_level > 2.0:
            self.ripples.append(SurfaceRipple(x, max_rx=ripple_size))
            if len(self.ripples) > 24:
                self.ripples = self.ripples[-24:]

        sy = self._surface_y_at(x)
        for _ in range(splash_count):
            self.splashes.append(
                SplashDrop(
                    x + random.uniform(-4.5, 4.5),
                    sy + 1.5,
                    vx=random.uniform(-68.0, 68.0),
                    vy=random.uniform(55.0, 130.0),
                    radius=random.uniform(1.3, 2.2),
                )
            )
        if len(self.splashes) > 60:
            self.splashes = self.splashes[-60:]

    def spawn_rain(self, count=1, x=None, y=None):
        """투명한 빗방울을 화면 상단에서 떨어뜨립니다."""
        if self.is_draining:
            return

        for _ in range(count):
            rx = (
                x + random.uniform(-30.0, 30.0)
                if x is not None
                else random.uniform(self.wall_left + 16.0, self.wall_right - 16.0)
            )
            ry = (
                y + random.uniform(-10.0, 16.0)
                if y is not None
                else self.screen_top - random.uniform(4.0, 22.0)
            )
            self.raindrops.append(Raindrop(rx, ry))

        if len(self.raindrops) > 150:
            self.raindrops = self.raindrops[-150:]

    def spawn_creature(self, x=None, y=None):
        """사실적인 바다거북 또는 돌고래를 등장시킵니다."""
        if self.is_draining:
            return

        if len(self.creatures) >= MAX_CREATURES:
            oldest = self.creatures.pop(0)
            if oldest == self.dragged_creature:
                self._release_drag()
            self.space.remove(oldest.shape, oldest.body)

        kind = random.choice(["sea_turtle", "sea_dolphin"])
        # 작업 화면을 가리지 않는 자연스러운 미니어처 크기
        radius = (
            random.uniform(18.0, 22.0)
            if kind == "sea_turtle"
            else random.uniform(21.0, 26.0)
        )
        mass = 1.5 if kind == "sea_turtle" else 1.8

        if x is None:
            margin = radius + 42.0
            x = random.uniform(self.wall_left + margin, self.wall_right - margin)
        if y is None:
            y = min(
                self.screen_top - 40.0,
                self.dock_bottom + self.target_water_level + random.uniform(110.0, 190.0),
            )

        # 생물이 공처럼 뒤집어지지 않도록 회전 관성을 무한대(inf)로 고정
        body = pymunk.Body(mass, float("inf"))
        body.position = (x, y)
        body.velocity = (random.uniform(-35.0, 35.0), random.uniform(-55.0, -10.0))

        shape = pymunk.Circle(body, radius * 0.62)
        shape.elasticity = 0.45
        shape.friction = 0.25
        # 생물끼리 정면 충돌해 막히지 않고 앞뒤로 자연스럽게 스쳐 지나가도록 같은 그룹 지정
        shape.filter = pymunk.ShapeFilter(group=1)
        self.space.add(body, shape)

        self.creatures.append(SeaCreature(body, shape, radius, kind))

    def mark_activity(self):
        """타자 입력 등 활동이 감지되면 썰물 타이머를 초기화합니다."""
        self.last_activity_time = time.time()
        if self.is_draining and self.is_idle_drain:
            self.is_draining = False
            self.is_idle_drain = False
            self.target_water_level = self.water_level

    def trigger_drain_clear(self, idle=False):
        """우클릭(빠른 썰물) 또는 무입력 10분 경과(느린 썰물) 시 바닷물이 빠집니다."""
        if self.water_level <= 0.5 and not self.creatures and not self.raindrops:
            return
        if self.is_draining:
            return

        self._release_drag()
        self.is_draining = True
        self.is_idle_drain = idle
        self.drain_speed = 26.0 if idle else 170.0
        self.target_water_level = 0.0
        self.raindrops.clear()

    def _finish_drain(self):
        for c in self.creatures:
            self.space.remove(c.shape, c.body)
        self.creatures.clear()
        self.bubbles.clear()
        self.splashes.clear()
        self.ripples.clear()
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
        """1D 스프링-질량 파도 물리 연산으로 부드럽고 자연스러운 물결을 만듭니다."""
        if self.is_draining:
            self.water_level = max(0.0, self.water_level - self.drain_speed * dt)
            if self.water_level <= 0.5:
                self._finish_drain()
                return
        else:
            self.water_level += (self.target_water_level - self.water_level) * min(1.0, dt * 4.5)

        if self.water_level <= 0.5:
            return

        tension = 105.0
        damping = 4.6
        spread = 0.22

        for i in range(self.num_cols):
            acc = -tension * self.wave_y[i] - damping * self.wave_vy[i]
            self.wave_vy[i] += acc * dt
            self.wave_y[i] += self.wave_vy[i] * dt

        for _ in range(2):
            left_deltas = [0.0] * self.num_cols
            right_deltas = [0.0] * self.num_cols
            for i in range(self.num_cols):
                if i > 0:
                    left_deltas[i] = spread * (self.wave_y[i] - self.wave_y[i - 1])
                    self.wave_vy[i - 1] += left_deltas[i] * 11.0
                if i < self.num_cols - 1:
                    right_deltas[i] = spread * (self.wave_y[i] - self.wave_y[i + 1])
                    self.wave_vy[i + 1] += right_deltas[i] * 11.0
            for i in range(self.num_cols):
                if i > 0:
                    self.wave_y[i - 1] += left_deltas[i]
                if i < self.num_cols - 1:
                    self.wave_y[i + 1] += right_deltas[i]

        # 파도 진폭을 절제해 125px 상한과 작업 가독성을 함께 보호
        for i in range(self.num_cols):
            self.wave_y[i] = max(-14.0, min(14.0, self.wave_y[i]))

    def _update_rain_and_effects(self, dt):
        """빗방울 낙하, 착수(수위 상승+잔물결+물보라), 기포 업데이트"""
        alive_rain = []
        for r in self.raindrops:
            r.x += r.vx * dt
            r.vy -= 520.0 * dt
            r.y += r.vy * dt

            sy = self._surface_y_at(r.x)
            if r.y <= sy + 2.0:
                if not self.is_draining:
                    self.target_water_level = min(
                        MAX_MEAN_LEVEL,
                        self.target_water_level + RAIN_RISE_PER_DROP,
                    )
                    self._splash_wave(r.x, -56.0, splash_count=2, ripple_size=20.0)
                continue

            if r.y > self.dock_bottom - 20.0:
                alive_rain.append(r)
        self.raindrops = alive_rain

        alive_splashes = []
        for s in self.splashes:
            s.x += s.vx * dt
            s.vy -= 460.0 * dt
            s.y += s.vy * dt
            s.alpha -= 1.6 * dt
            if s.alpha > 0.04 and s.y > self.dock_bottom:
                alive_splashes.append(s)
        self.splashes = alive_splashes

        alive_ripples = []
        for rp in self.ripples:
            rp.age += dt
            if rp.age < rp.duration:
                alive_ripples.append(rp)
        self.ripples = alive_ripples

        alive_bubbles = []
        for b in self.bubbles:
            b.y += b.vy * dt
            b.x += math.sin(self.elapsed_time * 4.2 + b.wobble_phase) * 11.0 * dt
            if b.y < self._surface_y_at(b.x) - 3.0:
                alive_bubbles.append(b)
        self.bubbles = alive_bubbles

    def _update_creatures(self, dt):
        """꼬리·지느러미 애니메이션, 추진-활강, 돌고래 수면 점프, 화면 끝 자연 전환을 처리합니다."""
        now = time.time()
        t = self.elapsed_time

        for c in self.creatures:
            body = c.body
            cx, cy = body.position
            sy = self._surface_y_at(cx)

            # 잠긴 정도(0.0 ~ 1.0)
            if self.water_level > 2.0:
                raw_sub = (sy - (cy - c.radius * 0.55)) / (c.radius * 1.1)
                c.submersion = max(0.0, min(1.0, raw_sub))
            else:
                c.submersion = 0.0

            # 애니메이션 위상 진행 (속도가 빠를수록 꼬리·지느러미가 조금 더 활발하게 움직임)
            speed_mag = math.hypot(body.velocity.x, body.velocity.y)
            anim_boost = 0.75 + min(0.85, speed_mag / 95.0)
            c.anim_phase = (c.anim_phase + dt * c.stroke_freq * anim_boost) % math.tau

            if c == self.dragged_creature:
                continue

            is_submerged = c.submersion > 0.18
            near_floor = cy <= self.dock_bottom + c.radius * 1.35

            # 공중에서 수면으로 퐁당! 입수 시 잔물결과 물보라
            if is_submerged and not c.in_water and body.velocity.y < -70.0:
                self._splash_wave(cx, -120.0, splash_count=3, ripple_size=30.0)
            # 돌고래가 수면 위로 살짝 뛰어오를 때도 작은 물보라
            if not is_submerged and c.in_water and body.velocity.y > 75.0:
                self._splash_wave(cx, 75.0, splash_count=2, ripple_size=24.0)
            c.in_water = is_submerged

            # 1) 종이 뒤집기 제거: 화면 양끝 밖으로 완전히 빠져나간 뒤 방향을 바꿔 여유롭게 재진입
            off_margin = c.radius * 2.1
            if cx < self.wall_left - off_margin and c.swim_dir < 0:
                c.swim_dir = 1.0
                c.facing_right = True
                c.depth_ratio = random.uniform(0.26, 0.72)
                body.velocity = (abs(body.velocity.x) * 0.5, 0.0)
            elif cx > self.wall_right + off_margin and c.swim_dir > 0:
                c.swim_dir = -1.0
                c.facing_right = False
                c.depth_ratio = random.uniform(0.26, 0.72)
                body.velocity = (-abs(body.velocity.x) * 0.5, 0.0)

            # 2) 생물별 리듬감 있는 추진력
            if c.kind == "sea_turtle":
                # 거북이: 앞지느러미를 한 번 젓고(1.45) 느긋하게 활강(0.32)
                stroke_power = 0.32 + 1.13 * (0.5 + 0.5 * math.sin(c.anim_phase)) ** 2
                arc_amp = 7.0
            else:
                # 돌고래: 꼬리 차기와 연동된 탄력 있는 추진 + 완만한 곡선 유영
                stroke_power = 0.60 + 0.75 * (0.5 + 0.5 * math.sin(c.anim_phase))
                arc_amp = 15.0

            if is_submerged:
                base_target = self.dock_bottom + max(
                    c.radius * 0.65,
                    min(self.water_level - c.radius * 0.70, self.water_level * c.depth_ratio),
                )
                usable_amp = min(arc_amp, max(2.5, self.water_level * 0.22))
                swim_arc = math.sin(t * 1.15 + c.phase) * usable_amp
                target_y = base_target + swim_arc

                buoyancy_force = (-GRAVITY + (target_y - cy) * 9.5) * body.mass
                body.apply_force_at_local_point((0.0, buoyancy_force), (0.0, 0.0))

                body.velocity = (body.velocity.x * 0.965, body.velocity.y * 0.935)

                # 돌고래 가끔씩 우아한 낮은 수면 점프 (수위 34px 이상, 화면 중앙 부근일 때만)
                if (
                    c.kind == "sea_dolphin"
                    and now >= c.next_breach_time
                    and self.water_level >= 34.0
                    and (self.wall_left + 140.0 < cx < self.wall_right - 140.0)
                ):
                    c.next_breach_time = now + random.uniform(12.0, 24.0)
                    body.apply_impulse_at_local_point(
                        (c.swim_dir * 65.0 * body.mass, 215.0 * body.mass), (0.0, 0.0)
                    )

                if now >= c.next_bubble_time:
                    c.next_bubble_time = now + random.uniform(2.6, 6.2)
                    self.bubbles.append(Bubble(cx + random.uniform(-6, 6), cy + c.radius * 0.3))

            if is_submerged or near_floor:
                speed_scale = 2.0 if is_submerged else 1.35
                if not is_submerged:
                    body.velocity = (body.velocity.x * 0.95, body.velocity.y)
                horiz_force = c.swim_dir * c.swim_speed * stroke_power * body.mass * speed_scale
                body.apply_force_at_local_point((horiz_force, 0.0), (0.0, 0.0))

            # 3) 실제 진행 벡터(vx, vy)를 따라 머리가 자연스럽게 위아래를 향하도록 보간
            vx, vy = body.velocity
            max_tilt = 0.22 if c.kind == "sea_turtle" else 0.42
            raw_tilt = math.atan2(vy, max(32.0, abs(vx) * 1.25))
            nod = math.cos(c.anim_phase) * (0.04 if c.kind == "sea_turtle" else 0.03)
            target_tilt = max(-max_tilt, min(max_tilt, raw_tilt + nod))
            c.visual_tilt += (target_tilt - c.visual_tilt) * min(1.0, dt * 7.5)

    def _apply_mouse_wave(self, mx, my):
        """마우스 커서가 수면을 스치면 끊기지 않고 한 줄기로 이어지는 부드러운 물결을 만듭니다."""
        if self.prev_global_mouse is None:
            self.prev_global_mouse = (mx, my)
            return

        prev_x, prev_y = self.prev_global_mouse
        dx = mx - prev_x
        dy = my - prev_y
        self.prev_global_mouse = (mx, my)

        if self.drag_joint is not None or self.dragging_trigger or self.water_level <= 4.0:
            return

        speed = math.hypot(dx, dy) * FPS
        if speed < WIND_MIN_SPEED:
            return

        sy = self._surface_y_at(mx)
        in_surface_band = self.dock_bottom - 8.0 <= my <= sy + 36.0
        if not in_surface_band:
            self.mouse_in_water = False
            return

        now = time.time()
        entered_now = not self.mouse_in_water
        self.mouse_in_water = True

        # 1) 이전 위치부터 현재 위치까지 지나간 모든 물결 칸에 연속으로 부드러운 힘 전달
        c0 = self._col_index(prev_x)
        c1 = self._col_index(mx)
        lo, hi = (c0, c1) if c0 <= c1 else (c1, c0)

        base_impulse = max(-140.0, min(140.0, dy * 2.2 - abs(dx) * 1.35))
        for col in range(max(0, lo - 2), min(self.num_cols, hi + 3)):
            if lo <= col <= hi:
                weight = 1.0
            else:
                dist = (lo - col) if col < lo else (col - hi)
                weight = 0.55 if dist == 1 else 0.25
            self.wave_vy[col] += base_impulse * weight

        # 2) 수면에 처음 닿는 순간(또는 0.22초 이상 간격): 원형 파문 + 물보라
        if entered_now or (now - self.last_ripple_time >= 0.22 and speed >= 260.0):
            self.last_ripple_time = now
            self.ripples.append(SurfaceRipple(mx, max_rx=32.0))
            if len(self.ripples) > 24:
                self.ripples = self.ripples[-24:]

        # 3) 스치는 동안 마우스 방향을 따라 자연스럽게 튀어 오르는 물보라 방울 유지
        drop_count = 3 if entered_now else (2 if speed >= 340.0 else 1)
        for _ in range(drop_count):
            self.splashes.append(
                SplashDrop(
                    mx + random.uniform(-6.0, 6.0),
                    sy + 1.5,
                    vx=max(-160.0, min(160.0, dx * 4.5 + random.uniform(-45.0, 45.0))),
                    vy=random.uniform(55.0, 145.0),
                    radius=random.uniform(1.4, 2.4),
                )
            )
        if len(self.splashes) > 70:
            self.splashes = self.splashes[-70:]

    def _update_click_through(self, mx, my):
        """마우스가 생물이나 버튼 위에 있을 때만 클릭을 받고, 빈 공간·바닷물·Dock은 통과시킵니다."""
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
            self.mark_activity()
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
            self.mark_activity()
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
            "🐢 거북이 · 돌고래 퐁당", "spawnCreature:", ""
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
    # 화면 그리기: 뒷파도 -> 기포 & 거북이/돌고래 -> 앞 투명 청록 바다 & 카우스틱 & 윤슬 -> 빗방울 -> 버튼
    # ------------------------------------------------------------------------
    def drawRect_(self, rect):
        NSColor.clearColor().set()
        NSBezierPath.fillRect_(rect)

        # 1) 뒷쪽 깊이감 물결 레이어 (매우 투명)
        self._draw_back_ocean()

        # 2) 수중 기포 & 잠긴 바다생물
        self._draw_bubbles()
        for c in self.creatures:
            if c.submersion >= 0.4:
                self._draw_creature(c)

        # 3) 앞쪽 맑은 청록 바다 + 수중 카우스틱 + 물결 각도 윤슬 + 수면 잔물결
        self._draw_front_ocean_and_lighting()

        # 4) 수면 위로 뛰어오른(또는 드래그 중인) 바다생물
        for c in self.creatures:
            if c.submersion < 0.4:
                self._draw_creature(c)

        # 5) 투명 빗방울 & 작은 물보라
        self._draw_raindrops()
        self._draw_splashes()

        # 6) 오른쪽 아래 거북이 버튼
        self._draw_trigger_button()

    def _build_smooth_wave_path(self, pts, close_to_bottom=True):
        """부드러운 2차 베지어 곡선으로 물결 경로를 생성합니다."""
        path = NSBezierPath.bezierPath()
        if close_to_bottom:
            path.moveToPoint_(NSMakePoint(self.wall_left, self.dock_bottom))
            path.lineToPoint_(NSMakePoint(pts[0][0], pts[0][1]))
        else:
            path.moveToPoint_(NSMakePoint(pts[0][0], pts[0][1]))

        for i in range(1, len(pts) - 1):
            mx = (pts[i][0] + pts[i + 1][0]) * 0.5
            my = (pts[i][1] + pts[i + 1][1]) * 0.5
            path.curveToPoint_controlPoint1_controlPoint2_(
                NSMakePoint(mx, my),
                NSMakePoint(pts[i][0], pts[i][1]),
                NSMakePoint(pts[i][0], pts[i][1]),
            )

        path.lineToPoint_(NSMakePoint(pts[-1][0], pts[-1][1]))
        if close_to_bottom:
            path.lineToPoint_(NSMakePoint(self.wall_right, self.dock_bottom))
            path.closePath()
        return path

    def _draw_back_ocean(self):
        if self.water_level <= 0.5:
            return
        pts = [
            (min(self.wall_right, self.wall_left + i * WAVE_BIN_WIDTH), self._back_wave_y_at_col(i))
            for i in range(self.num_cols)
        ]
        path = self._build_smooth_wave_path(pts, close_to_bottom=True)
        # 최종 중첩 투명도(수면 85~90%, 깊은 곳 70~80% 투명)를 맞추기 위한 은은한 뒷레이어
        top_c = NSColor.colorWithCalibratedRed_green_blue_alpha_(0.08, 0.45, 0.54, 0.05)
        bot_c = NSColor.colorWithCalibratedRed_green_blue_alpha_(0.03, 0.24, 0.34, 0.09)
        grad = NSGradient.alloc().initWithStartingColor_endingColor_(bot_c, top_c)
        grad.drawInBezierPath_angle_(path, 90.0)

    def _draw_front_ocean_and_lighting(self):
        if self.water_level <= 0.5:
            return

        pts = [
            (min(self.wall_right, self.wall_left + i * WAVE_BIN_WIDTH), self._surface_y_at_col(i))
            for i in range(self.num_cols)
        ]
        fill_path = self._build_smooth_wave_path(pts, close_to_bottom=True)

        # 1) 맑고 투명한 청록색 깊이 그라데이션
        #    뒷레이어와 중첩 시 수면 약 87% 투명(alpha 0.13), 깊은 곳 약 74% 투명(alpha 0.26)
        top_c = NSColor.colorWithCalibratedRed_green_blue_alpha_(0.14, 0.60, 0.68, 0.08)
        bot_c = NSColor.colorWithCalibratedRed_green_blue_alpha_(0.03, 0.28, 0.38, 0.19)
        grad = NSGradient.alloc().initWithStartingColor_endingColor_(bot_c, top_c)
        grad.drawInBezierPath_angle_(fill_path, 90.0)

        # 2) 수중 카우스틱(물결 빛 무늬) & 은은한 수중 빛줄기 — 물 영역 내부로만 클리핑
        if self.water_level >= 10.0:
            ctx = NSGraphicsContext.currentContext()
            ctx.saveGraphicsState()
            fill_path.addClip()
            self._draw_underwater_caustics(pts)
            ctx.restoreGraphicsState()

        # 3) 수면 윤슬 (기존의 균일하고 굵은 흰 선 제거 -> 물결 각도별 자연스러운 부분 반사)
        self._draw_surface_glint(pts)

        # 4) 빗방울 착수 잔물결 (은은한 타원형 수면 반사)
        self._draw_surface_ripples()

    def _draw_underwater_caustics(self, surface_pts):
        """움직이는 물결에 맞춰 변화하는 은은한 수중 빛 굴절·카우스틱을 그립니다."""
        t = self.elapsed_time
        base_y = self.dock_bottom

        # A) 아주 은은한 사선 수중 빛줄기 (과도한 번쩍임 없이 깊이감 부여)
        beam_count = 4
        span = self.ocean_width
        for b in range(beam_count):
            bx = self.wall_left + ((b + 0.35) / beam_count) * span + math.sin(t * 0.45 + b * 1.9) * 38.0
            top_y = self._surface_y_at(bx)
            bw_top = 26.0 + 8.0 * math.sin(t * 0.8 + b)
            bw_bot = bw_top * 2.1
            slant = 28.0

            beam = NSBezierPath.bezierPath()
            beam.moveToPoint_(NSMakePoint(bx - bw_top * 0.5, top_y))
            beam.lineToPoint_(NSMakePoint(bx + bw_top * 0.5, top_y))
            beam.lineToPoint_(NSMakePoint(bx + slant + bw_bot * 0.5, base_y))
            beam.lineToPoint_(NSMakePoint(bx + slant - bw_bot * 0.5, base_y))
            beam.closePath()

            beam_alpha = 0.028 + 0.014 * (0.5 + 0.5 * math.sin(t * 1.1 + b * 2.3))
            NSColor.colorWithCalibratedRed_green_blue_alpha_(
                0.68, 0.96, 0.98, beam_alpha
            ).setFill()
            beam.fill()

        # B) 물결과 연동되어 흔들리는 부드러운 카우스틱 빛 리본 2겹 (부드러운 외곽광 + 은은한 중심선)
        layers = [
            (0.68, 4.2, 0.036, 1.3, 0.070, 0.32, 1.55, 0.0),
            (0.36, 5.0, 0.028, 1.6, 0.050, 0.25, -1.15, 2.2),
        ]
        for depth_ratio, glow_w, glow_a, core_w, core_a, freq, speed, phase in layers:
            cpath = NSBezierPath.bezierPath()
            started = False
            for i in range(0, len(surface_pts), 2):
                x, sy = surface_pts[i]
                local_depth = max(0.0, sy - base_y)
                if local_depth < 8.0:
                    continue
                wave_shift = self.wave_y[i] * 0.45
                undulate = math.sin(i * freq + t * speed + phase) * (local_depth * 0.09)
                cy = base_y + local_depth * depth_ratio + undulate + wave_shift * 0.3
                pt = NSMakePoint(x, cy)
                if not started:
                    cpath.moveToPoint_(pt)
                    started = True
                else:
                    cpath.lineToPoint_(pt)
            if started:
                NSColor.colorWithCalibratedRed_green_blue_alpha_(
                    0.56, 0.94, 0.98, glow_a
                ).setStroke()
                cpath.setLineWidth_(glow_w)
                cpath.stroke()
                NSColor.colorWithCalibratedRed_green_blue_alpha_(
                    0.76, 0.98, 1.0, core_a
                ).setStroke()
                cpath.setLineWidth_(core_w)
                cpath.stroke()

    def _draw_surface_glint(self, pts):
        """물결의 기울기와 높이에 따라 빛이 부분적으로 반짝이는 실제 바다 윤슬을 그립니다."""
        t = self.elapsed_time
        mean_y = self.dock_bottom + self.water_level

        # 1) 라이트·다크 모드 모두에서 수면 출렁임이 부드럽게 인지되는 얇은 청록 수면선
        soft_edge = self._build_smooth_wave_path(pts, close_to_bottom=False)
        NSColor.colorWithCalibratedRed_green_blue_alpha_(0.08, 0.46, 0.58, 0.24).setStroke()
        soft_edge.setLineWidth_(1.1)
        soft_edge.stroke()

        # 2) 물결 각도 기반 윤슬(부분 반짝임) — 구간별로 강도와 두께가 자연스럽게 변화
        for i in range(len(pts) - 1):
            x0, y0 = pts[i]
            x1, y1 = pts[i + 1]
            dx = max(1.0, x1 - x0)
            slope = (y1 - y0) / dx
            y_mid = (y0 + y1) * 0.5

            # 완만한 마루(crest)와 빛을 받는 살짝 기울어진 면에서 윤슬 강화
            crest_boost = max(0.0, min(1.0, (y_mid - mean_y + 2.5) / 7.5))
            angle_catch = max(0.0, 1.0 - abs(slope - 0.08) * 3.8)
            shimmer = 0.5 + 0.5 * math.sin(i * 0.72 + t * 2.3) * math.cos(i * 0.31 - t * 1.4)

            glint = angle_catch * (0.35 + 0.65 * crest_boost) * shimmer
            if glint < 0.22:
                continue

            alpha = min(0.56, (glint - 0.18) * 0.72)
            seg = NSBezierPath.bezierPath()
            seg.moveToPoint_(NSMakePoint(x0, y0))
            seg.lineToPoint_(NSMakePoint(x1, y1))
            # 은은한 수면 반사광 + 얇은 윤슬 하이라이트
            NSColor.colorWithCalibratedRed_green_blue_alpha_(0.60, 0.95, 0.98, alpha * 0.32).setStroke()
            seg.setLineWidth_(2.4 + glint * 1.4)
            seg.stroke()
            NSColor.colorWithCalibratedRed_green_blue_alpha_(0.90, 0.99, 1.0, alpha).setStroke()
            seg.setLineWidth_(0.9 + glint * 0.9)
            seg.stroke()

    def _draw_surface_ripples(self):
        for rp in self.ripples:
            prog = rp.age / rp.duration
            rx = 5.0 + rp.max_rx * prog
            ry = max(1.6, rx * 0.18)
            fade = (1.0 - prog) * (1.0 - prog)
            alpha = 0.46 * fade
            if alpha <= 0.02:
                continue
            sy = self._surface_y_at(rp.x)

            # 흰 화면에서도 선명하게 보이는 깊은 청록 잔물결 그림자 고리
            shadow_ring = NSBezierPath.bezierPathWithOvalInRect_(
                NSMakeRect(rp.x - rx, sy - ry * 0.6 - 0.8, rx * 2.0, ry * 2.0)
            )
            NSColor.colorWithCalibratedRed_green_blue_alpha_(0.06, 0.44, 0.56, alpha * 0.80).setStroke()
            shadow_ring.setLineWidth_(1.1)
            shadow_ring.stroke()

            # 어두운 화면에서 반짝이는 연한 아쿠아 하이라이트 고리
            light_ring = NSBezierPath.bezierPathWithOvalInRect_(
                NSMakeRect(rp.x - rx, sy - ry * 0.6 + 0.5, rx * 2.0, ry * 2.0)
            )
            NSColor.colorWithCalibratedRed_green_blue_alpha_(0.84, 0.98, 1.0, alpha * 0.85).setStroke()
            light_ring.setLineWidth_(0.9)
            light_ring.stroke()

    def _draw_creature(self, c: SeaCreature):
        """꼬리·지느러미 애니메이션 프레임으로 거북이·돌고래를 자연스럽게 렌더링합니다."""
        x, y = c.body.position
        r = c.radius
        frames = self.assets.get(f"{c.kind}_frames")
        if frames:
            idx = int((c.anim_phase / math.tau) * len(frames)) % len(frames)
            img = frames[idx]
        else:
            img = self.assets.get(c.kind)
        if img is None:
            return

        ctx = NSGraphicsContext.currentContext()
        ctx.saveGraphicsState()

        tf = NSAffineTransform.transform()
        tf.translateXBy_yBy_(x, y)
        if not c.facing_right:
            tf.scaleXBy_yBy_(-1.0, 1.0)
        tf.rotateByRadians_(c.visual_tilt)
        tf.concat()

        drain_fade = min(1.0, self.water_level / 20.0) if self.is_draining else 1.0
        submerged_alpha = 0.94 - (c.submersion * 0.11)
        img.drawInRect_fromRect_operation_fraction_(
            NSMakeRect(-r, -r, r * 2, r * 2), NSZeroRect, 2, submerged_alpha * drain_fade
        )
        ctx.restoreGraphicsState()

    def _draw_raindrops(self):
        """실제 물방울처럼 투명한 내부, 얇은 굴절 테두리, 작은 반사광으로 그립니다."""
        for r in self.raindrops:
            px, py = r.x, r.y
            s = r.scale
            drop = NSBezierPath.bezierPath()
            drop.moveToPoint_(NSMakePoint(px, py + 10.0 * s))
            drop.curveToPoint_controlPoint1_controlPoint2_(
                NSMakePoint(px, py - 4.5 * s),
                NSMakePoint(px + 4.4 * s, py + 1.2 * s),
                NSMakePoint(px + 4.1 * s, py - 4.5 * s),
            )
            drop.curveToPoint_controlPoint1_controlPoint2_(
                NSMakePoint(px, py + 10.0 * s),
                NSMakePoint(px - 4.1 * s, py - 4.5 * s),
                NSMakePoint(px - 4.4 * s, py + 1.2 * s),
            )
            drop.closePath()

            # 투명한 물방울 내부
            NSColor.colorWithCalibratedRed_green_blue_alpha_(0.48, 0.84, 0.92, 0.24).setFill()
            drop.fill()

            # 얇은 유리빛 외곽 굴절선 (라이트·다크 모드 모두 선명)
            NSColor.colorWithCalibratedRed_green_blue_alpha_(0.22, 0.66, 0.78, 0.46).setStroke()
            drop.setLineWidth_(0.85)
            drop.stroke()

            # 작은 반사광 하이라이트
            NSColor.colorWithCalibratedRed_green_blue_alpha_(0.95, 1.0, 1.0, 0.72).setFill()
            NSBezierPath.bezierPathWithOvalInRect_(
                NSMakeRect(px - 1.4 * s, py - 1.1 * s, 1.4 * s, 2.6 * s)
            ).fill()

    def _draw_splashes(self):
        for s in self.splashes:
            rect = NSMakeRect(s.x - s.radius, s.y - s.radius, s.radius * 2, s.radius * 2)
            path = NSBezierPath.bezierPathWithOvalInRect_(rect)
            NSColor.colorWithCalibratedRed_green_blue_alpha_(
                0.55, 0.88, 0.95, s.alpha * 0.65
            ).setFill()
            path.fill()
            # 흰 화면에서도 톡 튀는 물방울이 보이도록 얇은 청록 굴절 테두리 추가
            NSColor.colorWithCalibratedRed_green_blue_alpha_(
                0.10, 0.50, 0.62, s.alpha * 0.85
            ).setStroke()
            path.setLineWidth_(0.8)
            path.stroke()

    def _draw_bubbles(self):
        for b in self.bubbles:
            NSColor.colorWithCalibratedRed_green_blue_alpha_(
                0.85, 0.98, 1.0, b.alpha
            ).setStroke()
            bp = NSBezierPath.bezierPathWithOvalInRect_(
                NSMakeRect(b.x - b.radius, b.y - b.radius, b.radius * 2, b.radius * 2)
            )
            bp.setLineWidth_(0.85)
            bp.stroke()

    def _draw_trigger_button(self):
        bx, by = self.trigger_x, self.trigger_y
        r = TRIGGER_RADIUS + (1.5 if self.trigger_hover else 0.0)

        bg_alpha = 0.84 if self.trigger_hover else 0.56
        NSColor.colorWithCalibratedRed_green_blue_alpha_(0.05, 0.22, 0.30, bg_alpha).setFill()
        btn_path = NSBezierPath.bezierPathWithOvalInRect_(
            NSMakeRect(bx - r, by - r, r * 2, r * 2)
        )
        btn_path.fill()

        NSColor.colorWithCalibratedRed_green_blue_alpha_(0.62, 0.90, 0.96, 0.42).setStroke()
        btn_path.setLineWidth_(1.2)
        btn_path.stroke()

        btn_img = self.assets.get("sea_turtle")
        if btn_img is not None:
            ir = r * 0.82
            btn_img.drawInRect_fromRect_operation_fraction_(
                NSMakeRect(bx - ir, by - ir, ir * 2, ir * 2),
                NSZeroRect,
                2,
                0.95,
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

            NSColor.colorWithCalibratedRed_green_blue_alpha_(0.05, 0.16, 0.24, 0.88).setFill()
            tip_rect = NSMakeRect(box_x, box_y, box_w, box_h)
            NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(tip_rect, 8.0, 8.0).fill()

            ns_tip.drawAtPoint_withAttributes_(
                NSMakePoint(box_x + pad_x, box_y + pad_y),
                tip_attrs,
            )


class StatusMenuDelegate(NSObject):
    """우클릭 메뉴 및 상단 메뉴바 동작을 처리합니다."""

    def initWithView_(self, view):
        self = objc.super(StatusMenuDelegate, self).init()
        if self is None:
            return None
        self.view = view
        return self

    def spawnRain_(self, sender):
        self.view.mark_activity()
        self.view.spawn_rain(count=10)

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
            "🐢 거북이 · 돌고래 퐁당", "spawnCreature:", ""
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

        self.view.mark_activity()

        # Enter(Return=36, NumPad Enter=76) -> 바다거북 또는 돌고래 등장!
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
        print("🌊 투명 청록색 바다 & 거북이·돌고래 오버레이 실행 중!")
        print("=" * 64)
        if not self.view.has_accessibility:
            print("⚠️  [권한 안내] macOS [시스템 설정 > 개인정보 보호 및 보안 > 손쉬운 사용]에서")
            print("   바다오버레이 및 Python 권한을 허용해 주세요.")
        else:
            print("✅ 전역 키보드 감지 권한 확인 완료! 아무 곳에서나 타자를 쳐 보세요.")
        print("")
        print("• 일반 타자: 투명한 빗방울 1개가 떨어지며 바다가 서서히 차오름 (최대 125px)")
        print("• 엔터(Enter) 키: 바다거북 / 돌고래가 등장해 헤엄침")
        print("• 마우스로 수면 스치기: 자연스러운 물결 발생")
        print("• 거북이 버튼 우클릭: 썰물 비우기 / 권한 설정 / 종료 메뉴")
        print("=" * 64)

        self.view.spawn_rain(count=4)
        self.app.run()


if __name__ == "__main__":
    if not acquire_single_instance_lock():
        print("🌊 바다 오버레이가 이미 실행 중입니다! 거북이 버튼 우클릭 메뉴를 확인해 주세요.")
        sys.exit(0)
    overlay = OceanOverlayApp()
    overlay.run()
