#!/usr/bin/env python3
"""
바다 테마(OceanTheme):
빗방울 -> 맑고 투명한 청록색 바다(파도 최고점 <= min(125px, max_height)) ->
물결 각도 기반 윤슬 · 수중 카우스틱 · 바다거북 & 돌고래(12프레임 유영 애니메이션).
"""

from __future__ import annotations

import math
import os
import random
import time

import pymunk
from Cocoa import (
    NSAffineTransform,
    NSBezierPath,
    NSBitmapImageRep,
    NSCalibratedRGBColorSpace,
    NSColor,
    NSCompositeCopy,
    NSGradient,
    NSGraphicsContext,
    NSImage,
    NSMakePoint,
    NSMakeRect,
    NSMakeSize,
    NSZeroRect,
)

from settings import AppSettings, ScreenGeometry


# ============================================================================
# 상수 및 성능 상한
# ============================================================================
GRAVITY = -620.0
WAVE_BIN_WIDTH = 16.0
ABSOLUTE_MAX_WATER_HEIGHT = 125.0
RAIN_RISE_PER_DROP = 0.04
WIND_MIN_SPEED = 140.0

MAX_RAINDROPS = 120
RAINDROP_MAX_AGE = 4.0
MAX_SPLASHES = 60
SPLASH_MAX_AGE = 1.2
MAX_RIPPLES = 24
MAX_BUBBLES = 40
BUBBLE_MAX_AGE = 6.0
MIN_MAX_CREATURES = 1
DEFAULT_MAX_CREATURES = 12
MAX_MAX_CREATURES = 35
MAX_CREATURES = DEFAULT_MAX_CREATURES

# 모듈 레벨 에셋 캐시 (테마 실시간 전환 시 12프레임 재생성 비용 0ms)
_OCEAN_ASSET_CACHE: dict[tuple[str, tuple[str, ...]], dict] = {}


def _unpack_rect(rect) -> tuple[float, float, float, float] | None:
    if rect is None:
        return None
    if isinstance(rect, tuple) and len(rect) == 4:
        return rect
    try:
        return (
            float(rect.origin.x),
            float(rect.origin.y),
            float(rect.size.width),
            float(rect.size.height),
        )
    except AttributeError:
        return None


def _rects_intersect(
    ax: float, ay: float, aw: float, ah: float,
    bx: float, by: float, bw: float, bh: float,
) -> bool:
    return not (ax + aw < bx or bx + bw < ax or ay + ah < by or by + bh < ay)


def classify_sea_species(kind: str) -> str:
    """파일명 키(대소문자 무시)로 바다 생물의 애니메이션·물리 행동 프로파일을 분류합니다."""
    k = kind.lower()
    if "coral" in k:
        return "coral"
    if "starfish" in k:
        return "starfish"
    if "jellyfish" in k:
        return "jellyfish"
    if "seahorse" in k:
        return "seahorse"
    if "turtle" in k:
        return "turtle"
    return "swimmer"


def build_swim_frames(img, kind: str, num_frames: int = 12, size: int = 128) -> list:
    """정지 PNG 1장에서 생물 종별 특성에 맞는 자연스러운 12프레임 애니메이션을 생성합니다."""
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
    profile = classify_sea_species(kind)
    size_m1 = size - 1
    sin_fn = math.sin
    hypot_fn = math.hypot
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
            v = y * inv_s
            row_off = y * out_bpr
            turtle_front_row = (profile == "turtle") and (v > 0.44)
            turtle_rear_row = (profile == "turtle") and (v > 0.36)
            wf_v = min(1.0, (v - 0.44) / 0.26) if turtle_front_row else 0.0

            # 프로파일별 행 단위 사전 계산
            coral_dx = 0.0
            coral_row = (profile == "coral") and (v < 0.85)
            if coral_row:
                w_c = ((0.88 - v) / 0.88) ** 1.6
                coral_dx = w_c * 4.5 * sin_p

            jelly_tentacle_row = (profile == "jellyfish") and (v >= 0.50)
            jelly_tentacle_dx = 0.0
            if jelly_tentacle_row:
                w_j = ((v - 0.50) / 0.50) ** 1.5
                jelly_tentacle_dx = w_j * 6.5 * sin_fn(phase - v * 3.0)

            seahorse_tail_row = (profile == "seahorse") and (v > 0.55)
            seahorse_tail_dx = 0.0
            if seahorse_tail_row:
                w_s = ((v - 0.55) / 0.45) ** 1.5
                seahorse_tail_dx = w_s * 3.0 * sin_p

            for x in range(size):
                u = x * inv_s
                oi = row_off + x * 4
                dx = 0.0
                dy = 0.0
                warped = False

                if profile == "coral":
                    # 바닥(v >= 0.85) 고정, 윗부분만 해류에 살랑이는 수평 흔들림
                    if coral_row:
                        dx = coral_dx
                        warped = True
                elif profile == "starfish":
                    # 꼬리 흔들기 없음 — 아주 미세한 방사형 호흡(<= 1.4px)
                    ru = u - 0.5
                    rv = v - 0.5
                    dist = hypot_fn(ru, rv)
                    if dist > 0.08:
                        sc = min(1.0, (dist - 0.08) / 0.42) * 1.4 * sin_p
                        dx = (ru / dist) * sc
                        dy = (rv / dist) * sc
                        warped = True
                elif profile == "jellyfish":
                    # 상단 갓(v < 0.50) 펄스 수축·이완 + 하단 촉수(v >= 0.50) 좌우 살랑임
                    if v < 0.50:
                        dx = (u - 0.5) * 4.5 * sin_p
                        dy = -2.0 * sin_p
                        warped = True
                    else:
                        dx = jelly_tentacle_dx
                        warped = True
                elif profile == "seahorse":
                    # 곧게 선 자세 유지 + 하단 꼬리만 미세하게 살랑임
                    if seahorse_tail_row:
                        dx = seahorse_tail_dx
                        warped = True
                elif profile == "turtle":
                    if turtle_front_row and u > 0.28:
                        wf = (wf_v * min(1.0, (u - 0.28) / 0.20)) ** 1.3
                        dy = wf * 15.0 * sin_p
                        dx = wf * 7.5 * cos_p
                        warped = True
                    elif turtle_rear_row and u < 0.34:
                        wr = ((0.34 - u) / 0.34) ** 1.5
                        dy = wr * 7.5 * sin_fn(phase - 1.5)
                        warped = True
                else:
                    # 기본 swimmer (돌고래 및 일반 물고기/고래): 꼬리지느러미 웨이브
                    if u < 0.58:
                        w = ((0.58 - u) / 0.58) ** 1.75
                        dy = w * 11.5 * sin_fn(phase - u * 4.5)
                        dx = w * 2.0 * cos_p
                        warped = True

                if not warped:
                    out_buf[oi] = src_bytes[oi]
                    out_buf[oi + 1] = src_bytes[oi + 1]
                    out_buf[oi + 2] = src_bytes[oi + 2]
                    out_buf[oi + 3] = src_bytes[oi + 3]
                    continue

                sx = x - dx
                sy = y - dy
                ix = math.floor(sx)
                iy = math.floor(sy)

                if 0 <= ix < size_m1 and 0 <= iy < size_m1:
                    p00 = iy * src_bpr + ix * 4
                    p10 = p00 + 4
                    p01 = p00 + src_bpr
                    p11 = p01 + 4

                    # 완전 투명 영역 빠른 스킵
                    if (
                        src_bytes[p00 + 3] == 0
                        and src_bytes[p10 + 3] == 0
                        and src_bytes[p01 + 3] == 0
                        and src_bytes[p11 + 3] == 0
                    ):
                        out_buf[oi] = 0
                        out_buf[oi + 1] = 0
                        out_buf[oi + 2] = 0
                        out_buf[oi + 3] = 0
                        continue

                    fx = sx - ix
                    fy = sy - iy
                    w00 = (1.0 - fx) * (1.0 - fy)
                    w10 = fx * (1.0 - fy)
                    w01 = (1.0 - fx) * fy
                    w11 = fx * fy

                    r_v = int(
                        src_bytes[p00] * w00
                        + src_bytes[p10] * w10
                        + src_bytes[p01] * w01
                        + src_bytes[p11] * w11
                    )
                    g_v = int(
                        src_bytes[p00 + 1] * w00
                        + src_bytes[p10 + 1] * w10
                        + src_bytes[p01 + 1] * w01
                        + src_bytes[p11 + 1] * w11
                    )
                    b_v = int(
                        src_bytes[p00 + 2] * w00
                        + src_bytes[p10 + 2] * w10
                        + src_bytes[p01 + 2] * w01
                        + src_bytes[p11 + 2] * w11
                    )
                    a_v = int(
                        src_bytes[p00 + 3] * w00
                        + src_bytes[p10 + 3] * w10
                        + src_bytes[p01 + 3] * w01
                        + src_bytes[p11 + 3] * w11
                    )
                    out_buf[oi] = 0 if r_v < 0 else (255 if r_v > 255 else r_v)
                    out_buf[oi + 1] = 0 if g_v < 0 else (255 if g_v > 255 else g_v)
                    out_buf[oi + 2] = 0 if b_v < 0 else (255 if b_v > 255 else b_v)
                    out_buf[oi + 3] = 0 if a_v < 0 else (255 if a_v > 255 else a_v)
                else:
                    out_buf[oi] = 0
                    out_buf[oi + 1] = 0
                    out_buf[oi + 2] = 0
                    out_buf[oi + 3] = 0

        frame_img = NSImage.alloc().initWithSize_(NSMakeSize(size, size))
        frame_img.addRepresentation_(out_rep)
        frames.append(frame_img)

    return frames


def discover_sea_species_files(assets_dir: str) -> list[str]:
    """assets_dir에서 sea_*.png 파일을 결정적 정렬 순서로 자동 탐색합니다."""
    if not os.path.isdir(assets_dir):
        return []
    try:
        entries = os.listdir(assets_dir)
    except OSError:
        return []
    return sorted(
        name
        for name in entries
        if name.startswith("sea_") and name.lower().endswith(".png")
    )


def load_ocean_assets(assets_dir: str) -> dict:
    """모듈 캐시를 사용해 모든 sea_*.png 및 12프레임 애니메이션을 자동 로드·캐시합니다."""
    abs_dir = os.path.abspath(assets_dir)
    species_files = discover_sea_species_files(abs_dir)
    cache_key = (abs_dir, tuple(species_files))
    cached = _OCEAN_ASSET_CACHE.get(cache_key)
    if cached is not None:
        return cached

    loaded: dict = {}
    species_keys: list[str] = []
    for filename in species_files:
        key = filename[:-4]
        path = os.path.join(abs_dir, filename)
        if os.path.isfile(path):
            img = NSImage.alloc().initWithContentsOfFile_(path)
            if img is not None:
                loaded[key] = img
                loaded[f"{key}_frames"] = build_swim_frames(img, key, num_frames=12, size=128)
                species_keys.append(key)

    loaded["_species"] = species_keys
    _OCEAN_ASSET_CACHE[cache_key] = loaded
    return loaded


# ============================================================================
# 파티클 / 생물 모델
# ============================================================================
class Raindrop:
    __slots__ = ("x", "y", "vx", "vy", "scale", "age")

    def __init__(self, x: float, y: float):
        self.x = x
        self.y = y
        self.vx = random.uniform(-14.0, 14.0)
        self.vy = random.uniform(-430.0, -330.0)
        self.scale = random.uniform(0.75, 1.08)
        self.age = 0.0


class SplashDrop:
    __slots__ = ("x", "y", "vx", "vy", "radius", "alpha", "age")

    def __init__(self, x: float, y: float, vx: float, vy: float, radius: float = 1.9):
        self.x = x
        self.y = y
        self.vx = vx
        self.vy = vy
        self.radius = radius
        self.alpha = random.uniform(0.32, 0.55)
        self.age = 0.0


class SurfaceRipple:
    __slots__ = ("x", "age", "duration", "max_rx", "alpha")

    def __init__(self, x: float, max_rx: float = 26.0):
        self.x = x
        self.age = 0.0
        self.duration = random.uniform(0.38, 0.54)
        self.max_rx = max_rx
        self.alpha = 0.30


class Bubble:
    __slots__ = ("x", "y", "vy", "radius", "wobble_phase", "alpha", "age")

    def __init__(self, x: float, y: float):
        self.x = x
        self.y = y
        self.vy = random.uniform(18.0, 38.0)
        self.radius = random.uniform(1.5, 3.0)
        self.wobble_phase = random.uniform(0.0, math.tau)
        self.alpha = random.uniform(0.22, 0.42)
        self.age = 0.0


class SeaCreature:
    __slots__ = (
        "body",
        "shape",
        "radius",
        "kind",
        "profile",
        "swim_dir",
        "facing_right",
        "visual_tilt",
        "anim_phase",
        "swim_speed",
        "stroke_freq",
        "phase",
        "depth_ratio",
        "in_water",
        "submersion",
        "next_breach_time",
        "next_bubble_time",
    )

    def __init__(self, body, shape, radius: float, kind: str):
        self.body = body
        self.shape = shape
        self.radius = radius
        self.kind = kind
        self.profile = classify_sea_species(kind)
        init_dir = random.choice([1.0, -1.0])
        self.swim_dir = init_dir
        self.facing_right = True if self.profile in ("coral", "starfish") else (init_dir > 0)
        self.visual_tilt = 0.0
        self.anim_phase = random.uniform(0.0, math.tau)
        if self.profile == "coral":
            self.swim_speed = 0.0
            self.stroke_freq = random.uniform(1.0, 1.5)
        elif self.profile == "starfish":
            self.swim_speed = 0.0
            self.stroke_freq = random.uniform(0.9, 1.3)
        elif self.profile == "jellyfish":
            self.swim_speed = random.uniform(8.0, 14.0)
            self.stroke_freq = random.uniform(1.7, 2.3)
        elif self.profile == "seahorse":
            self.swim_speed = random.uniform(10.0, 18.0)
            self.stroke_freq = random.uniform(2.0, 2.7)
        elif self.profile == "turtle":
            self.swim_speed = random.uniform(18.0, 30.0)
            self.stroke_freq = random.uniform(2.0, 2.7)
        else:
            self.swim_speed = random.uniform(36.0, 54.0)
            self.stroke_freq = random.uniform(4.2, 5.4)
        self.phase = random.uniform(0.0, math.tau)
        self.depth_ratio = random.uniform(0.26, 0.72)
        self.in_water = False
        self.submersion = 0.0
        now = time.time()
        self.next_breach_time = now + random.uniform(10.0, 22.0)
        self.next_bubble_time = now + random.uniform(1.6, 4.8)


# ============================================================================
# OceanTheme
# ============================================================================
class OceanTheme:
    """맑고 투명한 청록색 바다 + 윤슬 + 카우스틱 + 빗방울 + 바다거북·돌고래 테마"""

    name: str = "ocean"
    status_icon: str = "🌊"
    menu_labels: dict[str, str] = {
        "primary": "🌧️ 빗방울 뿌리기",
        "secondary": "🐢 거북이 · 돌고래 퐁당",
        "clear": "🌊 썰물로 비우기",
    }
    trigger_style: dict = {
        "bg_rgb": (0.05, 0.22, 0.30),
        "border_rgb": (0.62, 0.90, 0.96),
    }

    def __init__(self, geometry: ScreenGeometry, assets_dir: str, settings: AppSettings):
        self.geometry = geometry
        self.assets_dir = assets_dir
        self.settings = settings
        self.assets = load_ocean_assets(assets_dir)
        self.species_keys: list[str] = list(self.assets.get("_species", []))

        self.max_water_height = min(ABSOLUTE_MAX_WATER_HEIGHT, float(settings.max_height))
        self.max_mean_level = max(0.0, self.max_water_height - 13.0)
        self.max_creatures = self._clamp_max_creatures(
            getattr(settings, "max_creatures", DEFAULT_MAX_CREATURES)
        )

        self.dock_bottom = geometry.dock_bottom
        self.wall_left = geometry.wall_left
        self.wall_right = geometry.wall_right
        self.screen_top = geometry.screen_top
        self.ocean_width = max(1.0, self.wall_right - self.wall_left)

        self.num_cols = max(24, int(math.ceil(self.ocean_width / WAVE_BIN_WIDTH)) + 1)
        self.water_level = 0.0
        self.target_water_level = 0.0
        self.wave_y = [0.0] * self.num_cols
        self.wave_vy = [0.0] * self.num_cols
        self._left_deltas = [0.0] * self.num_cols
        self._right_deltas = [0.0] * self.num_cols

        self.raindrops: list[Raindrop] = []
        self.splashes: list[SplashDrop] = []
        self.ripples: list[SurfaceRipple] = []
        self.bubbles: list[Bubble] = []
        self.creatures: list[SeaCreature] = []

        self.elapsed_time = 0.0
        self.is_draining = False
        self.is_idle_drain = False
        self.drain_speed = 170.0

        # 물리 엔진
        self.space = pymunk.Space()
        self.space.gravity = (0.0, GRAVITY)
        self.space.damping = 0.985
        self._walls: list[pymunk.Segment] = []
        self._build_walls()

        # 드래그 상태
        self.mouse_body = pymunk.Body(body_type=pymunk.Body.KINEMATIC)
        self.drag_joint = None
        self.dragged_creature: SeaCreature | None = None
        self.drag_velocity = (0.0, 0.0)

        # 마우스 파도 추적 상태
        self.prev_mouse: tuple[float, float] | None = None
        self.mouse_in_water = False
        self.last_ripple_time = 0.0

        # 색상/그라데이션 캐시 (투명도 변경 시에만 재생성)
        self._cached_opacity = -1.0
        self._ensure_color_cache(float(settings.opacity))

        self._force_full_redraw = False

    # ------------------------------------------------------------------------
    # 메타데이터 & 라이프사이클
    # ------------------------------------------------------------------------
    @staticmethod
    def _clamp_max_creatures(value) -> int:
        try:
            n = int(value)
        except (TypeError, ValueError):
            n = DEFAULT_MAX_CREATURES
        return max(MIN_MAX_CREATURES, min(MAX_MAX_CREATURES, n))

    def _trim_excess_creatures(self):
        while len(self.creatures) > self.max_creatures:
            oldest = self.creatures.pop(0)
            if oldest == self.dragged_creature:
                self.end_drag()
            try:
                self.space.remove(oldest.shape, oldest.body)
            except Exception:
                pass

    def get_trigger_icon(self):
        if "sea_turtle" in self.assets:
            return self.assets["sea_turtle"]
        if self.species_keys:
            return self.assets.get(self.species_keys[0])
        return None

    def get_tooltip(self, has_accessibility: bool, paused: bool, focus_mode: bool) -> str:
        badges = []
        if paused:
            badges.append("일시정지")
        if focus_mode:
            badges.append("집중모드")
        prefix = f"[{'·'.join(badges)}] " if badges else ""
        if has_accessibility:
            return f"{prefix}수위 {int(self.water_level)}px · 바다생물 {len(self.creatures)} · 우클릭:메뉴"
        return f"{prefix}타자 권한 필요 · 우클릭:메뉴(권한설정/종료)"

    def _build_walls(self):
        for w in self._walls:
            self.space.remove(w)
        self._walls.clear()

        static_body = self.space.static_body
        w_left = self.wall_left
        w_right = self.wall_right
        floor_y = self.dock_bottom
        top_y = self.screen_top + 400.0

        walls = [
            pymunk.Segment(static_body, (w_left - 80.0, floor_y), (w_right + 80.0, floor_y), 4.0),
            pymunk.Segment(static_body, (w_left - 75.0, floor_y), (w_left - 75.0, top_y), 4.0),
            pymunk.Segment(static_body, (w_right + 75.0, floor_y), (w_right + 75.0, top_y), 4.0),
        ]
        for wall in walls:
            wall.elasticity = 0.50
            wall.friction = 0.35
            self.space.add(wall)
        self._walls = walls

    def resize(self, geometry: ScreenGeometry):
        old_cols = self.num_cols
        old_wave_y = self.wave_y
        old_wave_vy = self.wave_vy

        self.geometry = geometry
        self.dock_bottom = geometry.dock_bottom
        self.wall_left = geometry.wall_left
        self.wall_right = geometry.wall_right
        self.screen_top = geometry.screen_top
        self.ocean_width = max(1.0, self.wall_right - self.wall_left)

        new_cols = max(24, int(math.ceil(self.ocean_width / WAVE_BIN_WIDTH)) + 1)
        if new_cols != old_cols:
            new_y = [0.0] * new_cols
            new_vy = [0.0] * new_cols
            if old_cols > 1:
                scale = (old_cols - 1) / max(1, new_cols - 1)
                for i in range(new_cols):
                    src_idx = min(old_cols - 1, int(round(i * scale)))
                    new_y[i] = old_wave_y[src_idx]
                    new_vy[i] = old_wave_vy[src_idx]
            self.num_cols = new_cols
            self.wave_y = new_y
            self.wave_vy = new_vy
            self._left_deltas = [0.0] * new_cols
            self._right_deltas = [0.0] * new_cols

        self._build_walls()

        for c in self.creatures:
            cx, cy = c.body.position
            cx = max(self.wall_left - 50.0, min(self.wall_right + 50.0, cx))
            cy = max(self.dock_bottom + c.radius * 0.5, min(self.screen_top - 10.0, cy))
            c.body.position = (cx, cy)

        self.reset_mouse_tracking()
        self._force_full_redraw = True

    def apply_settings(self, settings: AppSettings):
        self.settings = settings
        self.max_water_height = min(ABSOLUTE_MAX_WATER_HEIGHT, float(settings.max_height))
        self.max_mean_level = max(0.0, self.max_water_height - 13.0)
        self.max_creatures = self._clamp_max_creatures(
            getattr(settings, "max_creatures", DEFAULT_MAX_CREATURES)
        )
        self._trim_excess_creatures()
        if self.target_water_level > self.max_mean_level:
            self.target_water_level = self.max_mean_level
        if self.water_level > self.max_mean_level:
            self.water_level = self.max_mean_level
        self._ensure_color_cache(float(settings.opacity))
        self._force_full_redraw = True

    def teardown(self):
        self.end_drag()
        for c in self.creatures:
            try:
                self.space.remove(c.shape, c.body)
            except Exception:
                pass
        self.creatures.clear()
        for w in self._walls:
            try:
                self.space.remove(w)
            except Exception:
                pass
        self._walls.clear()
        self.raindrops.clear()
        self.splashes.clear()
        self.ripples.clear()
        self.bubbles.clear()

    # ------------------------------------------------------------------------
    # 색상 / 그라데이션 캐시
    # ------------------------------------------------------------------------
    def _ensure_color_cache(self, opacity: float):
        op = max(0.0, min(1.0, float(opacity)))
        if abs(op - self._cached_opacity) < 1e-3:
            return
        self._cached_opacity = op

        c = NSColor.colorWithCalibratedRed_green_blue_alpha_

        # 뒷바다 그라데이션
        back_top = c(0.08, 0.45, 0.54, 0.05 * op)
        back_bot = c(0.03, 0.24, 0.34, 0.09 * op)
        self._back_grad = NSGradient.alloc().initWithStartingColor_endingColor_(back_bot, back_top)

        # 앞바다 그라데이션 (수면 약 87% 투명, 깊은 곳 약 74% 투명 * opacity)
        front_top = c(0.14, 0.60, 0.68, 0.08 * op)
        front_bot = c(0.03, 0.28, 0.38, 0.19 * op)
        self._front_grad = NSGradient.alloc().initWithStartingColor_endingColor_(front_bot, front_top)

        # 수중 빛줄기 (3단계 밝기 캐시)
        self._beam_colors = (
            c(0.68, 0.96, 0.98, 0.028 * op),
            c(0.68, 0.96, 0.98, 0.035 * op),
            c(0.68, 0.96, 0.98, 0.042 * op),
        )

        # 수중 카우스틱 2겹
        self._caustic_glow_0 = c(0.56, 0.94, 0.98, 0.036 * op)
        self._caustic_core_0 = c(0.76, 0.98, 1.0, 0.070 * op)
        self._caustic_glow_1 = c(0.56, 0.94, 0.98, 0.028 * op)
        self._caustic_core_1 = c(0.76, 0.98, 1.0, 0.050 * op)

        # 수면 경계선
        self._surface_edge_color = c(0.08, 0.46, 0.58, 0.24 * op)

        # 윤슬 3단계 배치 색상 (low / mid / high)
        self._glint_tiers = (
            (c(0.60, 0.95, 0.98, 0.14 * 0.32 * op), 2.8, c(0.90, 0.99, 1.0, 0.14 * op), 1.15),
            (c(0.60, 0.95, 0.98, 0.30 * 0.32 * op), 3.2, c(0.90, 0.99, 1.0, 0.30 * op), 1.40),
            (c(0.60, 0.95, 0.98, 0.48 * 0.32 * op), 3.6, c(0.90, 0.99, 1.0, 0.48 * op), 1.65),
        )

        # 잔물결 3단계 배치 색상 (low / mid / high)
        self._ripple_tiers = (
            (c(0.06, 0.44, 0.56, 0.10 * 0.80 * op), c(0.84, 0.98, 1.0, 0.10 * 0.85 * op)),
            (c(0.06, 0.44, 0.56, 0.24 * 0.80 * op), c(0.84, 0.98, 1.0, 0.24 * 0.85 * op)),
            (c(0.06, 0.44, 0.56, 0.40 * 0.80 * op), c(0.84, 0.98, 1.0, 0.40 * 0.85 * op)),
        )

        # 빗방울 배치 색상
        self._rain_fill = c(0.48, 0.84, 0.92, 0.24 * op)
        self._rain_stroke = c(0.22, 0.66, 0.78, 0.46 * op)
        self._rain_spec = c(0.95, 1.0, 1.0, 0.72 * op)

        # 물보라 3단계 배치 색상
        self._splash_tiers = (
            (c(0.55, 0.88, 0.95, 0.14 * 0.65 * op), c(0.10, 0.50, 0.62, 0.14 * 0.85 * op)),
            (c(0.55, 0.88, 0.95, 0.30 * 0.65 * op), c(0.10, 0.50, 0.62, 0.30 * 0.85 * op)),
            (c(0.55, 0.88, 0.95, 0.48 * 0.65 * op), c(0.10, 0.50, 0.62, 0.48 * 0.85 * op)),
        )

        # 수중 기포 2단계 배치 색상
        self._bubble_colors = (
            c(0.85, 0.98, 1.0, 0.26 * op),
            c(0.85, 0.98, 1.0, 0.38 * op),
        )

    # ------------------------------------------------------------------------
    # 파도 높이 계산 (앞/뒷파도 모두 <= min(125.0, max_height) 엄수)
    # ------------------------------------------------------------------------
    def _col_index(self, x: float) -> int:
        idx = int((x - self.wall_left) / WAVE_BIN_WIDTH)
        if idx < 0:
            return 0
        if idx >= self.num_cols:
            return self.num_cols - 1
        return idx

    def _clamp_ocean_y(self, raw_y: float) -> float:
        top_limit = self.dock_bottom + self.max_water_height
        if raw_y < self.dock_bottom:
            return self.dock_bottom
        if raw_y > top_limit:
            return top_limit
        return raw_y

    def _surface_y_at_col(self, idx: int) -> float:
        if self.water_level <= 0.5:
            return self.dock_bottom
        t = self.elapsed_time
        ambient = (
            3.2 * math.sin(idx * 0.21 + t * 1.45)
            + 1.6 * math.cos(idx * 0.43 - t * 1.05)
            + 0.8 * math.sin(idx * 0.77 + t * 2.15)
        )
        amp_scale = min(1.0, self.water_level / 18.0)
        raw_y = self.dock_bottom + self.water_level + (self.wave_y[idx] + ambient) * amp_scale
        return self._clamp_ocean_y(raw_y)

    def _surface_y_at(self, x: float) -> float:
        return self._surface_y_at_col(self._col_index(x))

    def _back_wave_y_at_col(self, idx: int) -> float:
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

    def _splash_wave(
        self, x: float, velocity_impulse: float, splash_count: int = 2, ripple_size: float = 22.0
    ):
        idx = self._col_index(x)
        self.wave_vy[idx] += velocity_impulse
        if idx > 0:
            self.wave_vy[idx - 1] += velocity_impulse * 0.48
        if idx < self.num_cols - 1:
            self.wave_vy[idx + 1] += velocity_impulse * 0.48

        if self.water_level > 2.0:
            self.ripples.append(SurfaceRipple(x, max_rx=ripple_size))
            if len(self.ripples) > MAX_RIPPLES:
                del self.ripples[:-MAX_RIPPLES]

        sy = self._surface_y_at_col(idx)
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
        if len(self.splashes) > MAX_SPLASHES:
            del self.splashes[:-MAX_SPLASHES]

    # ------------------------------------------------------------------------
    # 생성 & 사용자 액션
    # ------------------------------------------------------------------------
    def spawn_rain(self, count: int = 1, x: float | None = None, y: float | None = None):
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
        if len(self.raindrops) > MAX_RAINDROPS:
            del self.raindrops[:-MAX_RAINDROPS]

    def _choose_fair_species(self) -> str:
        species = self.species_keys or ["sea_turtle", "sea_dolphin"]
        counts = {sp: 0 for sp in species}
        for c in self.creatures:
            if c.kind in counts:
                counts[c.kind] += 1
        min_count = min(counts.values())
        candidates = [sp for sp, cnt in counts.items() if cnt == min_count]
        return random.choice(candidates)

    def spawn_creature(self, x: float | None = None, y: float | None = None):
        if self.is_draining:
            return

        while len(self.creatures) >= self.max_creatures:
            oldest = self.creatures.pop(0)
            if oldest == self.dragged_creature:
                self.end_drag()
            try:
                self.space.remove(oldest.shape, oldest.body)
            except Exception:
                pass

        kind = self._choose_fair_species()
        profile = classify_sea_species(kind)
        if profile == "coral":
            radius = random.uniform(14.0, 17.5)
            mass = 2.2
        elif profile == "starfish":
            radius = random.uniform(16.0, 20.0)
            mass = 1.8
        elif profile == "jellyfish":
            radius = random.uniform(12.5, 15.5)
            mass = 1.3
        elif profile == "seahorse":
            radius = random.uniform(12.0, 15.0)
            mass = 1.4
        elif profile == "turtle":
            radius = random.uniform(15.0, 18.5)
            mass = 1.5
        else:
            radius = random.uniform(17.5, 21.5)
            mass = 1.8

        if x is None:
            margin = radius + 42.0
            x = random.uniform(self.wall_left + margin, self.wall_right - margin)
        if y is None:
            y = min(
                self.screen_top - 40.0,
                self.dock_bottom + self.target_water_level + random.uniform(110.0, 190.0),
            )

        body = pymunk.Body(mass, float("inf"))
        body.position = (x, y)
        if profile in ("coral", "starfish"):
            body.velocity = (0.0, random.uniform(-45.0, -15.0))
        else:
            body.velocity = (random.uniform(-35.0, 35.0), random.uniform(-55.0, -10.0))

        shape = pymunk.Circle(body, radius * 0.62)
        shape.elasticity = 0.45
        shape.friction = 0.25
        shape.filter = pymunk.ShapeFilter(group=1)
        self.space.add(body, shape)

        self.creatures.append(SeaCreature(body, shape, radius, kind))

    def on_key_normal(self):
        self.cancel_idle_clear()
        self.spawn_rain(count=1)

    def on_key_enter(self):
        self.cancel_idle_clear()
        self.spawn_creature()

    def on_trigger_click(self):
        self.cancel_idle_clear()
        self.spawn_rain(count=6)

    def on_trigger_double_click(self, tx: float, ty: float):
        self.cancel_idle_clear()
        self.spawn_creature()

    def on_menu_primary(self):
        self.cancel_idle_clear()
        self.spawn_rain(count=10)

    def on_menu_secondary(self):
        self.cancel_idle_clear()
        self.spawn_creature()

    def trigger_clear(self, idle: bool = False):
        if self.water_level <= 0.5 and not self.creatures and not self.raindrops:
            return
        if self.is_draining:
            return
        self.end_drag()
        self.is_draining = True
        self.is_idle_drain = idle
        self.drain_speed = 26.0 if idle else 170.0
        self.target_water_level = 0.0
        self.raindrops.clear()

    def cancel_idle_clear(self):
        if self.is_draining and self.is_idle_drain:
            self.is_draining = False
            self.is_idle_drain = False
            self.target_water_level = self.water_level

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

    def has_content(self) -> bool:
        return (
            self.water_level > 0.5
            or self.target_water_level > 0.5
            or bool(self.creatures)
            or bool(self.raindrops)
            or bool(self.splashes)
            or bool(self.ripples)
            or bool(self.bubbles)
        )

    # ------------------------------------------------------------------------
    # 마우스 상호작용 (뷰 로컬 좌표)
    # ------------------------------------------------------------------------
    def _find_creature_at(self, x: float, y: float, radius: float = 6.0) -> SeaCreature | None:
        if not self.creatures:
            return None
        info = self.space.point_query_nearest((x, y), radius, pymunk.ShapeFilter())
        if info is None or info.shape is None:
            return None
        for c in self.creatures:
            if c.shape == info.shape:
                return c
        return None

    def hit_test(self, x: float, y: float, radius: float = 6.0) -> bool:
        return self._find_creature_at(x, y, radius=radius) is not None

    def begin_drag(self, x: float, y: float) -> bool:
        c = self._find_creature_at(x, y, radius=8.0)
        if c is None:
            return False
        self.cancel_idle_clear()
        self.mouse_body.position = (x, y)
        self.mouse_body.velocity = (0.0, 0.0)
        self.drag_joint = pymunk.PivotJoint(
            self.mouse_body, c.body, (0, 0), c.body.world_to_local((x, y))
        )
        self.drag_joint.max_force = 35000.0
        self.drag_joint.error_bias = (1.0 - 0.15) ** 60
        self.space.add(self.drag_joint)
        self.dragged_creature = c
        self.drag_velocity = (0.0, 0.0)
        return True

    def update_drag(self, x: float, y: float, vx: float, vy: float):
        if self.drag_joint is None:
            return
        cvx = max(-1600.0, min(1600.0, vx))
        cvy = max(-1600.0, min(1600.0, vy))
        self.drag_velocity = (cvx, cvy)
        self.mouse_body.position = (x, y)
        self.mouse_body.velocity = (cvx * 0.6, cvy * 0.6)

    def end_drag(self):
        if self.drag_joint is not None:
            if self.dragged_creature is not None:
                self.dragged_creature.body.velocity = (
                    self.drag_velocity[0] * 0.78,
                    self.drag_velocity[1] * 0.78,
                )
            try:
                self.space.remove(self.drag_joint)
            except Exception:
                pass
            self.drag_joint = None
            self.dragged_creature = None

    def is_dragging(self) -> bool:
        return self.drag_joint is not None

    def reset_mouse_tracking(self):
        self.prev_mouse = None
        self.mouse_in_water = False

    def on_mouse_move(self, mx: float, my: float, dt: float):
        if self.prev_mouse is None:
            self.prev_mouse = (mx, my)
            return

        prev_x, prev_y = self.prev_mouse
        dx = mx - prev_x
        dy = my - prev_y
        self.prev_mouse = (mx, my)

        if self.drag_joint is not None or self.water_level <= 4.0:
            return

        safe_dt = max(1.0 / 120.0, min(0.1, dt))
        speed = math.hypot(dx, dy) / safe_dt
        if speed < WIND_MIN_SPEED:
            return

        sy = self._surface_y_at(mx)
        if not (self.dock_bottom - 8.0 <= my <= sy + 36.0):
            self.mouse_in_water = False
            return

        now = time.time()
        entered_now = not self.mouse_in_water
        self.mouse_in_water = True

        # 60FPS 기준 변위로 정규화하여 30FPS/60FPS 모두 동일한 파도 감각 유지
        norm = (1.0 / 60.0) / safe_dt
        ndx = dx * norm
        ndy = dy * norm

        c0 = self._col_index(prev_x)
        c1 = self._col_index(mx)
        lo, hi = (c0, c1) if c0 <= c1 else (c1, c0)

        base_impulse = max(-140.0, min(140.0, ndy * 2.2 - abs(ndx) * 1.35))
        wave_vy = self.wave_vy
        n_cols = self.num_cols
        for col in range(max(0, lo - 2), min(n_cols, hi + 3)):
            if lo <= col <= hi:
                weight = 1.0
            else:
                dist = (lo - col) if col < lo else (col - hi)
                weight = 0.55 if dist == 1 else 0.25
            wave_vy[col] += base_impulse * weight

        if entered_now or (now - self.last_ripple_time >= 0.22 and speed >= 260.0):
            self.last_ripple_time = now
            self.ripples.append(SurfaceRipple(mx, max_rx=32.0))
            if len(self.ripples) > MAX_RIPPLES:
                del self.ripples[:-MAX_RIPPLES]

        drop_count = 3 if entered_now else (2 if speed >= 340.0 else 1)
        for _ in range(drop_count):
            self.splashes.append(
                SplashDrop(
                    mx + random.uniform(-6.0, 6.0),
                    sy + 1.5,
                    vx=max(-160.0, min(160.0, ndx * 4.5 + random.uniform(-45.0, 45.0))),
                    vy=random.uniform(55.0, 145.0),
                    radius=random.uniform(1.4, 2.4),
                )
            )
        if len(self.splashes) > MAX_SPLASHES:
            del self.splashes[:-MAX_SPLASHES]

    # ------------------------------------------------------------------------
    # 물리 스텝 & 활동 상태 / Dirty Rects
    # ------------------------------------------------------------------------
    def _update_waves(self, dt: float):
        if self.is_draining:
            self.water_level = max(0.0, self.water_level - self.drain_speed * dt)
            if self.water_level <= 0.5:
                self._finish_drain()
                return
        else:
            diff = self.target_water_level - self.water_level
            if abs(diff) > 1e-4:
                self.water_level += diff * min(1.0, dt * 4.5)

        if self.water_level <= 0.5:
            return

        wave_y = self.wave_y
        wave_vy = self.wave_vy
        n = self.num_cols
        left_deltas = self._left_deltas
        right_deltas = self._right_deltas

        tension = 105.0
        damping = 4.6
        spread = 0.22

        for i in range(n):
            wy = wave_y[i]
            wvy = wave_vy[i]
            wvy += (-tension * wy - damping * wvy) * dt
            wave_vy[i] = wvy
            wave_y[i] = wy + wvy * dt

        n_m1 = n - 1
        for _ in range(2):
            left_deltas[0] = 0.0
            right_deltas[n_m1] = 0.0
            for i in range(n):
                wy = wave_y[i]
                if i > 0:
                    ld = spread * (wy - wave_y[i - 1])
                    left_deltas[i] = ld
                    wave_vy[i - 1] += ld * 11.0
                if i < n_m1:
                    rd = spread * (wy - wave_y[i + 1])
                    right_deltas[i] = rd
                    wave_vy[i + 1] += rd * 11.0
            for i in range(n):
                if i > 0:
                    wave_y[i - 1] += left_deltas[i]
                if i < n_m1:
                    wave_y[i + 1] += right_deltas[i]

        for i in range(n):
            wy = wave_y[i]
            if wy > 14.0:
                wave_y[i] = 14.0
            elif wy < -14.0:
                wave_y[i] = -14.0

    def _update_rain_and_effects(self, dt: float):
        if self.raindrops:
            alive_rain = []
            dock_min = self.dock_bottom - 20.0
            for r in self.raindrops:
                r.age += dt
                if r.age >= RAINDROP_MAX_AGE:
                    continue
                r.x += r.vx * dt
                r.vy -= 520.0 * dt
                r.y += r.vy * dt

                sy = self._surface_y_at(r.x)
                if r.y <= sy + 2.0:
                    if not self.is_draining:
                        self.target_water_level = min(
                            self.max_mean_level,
                            self.target_water_level + RAIN_RISE_PER_DROP,
                        )
                        self._splash_wave(r.x, -56.0, splash_count=2, ripple_size=20.0)
                    continue

                if r.y > dock_min:
                    alive_rain.append(r)
            self.raindrops = alive_rain

        if self.splashes:
            alive_splashes = []
            dock_b = self.dock_bottom
            for s in self.splashes:
                s.age += dt
                if s.age >= SPLASH_MAX_AGE:
                    continue
                s.x += s.vx * dt
                s.vy -= 460.0 * dt
                s.y += s.vy * dt
                s.alpha -= 1.6 * dt
                if s.alpha > 0.04 and s.y > dock_b:
                    alive_splashes.append(s)
            self.splashes = alive_splashes

        if self.ripples:
            alive_ripples = []
            for rp in self.ripples:
                rp.age += dt
                if rp.age < rp.duration:
                    alive_ripples.append(rp)
            self.ripples = alive_ripples

        if self.bubbles:
            alive_bubbles = []
            t = self.elapsed_time
            for b in self.bubbles:
                b.age += dt
                if b.age >= BUBBLE_MAX_AGE:
                    continue
                b.y += b.vy * dt
                b.x += math.sin(t * 4.2 + b.wobble_phase) * 11.0 * dt
                if b.y < self._surface_y_at(b.x) - 3.0:
                    alive_bubbles.append(b)
            self.bubbles = alive_bubbles

    def _update_creatures(self, dt: float):
        if not self.creatures:
            return
        now = time.time()
        t = self.elapsed_time
        dock_b = self.dock_bottom
        w_left = self.wall_left
        w_right = self.wall_right
        water_lvl = self.water_level

        for c in self.creatures:
            body = c.body
            cx, cy = body.position
            sy = self._surface_y_at(cx)

            if water_lvl > 2.0:
                raw_sub = (sy - (cy - c.radius * 0.55)) / (c.radius * 1.1)
                c.submersion = 0.0 if raw_sub < 0.0 else (1.0 if raw_sub > 1.0 else raw_sub)
            else:
                c.submersion = 0.0

            vx, vy = body.velocity
            speed_mag = math.hypot(vx, vy)
            profile = c.profile
            if profile in ("coral", "starfish"):
                anim_boost = 1.0
            else:
                anim_boost = 0.75 + min(0.85, speed_mag / 95.0)
            c.anim_phase = (c.anim_phase + dt * c.stroke_freq * anim_boost) % math.tau

            if c == self.dragged_creature:
                if profile in ("coral", "starfish"):
                    c.visual_tilt = 0.0
                continue

            is_submerged = c.submersion > 0.18
            near_floor = cy <= dock_b + c.radius * 1.35

            if is_submerged and not c.in_water and vy < -70.0:
                self._splash_wave(cx, -120.0, splash_count=3, ripple_size=30.0)
            if not is_submerged and c.in_water and vy > 75.0:
                self._splash_wave(cx, 75.0, splash_count=2, ripple_size=24.0)
            c.in_water = is_submerged

            # ----------------------------------------------------------------
            # 바닥 정착형: 산호(coral) & 불가사리(starfish)
            # ----------------------------------------------------------------
            if profile in ("coral", "starfish"):
                c.visual_tilt = 0.0
                rest_y = dock_b + c.radius * (0.65 if profile == "coral" else 0.55)
                if cx < w_left + c.radius:
                    body.position = (w_left + c.radius, cy)
                    vx = max(0.0, vx)
                elif cx > w_right - c.radius:
                    body.position = (w_right - c.radius, cy)
                    vx = min(0.0, vx)

                if is_submerged:
                    # 물속에서 부드럽게 가라앉아 바닥에 안착 (떠오르거나 헤엄치지 않음)
                    body.velocity = (vx * 0.80, max(-90.0, vy * 0.88))
                    if cy > rest_y + 2.0:
                        # 중력을 부드럽게 완화해 천천히 착지
                        body.apply_force_at_local_point((0.0, -GRAVITY * 0.72 * body.mass), (0.0, 0.0))
                    else:
                        # 바닥 안착 유지
                        hold_force = (-GRAVITY + (rest_y - cy) * 14.0) * body.mass
                        body.apply_force_at_local_point((0.0, hold_force), (0.0, 0.0))
                        body.velocity = (body.velocity.x * 0.72, body.velocity.y * 0.75)

                    if profile == "coral" and now >= c.next_bubble_time:
                        c.next_bubble_time = now + random.uniform(3.5, 8.0)
                        self.bubbles.append(Bubble(cx + random.uniform(-8, 8), cy + c.radius * 0.35))
                        if len(self.bubbles) > MAX_BUBBLES:
                            del self.bubbles[:-MAX_BUBBLES]
                elif near_floor:
                    body.velocity = (vx * 0.75, vy * 0.85)
                continue

            # ----------------------------------------------------------------
            # 유영형 / 부유형: 화면 양끝 밖 자연 전환
            # ----------------------------------------------------------------
            off_margin = c.radius * 2.1
            if cx < w_left - off_margin and c.swim_dir < 0:
                c.swim_dir = 1.0
                c.facing_right = True
                c.depth_ratio = random.uniform(0.26, 0.72)
                body.velocity = (abs(vx) * 0.5, 0.0)
            elif cx > w_right + off_margin and c.swim_dir > 0:
                c.swim_dir = -1.0
                c.facing_right = False
                c.depth_ratio = random.uniform(0.26, 0.72)
                body.velocity = (-abs(vx) * 0.5, 0.0)

            # ----------------------------------------------------------------
            # 몽환적 수직 부유형: 해파리(jellyfish) & 해마(seahorse)
            # ----------------------------------------------------------------
            if profile == "jellyfish":
                if is_submerged:
                    base_target = dock_b + max(
                        c.radius * 0.70,
                        min(water_lvl - c.radius * 0.75, water_lvl * c.depth_ratio),
                    )
                    # 수축 펄스 시 위로 부드럽게 상승 -> 천천히 하강하는 몽환적 유영
                    pulse = math.sin(c.anim_phase)
                    bob_amp = min(16.0, max(3.0, water_lvl * 0.25))
                    target_y = base_target + pulse * bob_amp
                    buoyancy_force = (-GRAVITY + (target_y - cy) * 6.5) * body.mass
                    if pulse > 0.2:
                        buoyancy_force += (pulse - 0.2) * 95.0 * body.mass
                    body.apply_force_at_local_point((0.0, buoyancy_force), (0.0, 0.0))
                    body.velocity = (body.velocity.x * 0.96, body.velocity.y * 0.92)
                    drift_force = c.swim_dir * c.swim_speed * body.mass * 1.4
                    body.apply_force_at_local_point((drift_force, 0.0), (0.0, 0.0))
                elif near_floor:
                    body.velocity = (body.velocity.x * 0.92, body.velocity.y)
                    body.apply_force_at_local_point(
                        (c.swim_dir * c.swim_speed * body.mass * 1.1, 0.0), (0.0, 0.0)
                    )

                vx, _ = body.velocity
                target_tilt = max(-0.10, min(0.10, -vx * 0.002 + math.sin(t * 0.9 + c.phase) * 0.04))
                c.visual_tilt += (target_tilt - c.visual_tilt) * min(1.0, dt * 5.0)
                continue

            if profile == "seahorse":
                if is_submerged:
                    base_target = dock_b + max(
                        c.radius * 0.70,
                        min(water_lvl - c.radius * 0.75, water_lvl * c.depth_ratio),
                    )
                    bob_amp = min(9.0, max(2.5, water_lvl * 0.18))
                    target_y = base_target + math.sin(t * 1.3 + c.phase) * bob_amp
                    buoyancy_force = (-GRAVITY + (target_y - cy) * 8.5) * body.mass
                    body.apply_force_at_local_point((0.0, buoyancy_force), (0.0, 0.0))
                    body.velocity = (body.velocity.x * 0.955, body.velocity.y * 0.93)
                    drift_force = c.swim_dir * c.swim_speed * body.mass * 1.6
                    body.apply_force_at_local_point((drift_force, 0.0), (0.0, 0.0))

                    if now >= c.next_bubble_time:
                        c.next_bubble_time = now + random.uniform(3.2, 7.0)
                        self.bubbles.append(Bubble(cx + random.uniform(-4, 4), cy + c.radius * 0.35))
                        if len(self.bubbles) > MAX_BUBBLES:
                            del self.bubbles[:-MAX_BUBBLES]
                elif near_floor:
                    body.velocity = (body.velocity.x * 0.92, body.velocity.y)
                    body.apply_force_at_local_point(
                        (c.swim_dir * c.swim_speed * body.mass * 1.2, 0.0), (0.0, 0.0)
                    )

                vx, _ = body.velocity
                nod = math.sin(c.anim_phase) * 0.04
                target_tilt = max(-0.12, min(0.12, -vx * 0.0018 + nod))
                c.visual_tilt += (target_tilt - c.visual_tilt) * min(1.0, dt * 6.0)
                continue

            # ----------------------------------------------------------------
            # 일반 유영형: 바다거북(turtle) & 돌고래/물고기(swimmer)
            # ----------------------------------------------------------------
            is_turtle = profile == "turtle"
            if is_turtle:
                s_val = 0.5 + 0.5 * math.sin(c.anim_phase)
                stroke_power = 0.22 + 1.65 * (s_val ** 2.2)
                arc_amp = 10.5
            else:
                stroke_power = 0.60 + 0.75 * (0.5 + 0.5 * math.sin(c.anim_phase))
                arc_amp = 15.0

            if is_submerged:
                base_target = dock_b + max(
                    c.radius * 0.65,
                    min(water_lvl - c.radius * 0.70, water_lvl * c.depth_ratio),
                )
                usable_amp = min(arc_amp, max(2.5, water_lvl * 0.22))
                swim_arc = math.sin(t * 1.15 + c.phase) * usable_amp
                if is_turtle:
                    # 앞지느러미 아래로 젓는 박자에 맞춘 은은한 양력(상승-활강 리듬)
                    swim_arc += math.sin(c.anim_phase) * min(4.5, usable_amp * 0.45)
                target_y = base_target + swim_arc

                buoyancy_force = (-GRAVITY + (target_y - cy) * 9.5) * body.mass
                body.apply_force_at_local_point((0.0, buoyancy_force), (0.0, 0.0))

                body.velocity = (body.velocity.x * 0.965, body.velocity.y * 0.935)

                if (
                    "dolphin" in c.kind.lower()
                    and now >= c.next_breach_time
                    and water_lvl >= 34.0
                    and (w_left + 140.0 < cx < w_right - 140.0)
                ):
                    c.next_breach_time = now + random.uniform(12.0, 24.0)
                    body.apply_impulse_at_local_point(
                        (c.swim_dir * 65.0 * body.mass, 215.0 * body.mass), (0.0, 0.0)
                    )

                if now >= c.next_bubble_time:
                    c.next_bubble_time = now + random.uniform(2.6, 6.2)
                    self.bubbles.append(Bubble(cx + random.uniform(-6, 6), cy + c.radius * 0.3))
                    if len(self.bubbles) > MAX_BUBBLES:
                        del self.bubbles[:-MAX_BUBBLES]

            if is_submerged or near_floor:
                speed_scale = 2.0 if is_submerged else 1.35
                if not is_submerged:
                    body.velocity = (body.velocity.x * 0.95, body.velocity.y)
                horiz_force = c.swim_dir * c.swim_speed * stroke_power * body.mass * speed_scale
                body.apply_force_at_local_point((horiz_force, 0.0), (0.0, 0.0))

            vx, vy = body.velocity
            max_tilt = 0.26 if is_turtle else 0.42
            raw_tilt = math.atan2(vy, max(32.0, abs(vx) * 1.25))
            nod = math.cos(c.anim_phase) * (0.065 if is_turtle else 0.03)
            target_tilt = max(-max_tilt, min(max_tilt, raw_tilt + nod))
            c.visual_tilt += (target_tilt - c.visual_tilt) * min(1.0, dt * 7.5)

    def step(self, dt: float):
        self.elapsed_time += dt
        self._update_waves(dt)
        self._update_rain_and_effects(dt)
        self._update_creatures(dt)
        if self.creatures or self.drag_joint is not None:
            self.space.step(dt)

    def activity_level(self) -> str:
        if self._force_full_redraw:
            return "active"
        if (
            not self.is_draining
            and self.water_level <= 0.5
            and self.target_water_level <= 0.5
            and not self.creatures
            and not self.raindrops
            and not self.splashes
            and not self.ripples
            and not self.bubbles
            and self.drag_joint is None
        ):
            return "static"

        if (
            self.is_draining
            or self.drag_joint is not None
            or self.raindrops
            or self.splashes
            or self.ripples
            or abs(self.target_water_level - self.water_level) > 0.3
        ):
            return "active"

        for c in self.creatures:
            if not c.in_water:
                if c.profile not in ("coral", "starfish") or abs(c.body.velocity.y) > 5.0:
                    return "active"

        for vy in self.wave_vy:
            if vy > 1.5 or vy < -1.5:
                return "active"
        for wy in self.wave_y:
            if wy > 0.8 or wy < -0.8:
                return "active"

        return "calm"

    def dirty_rects(self) -> list[tuple[float, float, float, float]] | None:
        if self._force_full_redraw:
            self._force_full_redraw = False
            return None

        if self.activity_level() == "static":
            return []

        rects: list[tuple[float, float, float, float]] = []
        water_top = self.dock_bottom

        if self.water_level > 0.5 or self.ripples:
            strip_h = min(self.max_water_height + 10.0, self.water_level + 26.0)
            water_top = self.dock_bottom + strip_h
            rects.append((self.wall_left, self.dock_bottom, self.ocean_width, strip_h))

        # 수면 스트립 밖으로 나간 생물만 개별 rect 추가
        for c in self.creatures:
            cx, cy = c.body.position
            pad = c.radius + 8.0
            if cy + pad > water_top or self.water_level <= 0.5:
                rects.append((cx - pad, cy - pad, pad * 2.0, pad * 2.0))

        # 수면 스트립 위로 튄 물보라
        if self.splashes:
            min_x = 1e9
            min_y = 1e9
            max_x = -1e9
            max_y = -1e9
            found = False
            for s in self.splashes:
                if s.y + s.radius + 3.0 > water_top:
                    found = True
                    r = s.radius + 3.0
                    if s.x - r < min_x:
                        min_x = s.x - r
                    if s.y - r < min_y:
                        min_y = s.y - r
                    if s.x + r > max_x:
                        max_x = s.x + r
                    if s.y + r > max_y:
                        max_y = s.y + r
            if found:
                rects.append((min_x, min_y, max_x - min_x, max_y - min_y))

        # 빗방울
        n_rain = len(self.raindrops)
        if n_rain > 0:
            if n_rain <= 16:
                for r in self.raindrops:
                    s = r.scale
                    rects.append((r.x - 7.0 * s, r.y - 7.0 * s, 14.0 * s, 20.0 * s))
            else:
                min_x = min(r.x for r in self.raindrops) - 10.0
                min_y = min(r.y for r in self.raindrops) - 10.0
                max_x = max(r.x for r in self.raindrops) + 10.0
                max_y = max(r.y for r in self.raindrops) + 14.0
                rects.append((min_x, min_y, max_x - min_x, max_y - min_y))

        return rects

    # ------------------------------------------------------------------------
    # 렌더링 (배치 경로 + 캐시 색상/그라데이션 + dirty_rect 클리핑)
    # ------------------------------------------------------------------------
    def draw(self, dirty_rect, opacity: float):
        op = max(0.0, min(1.0, float(opacity)))
        if op <= 0.005:
            return
        self._ensure_color_cache(op)

        drect = _unpack_rect(dirty_rect)
        water_band_h = min(self.max_water_height + 12.0, self.water_level + 28.0)
        draw_water = self.water_level > 0.5 and (
            drect is None
            or _rects_intersect(
                drect[0], drect[1], drect[2], drect[3],
                self.wall_left, self.dock_bottom, self.ocean_width, water_band_h,
            )
        )

        # 1) 뒷쪽 깊이감 물결 레이어
        if draw_water:
            self._draw_back_ocean()

        # 2) 수중 기포 & 잠긴 바다생물
        if draw_water and self.bubbles:
            self._draw_bubbles(drect)
        if self.creatures:
            for c in self.creatures:
                if c.submersion >= 0.4:
                    self._draw_creature(c, op, drect)

        # 3) 앞쪽 맑은 청록 바다 + 수중 카우스틱 + 물결 각도 윤슬 + 수면 잔물결
        if draw_water:
            self._draw_front_ocean_and_lighting()

        # 4) 수면 위(또는 드래그 중) 바다생물
        if self.creatures:
            for c in self.creatures:
                if c.submersion < 0.4:
                    self._draw_creature(c, op, drect)

        # 5) 투명 빗방울 & 작은 물보라
        if self.raindrops:
            self._draw_raindrops(drect)
        if self.splashes:
            self._draw_splashes(drect)

    def _build_smooth_wave_path(self, pts, close_to_bottom: bool = True):
        path = NSBezierPath.bezierPath()
        if close_to_bottom:
            path.moveToPoint_(NSMakePoint(self.wall_left, self.dock_bottom))
            path.lineToPoint_(NSMakePoint(pts[0][0], pts[0][1]))
        else:
            path.moveToPoint_(NSMakePoint(pts[0][0], pts[0][1]))

        for i in range(1, len(pts) - 1):
            px, py = pts[i]
            nx, ny = pts[i + 1]
            path.curveToPoint_controlPoint1_controlPoint2_(
                NSMakePoint((px + nx) * 0.5, (py + ny) * 0.5),
                NSMakePoint(px, py),
                NSMakePoint(px, py),
            )

        path.lineToPoint_(NSMakePoint(pts[-1][0], pts[-1][1]))
        if close_to_bottom:
            path.lineToPoint_(NSMakePoint(self.wall_right, self.dock_bottom))
            path.closePath()
        return path

    def _draw_back_ocean(self):
        w_left = self.wall_left
        w_right = self.wall_right
        pts = [
            (min(w_right, w_left + i * WAVE_BIN_WIDTH), self._back_wave_y_at_col(i))
            for i in range(self.num_cols)
        ]
        path = self._build_smooth_wave_path(pts, close_to_bottom=True)
        self._back_grad.drawInBezierPath_angle_(path, 90.0)

    def _draw_front_ocean_and_lighting(self):
        w_left = self.wall_left
        w_right = self.wall_right
        pts = [
            (min(w_right, w_left + i * WAVE_BIN_WIDTH), self._surface_y_at_col(i))
            for i in range(self.num_cols)
        ]
        fill_path = self._build_smooth_wave_path(pts, close_to_bottom=True)
        self._front_grad.drawInBezierPath_angle_(fill_path, 90.0)

        if self.water_level >= 10.0:
            ctx = NSGraphicsContext.currentContext()
            ctx.saveGraphicsState()
            fill_path.addClip()
            self._draw_underwater_caustics(pts)
            ctx.restoreGraphicsState()

        self._draw_surface_glint(pts)
        if self.ripples:
            self._draw_surface_ripples()

    def _draw_underwater_caustics(self, surface_pts):
        t = self.elapsed_time
        base_y = self.dock_bottom
        span = self.ocean_width
        w_left = self.wall_left

        # A) 사선 수중 빛줄기 4줄 (캐시된 3단계 색상)
        beam_colors = self._beam_colors
        for b in range(4):
            bx = w_left + ((b + 0.35) * 0.25) * span + math.sin(t * 0.45 + b * 1.9) * 38.0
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

            shimmer = 0.5 + 0.5 * math.sin(t * 1.1 + b * 2.3)
            tier = 0 if shimmer < 0.33 else (1 if shimmer < 0.67 else 2)
            beam_colors[tier].setFill()
            beam.fill()

        # B) 수중 카우스틱 리본 2겹 (캐시 색상 사용)
        wave_y = self.wave_y
        layers = (
            (0.68, 4.2, self._caustic_glow_0, 1.3, self._caustic_core_0, 0.32, 1.55, 0.0),
            (0.36, 5.0, self._caustic_glow_1, 1.6, self._caustic_core_1, 0.25, -1.15, 2.2),
        )
        n_pts = len(surface_pts)
        for depth_ratio, glow_w, glow_c, core_w, core_c, freq, speed, phase in layers:
            cpath = NSBezierPath.bezierPath()
            started = False
            for i in range(0, n_pts, 2):
                x, sy = surface_pts[i]
                local_depth = sy - base_y
                if local_depth < 8.0:
                    continue
                undulate = math.sin(i * freq + t * speed + phase) * (local_depth * 0.09)
                cy = base_y + local_depth * depth_ratio + undulate + wave_y[i] * 0.135
                pt = NSMakePoint(x, cy)
                if not started:
                    cpath.moveToPoint_(pt)
                    started = True
                else:
                    cpath.lineToPoint_(pt)
            if started:
                glow_c.setStroke()
                cpath.setLineWidth_(glow_w)
                cpath.stroke()
                core_c.setStroke()
                cpath.setLineWidth_(core_w)
                cpath.stroke()

    def _draw_surface_glint(self, pts):
        """물결 각도 기반 윤슬을 최대 3개의 공유 NSBezierPath(low/mid/high)로 배치 렌더링합니다."""
        t = self.elapsed_time
        mean_y = self.dock_bottom + self.water_level

        # 1) 얇은 청록 수면선
        soft_edge = self._build_smooth_wave_path(pts, close_to_bottom=False)
        self._surface_edge_color.setStroke()
        soft_edge.setLineWidth_(1.1)
        soft_edge.stroke()

        # 2) 윤슬 3단계 배치 (최대 3개 NSBezierPath, 6회 stroke)
        tier_paths = [None, None, None]
        for i in range(len(pts) - 1):
            x0, y0 = pts[i]
            x1, y1 = pts[i + 1]
            dx = x1 - x0
            if dx < 1.0:
                dx = 1.0
            slope = (y1 - y0) / dx
            y_mid = (y0 + y1) * 0.5

            crest_boost = (y_mid - mean_y + 2.5) / 7.5
            if crest_boost < 0.0:
                crest_boost = 0.0
            elif crest_boost > 1.0:
                crest_boost = 1.0

            angle_catch = 1.0 - abs(slope - 0.08) * 3.8
            if angle_catch <= 0.0:
                continue

            shimmer = 0.5 + 0.5 * math.sin(i * 0.72 + t * 2.3) * math.cos(i * 0.31 - t * 1.4)
            glint = angle_catch * (0.35 + 0.65 * crest_boost) * shimmer
            if glint < 0.22:
                continue

            tier = 0 if glint < 0.45 else (1 if glint < 0.72 else 2)
            p = tier_paths[tier]
            if p is None:
                p = NSBezierPath.bezierPath()
                tier_paths[tier] = p
            p.moveToPoint_(NSMakePoint(x0, y0))
            p.lineToPoint_(NSMakePoint(x1, y1))

        tiers = self._glint_tiers
        for tier in range(3):
            p = tier_paths[tier]
            if p is None:
                continue
            glow_c, glow_w, core_c, core_w = tiers[tier]
            glow_c.setStroke()
            p.setLineWidth_(glow_w)
            p.stroke()
            core_c.setStroke()
            p.setLineWidth_(core_w)
            p.stroke()

    def _draw_surface_ripples(self):
        shadow_paths = [None, None, None]
        light_paths = [None, None, None]

        for rp in self.ripples:
            prog = rp.age / rp.duration
            rx = 5.0 + rp.max_rx * prog
            ry = max(1.6, rx * 0.18)
            fade = (1.0 - prog) * (1.0 - prog)
            if 0.46 * fade <= 0.02:
                continue
            sy = self._surface_y_at(rp.x)
            tier = 0 if fade < 0.33 else (1 if fade < 0.67 else 2)

            sp = shadow_paths[tier]
            if sp is None:
                sp = NSBezierPath.bezierPath()
                shadow_paths[tier] = sp
            sp.appendBezierPathWithOvalInRect_(
                NSMakeRect(rp.x - rx, sy - ry * 0.6 - 0.8, rx * 2.0, ry * 2.0)
            )

            lp = light_paths[tier]
            if lp is None:
                lp = NSBezierPath.bezierPath()
                light_paths[tier] = lp
            lp.appendBezierPathWithOvalInRect_(
                NSMakeRect(rp.x - rx, sy - ry * 0.6 + 0.5, rx * 2.0, ry * 2.0)
            )

        tiers = self._ripple_tiers
        for tier in range(3):
            sp = shadow_paths[tier]
            if sp is not None:
                tiers[tier][0].setStroke()
                sp.setLineWidth_(1.1)
                sp.stroke()
            lp = light_paths[tier]
            if lp is not None:
                tiers[tier][1].setStroke()
                lp.setLineWidth_(0.9)
                lp.stroke()

    def _draw_creature(self, c: SeaCreature, opacity: float, drect):
        x, y = c.body.position
        r = c.radius
        if drect is not None:
            pad = r + 4.0
            if not _rects_intersect(
                drect[0], drect[1], drect[2], drect[3],
                x - pad, y - pad, pad * 2.0, pad * 2.0,
            ):
                return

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
        submerged_alpha = (0.94 - (c.submersion * 0.11)) * drain_fade * opacity
        img.drawInRect_fromRect_operation_fraction_(
            NSMakeRect(-r, -r, r * 2.0, r * 2.0), NSZeroRect, 2, submerged_alpha
        )
        ctx.restoreGraphicsState()

    def _draw_raindrops(self, drect):
        drops_path = NSBezierPath.bezierPath()
        spec_path = NSBezierPath.bezierPath()
        any_drawn = False

        for r in self.raindrops:
            px, py, s = r.x, r.y, r.scale
            if drect is not None:
                if not _rects_intersect(
                    drect[0], drect[1], drect[2], drect[3],
                    px - 6.0 * s, py - 6.0 * s, 12.0 * s, 18.0 * s,
                ):
                    continue
            any_drawn = True
            drops_path.moveToPoint_(NSMakePoint(px, py + 10.0 * s))
            drops_path.curveToPoint_controlPoint1_controlPoint2_(
                NSMakePoint(px, py - 4.5 * s),
                NSMakePoint(px + 4.4 * s, py + 1.2 * s),
                NSMakePoint(px + 4.1 * s, py - 4.5 * s),
            )
            drops_path.curveToPoint_controlPoint1_controlPoint2_(
                NSMakePoint(px, py + 10.0 * s),
                NSMakePoint(px - 4.1 * s, py - 4.5 * s),
                NSMakePoint(px - 4.4 * s, py + 1.2 * s),
            )
            drops_path.closePath()
            spec_path.appendBezierPathWithOvalInRect_(
                NSMakeRect(px - 1.4 * s, py - 1.1 * s, 1.4 * s, 2.6 * s)
            )

        if not any_drawn:
            return
        self._rain_fill.setFill()
        drops_path.fill()
        self._rain_stroke.setStroke()
        drops_path.setLineWidth_(0.85)
        drops_path.stroke()
        self._rain_spec.setFill()
        spec_path.fill()

    def _draw_splashes(self, drect):
        tier_paths = [None, None, None]
        for s in self.splashes:
            rad = s.radius
            if drect is not None:
                if not _rects_intersect(
                    drect[0], drect[1], drect[2], drect[3],
                    s.x - rad - 1.0, s.y - rad - 1.0, rad * 2.0 + 2.0, rad * 2.0 + 2.0,
                ):
                    continue
            tier = 0 if s.alpha < 0.22 else (1 if s.alpha < 0.38 else 2)
            p = tier_paths[tier]
            if p is None:
                p = NSBezierPath.bezierPath()
                tier_paths[tier] = p
            p.appendBezierPathWithOvalInRect_(
                NSMakeRect(s.x - rad, s.y - rad, rad * 2.0, rad * 2.0)
            )

        tiers = self._splash_tiers
        for tier in range(3):
            p = tier_paths[tier]
            if p is None:
                continue
            tiers[tier][0].setFill()
            p.fill()
            tiers[tier][1].setStroke()
            p.setLineWidth_(0.8)
            p.stroke()

    def _draw_bubbles(self, drect):
        paths = [None, None]
        for b in self.bubbles:
            rad = b.radius
            if drect is not None:
                if not _rects_intersect(
                    drect[0], drect[1], drect[2], drect[3],
                    b.x - rad - 1.0, b.y - rad - 1.0, rad * 2.0 + 2.0, rad * 2.0 + 2.0,
                ):
                    continue
            tier = 0 if b.alpha < 0.32 else 1
            p = paths[tier]
            if p is None:
                p = NSBezierPath.bezierPath()
                paths[tier] = p
            p.appendBezierPathWithOvalInRect_(
                NSMakeRect(b.x - rad, b.y - rad, rad * 2.0, rad * 2.0)
            )

        for tier in range(2):
            p = paths[tier]
            if p is None:
                continue
            self._bubble_colors[tier].setStroke()
            p.setLineWidth_(0.85)
            p.stroke()
