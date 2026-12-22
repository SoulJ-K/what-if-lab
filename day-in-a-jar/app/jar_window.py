"""Borderless transparent per-jar NSWindow & JarView with cached static layers,
click-through hit-testing, B1 cork/condensation animations, drag & Option+Scroll resize.
"""

from __future__ import annotations

import math
from typing import Callable, Optional

import objc
from Cocoa import (
    NSAffineTransform,
    NSBackingStoreBuffered,
    NSBezierPath,
    NSBitmapImageRep,
    NSCalibratedRGBColorSpace,
    NSColor,
    NSCompositingOperationSourceOver,
    NSEvent,
    NSEventModifierFlagOption,
    NSFloatingWindowLevel,
    NSGradient,
    NSGraphicsContext,
    NSImage,
    NSMakePoint,
    NSMakeRect,
    NSMakeSize,
    NSMenu,
    NSNormalWindowLevel,
    NSScreen,
    NSTrackingActiveAlways,
    NSTrackingArea,
    NSTrackingInVisibleRect,
    NSTrackingMouseEnteredAndExited,
    NSTrackingMouseMoved,
    NSView,
    NSWindow,
    NSWindowCollectionBehaviorCanJoinAllSpaces,
    NSWindowCollectionBehaviorIgnoresCycle,
    NSWindowCollectionBehaviorStationary,
    NSWindowStyleMaskBorderless,
    NSZeroRect,
)
from Quartz import (
    CGContextScaleCTM,
    CGContextTranslateCTM,
    CGWindowLevelForKey,
    kCGDesktopIconWindowLevelKey,
)

from .assets import (
    SkinAssetBundle,
    SkinManifest,
    draw_layer_cork,
    draw_layer_fireflies_and_glow,
    draw_layer_jar_back,
    draw_layer_jar_front,
    draw_layer_moss,
    draw_layer_shadow,
    draw_layer_twine,
    hit_test_cork,
    hit_test_jar_body,
)
from .firefly_engine import FireflyEngine, FireflyRenderSample
from .models import FireflyConfig, Jar


MIN_SCALE = 0.70
MAX_SCALE = 5.5
EXPANDED_SCALE = 4.4
EXPAND_THRESHOLD_SCALE = 3.2
EXPAND_ANIM_DURATION = 0.20
DRAG_THRESHOLD_PT = 4.0
CORK_LIFT_DURATION = 0.30
CONDENSE_DURATION = 0.35
CORK_CLOSE_DELAY = 0.55


def clamp_window_origin_to_screens(x: float, y: float, w: float, h: float) -> tuple[float, float]:
    """Ensure a jar window stays reachable inside an active screen's visible frame."""
    screens = NSScreen.screens() or []
    if not screens:
        return (x, y)

    cx, cy = x + w * 0.5, y + h * 0.5
    best_screen = screens[0]
    best_dist = float("inf")
    for sc in screens:
        vf = sc.visibleFrame()
        if vf.origin.x <= cx <= vf.origin.x + vf.size.width and vf.origin.y <= cy <= vf.origin.y + vf.size.height:
            best_screen = sc
            break
        sx = max(vf.origin.x, min(vf.origin.x + vf.size.width, cx))
        sy = max(vf.origin.y, min(vf.origin.y + vf.size.height, cy))
        d = math.hypot(cx - sx, cy - sy)
        if d < best_dist:
            best_dist = d
            best_screen = sc

    vf = best_screen.visibleFrame()
    min_x = vf.origin.x - w * 0.15
    max_x = vf.origin.x + vf.size.width - w * 0.85
    min_y = vf.origin.y - h * 0.10
    max_y = vf.origin.y + vf.size.height - h * 0.85
    return (max(min_x, min(max_x, x)), max(min_y, min(max_y, y)))


def _ease_out_cubic(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1.0 - (1.0 - t) ** 3


def _ease_in_out_cubic(t: float) -> float:
    t = max(0.0, min(1.0, t))
    if t < 0.5:
        return 4.0 * t * t * t
    return 1.0 - ((-2.0 * t + 2.0) ** 3) / 2.0


def _render_flipped_cache(w: float, h: float, scale_factor: float, draw_fn: Callable[[float, float], None]) -> Optional[NSImage]:
    """Render static layers into a Retina-resolution offscreen NSImage using flipped top-left coords."""
    try:
        sf = max(1.0, min(3.0, float(scale_factor)))
        px_w = max(2, int(round(w * sf)))
        px_h = max(2, int(round(h * sf)))
        rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
            None, px_w, px_h, 8, 4, True, False, NSCalibratedRGBColorSpace, 0, 0
        )
        if rep is None:
            return None
        rep.setSize_(NSMakeSize(w, h))

        bm_ctx = NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep)
        if bm_ctx is None:
            return None

        cg_ctx = bm_ctx.CGContext()
        flipped_ctx = NSGraphicsContext.graphicsContextWithCGContext_flipped_(cg_ctx, True)
        NSGraphicsContext.saveGraphicsState()
        try:
            NSGraphicsContext.setCurrentContext_(flipped_ctx)
            # rep.setSize_(NSMakeSize(w, h)) already applies the Retina backing scale (sf)
            # on bm_ctx.CGContext(), so we only flip Y into top-left logical coords (w, h).
            CGContextTranslateCTM(cg_ctx, 0.0, h)
            CGContextScaleCTM(cg_ctx, 1.0, -1.0)
            draw_fn(w, h)
            flipped_ctx.flushGraphics()
        finally:
            NSGraphicsContext.restoreGraphicsState()

        img = NSImage.alloc().initWithSize_(NSMakeSize(w, h))
        img.addRepresentation_(rep)
        return img
    except Exception:
        return None


class JarView(NSView):
    """Flipped transparent view rendering the 8 jar layers + hover + B1 animations."""

    def initWithFrame_jar_manifest_bundle_engine_callbacks_(
        self,
        frame,
        jar: Jar,
        manifest: SkinManifest,
        bundle: SkinAssetBundle,
        engine: FireflyEngine,
        callbacks: dict,
    ):
        self = objc.super(JarView, self).initWithFrame_(frame)
        if self is None:
            return None

        self.jar = jar
        self.manifest = manifest
        self.bundle = bundle
        self.engine = engine
        self._callbacks = callbacks

        self._samples: list[FireflyRenderSample] = []
        self.hovered_date: Optional[str] = None
        self.cork_hovered: bool = False

        # B1 cork lift & condensation animation state
        self._cork_lift: float = 0.0
        self._cork_target: float = 0.0
        self._cork_close_countdown: float = 0.0
        self._condense_elapsed: float = -1.0  # >= 0 when active

        # Drag state
        self._dragging: bool = False
        self._drag_started_screen: Optional[tuple[float, float]] = None
        self._window_start_origin: Optional[tuple[float, float]] = None
        self._drag_moved: bool = False
        self._pressed_zone: Optional[str] = None  # "cork" | "firefly" | "body"
        self._pressed_firefly_date: Optional[str] = None

        # Offscreen caches for static layers
        self._back_cache: Optional[NSImage] = None
        self._front_cache: Optional[NSImage] = None
        self._cache_key: Optional[tuple] = None
        # Sub-rect inside this view where the jar itself is drawn (expanded during release)
        self._jar_draw_rect: tuple[float, float, float, float] = (
            0.0,
            0.0,
            float(frame.size.width),
            float(frame.size.height),
        )

        # Click-through state (matches NSWindow initial ignoresMouseEvents=True)
        self._ignoring_mouse: bool = True

        # Tracking area for hover highlight
        self._tracking_area = NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
            self.bounds(),
            NSTrackingMouseMoved | NSTrackingMouseEnteredAndExited | NSTrackingActiveAlways | NSTrackingInVisibleRect,
            self,
            None,
        )
        self.addTrackingArea_(self._tracking_area)
        return self

    def isFlipped(self):
        return True

    def acceptsFirstMouse_(self, event):
        return True

    @objc.python_method
    def setJarDrawRect(self, ox: float, oy: float, jw: float, jh: float) -> None:
        self._jar_draw_rect = (float(ox), float(oy), float(jw), float(jh))

    @objc.python_method
    def isAnimatingCorkOrCondense(self) -> bool:
        return (
            abs(self._cork_target - self._cork_lift) > 0.001
            or self._cork_close_countdown > 0.0
            or self._condense_elapsed >= 0.0
        )

    def invalidateStaticCache(self) -> None:
        self._back_cache = None
        self._front_cache = None
        self._cache_key = None

    def _ensure_static_caches(self, w: float, h: float) -> None:
        win = self.window()
        sf = win.backingScaleFactor() if win is not None else 2.0
        key = (round(w, 1), round(h, 1), round(sf, 2), self.jar.glass_tone, self.manifest.id)
        if self._cache_key == key and self._back_cache is not None and self._front_cache is not None:
            return

        def _draw_back(cw: float, ch: float) -> None:
            draw_layer_shadow(cw, ch, self.manifest)
            draw_layer_jar_back(cw, ch, self.manifest, glass_tone=self.jar.glass_tone, bundle=self.bundle)
            draw_layer_moss(cw, ch, self.manifest, bundle=self.bundle)

        def _draw_front(cw: float, ch: float) -> None:
            draw_layer_jar_front(cw, ch, self.manifest, glass_tone=self.jar.glass_tone, bundle=self.bundle)
            draw_layer_twine(cw, ch, self.manifest, bundle=self.bundle)

        self._back_cache = _render_flipped_cache(w, h, sf, _draw_back)
        self._front_cache = _render_flipped_cache(w, h, sf, _draw_front)
        self._cache_key = key

    def setCorkOpen_(self, open_flag: bool) -> None:
        self._cork_target = 1.0 if open_flag else 0.0
        if open_flag:
            self._cork_close_countdown = 0.0

    def triggerCondenseAnimation(self) -> None:
        """Start B1 memo-to-light condensation at jar mouth, then close cork smoothly."""
        self._cork_target = 1.0
        self._condense_elapsed = 0.0
        self._cork_close_countdown = CONDENSE_DURATION + CORK_CLOSE_DELAY

    def _norm_from_view_point(self, pt) -> tuple[float, float]:
        ox, oy, jw, jh = self._jar_draw_rect
        return ((pt.x - ox) / max(1.0, jw), (pt.y - oy) / max(1.0, jh))

    def _hit_zone(self, norm_x: float, norm_y: float) -> tuple[Optional[str], Optional[str]]:
        """Priority: Cork > Nearest Firefly > Jar Body > Transparent."""
        if hit_test_cork(self.manifest, norm_x, norm_y):
            return ("cork", None)
        ff_date = self.engine.find_nearest_firefly(self.jar, norm_x, norm_y, max_dist=0.058)
        if ff_date is not None:
            return ("firefly", ff_date)
        if hit_test_jar_body(self.manifest, norm_x, norm_y):
            return ("body", None)
        return (None, None)

    def updatePointerHoverAndClickThrough(self) -> None:
        """Update hover state & transparent click-through only when cursor is over this jar window."""
        win = self.window()
        if win is None or not win.isVisible():
            return

        if self._dragging:
            if self._ignoring_mouse:
                self._ignoring_mouse = False
                win.setIgnoresMouseEvents_(False)
            return

        mouse_screen = NSEvent.mouseLocation()
        wf = win.frame()
        in_frame = (
            wf.origin.x <= mouse_screen.x <= wf.origin.x + wf.size.width
            and wf.origin.y <= mouse_screen.y <= wf.origin.y + wf.size.height
        )
        if not in_frame:
            self.hovered_date = None
            self.cork_hovered = False
            if not self._ignoring_mouse:
                self._ignoring_mouse = True
                win.setIgnoresMouseEvents_(True)
            return

        win_pt = win.convertPointFromScreen_(mouse_screen)
        view_pt = self.convertPoint_fromView_(win_pt, None)
        u, v = self._norm_from_view_point(view_pt)
        zone, ff_date = self._hit_zone(u, v)

        self.cork_hovered = zone == "cork"
        self.hovered_date = ff_date if zone == "firefly" else None

        should_ignore = zone is None
        if should_ignore != self._ignoring_mouse:
            self._ignoring_mouse = should_ignore
            win.setIgnoresMouseEvents_(should_ignore)

    @objc.python_method
    def stepFrame(self, dt: float, sim_time: float, today: str, config: FireflyConfig) -> None:
        self.updatePointerHoverAndClickThrough()

        # Cork lift easing
        if self._cork_close_countdown > 0.0:
            self._cork_close_countdown = max(0.0, self._cork_close_countdown - dt)
            if self._cork_close_countdown == 0.0:
                self._cork_target = 0.0

        if abs(self._cork_target - self._cork_lift) > 0.001:
            step = dt / CORK_LIFT_DURATION
            if self._cork_target > self._cork_lift:
                self._cork_lift = min(self._cork_target, self._cork_lift + step)
            else:
                self._cork_lift = max(self._cork_target, self._cork_lift - step)

        # Condensation orb animation
        if self._condense_elapsed >= 0.0:
            self._condense_elapsed += dt
            if self._condense_elapsed >= CONDENSE_DURATION:
                self._condense_elapsed = -1.0

        self._samples = self.engine.step(
            jar=self.jar,
            dt=dt,
            sim_time=sim_time,
            today=today,
            config=config,
            polygon=self.manifest.interior_polygon,
            moss_top_y=self.manifest.moss_top_y,
            hovered_date=self.hovered_date,
        )
        self.setNeedsDisplay_(True)

    def _draw_condensation_orb(self, w: float, h: float) -> None:
        if self._condense_elapsed < 0.0:
            return
        t = min(1.0, self._condense_elapsed / CONDENSE_DURATION)
        eased = _ease_in_out_cubic(t)
        mx, my = self.manifest.mouth_entry_point
        cx = mx * w
        # Start slightly above the mouth (where the memo card sat) and condense into the mouth point
        cy = (my - 0.14 * (1.0 - eased)) * h

        # Shrink from soft warm card halo to crisp bright firefly orb
        cur_scale = w / max(1.0, self.manifest.default_display_width)
        rw = (34.0 * (1.0 - eased) + 8.0) * max(0.55, cur_scale * 0.45)
        rh = (22.0 * (1.0 - eased) + 8.0) * max(0.55, cur_scale * 0.45)

        outer = NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(cx - rw, cy - rh, rw * 2.0, rh * 2.0))
        c_center = NSColor.colorWithCalibratedRed_green_blue_alpha_(1.0, 0.94, 0.72, 0.85 * (0.5 + 0.5 * eased))
        c_edge = NSColor.colorWithCalibratedRed_green_blue_alpha_(1.0, 0.82, 0.35, 0.0)
        NSGradient.alloc().initWithStartingColor_endingColor_(c_center, c_edge).drawInBezierPath_relativeCenterPosition_(
            outer, NSMakePoint(0.0, 0.0)
        )

        core_r = (2.5 + 3.2 * eased) * max(0.55, cur_scale * 0.45)
        NSColor.colorWithCalibratedRed_green_blue_alpha_(1.0, 0.98, 0.86, 0.95).setFill()
        NSBezierPath.bezierPathWithOvalInRect_(
            NSMakeRect(cx - core_r, cy - core_r, core_r * 2.0, core_r * 2.0)
        ).fill()

    def drawRect_(self, rect):
        bounds = self.bounds()
        NSColor.clearColor().set()
        NSBezierPath.fillRect_(bounds)

        ox, oy, w, h = self._jar_draw_rect
        self._ensure_static_caches(w, h)
        jar_bounds = NSMakeRect(0.0, 0.0, w, h)

        ctx = NSGraphicsContext.currentContext()
        ctx.saveGraphicsState()
        try:
            if ox != 0.0 or oy != 0.0:
                tf = NSAffineTransform.transform()
                tf.translateXBy_yBy_(ox, oy)
                tf.concat()

            # L0 + L1 + L2 (cached at tight jar size w x h)
            if self._back_cache is not None:
                self._back_cache.drawInRect_fromRect_operation_fraction_respectFlipped_hints_(
                    jar_bounds, NSZeroRect, NSCompositingOperationSourceOver, 1.0, True, None
                )
            else:
                draw_layer_shadow(w, h, self.manifest)
                draw_layer_jar_back(w, h, self.manifest, glass_tone=self.jar.glass_tone, bundle=self.bundle)
                draw_layer_moss(w, h, self.manifest, bundle=self.bundle)

            # Split fireflies: inside (behind front glass) vs outside (in front of front glass)
            cur_scale = w / max(1.0, self.manifest.default_display_width)
            inside_samples = [s for s in self._samples if not s.is_outside]
            outside_samples = [s for s in self._samples if s.is_outside]

            # L3 + L4 (inside): Fireflies & Glow inside the jar
            if inside_samples:
                draw_layer_fireflies_and_glow(w, h, inside_samples, scale=cur_scale, bundle=self.bundle)

            # L5: Cork Stopper (drawn before front glass lip per v0.3 drawOrder)
            release_lift = self.engine.get_release_cork_lift(self.jar.id)
            if release_lift is not None:
                eased_lift = release_lift
            else:
                eased_lift = _ease_out_cubic(self._cork_lift)
                if self.cork_hovered and self._cork_target == 0.0 and self._cork_lift < 0.01:
                    eased_lift = 0.08  # Subtle hover invite on cork
            draw_layer_cork(w, h, self.manifest, lift_progress=eased_lift, bundle=self.bundle)

            # L6 + L7: Jar Front Glass + Twine (cached)
            if self._front_cache is not None:
                self._front_cache.drawInRect_fromRect_operation_fraction_respectFlipped_hints_(
                    jar_bounds, NSZeroRect, NSCompositingOperationSourceOver, 1.0, True, None
                )
            else:
                draw_layer_jar_front(w, h, self.manifest, glass_tone=self.jar.glass_tone, bundle=self.bundle)
                draw_layer_twine(w, h, self.manifest, bundle=self.bundle)

            # B1 condensation orb entering jar mouth
            self._draw_condensation_orb(w, h)

            # L8 (outside): Released fireflies roaming freely outside & in front of the glass
            if outside_samples:
                draw_layer_fireflies_and_glow(w, h, outside_samples, scale=cur_scale, bundle=self.bundle)
        finally:
            ctx.restoreGraphicsState()

    # ------------------------------------------------------------------
    # Mouse & Scroll Gestures
    # ------------------------------------------------------------------
    def mouseExited_(self, event):
        self.hovered_date = None
        self.cork_hovered = False

    def mouseDown_(self, event):
        pt = self.convertPoint_fromView_(event.locationInWindow(), None)
        u, v = self._norm_from_view_point(pt)
        zone, ff_date = self._hit_zone(u, v)
        if zone is None:
            return

        self._pressed_zone = zone
        self._pressed_firefly_date = ff_date
        self._dragging = True
        self._drag_moved = False
        ms = NSEvent.mouseLocation()
        self._drag_started_screen = (ms.x, ms.y)
        wf = self.window().frame()
        self._window_start_origin = (wf.origin.x, wf.origin.y)

    def mouseDragged_(self, event):
        if not self._dragging or self._drag_started_screen is None or self._window_start_origin is None:
            return
        ms = NSEvent.mouseLocation()
        dx = ms.x - self._drag_started_screen[0]
        dy = ms.y - self._drag_started_screen[1]
        if not self._drag_moved and math.hypot(dx, dy) >= DRAG_THRESHOLD_PT:
            self._drag_moved = True
        if self._drag_moved:
            nx = self._window_start_origin[0] + dx
            ny = self._window_start_origin[1] + dy
            self.window().setFrameOrigin_(NSMakePoint(nx, ny))

    def mouseUp_(self, event):
        if not self._dragging:
            return
        was_dragged = self._drag_moved
        zone = self._pressed_zone
        ff_date = self._pressed_firefly_date

        self._dragging = False
        self._drag_moved = False
        self._pressed_zone = None
        self._pressed_firefly_date = None

        if was_dragged:
            wf = self.window().frame()
            cx, cy = clamp_window_origin_to_screens(wf.origin.x, wf.origin.y, wf.size.width, wf.size.height)
            self.window().setFrameOrigin_(NSMakePoint(cx, cy))
            dx = cx - self._window_start_origin[0] if self._window_start_origin else 0.0
            dy = cy - self._window_start_origin[1] if self._window_start_origin else 0.0
            cb = self._callbacks.get("on_drag_finished")
            if cb:
                cb(self.jar.id, cx, cy, dx, dy)
            return

        # Click (< 4px movement)
        if zone == "cork":
            cb = self._callbacks.get("on_cork_click")
            if cb:
                cb(self.jar.id)
        elif zone == "firefly" and ff_date is not None:
            cb = self._callbacks.get("on_firefly_click")
            if cb:
                cb(self.jar.id, ff_date)
        elif zone == "body":
            cb = self._callbacks.get("on_body_click")
            if cb:
                cb(self.jar.id)

    def scrollWheel_(self, event):
        flags = event.modifierFlags()
        if not (flags & NSEventModifierFlagOption):
            return
        delta = float(event.scrollingDeltaY())
        if abs(delta) < 0.01:
            return
        factor = 1.0 + (0.015 if delta > 0 else -0.015) * min(6.0, abs(delta))
        new_scale = max(MIN_SCALE, min(MAX_SCALE, self.jar.layout.scale * factor))
        if abs(new_scale - self.jar.layout.scale) > 0.002:
            cb = self._callbacks.get("on_scale_changed")
            if cb:
                cb(self.jar.id, new_scale)

    def rightMouseDown_(self, event):
        pt = self.convertPoint_fromView_(event.locationInWindow(), None)
        u, v = self._norm_from_view_point(pt)
        zone, _ = self._hit_zone(u, v)
        if zone is None:
            return
        builder = self._callbacks.get("build_context_menu")
        if builder is not None:
            menu = builder(self.jar.id)
            if menu is not None:
                NSMenu.popUpContextMenu_withEvent_forView_(menu, event, self)


def desktop_jar_window_level(always_on_top: bool = False) -> int:
    """Strictly desktop level (behind ALL normal app windows) by default;
    NSFloatingWindowLevel when always_on_top is enabled.
    """
    if always_on_top:
        return int(NSFloatingWindowLevel)
    return int(CGWindowLevelForKey(kCGDesktopIconWindowLevelKey)) + 1


class JarWindowController:
    """Manages one borderless transparent NSWindow + JarView for a single Jar,
    including desktop-icon resting size & smooth click-to-expand / collapse animation.
    """

    def __init__(
        self,
        jar: Jar,
        manifest: SkinManifest,
        bundle: SkinAssetBundle,
        engine: FireflyEngine,
        callbacks: dict,
        always_on_top: bool = False,
    ) -> None:
        self.jar = jar
        self.manifest = manifest
        self.bundle = bundle
        self.engine = engine
        self._always_on_top = always_on_top

        # Resting vs animated expanded state (never mutates jar.layout.scale when temporarily expanded)
        self.is_expanded: bool = False
        self._display_scale: float = float(jar.layout.scale)
        self._anim_start_scale: float = float(jar.layout.scale)
        self._anim_target_scale: float = float(jar.layout.scale)
        self._anim_elapsed: float = EXPAND_ANIM_DURATION
        self._resting_center: Optional[tuple[float, float]] = None
        # Release canvas expansion state (zero-clipping transparent halo around jar)
        self._release_jar_frame: Optional[tuple[float, float, float, float]] = None
        self._release_padding: Optional[tuple[float, float, float, float]] = None

        w, h = manifest.display_size(jar.layout.scale)
        x, y = clamp_window_origin_to_screens(jar.layout.x, jar.layout.y, w, h)
        jar.layout.x = x
        jar.layout.y = y

        self.window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(x, y, w, h),
            NSWindowStyleMaskBorderless,
            NSBackingStoreBuffered,
            False,
        )
        self.window.setReleasedWhenClosed_(False)
        self.window.setOpaque_(False)
        self.window.setBackgroundColor_(NSColor.clearColor())
        self.window.setHasShadow_(False)
        self.window.setLevel_(desktop_jar_window_level(always_on_top))
        self.window.setCollectionBehavior_(
            NSWindowCollectionBehaviorCanJoinAllSpaces
            | NSWindowCollectionBehaviorStationary
            | NSWindowCollectionBehaviorIgnoresCycle
        )
        self.window.setIgnoresMouseEvents_(True)

        self.view = JarView.alloc().initWithFrame_jar_manifest_bundle_engine_callbacks_(
            NSMakeRect(0, 0, w, h),
            jar,
            manifest,
            bundle,
            engine,
            callbacks,
        )
        self.window.setContentView_(self.view)

        if jar.is_visible and jar.status == "active":
            self.window.orderFrontRegardless()

    def is_animating_scale(self) -> bool:
        return self._anim_elapsed < EXPAND_ANIM_DURATION

    def can_click_expand(self) -> bool:
        return (not self.is_expanded) and (self.jar.layout.scale < EXPAND_THRESHOLD_SCALE)

    def _compute_frame_for_scale(self, scale: float, center: tuple[float, float]) -> tuple[float, float, float, float]:
        w, h = self.manifest.display_size(scale)
        nx, ny = clamp_window_origin_to_screens(center[0] - w * 0.5, center[1] - h * 0.5, w, h)
        return (nx, ny, w, h)

    def _apply_display_frame(self, x: float, y: float, w: float, h: float) -> None:
        self.window.setFrame_display_(NSMakeRect(x, y, w, h), True)
        self.view.setFrame_(NSMakeRect(0, 0, w, h))
        self.view.setJarDrawRect(0.0, 0.0, w, h)
        self.view.invalidateStaticCache()
        self.view.setNeedsDisplay_(True)

    def is_release_canvas_active(self) -> bool:
        return self._release_jar_frame is not None

    def _active_screen_visible_frame(self, cx: float, cy: float):
        screens = NSScreen.screens() or []
        if not screens:
            return NSMakeRect(0.0, 0.0, 1440.0, 900.0)
        best = screens[0]
        for sc in screens:
            vf = sc.visibleFrame()
            if vf.origin.x <= cx <= vf.origin.x + vf.size.width and vf.origin.y <= cy <= vf.origin.y + vf.size.height:
                return vf
        return best.visibleFrame()

    def begin_release_canvas(self, num_entries: int) -> tuple[float, float, float, float]:
        """Expand transparent NSWindow canvas around the jar (0px jar shift) for zero-clipping flight.
        Returns roam_bounds (u_min, u_max, v_min, v_max) in jar-normalized coords.
        """
        if self._release_jar_frame is not None:
            self.end_release_canvas()

        wf = self.window.frame()
        jar_x, jar_y, jar_w, jar_h = float(wf.origin.x), float(wf.origin.y), float(wf.size.width), float(wf.size.height)

        # Scale roaming halo naturally with firefly count N
        t_n = max(0.0, min(1.0, (num_entries - 10.0) / 40.0))
        want_h = max(84.0, jar_w * (0.95 + 0.75 * t_n))
        want_top = max(84.0, jar_h * (0.85 + 0.40 * t_n))
        want_bot = max(42.0, jar_h * (0.35 + 0.10 * t_n))

        vf = self._active_screen_visible_frame(jar_x + jar_w * 0.5, jar_y + jar_h * 0.5)
        pad_l = min(want_h, max(0.0, jar_x - float(vf.origin.x)))
        pad_r = min(want_h, max(0.0, (float(vf.origin.x) + float(vf.size.width)) - (jar_x + jar_w)))
        pad_b = min(want_bot, max(0.0, jar_y - float(vf.origin.y)))
        min_cork_pad = max(16.0, abs(self.manifest.cork_lift_offset.dy) * jar_h)
        avail_top = max(0.0, (float(vf.origin.y) + float(vf.size.height)) - (jar_y + jar_h))
        pad_t = min(max(want_top, min_cork_pad), avail_top)

        self._release_jar_frame = (jar_x, jar_y, jar_w, jar_h)
        self._release_padding = (pad_l, pad_r, pad_t, pad_b)

        total_w = jar_w + pad_l + pad_r
        total_h = jar_h + pad_t + pad_b
        self.window.setFrame_display_(NSMakeRect(jar_x - pad_l, jar_y - pad_b, total_w, total_h), True)
        self.view.setFrame_(NSMakeRect(0.0, 0.0, total_w, total_h))
        # In flipped top-left coords, top padding is oy=pad_t so jar stays at exact screen (jar_x, jar_y)
        self.view.setJarDrawRect(pad_l, pad_t, jar_w, jar_h)
        self.view.setNeedsDisplay_(True)

        # Keep ~22pt inner margin so firefly halos never clip against the expanded window edges
        margin = 22.0
        u_min = -max(0.0, pad_l - margin) / max(1.0, jar_w)
        u_max = 1.0 + max(0.0, pad_r - margin) / max(1.0, jar_w)
        v_min = -max(0.0, pad_t - margin) / max(1.0, jar_h)
        v_max = 1.0 + max(0.0, pad_b - margin) / max(1.0, jar_h)
        return (u_min, u_max, v_min, v_max)

    def end_release_canvas(self) -> None:
        """Seamlessly shrink NSWindow back to the tight jar bounds (0px visual jump)."""
        if self._release_jar_frame is None:
            return
        jar_x, jar_y, jar_w, jar_h = self._release_jar_frame
        self._release_jar_frame = None
        self._release_padding = None
        self.window.setFrame_display_(NSMakeRect(jar_x, jar_y, jar_w, jar_h), True)
        self.view.setFrame_(NSMakeRect(0.0, 0.0, jar_w, jar_h))
        self.view.setJarDrawRect(0.0, 0.0, jar_w, jar_h)
        self.view.setNeedsDisplay_(True)

    def expand(self, instant: bool = False) -> tuple[float, float, float, float]:
        """Smoothly expand a small desktop jar to EXPANDED_SCALE without mutating resting layout."""
        rest_w, rest_h = self.manifest.display_size(self.jar.layout.scale)
        if self._resting_center is None:
            self._resting_center = (self.jar.layout.x + rest_w * 0.5, self.jar.layout.y + rest_h * 0.5)

        self.is_expanded = True
        # Always keep desktop level unless user explicitly enabled always_on_top
        self.window.setLevel_(desktop_jar_window_level(self._always_on_top))
        self.window.orderFrontRegardless()

        target_scale = max(EXPANDED_SCALE, self.jar.layout.scale)
        self._anim_start_scale = self._display_scale
        self._anim_target_scale = target_scale
        if instant:
            self._anim_elapsed = EXPAND_ANIM_DURATION
            self._display_scale = target_scale
            fx, fy, fw, fh = self._compute_frame_for_scale(target_scale, self._resting_center)
            self._apply_display_frame(fx, fy, fw, fh)
        else:
            self._anim_elapsed = 0.0

        return self._compute_frame_for_scale(target_scale, self._resting_center)

    def collapse(self, instant: bool = False) -> None:
        """Smoothly collapse back to resting desktop-icon scale and restore desktop window level."""
        if not self.is_expanded and abs(self._display_scale - self.jar.layout.scale) < 0.005:
            return
        rest_w, rest_h = self.manifest.display_size(self.jar.layout.scale)
        if self._resting_center is None:
            self._resting_center = (self.jar.layout.x + rest_w * 0.5, self.jar.layout.y + rest_h * 0.5)

        self.is_expanded = False
        self._anim_start_scale = self._display_scale
        self._anim_target_scale = float(self.jar.layout.scale)
        if instant:
            self._anim_elapsed = EXPAND_ANIM_DURATION
            self._display_scale = float(self.jar.layout.scale)
            rx, ry = clamp_window_origin_to_screens(self.jar.layout.x, self.jar.layout.y, rest_w, rest_h)
            self._apply_display_frame(rx, ry, rest_w, rest_h)
            self._resting_center = None
            self.window.setLevel_(desktop_jar_window_level(self._always_on_top))
        else:
            self._anim_elapsed = 0.0

    def step_scale_animation(self, dt: float) -> None:
        """Advance smooth expand/collapse animation on each tick."""
        if self._anim_elapsed >= EXPAND_ANIM_DURATION:
            return
        self._anim_elapsed = min(EXPAND_ANIM_DURATION, self._anim_elapsed + dt)
        t = self._anim_elapsed / EXPAND_ANIM_DURATION
        eased = _ease_out_cubic(t)
        self._display_scale = self._anim_start_scale + (self._anim_target_scale - self._anim_start_scale) * eased

        rest_w, rest_h = self.manifest.display_size(self.jar.layout.scale)
        center = self._resting_center or (self.jar.layout.x + rest_w * 0.5, self.jar.layout.y + rest_h * 0.5)

        if self._anim_elapsed >= EXPAND_ANIM_DURATION and not self.is_expanded:
            self._display_scale = float(self.jar.layout.scale)
            rx, ry = clamp_window_origin_to_screens(self.jar.layout.x, self.jar.layout.y, rest_w, rest_h)
            self._apply_display_frame(rx, ry, rest_w, rest_h)
            self._resting_center = None
            self.window.setLevel_(desktop_jar_window_level(self._always_on_top))
        else:
            fx, fy, fw, fh = self._compute_frame_for_scale(self._display_scale, center)
            self._apply_display_frame(fx, fy, fw, fh)

    def handle_drag_finished(self, win_x: float, win_y: float, dx: float, dy: float) -> tuple[float, float, float]:
        """Persist only the resting position even if dragged while temporarily expanded or releasing."""
        if self._release_jar_frame is not None:
            jx, jy, jw, jh = self._release_jar_frame
            self._release_jar_frame = (jx + dx, jy + dy, jw, jh)
        rest_w, rest_h = self.manifest.display_size(self.jar.layout.scale)
        if self.is_expanded or self._release_jar_frame is not None:
            new_rx, new_ry = clamp_window_origin_to_screens(
                self.jar.layout.x + dx, self.jar.layout.y + dy, rest_w, rest_h
            )
            self.jar.layout.x = new_rx
            self.jar.layout.y = new_ry
            if self.is_expanded:
                self._resting_center = (new_rx + rest_w * 0.5, new_ry + rest_h * 0.5)
        else:
            self.jar.layout.x = win_x
            self.jar.layout.y = win_y
        return (self.jar.layout.x, self.jar.layout.y, self.jar.layout.scale)

    def apply_scale(self, new_scale: float) -> tuple[float, float, float]:
        """Set a new persistent resting scale (clears temporary expanded/release state)."""
        if self._release_jar_frame is not None:
            self.engine.cancel_release(self.jar.id)
            self.end_release_canvas()
        new_scale = max(MIN_SCALE, min(MAX_SCALE, float(new_scale)))
        old_frame = self.window.frame()
        cx = old_frame.origin.x + old_frame.size.width * 0.5
        cy = old_frame.origin.y + old_frame.size.height * 0.5

        w, h = self.manifest.display_size(new_scale)
        nx, ny = clamp_window_origin_to_screens(cx - w * 0.5, cy - h * 0.5, w, h)

        self.is_expanded = False
        self._resting_center = None
        self._display_scale = round(new_scale, 3)
        self._anim_start_scale = self._display_scale
        self._anim_target_scale = self._display_scale
        self._anim_elapsed = EXPAND_ANIM_DURATION

        self.jar.layout.scale = round(new_scale, 3)
        self.jar.layout.x = nx
        self.jar.layout.y = ny

        self.window.setLevel_(desktop_jar_window_level(self._always_on_top))
        self._apply_display_frame(nx, ny, w, h)
        return (nx, ny, self.jar.layout.scale)

    def clamp_to_screens(self) -> None:
        wf = self.window.frame()
        nx, ny = clamp_window_origin_to_screens(wf.origin.x, wf.origin.y, wf.size.width, wf.size.height)
        if abs(nx - wf.origin.x) > 0.5 or abs(ny - wf.origin.y) > 0.5:
            self.window.setFrameOrigin_(NSMakePoint(nx, ny))
            if not self.is_expanded:
                self.jar.layout.x = nx
                self.jar.layout.y = ny

    def screen_point_for_norm(self, norm_x: float, norm_y: float) -> tuple[float, float]:
        """Convert normalized top-left jar coords to macOS screen coords (uses target frame if expanding)."""
        if self._release_jar_frame is not None:
            jx, jy, jw, jh = self._release_jar_frame
            return (jx + norm_x * jw, jy + (1.0 - norm_y) * jh)
        if self.is_expanded and self._resting_center is not None and self._anim_elapsed < EXPAND_ANIM_DURATION:
            fx, fy, fw, fh = self._compute_frame_for_scale(self._anim_target_scale, self._resting_center)
            return (fx + norm_x * fw, fy + (1.0 - norm_y) * fh)
        wf = self.window.frame()
        sx = wf.origin.x + norm_x * wf.size.width
        sy = wf.origin.y + (1.0 - norm_y) * wf.size.height
        return (sx, sy)

    def demote_to_desktop_level(self) -> None:
        """Drop window level immediately back to desktop level (behind all active apps)."""
        self.window.setLevel_(desktop_jar_window_level(self._always_on_top))

    def set_always_on_top(self, always_on_top: bool) -> None:
        self._always_on_top = always_on_top
        self.window.setLevel_(desktop_jar_window_level(always_on_top))
        if self.jar.is_visible and self.jar.status == "active":
            self.window.orderFrontRegardless()

    def show(self) -> None:
        self.window.orderFrontRegardless()
        self.view.setNeedsDisplay_(True)

    def hide(self) -> None:
        self.window.orderOut_(None)

    def close(self) -> None:
        if getattr(self, "_closed", False):
            return
        self._closed = True
        self.engine.cancel_release(self.jar.id)
        self._release_jar_frame = None
        self._release_padding = None
        if self.view is not None:
            if getattr(self.view, "_tracking_area", None) is not None:
                self.view.removeTrackingArea_(self.view._tracking_area)
                self.view._tracking_area = None
            self.view._callbacks = {}
        self.window.orderOut_(None)
        self.window.close()
