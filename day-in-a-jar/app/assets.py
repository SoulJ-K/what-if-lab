"""Layered jar skin manifest, PNG loader, hit-testing, and procedural AppKit/Quartz fallback."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from .firefly_engine import FireflyRenderSample, Point, point_in_polygon

try:
    from Cocoa import (  # type: ignore
        NSAffineTransform,
        NSBezierPath,
        NSColor,
        NSCompositingOperationSourceOver,
        NSGradient,
        NSGraphicsContext,
        NSImage,
        NSMakePoint,
        NSMakeRect,
        NSZeroRect,
    )
    from Quartz import (  # type: ignore
        CGColorSpaceCreateDeviceRGB,
        CGContextDrawRadialGradient,
        CGContextRestoreGState,
        CGContextSaveGState,
        CGGradientCreateWithColorComponents,
        CGPointMake,
    )

    HAS_COCOA = True
except Exception:  # pragma: no cover - allows headless unit tests without PyObjC
    HAS_COCOA = False

_RGB_COLORSPACE = CGColorSpaceCreateDeviceRGB() if HAS_COCOA else None


DEFAULT_ASSETS_ROOT = Path(__file__).resolve().parent.parent / "assets" / "jar-skins"


@dataclass
class RectNorm:
    x: float
    y: float
    w: float
    h: float

    def contains(self, norm_x: float, norm_y: float) -> bool:
        return self.x <= norm_x <= (self.x + self.w) and self.y <= norm_y <= (self.y + self.h)


@dataclass
class CorkLiftOffset:
    dx: float = 0.0
    dy: float = -0.095
    rotate_deg: float = -7.0


@dataclass
class SkinManifest:
    """Contract parsed from assets/jar-skins/<skin_id>/manifest.json."""

    id: str
    name: str
    version: int
    canvas_width: int
    canvas_height: int
    default_display_width: float
    layers: dict[str, str]
    cork_hit_rect: RectNorm
    cork_lift_offset: CorkLiftOffset
    mouth_entry_point: Point
    status_anchor: Point
    interior_polygon: list[Point]
    moss_top_y: float
    jar_body_polygon: list[Point]
    skin_dir: Path

    @property
    def aspect_ratio(self) -> float:
        return self.canvas_height / max(1, self.canvas_width)

    def display_size(self, scale: float = 1.0) -> tuple[float, float]:
        w = self.default_display_width * scale
        h = w * self.aspect_ratio
        return (w, h)

    def layer_path(self, layer_key: str) -> Optional[Path]:
        filename = self.layers.get(layer_key)
        if not filename:
            return None
        path = self.skin_dir / filename
        return path if path.is_file() else None


def load_skin(skin_id: str = "default", assets_root: Optional[Path] = None) -> SkinManifest:
    """Load a SkinManifest from assets/jar-skins/<skin_id>/manifest.json."""
    root = assets_root or DEFAULT_ASSETS_ROOT
    skin_dir = root / skin_id
    manifest_path = skin_dir / "manifest.json"
    if not manifest_path.is_file():
        # Fall back to default skin if requested skin is missing
        skin_dir = root / "default"
        manifest_path = skin_dir / "manifest.json"

    with manifest_path.open("r", encoding="utf-8") as f:
        data: dict[str, Any] = json.load(f)

    canvas = data.get("canvasSize", {})
    anchors = data.get("anchors", {})
    cork_rect_raw = anchors.get("corkHitRect", {"x": 0.31, "y": 0.13, "w": 0.38, "h": 0.14})
    cork_lift_raw = anchors.get("corkLiftOffset", {"dx": 0.0, "dy": -0.095, "rotateDeg": -7.0})
    mouth_raw = anchors.get("mouthEntryPoint", {"x": 0.5, "y": 0.26})
    status_raw = anchors.get("statusAnchor", {"x": 0.5, "y": 0.96})
    interior_raw = data.get("interiorBounds", {})
    body_raw = data.get("jarBodyBounds", {})

    interior_pts = [(float(p[0]), float(p[1])) for p in interior_raw.get("normalizedPoints", [])]
    body_pts = [(float(p[0]), float(p[1])) for p in body_raw.get("normalizedPoints", [])]

    return SkinManifest(
        id=str(data.get("id", skin_id)),
        name=str(data.get("name", "Default Glass Jar")),
        version=int(data.get("version", 1)),
        canvas_width=int(canvas.get("width", 600)),
        canvas_height=int(canvas.get("height", 800)),
        default_display_width=float(data.get("defaultDisplayWidth", 230.0)),
        layers={str(k): str(v) for k, v in data.get("layers", {}).items()},
        cork_hit_rect=RectNorm(
            x=float(cork_rect_raw["x"]),
            y=float(cork_rect_raw["y"]),
            w=float(cork_rect_raw["w"]),
            h=float(cork_rect_raw["h"]),
        ),
        cork_lift_offset=CorkLiftOffset(
            dx=float(cork_lift_raw.get("dx", 0.0)),
            dy=float(cork_lift_raw.get("dy", -0.095)),
            rotate_deg=float(cork_lift_raw.get("rotateDeg", -7.0)),
        ),
        mouth_entry_point=(float(mouth_raw["x"]), float(mouth_raw["y"])),
        status_anchor=(float(status_raw["x"]), float(status_raw["y"])),
        interior_polygon=interior_pts,
        moss_top_y=float(interior_raw.get("mossTopY", 0.78)),
        jar_body_polygon=body_pts,
        skin_dir=skin_dir,
    )


def hit_test_cork(manifest: SkinManifest, norm_x: float, norm_y: float) -> bool:
    """Return True if normalized top-left point hits the cork stopper."""
    return manifest.cork_hit_rect.contains(norm_x, norm_y)


def hit_test_jar_body(manifest: SkinManifest, norm_x: float, norm_y: float) -> bool:
    """Return True if normalized top-left point hits the glass jar silhouette."""
    return point_in_polygon(norm_x, norm_y, manifest.jar_body_polygon)


class SkinAssetBundle:
    """Loads optional PNG layers for a skin; missing PNGs fall back to procedural drawing."""

    LAYER_KEYS = ("jarBack", "moss", "jarFront", "twine", "cork", "fireflyCore", "fireflyHalo")

    def __init__(self, manifest: SkinManifest) -> None:
        self.manifest = manifest
        self._images: dict[str, Any] = {}
        self.reload()

    def reload(self) -> None:
        self._images.clear()
        if not HAS_COCOA:
            return
        for key in self.LAYER_KEYS:
            path = self.manifest.layer_path(key)
            if path is not None:
                img = NSImage.alloc().initWithContentsOfFile_(str(path))
                if img is not None:
                    self._images[key] = img

    def image_for(self, layer_key: str) -> Any:
        return self._images.get(layer_key)

    def loaded_layers(self) -> list[str]:
        return sorted(self._images.keys())


# ---------------------------------------------------------------------------
# Procedural AppKit / Quartz Rendering (Flipped top-left coordinates: y=0 top)
# ---------------------------------------------------------------------------


def _pt(x: float, y: float, w: float, h: float) -> Any:
    return NSMakePoint(x * w, y * h)


def _jar_outer_path(w: float, h: float) -> Any:
    """Smooth realistic apothecary glass jar silhouette in flipped top-left coords."""
    path = NSBezierPath.bezierPath()
    # Neck top-left -> top-right
    path.moveToPoint_(_pt(0.32, 0.245, w, h))
    path.lineToPoint_(_pt(0.68, 0.245, w, h))
    # Neck lip right -> shoulder right
    path.curveToPoint_controlPoint1_controlPoint2_(
        _pt(0.70, 0.305, w, h),
        _pt(0.71, 0.260, w, h),
        _pt(0.70, 0.290, w, h),
    )
    path.curveToPoint_controlPoint1_controlPoint2_(
        _pt(0.855, 0.465, w, h),
        _pt(0.82, 0.345, w, h),
        _pt(0.855, 0.405, w, h),
    )
    # Right vertical side -> rounded bottom right
    path.lineToPoint_(_pt(0.855, 0.785, w, h))
    path.curveToPoint_controlPoint1_controlPoint2_(
        _pt(0.74, 0.895, w, h),
        _pt(0.855, 0.860, w, h),
        _pt(0.805, 0.895, w, h),
    )
    # Bottom flat -> rounded bottom left
    path.lineToPoint_(_pt(0.26, 0.895, w, h))
    path.curveToPoint_controlPoint1_controlPoint2_(
        _pt(0.145, 0.785, w, h),
        _pt(0.195, 0.895, w, h),
        _pt(0.145, 0.860, w, h),
    )
    # Left vertical side -> shoulder left -> neck top-left
    path.lineToPoint_(_pt(0.145, 0.465, w, h))
    path.curveToPoint_controlPoint1_controlPoint2_(
        _pt(0.30, 0.305, w, h),
        _pt(0.145, 0.405, w, h),
        _pt(0.18, 0.345, w, h),
    )
    path.curveToPoint_controlPoint1_controlPoint2_(
        _pt(0.32, 0.245, w, h),
        _pt(0.30, 0.290, w, h),
        _pt(0.29, 0.260, w, h),
    )
    path.closePath()
    return path


def _draw_png_if_present(bundle: Optional[SkinAssetBundle], key: str, w: float, h: float) -> bool:
    if not HAS_COCOA or bundle is None:
        return False
    img = bundle.image_for(key)
    if img is None:
        return False
    img.drawInRect_fromRect_operation_fraction_respectFlipped_hints_(
        NSMakeRect(0, 0, w, h),
        NSZeroRect,
        NSCompositingOperationSourceOver,
        1.0,
        True,
        None,
    )
    return True


def _manifest_body_path(w: float, h: float, manifest: SkinManifest) -> Any:
    """Build an NSBezierPath from manifest.jar_body_polygon for skin-aligned clipping/tinting."""
    pts = manifest.jar_body_polygon
    if len(pts) < 3:
        return _jar_outer_path(w, h)
    path = NSBezierPath.bezierPath()
    path.moveToPoint_(_pt(pts[0][0], pts[0][1], w, h))
    for px, py in pts[1:]:
        path.lineToPoint_(_pt(px, py, w, h))
    path.closePath()
    return path


def draw_layer_shadow(w: float, h: float, manifest: SkinManifest) -> None:
    """L0: Soft ambient contact shadow grounded beneath the jar."""
    if not HAS_COCOA:
        return
    if manifest.jar_body_polygon:
        xs = [p[0] for p in manifest.jar_body_polygon]
        ys = [p[1] for p in manifest.jar_body_polygon]
        min_x, max_x = min(xs), max(xs)
        max_y = max(ys)
        sw = (max_x - min_x) * 0.82 * w
        sx = (min_x + max_x) * 0.5 * w - sw * 0.5
        sy = (max_y - 0.025) * h
        sh = h * 0.048
        shadow_rect = NSMakeRect(sx, sy, sw, sh)
    else:
        shadow_rect = NSMakeRect(w * 0.17, h * 0.875, w * 0.66, h * 0.055)
    oval = NSBezierPath.bezierPathWithOvalInRect_(shadow_rect)
    grad = NSGradient.alloc().initWithColors_([
        NSColor.colorWithCalibratedRed_green_blue_alpha_(0.05, 0.07, 0.09, 0.22),
        NSColor.colorWithCalibratedRed_green_blue_alpha_(0.05, 0.07, 0.09, 0.0),
    ])
    grad.drawInBezierPath_relativeCenterPosition_(oval, NSMakePoint(0.0, 0.0))


def draw_layer_jar_back(
    w: float,
    h: float,
    manifest: SkinManifest,
    glass_tone: str = "clear",
    bundle: Optional[SkinAssetBundle] = None,
) -> None:
    """L1: Rear glass body with optical contrast and optional smoked tone (A3)."""
    if not HAS_COCOA:
        return
    if _draw_png_if_present(bundle, "jarBack", w, h):
        return

    # If a real PNG jarFront skin is loaded (e.g. v0.2 single-layer transparent glass PNG),
    # keep "clear" mode 100% crystal-clear with zero dark backing, and apply only a subtle
    # clipped smoked tint when the user explicitly selects "smoked" tone (A3).
    if bundle is not None and bundle.image_for("jarFront") is not None:
        if glass_tone == "smoked":
            body = _manifest_body_path(w, h, manifest)
            grad = NSGradient.alloc().initWithColors_([
                NSColor.colorWithCalibratedRed_green_blue_alpha_(0.10, 0.13, 0.16, 0.14),
                NSColor.colorWithCalibratedRed_green_blue_alpha_(0.08, 0.11, 0.14, 0.22),
                NSColor.colorWithCalibratedRed_green_blue_alpha_(0.06, 0.09, 0.12, 0.26),
            ])
            grad.drawInBezierPath_angle_(body, 90.0)
        return

    body = _jar_outer_path(w, h)
    is_smoked = glass_tone == "smoked"

    # Subtle glass fill — stronger warm-charcoal tint in smoked mode for bright wallpapers
    top_alpha = 0.26 if is_smoked else 0.11
    mid_alpha = 0.34 if is_smoked else 0.15
    bot_alpha = 0.40 if is_smoked else 0.20

    grad = NSGradient.alloc().initWithColors_([
        NSColor.colorWithCalibratedRed_green_blue_alpha_(0.14, 0.18, 0.22, top_alpha),
        NSColor.colorWithCalibratedRed_green_blue_alpha_(0.11, 0.15, 0.18, mid_alpha),
        NSColor.colorWithCalibratedRed_green_blue_alpha_(0.08, 0.12, 0.14, bot_alpha),
    ])
    grad.drawInBezierPath_angle_(body, 90.0)

    # Thick glass bottom base refraction
    base_rect = NSMakeRect(w * 0.21, h * 0.845, w * 0.58, h * 0.042)
    base_oval = NSBezierPath.bezierPathWithOvalInRect_(base_rect)
    NSColor.colorWithCalibratedRed_green_blue_alpha_(
        0.10, 0.14, 0.16, 0.26 if is_smoked else 0.16
    ).setFill()
    base_oval.fill()


def draw_layer_moss(
    w: float,
    h: float,
    manifest: SkinManifest,
    bundle: Optional[SkinAssetBundle] = None,
) -> None:
    """L2: Low soft moss bed at the bottom interior (no flowers)."""
    if not HAS_COCOA:
        return
    if _draw_png_if_present(bundle, "moss", w, h):
        return

    ctx = NSGraphicsContext.currentContext()
    ctx.saveGraphicsState()
    _jar_outer_path(w, h).addClip()

    # Soft organic overlapping moss cushions (forest green -> gentle olive highlight)
    cushions = [
        (0.15, 0.79, 0.34, 0.12, (0.14, 0.27, 0.15, 0.90)),
        (0.45, 0.785, 0.40, 0.13, (0.12, 0.25, 0.14, 0.92)),
        (0.28, 0.80, 0.38, 0.11, (0.19, 0.35, 0.18, 0.92)),
        (0.18, 0.82, 0.64, 0.09, (0.10, 0.21, 0.11, 0.95)),
        (0.25, 0.805, 0.22, 0.06, (0.27, 0.44, 0.22, 0.65)),
        (0.50, 0.80, 0.24, 0.065, (0.24, 0.41, 0.20, 0.60)),
    ]
    for cx, cy, cw, ch, rgba in cushions:
        p = NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(cx * w, cy * h, cw * w, ch * h))
        NSColor.colorWithCalibratedRed_green_blue_alpha_(*rgba).setFill()
        p.fill()

    ctx.restoreGraphicsState()


def _gaussian_alpha(t: float, k: float) -> float:
    """Smooth Gaussian falloff normalized to 1.0 at t=0 and exactly 0.0 at t=1."""
    if t <= 0.0:
        return 1.0
    if t >= 1.0:
        return 0.0
    e_k = math.exp(-k)
    return (math.exp(-k * t * t) - e_k) / (1.0 - e_k)


def _draw_gaussian_radial(
    cg_ctx: Any,
    cx: float,
    cy: float,
    radius: float,
    peak_alpha: float,
    color_stops: list[tuple[float, float, float]],
    locations: list[float],
    falloff_k: float,
) -> None:
    """Draw a smooth multi-stop Gaussian radial gradient with zero hard edge."""
    if radius <= 0.2 or peak_alpha <= 0.002 or _RGB_COLORSPACE is None:
        return

    components: list[float] = []
    for loc, (r, g, b) in zip(locations, color_stops):
        a = max(0.0, min(1.0, peak_alpha * _gaussian_alpha(loc, falloff_k)))
        components.extend((r, g, b, a))

    grad = CGGradientCreateWithColorComponents(_RGB_COLORSPACE, components, locations, len(locations))
    if grad is None:
        return
    center = CGPointMake(cx, cy)
    CGContextDrawRadialGradient(cg_ctx, grad, center, 0.0, center, radius, 0)


def draw_layer_fireflies_and_glow(
    w: float,
    h: float,
    samples: list[FireflyRenderSample],
    scale: float = 1.0,
    bundle: Optional[SkinAssetBundle] = None,
) -> None:
    """L3 (Soft bioluminescent halo) + L4 (Delicate luminous core).

    When the active skin provides `firefly_halo.png` and `firefly_core.png`
    (v0.3 asset contract), renders those RGBA sprites with independent brightness,
    glow radius, and glow intensity scaling. Otherwise falls back to the 3-layer
    CoreGraphics Gaussian radial gradient renderer.
    """
    if not HAS_COCOA or not samples:
        return

    halo_img = bundle.image_for("fireflyHalo") if bundle is not None else None
    core_img = bundle.image_for("fireflyCore") if bundle is not None else None

    if halo_img is not None and core_img is not None:
        # Proportions scaled ~1.4x from v0.3 layout.json so every firefly reads clearly
        # as a warm luminous orb (never a tiny dust speck), even on mid-gray desktops.
        small_boost = max(1.0, (135.0 / max(60.0, float(w))) ** 0.35)
        ns_ctx = NSGraphicsContext.currentContext()
        cg_ctx = ns_ctx.CGContext() if ns_ctx is not None else None
        halo_locs = [0.0, 0.18, 0.38, 0.60, 0.82, 1.0]
        spark_locs = [0.0, 0.22, 0.48, 0.74, 1.0]

        # Pass 1: Soft outer halos (v0.3 firefly_halo.png + warm golden luminous bloom)
        for s in samples:
            cx = s.u * w
            cy = s.v * h
            glow_ratio = max(0.35, s.glow_radius_pt / 14.0)
            today_sz = 1.14 if s.is_today else 1.0
            hover_sz = 1.22 if s.is_hovered else 1.0
            halo_size = max(
                12.0,
                (76.0 / 600.0) * w * small_boost * glow_ratio * s.size_scale * today_sz * hover_sz,
            )
            intensity_ratio = max(0.15, min(1.35, s.glow_intensity / 0.72))
            halo_alpha = min(
                1.0,
                (0.22 + 0.78 * s.brightness) * intensity_ratio * (1.0 if s.is_today else 0.92)
                + (0.16 if s.is_hovered else 0.0),
            )
            halo_img.drawInRect_fromRect_operation_fraction_respectFlipped_hints_(
                NSMakeRect(cx - halo_size * 0.5, cy - halo_size * 0.5, halo_size, halo_size),
                NSZeroRect,
                NSCompositingOperationSourceOver,
                halo_alpha,
                True,
                None,
            )
            # Warm golden-chartreuse luminous radiance so fireflies glow cleanly on gray/dark desktops
            if cg_ctx is not None:
                lime = max(0.0, min(1.0, (s.hue_shift + 0.035) / 0.07))
                rad_colors = [
                    (1.00, 0.96, 0.68),
                    (0.99 - 0.04 * lime, 0.92 + 0.03 * lime, 0.46 - 0.08 * lime),
                    (0.96 - 0.06 * lime, 0.86 + 0.04 * lime, 0.30 - 0.06 * lime),
                    (0.92 - 0.06 * lime, 0.80 + 0.04 * lime, 0.22 - 0.04 * lime),
                    (0.88 - 0.06 * lime, 0.76 + 0.04 * lime, 0.18),
                    (0.86 - 0.06 * lime, 0.74 + 0.04 * lime, 0.16),
                ]
                rad_peak = min(
                    0.50,
                    (0.36 if s.is_today else 0.30) * s.brightness * intensity_ratio
                    + (0.12 if s.is_hovered else 0.0),
                )
                _draw_gaussian_radial(
                    cg_ctx, cx, cy, halo_size * 0.48, rad_peak, rad_colors, halo_locs, falloff_k=5.4
                )

        # Pass 2: Crisp luminous cores (v0.3 firefly_core.png + bright ivory-gold pinpoint heart)
        for s in samples:
            cx = s.u * w
            cy = s.v * h
            today_sz = 1.14 if s.is_today else 1.0
            hover_sz = 1.20 if s.is_hovered else 1.0
            core_size = max(
                4.8,
                (22.0 / 600.0) * w * small_boost * s.size_scale * today_sz * hover_sz,
            )
            core_alpha = min(
                1.0,
                (0.32 + 0.68 * s.brightness) * (1.04 if s.is_today else 0.96)
                + (0.12 if s.is_hovered else 0.0),
            )
            core_img.drawInRect_fromRect_operation_fraction_respectFlipped_hints_(
                NSMakeRect(cx - core_size * 0.5, cy - core_size * 0.5, core_size, core_size),
                NSZeroRect,
                NSCompositingOperationSourceOver,
                core_alpha,
                True,
                None,
            )
            # Tiny luminous ivory-white pinpoint heart so it reads unmistakably as glowing light
            if cg_ctx is not None:
                spark_r = max(1.6, core_size * 0.27)
                spark_peak = min(
                    1.0,
                    (0.38 + 0.62 * s.brightness) * (1.06 if s.is_today else 0.94),
                )
                spark_colors = [
                    (1.00, 1.00, 0.96),
                    (1.00, 0.99, 0.86),
                    (1.00, 0.95, 0.64),
                    (0.98, 0.88, 0.38),
                    (0.96, 0.84, 0.30),
                ]
                _draw_gaussian_radial(
                    cg_ctx, cx, cy, spark_r, spark_peak, spark_colors, spark_locs, falloff_k=4.2
                )
        return

    ns_ctx = NSGraphicsContext.currentContext()
    if ns_ctx is None:
        return
    cg_ctx = ns_ctx.CGContext()

    outer_locs = [0.0, 0.14, 0.28, 0.44, 0.62, 0.80, 1.0]
    mid_locs = [0.0, 0.15, 0.30, 0.48, 0.66, 0.84, 1.0]
    core_locs = [0.0, 0.18, 0.36, 0.56, 0.78, 1.0]

    # Derive visual size proportionally from actual rendered jar width `w` (reference 240pt)
    # so fireflies stay delicate at desktop-icon size (~96pt) and lush when expanded (~230pt).
    visual_scale = max(0.45, (max(32.0, float(w)) / 240.0) ** 0.72)

    CGContextSaveGState(cg_ctx)
    try:
        # Pass 1: Layer 1 — Outer soft yellow-chartreuse atmosphere
        for s in samples:
            cx = s.u * w
            cy = s.v * h
            # Map hue_shift (-0.035..+0.035) to natural honey-gold <-> chartreuse-lime blend
            lime = max(0.0, min(1.0, (s.hue_shift + 0.035) / 0.07))

            r0 = 0.94 - 0.06 * lime
            g0 = 0.95 + 0.02 * lime
            b0 = 0.44 - 0.08 * lime

            r1 = 0.84 - 0.07 * lime
            g1 = 0.89 + 0.03 * lime
            b1 = 0.28 - 0.06 * lime

            today_boost = 1.12 if s.is_today else 1.0
            hover_boost = 1.24 if s.is_hovered else 1.0

            # Extended radius with steep Gaussian (k=6.0) ensures alpha melts to 0.0 invisibly
            outer_r = max(4.5, s.glow_radius_pt * 1.55 * visual_scale * s.size_scale * today_boost * hover_boost)
            outer_peak = min(
                0.42,
                (0.27 if s.is_today else 0.22) * s.glow_intensity * s.brightness + (0.09 if s.is_hovered else 0.0),
            )
            outer_colors = [
                (r0, g0, b0),
                (r0 * 0.98 + r1 * 0.02, g0 * 0.98 + g1 * 0.02, b0 * 0.95 + b1 * 0.05),
                (r0 * 0.70 + r1 * 0.30, g0 * 0.70 + g1 * 0.30, b0 * 0.60 + b1 * 0.40),
                (r0 * 0.35 + r1 * 0.65, g0 * 0.35 + g1 * 0.65, b0 * 0.30 + b1 * 0.70),
                (r1, g1, b1),
                (r1 * 0.95, g1 * 0.97, b1 * 0.90),
                (r1 * 0.92, g1 * 0.95, b1 * 0.85),
            ]
            _draw_gaussian_radial(cg_ctx, cx, cy, outer_r, outer_peak, outer_colors, outer_locs, falloff_k=6.2)

        # Pass 2: Layer 2 (Inner warm golden-lime bloom) + Layer 3 (Delicate luminous heart)
        for s in samples:
            cx = s.u * w
            cy = s.v * h
            lime = max(0.0, min(1.0, (s.hue_shift + 0.035) / 0.07))

            today_boost = 1.12 if s.is_today else 1.0
            hover_boost = 1.18 if s.is_hovered else 1.0

            # Layer 2: Inner bioluminescent bloom (#FFF8BE -> #F3EC6C -> #CBE048 -> 0.0)
            mid_r = max(2.8, s.glow_radius_pt * 0.56 * visual_scale * s.size_scale * today_boost * hover_boost)
            mid_peak = min(
                0.86,
                (0.80 if s.is_today else 0.72) * s.brightness * (0.55 + 0.45 * s.glow_intensity)
                + (0.10 if s.is_hovered else 0.0),
            )
            mr_mid = 0.96 - 0.04 * lime
            mg_mid = 0.93 + 0.03 * lime
            mb_mid = 0.44 - 0.08 * lime

            mr_edge = 0.84 - 0.06 * lime
            mg_edge = 0.88 + 0.03 * lime
            mb_edge = 0.28 - 0.04 * lime

            mid_colors = [
                (1.00, 0.98, 0.78),
                (0.99, 0.96, 0.66),
                (mr_mid, mg_mid, mb_mid),
                (mr_mid * 0.55 + mr_edge * 0.45, mg_mid * 0.55 + mg_edge * 0.45, mb_mid * 0.55 + mb_edge * 0.45),
                (mr_edge, mg_edge, mb_edge),
                (mr_edge, mg_edge, mb_edge),
                (mr_edge, mg_edge, mb_edge),
            ]
            _draw_gaussian_radial(cg_ctx, cx, cy, mid_r, mid_peak, mid_colors, mid_locs, falloff_k=5.4)

            # Layer 3: Delicate luminous heart (#FFFFF5 -> #FFF7B4 -> #E5EE68 -> 0.0, NO hard dot)
            core_r = (3.6 if s.is_today else 2.85) * visual_scale * s.size_scale * (1.16 if s.is_hovered else 1.0)
            core_peak = min(1.0, (0.42 + 0.58 * s.brightness) * (1.05 if s.is_today else 0.96))
            core_colors = [
                (1.00, 1.00, 0.95),
                (1.00, 0.99, 0.84),
                (0.99, 0.96, 0.66),
                (0.94 - 0.04 * lime, 0.94 + 0.02 * lime, 0.44 - 0.06 * lime),
                (0.86 - 0.05 * lime, 0.90 + 0.02 * lime, 0.30 - 0.05 * lime),
                (0.84 - 0.05 * lime, 0.88 + 0.02 * lime, 0.28 - 0.05 * lime),
            ]
            _draw_gaussian_radial(cg_ctx, cx, cy, core_r, core_peak, core_colors, core_locs, falloff_k=4.6)
    finally:
        CGContextRestoreGState(cg_ctx)


def draw_layer_jar_front(
    w: float,
    h: float,
    manifest: SkinManifest,
    glass_tone: str = "clear",
    bundle: Optional[SkinAssetBundle] = None,
) -> None:
    """L5: Front curved glass specular highlights & optical rim contour (A3)."""
    if not HAS_COCOA:
        return
    if _draw_png_if_present(bundle, "jarFront", w, h):
        return

    body = _jar_outer_path(w, h)
    is_smoked = glass_tone == "smoked"

    # Subtle dark-glass outer contour for crisp readability on bright wallpapers
    body.setLineWidth_(max(1.2, w * 0.008))
    NSColor.colorWithCalibratedRed_green_blue_alpha_(
        0.16, 0.21, 0.25, 0.44 if is_smoked else 0.30
    ).setStroke()
    body.stroke()

    # Left vertical curved glass specular highlight
    hl_left = NSBezierPath.bezierPath()
    hl_left.moveToPoint_(_pt(0.205, 0.45, w, h))
    hl_left.curveToPoint_controlPoint1_controlPoint2_(
        _pt(0.205, 0.76, w, h),
        _pt(0.185, 0.55, w, h),
        _pt(0.185, 0.68, w, h),
    )
    hl_left.setLineWidth_(max(2.0, w * 0.018))
    hl_left.setLineCapStyle_(1)  # NSRoundLineCapStyle
    NSColor.colorWithCalibratedRed_green_blue_alpha_(1.0, 1.0, 1.0, 0.32).setStroke()
    hl_left.stroke()

    # Right soft rim highlight
    hl_right = NSBezierPath.bezierPath()
    hl_right.moveToPoint_(_pt(0.805, 0.47, w, h))
    hl_right.curveToPoint_controlPoint1_controlPoint2_(
        _pt(0.805, 0.74, w, h),
        _pt(0.822, 0.56, w, h),
        _pt(0.822, 0.66, w, h),
    )
    hl_right.setLineWidth_(max(1.2, w * 0.009))
    hl_right.setLineCapStyle_(1)
    NSColor.colorWithCalibratedRed_green_blue_alpha_(1.0, 1.0, 1.0, 0.22).setStroke()
    hl_right.stroke()

    # Glass lip rim oval at jar mouth
    lip_rect = NSMakeRect(w * 0.305, h * 0.236, w * 0.39, h * 0.024)
    lip = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(lip_rect, w * 0.012, h * 0.012)
    NSColor.colorWithCalibratedRed_green_blue_alpha_(1.0, 1.0, 1.0, 0.28).setFill()
    lip.fill()
    lip.setLineWidth_(max(1.0, w * 0.005))
    NSColor.colorWithCalibratedRed_green_blue_alpha_(0.20, 0.25, 0.28, 0.32).setStroke()
    lip.stroke()


def draw_layer_twine(
    w: float,
    h: float,
    manifest: SkinManifest,
    bundle: Optional[SkinAssetBundle] = None,
) -> None:
    """L6: Natural jute twine wrapped gently around the jar neck."""
    if not HAS_COCOA:
        return
    if _draw_png_if_present(bundle, "twine", w, h):
        return
    # Skip procedural twine when skin explicitly integrates twine into jarFront PNG
    if bundle is not None and bundle.image_for("jarFront") is not None and not manifest.layers.get("twine"):
        return

    # Three soft twine strands wrapped around the neck
    strand_ys = (0.284, 0.296, 0.308)
    for idx, sy in enumerate(strand_ys):
        p = NSBezierPath.bezierPath()
        p.moveToPoint_(_pt(0.30, sy, w, h))
        p.curveToPoint_controlPoint1_controlPoint2_(
            _pt(0.70, sy + (0.003 if idx == 1 else -0.002), w, h),
            _pt(0.43, sy + 0.012, w, h),
            _pt(0.57, sy + 0.012, w, h),
        )
        p.setLineWidth_(max(1.8, w * 0.012))
        p.setLineCapStyle_(1)
        shade = 0.66 - idx * 0.05
        NSColor.colorWithCalibratedRed_green_blue_alpha_(
            shade, shade * 0.78, shade * 0.54, 0.92
        ).setStroke()
        p.stroke()

    # Small twine knot & hanging tails on right neck
    knot = NSBezierPath.bezierPathWithOvalInRect_(
        NSMakeRect(w * 0.59, h * 0.292, w * 0.042, h * 0.026)
    )
    NSColor.colorWithCalibratedRed_green_blue_alpha_(0.58, 0.44, 0.29, 0.95).setFill()
    knot.fill()

    for dx, dy in ((0.03, 0.06), (-0.015, 0.055)):
        tail = NSBezierPath.bezierPath()
        tail.moveToPoint_(_pt(0.612, 0.305, w, h))
        tail.curveToPoint_controlPoint1_controlPoint2_(
            _pt(0.612 + dx, 0.305 + dy, w, h),
            _pt(0.612 + dx * 0.4, 0.305 + dy * 0.55, w, h),
            _pt(0.612 + dx * 0.85, 0.305 + dy * 0.85, w, h),
        )
        tail.setLineWidth_(max(1.4, w * 0.0085))
        tail.setLineCapStyle_(1)
        NSColor.colorWithCalibratedRed_green_blue_alpha_(0.60, 0.46, 0.31, 0.88).setStroke()
        tail.stroke()


def draw_layer_cork(
    w: float,
    h: float,
    manifest: SkinManifest,
    lift_progress: float = 0.0,
    bundle: Optional[SkinAssetBundle] = None,
) -> None:
    """L7: Natural cork stopper with smooth lift & tilt transform (B1)."""
    if not HAS_COCOA:
        return

    p = max(0.0, min(1.0, float(lift_progress)))
    # Smoothstep for organic motion
    eased = p * p * (3.0 - 2.0 * p)
    dx = manifest.cork_lift_offset.dx * w * eased
    dy = manifest.cork_lift_offset.dy * h * eased
    rot = manifest.cork_lift_offset.rotate_deg * eased

    ctx = NSGraphicsContext.currentContext()
    ctx.saveGraphicsState()

    if eased > 0.0001:
        cr = manifest.cork_hit_rect
        pivot_x = w * (cr.x + cr.w * 0.5)
        pivot_y = h * (cr.y + cr.h * 0.5)
        xf = NSAffineTransform.transform()
        xf.translateXBy_yBy_(pivot_x + dx, pivot_y + dy)
        xf.rotateByDegrees_(rot)
        xf.translateXBy_yBy_(-pivot_x, -pivot_y)
        xf.concat()

    if _draw_png_if_present(bundle, "cork", w, h):
        ctx.restoreGraphicsState()
        return

    # Tapered natural cork stopper
    cork = NSBezierPath.bezierPath()
    cork.moveToPoint_(_pt(0.355, 0.155, w, h))
    cork.lineToPoint_(_pt(0.645, 0.155, w, h))
    cork.curveToPoint_controlPoint1_controlPoint2_(
        _pt(0.660, 0.175, w, h),
        _pt(0.660, 0.158, w, h),
        _pt(0.660, 0.166, w, h),
    )
    cork.lineToPoint_(_pt(0.630, 0.258, w, h))
    cork.lineToPoint_(_pt(0.370, 0.258, w, h))
    cork.lineToPoint_(_pt(0.340, 0.175, w, h))
    cork.curveToPoint_controlPoint1_controlPoint2_(
        _pt(0.355, 0.155, w, h),
        _pt(0.340, 0.166, w, h),
        _pt(0.340, 0.158, w, h),
    )
    cork.closePath()

    grad = NSGradient.alloc().initWithColors_([
        NSColor.colorWithCalibratedRed_green_blue_alpha_(0.78, 0.62, 0.44, 0.98),
        NSColor.colorWithCalibratedRed_green_blue_alpha_(0.69, 0.52, 0.35, 0.98),
        NSColor.colorWithCalibratedRed_green_blue_alpha_(0.58, 0.42, 0.27, 0.98),
    ])
    grad.drawInBezierPath_angle_(cork, 0.0)

    cork.setLineWidth_(max(1.0, w * 0.005))
    NSColor.colorWithCalibratedRed_green_blue_alpha_(0.40, 0.28, 0.18, 0.55).setStroke()
    cork.stroke()

    # Subtle organic cork pores
    pores = [
        (0.41, 0.185, 0.014),
        (0.52, 0.178, 0.012),
        (0.58, 0.205, 0.015),
        (0.45, 0.222, 0.013),
        (0.54, 0.232, 0.011),
        (0.39, 0.212, 0.010),
    ]
    NSColor.colorWithCalibratedRed_green_blue_alpha_(0.44, 0.31, 0.19, 0.38).setFill()
    for px, py, pr in pores:
        dot = NSBezierPath.bezierPathWithOvalInRect_(
            NSMakeRect(px * w, py * h, pr * w, pr * w * 0.7)
        )
        dot.fill()

    ctx.restoreGraphicsState()
