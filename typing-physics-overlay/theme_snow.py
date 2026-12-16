#!/usr/bin/env python3
"""
겨울 눈 테마(SnowTheme):
함박눈(가우시안 블러) + 크리스탈 눈꽃 -> 실제 부드러운 눈더미(설원) 곡선 ->
3D 클레이 미니 눈사람 + 마우스 바람/눈더미 파임 + 눈보라 비우기 / 무입력 녹이기.
"""

from __future__ import annotations

import math
import os
import random

import pymunk
from Cocoa import (
    NSAffineTransform,
    NSBezierPath,
    NSBitmapImageRep,
    NSCalibratedRGBColorSpace,
    NSColor,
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
GRAVITY = -420.0
SNOW_BIN_WIDTH = 10.0
FLOOR_SEGMENT_STEP = 4  # 40px 간격 바닥 충돌 선분
ABSOLUTE_MAX_SNOW_HEIGHT = 125.0

MAX_PARTICLES = 220
PARTICLE_MAX_AGE = 12.0
MAX_SNOWMEN = 45

WIND_MIN_SPEED = 360.0
WIND_RADIUS = 110.0

# 모듈 레벨 에셋 캐시 (테마 실시간 전환 시 재생성 비용 0ms)
_SNOW_ASSET_CACHE: dict[str, dict] = {}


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


def create_soft_snow_image(size: int = 48):
    """가장자리가 보드랍게 퍼지는 가우시안 눈송이 텍스처를 생성합니다."""
    rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
        None, size, size, 8, 4, True, False, NSCalibratedRGBColorSpace, 0, 0
    )
    buf = rep.bitmapData()
    bpr = rep.bytesPerRow()
    half = (size - 1) / 2.0

    for y in range(size):
        row_off = y * bpr
        dy = (y - half) / half
        dy2 = dy * dy
        for x in range(size):
            dx = (x - half) / half
            d2 = dx * dx + dy2
            if d2 >= 1.0:
                a = 0
            else:
                falloff = math.exp(-4.2 * d2) * (1.0 - d2)
                a = int(max(0.0, min(255.0, falloff * 245.0)))
            i = row_off + x * 4
            af = a / 255.0
            buf[i] = int(244 * af)
            buf[i + 1] = int(250 * af)
            buf[i + 2] = int(255 * af)
            buf[i + 3] = a

    img = NSImage.alloc().initWithSize_(NSMakeSize(size, size))
    img.addRepresentation_(rep)
    return img


def load_snow_assets(assets_dir: str) -> dict:
    """모듈 캐시를 사용해 soft_snow 텍스처 및 눈꽃·눈사람 PNG를 1회만 로드합니다."""
    cache_key = os.path.abspath(assets_dir)
    cached = _SNOW_ASSET_CACHE.get(cache_key)
    if cached is not None:
        return cached

    loaded = {
        "soft_snow": create_soft_snow_image(48),
    }
    for key in ("snowflake_1", "snowflake_2", "snowman_special"):
        path = os.path.join(cache_key, f"{key}.png")
        if os.path.exists(path):
            img = NSImage.alloc().initWithContentsOfFile_(path)
            if img is not None:
                loaded[key] = img

    _SNOW_ASSET_CACHE[cache_key] = loaded
    return loaded


# ============================================================================
# 파티클 / 눈사람 모델
# ============================================================================
class SnowParticle:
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
        "age",
    )

    def __init__(
        self,
        x: float,
        y: float,
        kind: str,
        radius: float,
        deposit: float,
        vx: float = 0.0,
        vy: float = -45.0,
        fade_rate: float = 0.0,
    ):
        self.x = x
        self.y = y
        self.vx = vx
        self.vy = vy
        self.radius = radius
        self.angle = random.uniform(0.0, math.tau)
        self.v_angle = random.uniform(-1.8, 1.8)
        self.kind = kind
        self.sway_phase = random.uniform(0.0, math.tau)
        self.sway_freq = random.uniform(1.5, 2.8)
        self.sway_amp = random.uniform(22.0, 48.0)
        self.deposit = deposit
        self.alpha = random.uniform(0.62, 0.90)
        self.fade_rate = fade_rate
        self.age = 0.0


class SnowmanItem:
    __slots__ = ("body", "shape", "radius")

    def __init__(self, body, shape, radius: float):
        self.body = body
        self.shape = shape
        self.radius = radius


# ============================================================================
# SnowTheme
# ============================================================================
class SnowTheme:
    """함박눈 + 크리스탈 눈꽃 + 부드러운 설원 눈더미 + 3D 클레이 미니 눈사람 테마"""

    name: str = "snow"
    status_icon: str = "❄️"
    menu_labels: dict[str, str] = {
        "primary": "❄️ 눈송이 뿌리기",
        "secondary": "⛄ 미니 눈사람 떨어뜨리기",
        "clear": "🌬️ 눈보라로 비우기",
    }
    trigger_style: dict = {
        "bg_rgb": (0.13, 0.17, 0.25),
        "border_rgb": (0.78, 0.90, 1.0),
    }

    def __init__(self, geometry: ScreenGeometry, assets_dir: str, settings: AppSettings):
        self.geometry = geometry
        self.assets_dir = assets_dir
        self.settings = settings
        self.assets = load_snow_assets(assets_dir)

        self.max_snow_height = min(ABSOLUTE_MAX_SNOW_HEIGHT, float(settings.max_height))

        self.dock_bottom = geometry.dock_bottom
        self.wall_left = geometry.wall_left
        self.wall_right = geometry.wall_right
        self.screen_top = geometry.screen_top
        self.snow_width = max(1.0, self.wall_right - self.wall_left)

        self.num_bins = max(20, int(math.ceil(self.snow_width / SNOW_BIN_WIDTH)) + 1)
        self.snow_heights = [0.0] * self.num_bins
        self._max_snow_height = 0.0

        # 증분 바닥 충돌 및 베지어 경로 캐시
        self.snow_dirty = False
        self._dirty_min_bin: int | None = None
        self._dirty_max_bin: int | None = None
        self.last_floor_sync = 0.0
        self.floor_segments: list[pymunk.Segment] = []
        self._seg_bins: list[tuple[int, int]] = []

        self._path_dirty = False
        self._snowdrift_visual_dirty = False
        self._cached_fill_path = None
        self._cached_ridge_path = None

        self.particles: list[SnowParticle] = []
        self.snowmen: list[SnowmanItem] = []

        self.elapsed_time = 0.0
        self.is_clearing = False
        self.is_idle_clear = False
        self.clear_alpha = 1.0
        self.clear_timer = 0.0
        self._settled_frames = 2
        self._force_full_redraw = False

        # 물리 엔진
        self.space = pymunk.Space()
        self.space.gravity = (0.0, GRAVITY)
        self.space.damping = 0.965
        self._side_walls: list[pymunk.Segment] = []
        self._build_side_walls()
        self._rebuild_snow_floor()

        # 드래그 상태
        self.mouse_body = pymunk.Body(body_type=pymunk.Body.KINEMATIC)
        self.drag_joint = None
        self.dragged_snowman: SnowmanItem | None = None
        self.drag_velocity = (0.0, 0.0)

        # 마우스 바람 추적 상태
        self.prev_mouse: tuple[float, float] | None = None

        # 색상/그라데이션 캐시
        self._cached_eff_alpha = -1.0
        self._ensure_color_cache(float(settings.opacity))

    # ------------------------------------------------------------------------
    # 메타데이터 & 라이프사이클
    # ------------------------------------------------------------------------
    def get_trigger_icon(self):
        return self.assets.get("snowman_special")

    def get_tooltip(self, has_accessibility: bool, paused: bool, focus_mode: bool) -> str:
        badges = []
        if paused:
            badges.append("일시정지")
        if focus_mode:
            badges.append("집중모드")
        prefix = f"[{'·'.join(badges)}] " if badges else ""
        if has_accessibility:
            peak = int(self._max_snow_height)
            return f"{prefix}적설 {peak}px · 눈사람 {len(self.snowmen)} · 우클릭:메뉴"
        return f"{prefix}타자 권한 필요 · 우클릭:메뉴(권한설정/종료)"

    def _build_side_walls(self):
        for w in self._side_walls:
            self.space.remove(w)
        self._side_walls.clear()

        static_body = self.space.static_body
        w_left = self.wall_left
        w_right = self.wall_right
        floor_y = self.dock_bottom
        top_y = self.screen_top + 400.0

        walls = [
            pymunk.Segment(static_body, (w_left, floor_y), (w_left, top_y), 4.0),
            pymunk.Segment(static_body, (w_right, floor_y), (w_right, top_y), 4.0),
        ]
        for wall in walls:
            wall.elasticity = 0.45
            wall.friction = 0.75
            self.space.add(wall)
        self._side_walls = walls

    def _make_floor_segment(self, b0: int, b1: int) -> pymunk.Segment:
        x0 = self.wall_left + b0 * SNOW_BIN_WIDTH
        x1 = min(self.wall_right, self.wall_left + b1 * SNOW_BIN_WIDTH)
        y0 = self.dock_bottom + max(0.0, self.snow_heights[b0] - 3.0)
        y1 = self.dock_bottom + max(0.0, self.snow_heights[b1] - 3.0)
        seg = pymunk.Segment(self.space.static_body, (x0, y0), (x1, y1), 3.0)
        seg.elasticity = 0.32
        seg.friction = 0.85
        return seg

    def _rebuild_snow_floor(self):
        """전체 눈더미 바닥 선분을 처음 구축하거나 리사이즈 시 재구축합니다."""
        for seg in self.floor_segments:
            self.space.remove(seg)
        self.floor_segments.clear()
        self._seg_bins.clear()

        indices = list(range(0, self.num_bins - 1, FLOOR_SEGMENT_STEP))
        if not indices or indices[-1] != self.num_bins - 1:
            indices.append(self.num_bins - 1)

        for i in range(len(indices) - 1):
            b0 = indices[i]
            b1 = indices[i + 1]
            seg = self._make_floor_segment(b0, b1)
            self.space.add(seg)
            self.floor_segments.append(seg)
            self._seg_bins.append((b0, b1))

        self.snow_dirty = False
        self._dirty_min_bin = None
        self._dirty_max_bin = None
        self.last_floor_sync = self.elapsed_time

    def _sync_snow_floor(self):
        """변경된 구간(_dirty_min_bin.._dirty_max_bin)의 40px 바닥 선분만 증분 갱신합니다."""
        if self._dirty_min_bin is None or self._dirty_max_bin is None:
            self.snow_dirty = False
            return

        dmin = self._dirty_min_bin
        dmax = self._dirty_max_bin
        space = self.space
        segs = self.floor_segments
        seg_bins = self._seg_bins

        for i, (b0, b1) in enumerate(seg_bins):
            if b1 < dmin:
                continue
            if b0 > dmax:
                break
            old_seg = segs[i]
            space.remove(old_seg)
            new_seg = self._make_floor_segment(b0, b1)
            space.add(new_seg)
            segs[i] = new_seg

        self.snow_dirty = False
        self._dirty_min_bin = None
        self._dirty_max_bin = None
        self.last_floor_sync = self.elapsed_time

    def _mark_bins_dirty(self, min_b: int, max_b: int):
        lo = max(0, min_b)
        hi = min(self.num_bins - 1, max_b)
        if self._dirty_min_bin is None or lo < self._dirty_min_bin:
            self._dirty_min_bin = lo
        if self._dirty_max_bin is None or hi > self._dirty_max_bin:
            self._dirty_max_bin = hi
        self.snow_dirty = True
        self._path_dirty = True
        self._snowdrift_visual_dirty = True
        self._settled_frames = 0

    def resize(self, geometry: ScreenGeometry):
        old_bins = self.num_bins
        old_heights = self.snow_heights

        self.geometry = geometry
        self.dock_bottom = geometry.dock_bottom
        self.wall_left = geometry.wall_left
        self.wall_right = geometry.wall_right
        self.screen_top = geometry.screen_top
        self.snow_width = max(1.0, self.wall_right - self.wall_left)

        new_bins = max(20, int(math.ceil(self.snow_width / SNOW_BIN_WIDTH)) + 1)
        if new_bins != old_bins:
            new_heights = [0.0] * new_bins
            if old_bins > 1:
                scale = (old_bins - 1) / max(1, new_bins - 1)
                for i in range(new_bins):
                    src = min(old_bins - 1, int(round(i * scale)))
                    new_heights[i] = old_heights[src]
            self.num_bins = new_bins
            self.snow_heights = new_heights

        self._max_snow_height = max(self.snow_heights) if self.snow_heights else 0.0
        self._build_side_walls()
        self._rebuild_snow_floor()
        self._path_dirty = True
        self._snowdrift_visual_dirty = True

        for sm in self.snowmen:
            sx, sy = sm.body.position
            sx = max(self.wall_left + sm.radius, min(self.wall_right - sm.radius, sx))
            min_y = self._snow_surface_y(sx) + sm.radius * 0.5
            sy = max(min_y, min(self.screen_top - sm.radius, sy))
            sm.body.position = (sx, sy)

        self.reset_mouse_tracking()
        self._settled_frames = 0
        self._force_full_redraw = True

    def apply_settings(self, settings: AppSettings):
        self.settings = settings
        self.max_snow_height = min(ABSOLUTE_MAX_SNOW_HEIGHT, float(settings.max_height))
        clamped_any = False
        for i, h in enumerate(self.snow_heights):
            if h > self.max_snow_height:
                self.snow_heights[i] = self.max_snow_height
                clamped_any = True
        if clamped_any:
            self._max_snow_height = max(self.snow_heights) if self.snow_heights else 0.0
            self._mark_bins_dirty(0, self.num_bins - 1)
            self._sync_snow_floor()
        self._ensure_color_cache(float(settings.opacity) * (self.clear_alpha if self.is_clearing else 1.0))
        self._settled_frames = 0
        self._force_full_redraw = True

    def teardown(self):
        self.end_drag()
        for sm in self.snowmen:
            try:
                self.space.remove(sm.shape, sm.body)
            except Exception:
                pass
        self.snowmen.clear()
        for seg in self.floor_segments:
            try:
                self.space.remove(seg)
            except Exception:
                pass
        self.floor_segments.clear()
        self._seg_bins.clear()
        for w in self._side_walls:
            try:
                self.space.remove(w)
            except Exception:
                pass
        self._side_walls.clear()
        self.particles.clear()
        self._cached_fill_path = None
        self._cached_ridge_path = None

    # ------------------------------------------------------------------------
    # 색상 / 그라데이션 캐시 & 눈더미 경로 캐시
    # ------------------------------------------------------------------------
    def _ensure_color_cache(self, effective_alpha: float):
        ea = round(max(0.0, min(1.0, float(effective_alpha))), 2)
        if abs(ea - self._cached_eff_alpha) < 1e-3:
            return
        self._cached_eff_alpha = ea

        c = NSColor.colorWithCalibratedRed_green_blue_alpha_
        top_c = c(0.98, 0.99, 1.0, 0.92 * ea)
        bot_c = c(0.84, 0.90, 0.97, 0.90 * ea)
        self._snow_grad = NSGradient.alloc().initWithStartingColor_endingColor_(bot_c, top_c)
        self._ridge_color = c(0.74, 0.85, 0.98, 0.35 * ea)

    def _ensure_snowdrift_paths(self):
        if not self._path_dirty:
            return
        self._path_dirty = False

        max_h = max(self.snow_heights) if self.snow_heights else 0.0
        self._max_snow_height = max_h
        if max_h <= 0.4:
            self._cached_fill_path = None
            self._cached_ridge_path = None
            return

        # 3패스 스무딩 (뾰족한 모서리 제거)
        smooth_h = list(self.snow_heights)
        n = self.num_bins
        for _ in range(3):
            nxt = list(smooth_h)
            for b in range(1, n - 1):
                nxt[b] = smooth_h[b - 1] * 0.25 + smooth_h[b] * 0.50 + smooth_h[b + 1] * 0.25
            smooth_h = nxt

        base_y = self.dock_bottom
        w_left = self.wall_left
        w_right = self.wall_right
        pts = [
            (min(w_right, w_left + b * SNOW_BIN_WIDTH), base_y + smooth_h[b])
            for b in range(n)
        ]

        fill_path = NSBezierPath.bezierPath()
        ridge_path = NSBezierPath.bezierPath()

        p0 = NSMakePoint(pts[0][0], pts[0][1])
        fill_path.moveToPoint_(NSMakePoint(w_left, base_y))
        fill_path.lineToPoint_(p0)
        ridge_path.moveToPoint_(p0)

        for i in range(1, n - 1):
            px, py = pts[i]
            nx, ny = pts[i + 1]
            ctrl = NSMakePoint(px, py)
            mid = NSMakePoint((px + nx) * 0.5, (py + ny) * 0.5)
            fill_path.curveToPoint_controlPoint1_controlPoint2_(mid, ctrl, ctrl)
            ridge_path.curveToPoint_controlPoint1_controlPoint2_(mid, ctrl, ctrl)

        last_pt = NSMakePoint(pts[-1][0], pts[-1][1])
        fill_path.lineToPoint_(last_pt)
        fill_path.lineToPoint_(NSMakePoint(w_right, base_y))
        fill_path.closePath()
        ridge_path.lineToPoint_(last_pt)
        ridge_path.setLineWidth_(1.5)

        self._cached_fill_path = fill_path
        self._cached_ridge_path = ridge_path

    # ------------------------------------------------------------------------
    # 눈더미 지형 연산
    # ------------------------------------------------------------------------
    def _snow_surface_y(self, x: float) -> float:
        rel = (x - self.wall_left) / SNOW_BIN_WIDTH
        idx = int(rel)
        if idx < 0:
            return self.dock_bottom + self.snow_heights[0]
        if idx >= self.num_bins - 1:
            return self.dock_bottom + self.snow_heights[-1]
        frac = rel - idx
        h = self.snow_heights[idx] * (1.0 - frac) + self.snow_heights[idx + 1] * frac
        return self.dock_bottom + h

    def _deposit_snow(self, x: float, amount: float):
        center_bin = int((x - self.wall_left) / SNOW_BIN_WIDTH)
        spread = 4
        sigma = 2.0
        max_h_cap = self.max_snow_height
        heights = self.snow_heights
        n = self.num_bins

        for offset in range(-spread, spread + 1):
            b = center_bin + offset
            if 0 <= b < n:
                weight = math.exp(-(offset * offset) / (2.0 * sigma * sigma))
                new_h = heights[b] + amount * weight
                if new_h > max_h_cap:
                    new_h = max_h_cap
                heights[b] = new_h
                if new_h > self._max_snow_height:
                    self._max_snow_height = new_h

        start_b = max(1, center_bin - spread - 1)
        end_b = min(n - 2, center_bin + spread + 1)
        self._relax_snow(start_b, end_b)
        self._mark_bins_dirty(start_b - 1, end_b + 1)

    def _relax_snow(self, start_b: int, end_b: int):
        max_slope = 3.2
        heights = self.snow_heights
        for _ in range(2):
            for b in range(start_b, end_b + 1):
                hb = heights[b]
                for nb in (b - 1, b + 1):
                    diff = hb - heights[nb]
                    if diff > max_slope:
                        transfer = (diff - max_slope) * 0.35
                        hb -= transfer
                        heights[b] = hb
                        heights[nb] += transfer

    # ------------------------------------------------------------------------
    # 생성 & 사용자 액션
    # ------------------------------------------------------------------------
    def spawn_snow(self, count: int = 1, x: float | None = None, y: float | None = None):
        if self.is_clearing:
            return

        for _ in range(count):
            if random.random() < 0.24:
                kind = random.choice(["snowflake_1", "snowflake_2"])
                radius = random.uniform(6.0, 9.0)
                deposit = random.uniform(2.4, 3.6)
                vy = random.uniform(-58.0, -35.0)
            else:
                kind = "fluffy"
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

        if len(self.particles) > MAX_PARTICLES:
            del self.particles[:-MAX_PARTICLES]
        self._settled_frames = 0

    def spawn_snowman(self, x: float | None = None, y: float | None = None):
        if self.is_clearing:
            return

        if len(self.snowmen) >= MAX_SNOWMEN:
            oldest = self.snowmen.pop(0)
            if oldest == self.dragged_snowman:
                self.end_drag()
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
        self._settled_frames = 0

    def on_key_normal(self):
        self.cancel_idle_clear()
        self.spawn_snow(count=random.choice([1, 1, 2]))

    def on_key_enter(self):
        self.cancel_idle_clear()
        self.spawn_snowman()

    def on_trigger_click(self):
        self.cancel_idle_clear()
        self.spawn_snow(count=5)

    def on_trigger_double_click(self, tx: float, ty: float):
        self.cancel_idle_clear()
        self.spawn_snowman(
            x=tx + random.uniform(-24.0, 24.0),
            y=min(self.screen_top - 24.0, ty + 46.0),
        )

    def on_menu_primary(self):
        self.cancel_idle_clear()
        self.spawn_snow(count=10)

    def on_menu_secondary(self):
        self.cancel_idle_clear()
        self.spawn_snowman()

    def trigger_clear(self, idle: bool = False):
        has_snow = self._max_snow_height > 0.5
        if not self.snowmen and not self.particles and not has_snow:
            return
        if self.is_clearing:
            return

        self.end_drag()
        self.is_clearing = True
        self.is_idle_clear = idle
        self.clear_alpha = 1.0
        self.clear_timer = 0.0
        self._settled_frames = 0

        if not idle:
            # 수동 눈보라 비우기: 눈더미에서 눈가루 피어오름 + 눈사람 날아감
            for b in range(0, self.num_bins, 3):
                if self.snow_heights[b] > 2.0:
                    px = self.wall_left + b * SNOW_BIN_WIDTH
                    py = self.dock_bottom + self.snow_heights[b] * 0.6
                    self.particles.append(
                        SnowParticle(
                            px,
                            py,
                            "fluffy",
                            random.uniform(3.0, 5.5),
                            0.0,
                            vx=random.uniform(-220.0, 220.0),
                            vy=random.uniform(160.0, 420.0),
                        )
                    )
            if len(self.particles) > MAX_PARTICLES:
                del self.particles[:-MAX_PARTICLES]

            center_x = (self.wall_left + self.wall_right) * 0.5
            for sm in self.snowmen:
                dx = sm.body.position.x - center_x
                sm.body.velocity = (
                    dx * 1.1 + random.uniform(-200.0, 200.0),
                    random.uniform(280.0, 620.0),
                )
                sm.body.angular_velocity = random.uniform(-9.0, 9.0)

    def cancel_idle_clear(self):
        if self.is_clearing and self.is_idle_clear:
            self.is_clearing = False
            self.is_idle_clear = False
            self.clear_alpha = 1.0
            self.clear_timer = 0.0
            self._path_dirty = True
            self._snowdrift_visual_dirty = True
            self._settled_frames = 0

    def _finish_clear(self):
        for sm in self.snowmen:
            self.space.remove(sm.shape, sm.body)
        self.snowmen.clear()
        self.particles.clear()
        self.snow_heights = [0.0] * self.num_bins
        self._max_snow_height = 0.0
        self._rebuild_snow_floor()
        self._path_dirty = False
        self._cached_fill_path = None
        self._cached_ridge_path = None
        self._snowdrift_visual_dirty = True
        self.is_clearing = False
        self.is_idle_clear = False
        self.clear_alpha = 1.0
        self.clear_timer = 0.0
        self._settled_frames = 0

    def has_content(self) -> bool:
        return (
            self._max_snow_height > 0.5
            or bool(self.snowmen)
            or bool(self.particles)
        )

    # ------------------------------------------------------------------------
    # 마우스 상호작용 (뷰 로컬 좌표)
    # ------------------------------------------------------------------------
    def _find_snowman_at(self, x: float, y: float, radius: float = 6.0) -> SnowmanItem | None:
        if not self.snowmen:
            return None
        info = self.space.point_query_nearest((x, y), radius, pymunk.ShapeFilter())
        if info is None or info.shape is None:
            return None
        for sm in self.snowmen:
            if sm.shape == info.shape:
                return sm
        return None

    def hit_test(self, x: float, y: float, radius: float = 6.0) -> bool:
        return self._find_snowman_at(x, y, radius=radius) is not None

    def begin_drag(self, x: float, y: float) -> bool:
        sm = self._find_snowman_at(x, y, radius=8.0)
        if sm is None:
            return False
        self.cancel_idle_clear()
        self.mouse_body.position = (x, y)
        self.mouse_body.velocity = (0.0, 0.0)
        self.drag_joint = pymunk.PivotJoint(
            self.mouse_body, sm.body, (0, 0), sm.body.world_to_local((x, y))
        )
        self.drag_joint.max_force = 35000.0
        self.drag_joint.error_bias = (1.0 - 0.15) ** 60
        self.space.add(self.drag_joint)
        self.dragged_snowman = sm
        self.drag_velocity = (0.0, 0.0)
        self._settled_frames = 0
        return True

    def update_drag(self, x: float, y: float, vx: float, vy: float):
        if self.drag_joint is None:
            return
        cvx = max(-1600.0, min(1600.0, vx))
        cvy = max(-1600.0, min(1600.0, vy))
        self.drag_velocity = (cvx, cvy)
        self.mouse_body.position = (x, y)
        self.mouse_body.velocity = (cvx * 0.6, cvy * 0.6)
        self._settled_frames = 0

    def end_drag(self):
        if self.drag_joint is not None:
            if self.dragged_snowman is not None:
                self.dragged_snowman.body.velocity = (
                    self.drag_velocity[0] * 0.8,
                    self.drag_velocity[1] * 0.8,
                )
            try:
                self.space.remove(self.drag_joint)
            except Exception:
                pass
            self.drag_joint = None
            self.dragged_snowman = None

    def is_dragging(self) -> bool:
        return self.drag_joint is not None

    def reset_mouse_tracking(self):
        self.prev_mouse = None

    def on_mouse_move(self, mx: float, my: float, dt: float):
        if self.prev_mouse is None:
            self.prev_mouse = (mx, my)
            return

        dx = mx - self.prev_mouse[0]
        dy = my - self.prev_mouse[1]
        self.prev_mouse = (mx, my)

        if self.drag_joint is not None or self.is_clearing:
            return

        safe_dt = max(1.0 / 120.0, min(0.1, dt))
        speed = math.hypot(dx, dy) / safe_dt
        if speed < WIND_MIN_SPEED:
            return

        vx_wind = max(-750.0, min(750.0, (dx / safe_dt) * 0.42))
        vy_wind = max(-180.0, min(520.0, (dy / safe_dt) * 0.42))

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
                self._settled_frames = 0

        # 3) 바닥 눈더미를 스치면 눈가루가 파이며 공중으로 흩날림
        if self._max_snow_height > 1.5:
            surface_y = self._snow_surface_y(mx)
            if self.dock_bottom - 10.0 <= my <= surface_y + 42.0:
                center_bin = int((mx - self.wall_left) / SNOW_BIN_WIDTH)
                scooped = 0.0
                for offset in range(-3, 4):
                    b = center_bin + offset
                    if 0 <= b < self.num_bins and self.snow_heights[b] > 1.5:
                        take = min(self.snow_heights[b] * 0.32, 4.2)
                        self.snow_heights[b] -= take
                        scooped += take

                if scooped > 0.8:
                    self._mark_bins_dirty(center_bin - 3, center_bin + 3)
                    puff_count = min(7, max(3, int(scooped / 1.8)))
                    for _ in range(puff_count):
                        kind = "snowflake_1" if random.random() < 0.16 else "fluffy"
                        rad = (
                            random.uniform(5.0, 7.5)
                            if kind != "fluffy"
                            else random.uniform(5.0, 11.0)
                        )
                        p = SnowParticle(
                            mx + random.uniform(-22.0, 22.0),
                            max(self.dock_bottom + 4.0, surface_y),
                            kind,
                            rad,
                            deposit=0.8,
                            vx=vx_wind * random.uniform(0.30, 0.70) + random.uniform(-45.0, 45.0),
                            vy=random.uniform(75.0, 195.0),
                            fade_rate=random.uniform(0.75, 1.35),
                        )
                        p.alpha = random.uniform(0.45, 0.75)
                        self.particles.append(p)
                    if len(self.particles) > MAX_PARTICLES:
                        del self.particles[:-MAX_PARTICLES]

    # ------------------------------------------------------------------------
    # 물리 스텝 & 활동 상태 / Dirty Rects
    # ------------------------------------------------------------------------
    def _update_particles(self, dt: float):
        if not self.particles:
            return
        t = self.elapsed_time
        alive = []
        w_left_lim = self.wall_left + 4.0
        w_right_lim = self.wall_right - 4.0
        dock_min = self.dock_bottom - 30.0
        clearing = self.is_clearing

        for p in self.particles:
            p.age += dt
            if p.age >= PARTICLE_MAX_AGE:
                continue
            if p.fade_rate > 0.0:
                p.alpha -= p.fade_rate * dt
                if p.alpha <= 0.02:
                    continue

            sway = math.sin(t * p.sway_freq + p.sway_phase) * p.sway_amp
            p.vx = p.vx * 0.95 + sway * dt * 2.0
            if not clearing:
                p.vy = max(-105.0, p.vy - 82.0 * dt)
            else:
                p.vy -= 160.0 * dt

            p.x += p.vx * dt
            p.y += p.vy * dt
            p.angle += p.v_angle * dt

            if p.x < w_left_lim:
                p.x = w_left_lim
                p.vx = abs(p.vx) * 0.5
            elif p.x > w_right_lim:
                p.x = w_right_lim
                p.vx = -abs(p.vx) * 0.5

            if not clearing:
                surface_y = self._snow_surface_y(p.x)
                if p.y <= surface_y + p.radius * 0.3:
                    if p.deposit > 0.0:
                        self._deposit_snow(p.x, p.deposit)
                    continue

            if p.y > dock_min:
                alive.append(p)

        self.particles = alive

    def _any_snowman_moving(self, vel_sq_thresh: float = 4.0, ang_thresh: float = 0.08) -> bool:
        for sm in self.snowmen:
            vx, vy = sm.body.velocity
            if (vx * vx + vy * vy) > vel_sq_thresh or abs(sm.body.angular_velocity) > ang_thresh:
                return True
        return False

    def step(self, dt: float):
        self.elapsed_time += dt

        # 1) 공중 눈송이 업데이트
        self._update_particles(dt)

        # 2) 변경된 눈더미 구간만 증분 바닥 선분 갱신 (초당 최대 ~8회)
        if self.snow_dirty and (self.elapsed_time - self.last_floor_sync >= 0.12):
            self._sync_snow_floor()

        # 3) 미니 눈사람 물리 스텝 (움직일 때만 실행)
        if self.snowmen and (
            self.drag_joint is not None
            or self.is_clearing
            or self.snow_dirty
            or self._settled_frames < 2
            or self._any_snowman_moving(vel_sq_thresh=1.0, ang_thresh=0.04)
        ):
            self.space.step(dt)

        # 4) 비우기 연출 (수동 눈보라 vs 무입력 부드러운 녹기)
        if self.is_clearing:
            self.clear_timer += dt
            if self.is_idle_clear:
                melt_step = 18.0 * dt
                max_h = 0.0
                for i in range(self.num_bins):
                    nh = self.snow_heights[i] - melt_step
                    if nh < 0.0:
                        nh = 0.0
                    self.snow_heights[i] = nh
                    if nh > max_h:
                        max_h = nh
                self._max_snow_height = max_h
                self._mark_bins_dirty(0, self.num_bins - 1)
                self.clear_alpha = max(0.0, 1.0 - (self.clear_timer / 4.5))
                if max_h <= 0.4 and self.clear_alpha <= 0.02:
                    self._finish_clear()
            else:
                self.clear_alpha = max(0.0, 1.0 - (self.clear_timer / 0.55))
                decay = 0.88 ** (dt * 60.0)
                max_h = 0.0
                for i in range(self.num_bins):
                    nh = self.snow_heights[i] * decay
                    self.snow_heights[i] = nh
                    if nh > max_h:
                        max_h = nh
                self._max_snow_height = max_h
                self._path_dirty = True
                self._snowdrift_visual_dirty = True
                if self.clear_timer >= 0.55:
                    self._finish_clear()
        else:
            # 정지 상태 수렴 판정 (마지막 정지 프레임이 확실히 그려진 뒤 static 전환)
            if (
                not self.particles
                and self.drag_joint is None
                and not self.snow_dirty
                and not self._path_dirty
                and not self._any_snowman_moving(vel_sq_thresh=4.0, ang_thresh=0.08)
            ):
                if self._settled_frames < 3:
                    self._settled_frames += 1
            else:
                self._settled_frames = 0

    def activity_level(self) -> str:
        if self._force_full_redraw:
            return "active"
        if (
            self.is_clearing
            or self.drag_joint is not None
            or self.particles
            or self.snow_dirty
            or self._path_dirty
            or self._any_snowman_moving(vel_sq_thresh=144.0, ang_thresh=0.35)
        ):
            return "active"
        if self._any_snowman_moving(vel_sq_thresh=4.0, ang_thresh=0.08) or self._settled_frames < 2:
            return "calm"
        return "static"

    def dirty_rects(self) -> list[tuple[float, float, float, float]] | None:
        if self._force_full_redraw:
            self._force_full_redraw = False
            self._snowdrift_visual_dirty = False
            return None

        if self.activity_level() == "static":
            return []

        rects: list[tuple[float, float, float, float]] = []

        # 눈더미가 바뀌었거나 비우기 중일 때만 설원 스트립 갱신
        if self._snowdrift_visual_dirty or self.is_clearing or self.snow_dirty:
            strip_h = max(14.0, self._max_snow_height + 14.0)
            rects.append((self.wall_left, self.dock_bottom, self.snow_width, strip_h))
            self._snowdrift_visual_dirty = False

        # 움직이거나 비우기 중인 눈사람만 rect 추가
        for sm in self.snowmen:
            vx, vy = sm.body.velocity
            moving = (
                self.is_clearing
                or sm == self.dragged_snowman
                or (vx * vx + vy * vy) > 4.0
                or abs(sm.body.angular_velocity) > 0.08
                or self._settled_frames < 2
            )
            if moving:
                sx, sy = sm.body.position
                pad = sm.radius + 5.0
                rects.append((sx - pad, sy - pad, pad * 2.0, pad * 2.0))

        # 공중 눈송이
        n_p = len(self.particles)
        if n_p > 0:
            if n_p <= 20:
                for p in self.particles:
                    pad = p.radius + 3.0
                    rects.append((p.x - pad, p.y - pad, pad * 2.0, pad * 2.0))
            else:
                min_x = min(p.x - p.radius for p in self.particles) - 4.0
                min_y = min(p.y - p.radius for p in self.particles) - 4.0
                max_x = max(p.x + p.radius for p in self.particles) + 4.0
                max_y = max(p.y + p.radius for p in self.particles) + 4.0
                rects.append((min_x, min_y, max_x - min_x, max_y - min_y))

        return rects

    # ------------------------------------------------------------------------
    # 렌더링 (캐시된 설원 경로 + 캐시 색상/그라데이션 + dirty_rect 클리핑)
    # ------------------------------------------------------------------------
    def draw(self, dirty_rect, opacity: float):
        op = max(0.0, min(1.0, float(opacity)))
        eff_alpha = op * (self.clear_alpha if self.is_clearing else 1.0)
        if eff_alpha <= 0.005:
            return

        self._ensure_color_cache(eff_alpha)
        drect = _unpack_rect(dirty_rect)

        # 1) Dock 위 실제 쌓인 눈더미 (캐시된 스무딩 경로)
        self._draw_snowdrift(drect)

        # 2) 눈더미 위의 미니 눈사람들
        if self.snowmen:
            for sm in self.snowmen:
                self._draw_snowman(sm, eff_alpha, drect)

        # 3) 공중 함박눈 & 크리스탈 눈꽃
        if self.particles:
            for p in self.particles:
                self._draw_particle(p, eff_alpha, drect)

    def _draw_snowdrift(self, drect):
        self._ensure_snowdrift_paths()
        fill_path = self._cached_fill_path
        if fill_path is None:
            return

        if drect is not None:
            if not _rects_intersect(
                drect[0], drect[1], drect[2], drect[3],
                self.wall_left, self.dock_bottom, self.snow_width, self._max_snow_height + 10.0,
            ):
                return

        self._snow_grad.drawInBezierPath_angle_(fill_path, 90.0)
        if self._cached_ridge_path is not None:
            self._ridge_color.setStroke()
            self._cached_ridge_path.stroke()

    def _draw_snowman(self, sm: SnowmanItem, alpha: float, drect):
        x, y = sm.body.position
        r = sm.radius
        if drect is not None:
            pad = r + 3.0
            if not _rects_intersect(
                drect[0], drect[1], drect[2], drect[3],
                x - pad, y - pad, pad * 2.0, pad * 2.0,
            ):
                return

        img = self.assets.get("snowman_special")
        if img is None:
            return

        ctx = NSGraphicsContext.currentContext()
        ctx.saveGraphicsState()

        transform = NSAffineTransform.transform()
        transform.translateXBy_yBy_(x, y)
        transform.rotateByRadians_(sm.body.angle)
        transform.concat()

        img.drawInRect_fromRect_operation_fraction_(
            NSMakeRect(-r, -r, r * 2.0, r * 2.0), NSZeroRect, 2, alpha
        )
        ctx.restoreGraphicsState()

    def _draw_particle(self, p: SnowParticle, global_alpha: float, drect):
        r = p.radius
        if drect is not None:
            pad = r + 2.0
            if not _rects_intersect(
                drect[0], drect[1], drect[2], drect[3],
                p.x - pad, p.y - pad, pad * 2.0, pad * 2.0,
            ):
                return

        a = p.alpha * global_alpha
        if p.kind == "fluffy":
            soft_img = self.assets.get("soft_snow")
            if soft_img is not None:
                soft_img.drawInRect_fromRect_operation_fraction_(
                    NSMakeRect(p.x - r, p.y - r, r * 2.0, r * 2.0),
                    NSZeroRect,
                    2,
                    a,
                )
            return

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
            NSMakeRect(-r, -r, r * 2.0, r * 2.0), NSZeroRect, 2, a * 0.92
        )
        ctx.restoreGraphicsState()
