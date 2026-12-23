"""Firefly placement (D1 Best-Candidate), living drift, random repositioning, and glow engine."""

from __future__ import annotations

import copy
import math
import random
from dataclasses import dataclass
from typing import Callable, Optional

from .models import (
    AppState,
    Entry,
    FireflyConfig,
    FireflyState,
    Jar,
    active_entries,
    can_record_date,
    get_active_entry,
    today_str,
    utc_now_iso,
)


Point = tuple[float, float]


@dataclass
class FireflyRenderSample:
    """Computed per-frame rendering data for a single firefly (normalized top-left coords)."""

    date: str
    u: float
    v: float
    brightness: float
    glow_radius_pt: float
    glow_intensity: float
    size_scale: float
    hue_shift: float
    is_today: bool
    is_hovered: bool
    is_outside: bool = False


def _smoothstep(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * (3.0 - 2.0 * t)


def _hermite_point(
    p0: Point,
    m0: Point,
    p1: Point,
    m1: Point,
    t: float,
) -> Point:
    """Evaluate C1-continuous cubic Hermite spline at t in [0, 1]."""
    t = max(0.0, min(1.0, t))
    t2 = t * t
    t3 = t2 * t
    h00 = 2.0 * t3 - 3.0 * t2 + 1.0
    h10 = t3 - 2.0 * t2 + t
    h01 = -2.0 * t3 + 3.0 * t2
    h11 = t3 - t2
    u = h00 * p0[0] + h10 * m0[0] + h01 * p1[0] + h11 * m1[0]
    v = h00 * p0[1] + h10 * m0[1] + h01 * p1[1] + h11 * m1[1]
    return (u, v)


@dataclass
class _ReleaseFirefly:
    """Per-firefly state during a Release & Return session."""

    date: str
    stage: str = "waiting"  # waiting | exiting | roaming | returning | settling | settled
    exit_delay: float = 0.0
    stage_elapsed: float = 0.0
    stage_duration: float = 0.8
    roam_duration: float = 7.0
    u: float = 0.5
    v: float = 0.5
    vx: float = 0.0
    vy: float = 0.0
    # Spline endpoints & tangents for C1-continuous exit / return / settle
    p0: Point = (0.5, 0.5)
    m0: Point = (0.0, 0.0)
    p1: Point = (0.5, 0.25)
    m1: Point = (0.0, -0.3)
    sway_amp: float = 0.0
    sway_sign: float = 1.0
    # Organic roaming steering params (dual-frequency slow angular wander)
    base_speed: float = 0.28
    freq1: float = 0.65
    freq2: float = 0.37
    phase1: float = 0.0
    phase2: float = 0.0
    turn_amp1: float = 0.75
    turn_amp2: float = 0.45
    launch_angle: float = -math.pi * 0.5
    is_outside: bool = False


@dataclass
class ReleaseSession:
    """Independent per-jar cork-open -> firefly release -> roam -> return -> cork-close session."""

    jar_id: str
    mouth_point: Point
    roam_bounds: tuple[float, float, float, float]  # (u_min, u_max, v_min, v_max)
    soft_bounds: tuple[float, float, float, float]  # N-scaled organic roam envelope
    phase: str = "opening"  # opening | active | closing
    phase_elapsed: float = 0.0
    open_duration: float = 0.55
    close_duration: float = 0.55
    empty_hold_duration: float = 0.85
    fireflies: dict[str, _ReleaseFirefly] = None  # type: ignore[assignment]
    placed_return_points: list[Point] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.fireflies is None:
            self.fireflies = {}
        if self.placed_return_points is None:
            self.placed_return_points = []

    def cork_lift(self) -> float:
        if self.phase == "opening":
            return _smoothstep(self.phase_elapsed / max(0.05, self.open_duration))
        if self.phase == "active":
            return 1.0
        if self.phase == "closing":
            return 1.0 - _smoothstep(self.phase_elapsed / max(0.05, self.close_duration))
        return 0.0


@dataclass
class _GlideTransition:
    start_u: float
    start_v: float
    end_u: float
    end_v: float
    duration: float
    elapsed: float = 0.0

    def progress(self) -> float:
        if self.duration <= 0.0:
            return 1.0
        t = max(0.0, min(1.0, self.elapsed / self.duration))
        # Smoothstep ease-in-out
        return t * t * (3.0 - 2.0 * t)

    def current(self) -> Point:
        p = self.progress()
        return (
            self.start_u + (self.end_u - self.start_u) * p,
            self.start_v + (self.end_v - self.start_v) * p,
        )

    def is_done(self) -> bool:
        return self.elapsed >= self.duration


@dataclass
class _RolloverTransition:
    duration: float = 1.8
    elapsed: float = 0.0

    def blend(self) -> float:
        if self.duration <= 0.0:
            return 1.0
        t = max(0.0, min(1.0, self.elapsed / self.duration))
        return t * t * (3.0 - 2.0 * t)

    def is_done(self) -> bool:
        return self.elapsed >= self.duration


def point_in_polygon(u: float, v: float, polygon: list[Point]) -> bool:
    """Ray-casting point-in-polygon check."""
    n = len(polygon)
    if n < 3:
        return True
    inside = False
    j = n - 1
    for i in range(n):
        xi, yi = polygon[i]
        xj, yj = polygon[j]
        intersects = ((yi > v) != (yj > v)) and (
            u < (xj - xi) * (v - yi) / ((yj - yi) if (yj - yi) != 0.0 else 1e-12) + xi
        )
        if intersects:
            inside = not inside
        j = i
    return inside


def polygon_bbox(polygon: list[Point]) -> tuple[float, float, float, float]:
    """Return (min_u, min_v, max_u, max_v) of polygon."""
    if not polygon:
        return (0.2, 0.35, 0.8, 0.8)
    us = [p[0] for p in polygon]
    vs = [p[1] for p in polygon]
    return (min(us), min(vs), max(us), max(vs))


def _dist_sq(a: Point, b: Point) -> float:
    du = a[0] - b[0]
    dv = a[1] - b[1]
    return du * du + dv * dv


def _sample_interior_point(
    polygon: list[Point],
    moss_top_y: float,
    existing_count: int,
    rng: random.Random,
    wall_margin: float = 0.028,
) -> Point:
    """Sample a random valid point inside the jar interior polygon above moss_top_y.

    Applies gentle bottom-weighted distribution when existing_count is low so
    2-15 fireflies settle naturally in the cozy lower-middle heart of the jar
    instead of floating awkwardly at the neck.
    """
    min_u, min_v, max_u, max_v = polygon_bbox(polygon)
    top_v = min_v + wall_margin
    bottom_v = min(max_v, moss_top_y) - 0.018
    if bottom_v <= top_v:
        bottom_v = top_v + 0.05

    # Bottom-weight factor smoothly relaxes from 0.65 (0 fireflies) -> 0.0 (35+ fireflies)
    bottom_bias = max(0.0, 1.0 - existing_count / 35.0) * 0.65

    for _ in range(80):
        u = rng.uniform(min_u + wall_margin, max_u - wall_margin)
        raw_t = rng.random()
        # Bias toward lower half (larger v) when jar is sparse
        biased_t = raw_t ** (1.0 - bottom_bias * 0.65)
        v = top_v + (bottom_v - top_v) * biased_t

        if point_in_polygon(u, v, polygon) and v <= bottom_v:
            # Verify slight horizontal inset from glass walls
            if point_in_polygon(u - wall_margin * 0.7, v, polygon) and point_in_polygon(
                u + wall_margin * 0.7, v, polygon
            ):
                return (u, v)

    # Safe fallback near jar center
    return ((min_u + max_u) * 0.5, (top_v + bottom_v) * 0.55)


def pick_best_candidate_spot(
    existing_points: list[Point],
    polygon: list[Point],
    moss_top_y: float,
    existing_count: Optional[int] = None,
    rng: Optional[random.Random] = None,
    candidates: int = 42,
) -> Point:
    """D1 Bottom-Weighted Mitchell's Best-Candidate sampling.

    Maximizes minimum distance to all existing fireflies while staying organically
    inside the jar interior above the moss bed.
    """
    r = rng or random.Random()
    count = len(existing_points) if existing_count is None else existing_count

    if not existing_points:
        return _sample_interior_point(polygon, moss_top_y, count, r)

    scored: list[tuple[float, Point]] = []
    for _ in range(max(8, candidates)):
        pt = _sample_interior_point(polygon, moss_top_y, count, r)
        min_d2 = min(_dist_sq(pt, other) for other in existing_points)
        scored.append((min_d2, pt))

    # Pick randomly among the top 3-4 best-spaced candidates + tiny organic jitter
    # so 108 fireflies stay well-spaced without forming a rigid polka-dot lattice.
    scored.sort(key=lambda item: item[0], reverse=True)
    top_k = min(len(scored), 4 if count >= 20 else 2)
    chosen = scored[r.randrange(top_k)][1]

    ju = chosen[0] + r.uniform(-0.011, 0.011)
    jv = chosen[1] + r.uniform(-0.010, 0.010)
    if point_in_polygon(ju, jv, polygon) and jv <= moss_top_y - 0.010:
        return (ju, jv)
    return chosen


def create_firefly_state(
    existing_points: list[Point],
    polygon: list[Point],
    moss_top_y: float,
    config: Optional[FireflyConfig] = None,
    rng: Optional[random.Random] = None,
) -> FireflyState:
    """Create a new FireflyState placed via D1 Best-Candidate with 3D depth & independent blink params."""
    r = rng or random.Random()
    cfg = config or FireflyConfig()
    u, v = pick_best_candidate_spot(existing_points, polygon, moss_top_y, rng=r)
    # 3D depth distribution: ~60% mid-distance fireflies (0.78..1.00),
    # ~40% closer foreground fireflies (1.02..1.28) — luminous orbs, never tiny dust specks.
    if r.random() < 0.60:
        size_scale = r.uniform(0.78, 1.00)
    else:
        size_scale = r.uniform(1.02, 1.28)
    return FireflyState(
        u=u,
        v=v,
        target_u=u,
        target_v=v,
        size_scale=size_scale,
        blink_period_sec=r.uniform(cfg.min_blink_period_sec, cfg.max_blink_period_sec),
        blink_phase_rad=r.uniform(0.0, math.tau),
        hue_shift=r.uniform(-0.035, 0.035),
        drift_phase_x=r.uniform(0.0, math.tau),
        drift_phase_y=r.uniform(0.0, math.tau),
        drift_speed=r.uniform(0.42, 0.78),
    )


def compute_firefly_brightness(
    entry_date: str,
    today: str,
    firefly: FireflyState,
    config: FireflyConfig,
    sim_time: float,
    rollover_blend: Optional[float] = None,
) -> float:
    """Compute brightness following the updated glow rules.

    - Today's firefly does NOT blink: steady at config.today_brightness (upper bound).
    - Past fireflies blink independently & slowly between past_min_brightness (> 0)
      and a depth-modulated ceiling <= past_max_brightness (< today_brightness).
    - On midnight rollover, yesterday's firefly smoothly cross-fades from steady
      today_brightness into its normal slow blink curve via rollover_blend in [0, 1].
    """
    if entry_date == today:
        return config.today_brightness

    period = max(2.5, firefly.blink_period_sec)
    # Smooth raised cosine wave in [0, 1]
    wave = 0.5 * (1.0 + math.sin((math.tau * sim_time / period) + firefly.blink_phase_rad))
    # Gentle 3D depth modulation (floor 0.84 so background fireflies stay luminous, never muddy dust)
    depth_t = max(0.0, min(1.0, (firefly.size_scale - 0.78) / 0.50))
    depth_factor = 0.84 + 0.16 * depth_t
    local_max = config.past_min_brightness + (
        config.past_max_brightness - config.past_min_brightness
    ) * depth_factor
    past_b = config.past_min_brightness + (local_max - config.past_min_brightness) * wave

    if rollover_blend is not None:
        b = max(0.0, min(1.0, rollover_blend))
        return config.today_brightness * (1.0 - b) + past_b * b

    return past_b


class FireflyEngine:
    """Manages living drift, smooth random repositioning, periodic wandering, and hit-testing."""

    def __init__(
        self,
        rng: Optional[random.Random] = None,
        wander_interval_range: tuple[float, float] = (8.0, 16.0),
        drift_amp_u: float = 0.026,
        drift_amp_v: float = 0.022,
        on_positions_changed: Optional[Callable[[str], None]] = None,
    ) -> None:
        self._rng = rng or random.Random()
        self._wander_interval_range = wander_interval_range
        self._drift_amp_u = drift_amp_u
        self._drift_amp_v = drift_amp_v
        self._on_positions_changed = on_positions_changed

        # Keyed by (jar_id, entry_date)
        self._glides: dict[tuple[str, str], _GlideTransition] = {}
        self._rollovers: dict[tuple[str, str], _RolloverTransition] = {}
        self._live_positions: dict[tuple[str, str], Point] = {}
        self._next_wander_time: dict[str, float] = {}
        # Keyed by jar_id (independent per jar)
        self._releases: dict[str, ReleaseSession] = {}
        # Smooth drift ramp-in timestamp after momentum-based settling (keyed by (jar_id, date))
        self._drift_ramp_start: dict[tuple[str, str], float] = {}

    def is_releasing(self, jar_id: str) -> bool:
        """Return True if this jar currently has an active release & return session."""
        return jar_id in self._releases

    def get_release_phase(self, jar_id: str) -> str:
        """Return 'idle' | 'opening' | 'active' | 'closing' for this jar."""
        sess = self._releases.get(jar_id)
        return sess.phase if sess is not None else "idle"

    def get_release_cork_lift(self, jar_id: str) -> Optional[float]:
        """Return cork lift [0.0..1.0] while releasing, or None when idle."""
        sess = self._releases.get(jar_id)
        return sess.cork_lift() if sess is not None else None

    def cancel_release(self, jar_id: str) -> None:
        """Cancel any active release session for jar_id cleanly."""
        self._releases.pop(jar_id, None)

    def start_release(
        self,
        jar: Jar,
        mouth_point: Point,
        sim_time: float,
        roam_bounds: tuple[float, float, float, float] = (-0.9, 1.9, -0.75, 1.35),
    ) -> bool:
        """Start a quiet, poetic Release & Return animation for ALL fireflies in jar.

        Returns False if jar already has an active release session (prevents duplicate-click collision).
        """
        if jar.id in self._releases:
            return False

        u_min, u_max, v_min, v_max = roam_bounds
        # Ensure sensible ordering
        if u_min > u_max:
            u_min, u_max = u_max, u_min
        if v_min > v_max:
            v_min, v_max = v_max, v_min

        live_entries = active_entries(jar)
        dates = list(live_entries.keys())
        n = len(dates)
        self._rng.shuffle(dates)

        # Scale preferred roaming envelope naturally with firefly count N (clamped inside roam_bounds)
        # Cozy cohesive glowing halo around the jar (avoids stray specks in far screen corners).
        spread_t = min(1.0, max(0.0, (n - 4) / 56.0))
        soft_u_min = max(u_min + 0.08, -0.26 - 0.38 * spread_t)
        soft_u_max = min(u_max - 0.08, 1.26 + 0.38 * spread_t)
        soft_v_min = max(v_min + 0.08, -0.28 - 0.28 * spread_t)
        soft_v_max = min(v_max - 0.08, 0.82 + 0.18 * spread_t)
        if soft_u_min >= soft_u_max:
            soft_u_min, soft_u_max = u_min, u_max
        if soft_v_min >= soft_v_max:
            soft_v_min, soft_v_max = v_min, v_max

        max_delay = min(4.2, 0.25 + 0.038 * n) if n > 1 else 0.0
        # Scale roaming duration & return stagger generously with firefly count N:
        # N <= 10: ~6.0-9.0s | N = 50: ~10.6-15.9s | N = 108+: ~14.0-21.0s
        n_scale = (min(1.0, max(0.0, (n - 10) / 98.0))) ** 0.62 if n > 10 else 0.0
        roam_min = 6.0 + 8.0 * n_scale
        roam_max = 9.0 + 12.0 * n_scale

        rel_fireflies: dict[str, _ReleaseFirefly] = {}

        for idx, d in enumerate(dates):
            entry = jar.entries[d]
            cur_u, cur_v = self.get_live_position(jar.id, entry)
            # Staggered organic exit delay
            if n > 1:
                base_frac = idx / float(n - 1)
                jitter = self._rng.uniform(-0.08, 0.08) * max_delay
                delay = max(0.0, min(max_delay, base_frac * max_delay + jitter))
            else:
                delay = 0.0

            # Gentle upward-fanning launch angle (-145 deg to -35 deg in top-left coords)
            launch_angle = self._rng.uniform(-math.pi * 0.80, -math.pi * 0.20)
            base_speed = self._rng.uniform(0.22, 0.38)
            roam_dur = self._rng.uniform(roam_min, roam_max)

            rel_fireflies[d] = _ReleaseFirefly(
                date=d,
                stage="waiting",
                exit_delay=delay,
                stage_elapsed=0.0,
                stage_duration=self._rng.uniform(0.68, 1.02),
                roam_duration=roam_dur,
                u=cur_u,
                v=cur_v,
                vx=0.0,
                vy=0.0,
                base_speed=base_speed,
                freq1=self._rng.uniform(0.45, 0.95),
                freq2=self._rng.uniform(0.22, 0.52),
                phase1=self._rng.uniform(0.0, math.tau),
                phase2=self._rng.uniform(0.0, math.tau),
                turn_amp1=self._rng.uniform(0.55, 1.05),
                turn_amp2=self._rng.uniform(0.30, 0.65),
                launch_angle=launch_angle,
                is_outside=False,
            )

        self._releases[jar.id] = ReleaseSession(
            jar_id=jar.id,
            mouth_point=mouth_point,
            roam_bounds=(u_min, u_max, v_min, v_max),
            soft_bounds=(soft_u_min, soft_u_max, soft_v_min, soft_v_max),
            phase="opening",
            phase_elapsed=0.0,
            fireflies=rel_fireflies,
        )
        return True

    def _step_release_session(
        self,
        sess: ReleaseSession,
        jar: Jar,
        dt: float,
        sim_time: float,
        polygon: list[Point],
        moss_top_y: float,
    ) -> None:
        """Advance per-jar ReleaseSession by dt (O(N), C1-continuous, zero teleportation)."""
        sess.phase_elapsed += dt
        if sess.phase == "opening":
            if sess.phase_elapsed >= sess.open_duration:
                sess.phase = "active"
                sess.phase_elapsed = 0.0
            return

        if sess.phase == "closing":
            if sess.phase_elapsed >= sess.close_duration:
                self._releases.pop(sess.jar_id, None)
            return

        # Phase == "active"
        if not sess.fireflies:
            if sess.phase_elapsed >= sess.empty_hold_duration:
                sess.phase = "closing"
                sess.phase_elapsed = 0.0
            return

        u_min, u_max, v_min, v_max = sess.roam_bounds
        su_min, su_max, sv_min, sv_max = sess.soft_bounds
        mx, my = sess.mouth_point
        center_u = (su_min + su_max) * 0.5
        center_v = (sv_min + sv_max) * 0.45
        in_min_u, in_min_v, in_max_u, in_max_v = polygon_bbox(polygon)
        in_center_u = (in_min_u + in_max_u) * 0.5
        in_center_v = (in_min_v + min(in_max_v, moss_top_y)) * 0.54

        all_settled = True
        for d, rf in sess.fireflies.items():
            entry = jar.entries.get(d)
            if entry is None:
                rf.stage = "settled"
                rf.is_outside = False
                continue

            if rf.stage == "waiting":
                all_settled = False
                rf.stage_elapsed += dt
                # Sync with current live inside position so launch has zero jump
                rf.u, rf.v = self.get_live_position(jar.id, entry)
                if rf.stage_elapsed >= rf.exit_delay:
                    rf.stage = "exiting"
                    rf.stage_elapsed = 0.0
                    rf.p0 = (rf.u, rf.v)
                    rf.m0 = (self._rng.uniform(-0.08, 0.08), -0.18)
                    rf.p1 = (mx, my)
                    # Launch tangent matches initial roaming velocity vector for C1 continuity
                    lvx = math.cos(rf.launch_angle) * rf.base_speed
                    lvy = math.sin(rf.launch_angle) * rf.base_speed
                    rf.m1 = (lvx * rf.stage_duration, lvy * rf.stage_duration)
                    rf.sway_amp = self._rng.uniform(0.02, 0.06)
                    rf.sway_sign = -1.0 if self._rng.random() < 0.5 else 1.0
                continue

            if rf.stage == "exiting":
                all_settled = False
                rf.stage_elapsed += dt
                t = min(1.0, rf.stage_elapsed / max(0.05, rf.stage_duration))
                pu, pv = _hermite_point(rf.p0, rf.m0, rf.p1, rf.m1, t)
                # Subtle organic curve sway
                pu += math.sin(math.pi * t) * rf.sway_amp * rf.sway_sign
                rf.u, rf.v = pu, pv
                # Flip is_outside right as firefly passes through the jar neck/mouth
                rf.is_outside = t >= 0.86
                if t >= 1.0:
                    rf.stage = "roaming"
                    rf.stage_elapsed = 0.0
                    rf.is_outside = True
                    rf.u, rf.v = mx, my
                    rf.vx = math.cos(rf.launch_angle) * rf.base_speed
                    rf.vy = math.sin(rf.launch_angle) * rf.base_speed
                continue

            if rf.stage == "roaming":
                all_settled = False
                rf.stage_elapsed += dt
                rf.is_outside = True

                # Smooth dual-frequency angular wander (organic curves, never rigid circles)
                heading = math.atan2(rf.vy, rf.vx) if (rf.vx * rf.vx + rf.vy * rf.vy) > 1e-8 else rf.launch_angle
                t_loc = rf.stage_elapsed
                omega = (
                    rf.turn_amp1 * math.sin(t_loc * rf.freq1 + rf.phase1)
                    + rf.turn_amp2 * math.sin(t_loc * rf.freq2 + rf.phase2)
                )
                heading += omega * dt

                # Gentle breathing speed variation
                spd = rf.base_speed * (0.85 + 0.25 * math.sin(t_loc * 0.7 + rf.phase2))
                tx = math.cos(heading) * spd
                ty = math.sin(heading) * spd

                # Smoothly blend velocity toward desired wander velocity
                blend = min(1.0, dt * 3.2)
                rf.vx += (tx - rf.vx) * blend
                rf.vy += (ty - rf.vy) * blend

                # Soft boundary steering (smoothly curves back inward before reaching edge)
                margin = 0.16
                ax, ay = 0.0, 0.0
                if rf.u < su_min + margin:
                    ax += ((su_min + margin) - rf.u) * 2.4
                elif rf.u > su_max - margin:
                    ax -= (rf.u - (su_max - margin)) * 2.4
                if rf.v < sv_min + margin:
                    ay += ((sv_min + margin) - rf.v) * 2.4
                elif rf.v > sv_max - margin:
                    ay -= (rf.v - (sv_max - margin)) * 2.4

                # Very soft pull toward jar neighborhood so fireflies stay poetically nearby
                ax += (center_u - rf.u) * 0.12
                ay += (center_v - rf.v) * 0.12

                rf.vx += ax * dt
                rf.vy += ay * dt

                # Cap velocity softly so motion stays calm & dreamy
                cur_spd = math.hypot(rf.vx, rf.vy)
                max_spd = rf.base_speed * 1.45
                if cur_spd > max_spd:
                    scale_s = max_spd / cur_spd
                    rf.vx *= scale_s
                    rf.vy *= scale_s

                rf.u = max(u_min, min(u_max, rf.u + rf.vx * dt))
                rf.v = max(v_min, min(v_max, rf.v + rf.vy * dt))

                if rf.stage_elapsed >= rf.roam_duration:
                    rf.stage = "returning"
                    rf.stage_elapsed = 0.0
                    dist = math.hypot(mx - rf.u, my - rf.v)
                    dur = max(1.15, min(2.45, dist / max(0.18, rf.base_speed * 0.95)))
                    rf.stage_duration = dur
                    rf.p0 = (rf.u, rf.v)
                    # C1-continuous start tangent = exact current velocity * duration
                    rf.m0 = (rf.vx * dur, rf.vy * dur)
                    rf.p1 = (mx, my)
                    # Gentle downward entry tangent straight into jar mouth
                    rf.m1 = (0.0, 0.26 * dur)
                    rf.sway_amp = self._rng.uniform(0.02, 0.065)
                    rf.sway_sign = -1.0 if self._rng.random() < 0.5 else 1.0
                continue

            if rf.stage == "returning":
                all_settled = False
                rf.stage_elapsed += dt
                t = min(1.0, rf.stage_elapsed / max(0.05, rf.stage_duration))
                pu, pv = _hermite_point(rf.p0, rf.m0, rf.p1, rf.m1, t)
                pu += math.sin(math.pi * t) * rf.sway_amp * rf.sway_sign
                rf.u = max(u_min, min(u_max, pu))
                rf.v = max(v_min, min(v_max, pv))
                # Flip is_outside = False right as it dives back into the jar neck
                rf.is_outside = t < 0.90
                if t >= 1.0:
                    # Enter the jar with natural downward-and-sideways momentum (NO pre-assigned seat!)
                    rf.stage = "settling"
                    rf.stage_elapsed = 0.0
                    rf.is_outside = False
                    rf.stage_duration = self._rng.uniform(2.2, 4.0)
                    rf.u, rf.v = mx, my
                    # Varied downward entry angle (roughly +52° to +128° in top-left coords)
                    entry_angle = self._rng.uniform(math.pi * 0.29, math.pi * 0.71)
                    entry_speed = self._rng.uniform(0.32, 0.56)
                    rf.vx = math.cos(entry_angle) * entry_speed
                    rf.vy = math.sin(entry_angle) * entry_speed
                    # Fresh organic flutter params inside the jar
                    rf.freq1 = self._rng.uniform(1.1, 2.2)
                    rf.freq2 = self._rng.uniform(0.55, 1.15)
                    rf.phase1 = self._rng.uniform(0.0, math.tau)
                    rf.phase2 = self._rng.uniform(0.0, math.tau)
                    rf.turn_amp1 = self._rng.uniform(0.9, 1.8)
                    rf.turn_amp2 = self._rng.uniform(0.5, 1.1)
                continue

            if rf.stage == "settling":
                all_settled = False
                rf.stage_elapsed += dt
                rf.is_outside = False
                t_norm = min(1.0, rf.stage_elapsed / max(0.05, rf.stage_duration))

                # 1. Smooth organic fluttering turn rate (NO target seat steering!)
                cur_spd = math.hypot(rf.vx, rf.vy)
                if cur_spd > 1e-5:
                    heading = math.atan2(rf.vy, rf.vx)
                    t_loc = rf.stage_elapsed
                    omega = (
                        rf.turn_amp1 * math.sin(t_loc * rf.freq1 + rf.phase1)
                        + rf.turn_amp2 * math.sin(t_loc * rf.freq2 + rf.phase2)
                    )
                    # Gently turn away from straight vertical drop once past the neck
                    heading += omega * dt
                    rf.vx = math.cos(heading) * cur_spd
                    rf.vy = math.sin(heading) * cur_spd

                # 2. Soft inward glass-wall & moss cushion (once past the narrow neck)
                ax, ay = 0.0, 0.0
                in_interior = point_in_polygon(rf.u, rf.v, polygon) and rf.v <= moss_top_y - 0.015
                if rf.v < in_min_v + 0.03:
                    # Still descending through the glass neck: keep centered in neck & gently downward
                    ax += (mx - rf.u) * 3.5
                    ay += max(0.0, 0.22 - rf.vy) * 2.0
                else:
                    # Lookahead soft repulsion from interior glass walls & moss bed
                    look_u = rf.u + rf.vx * 0.28
                    look_v = rf.v + rf.vy * 0.28
                    if not (point_in_polygon(look_u, look_v, polygon) and look_v <= moss_top_y - 0.018):
                        dir_u = in_center_u - rf.u
                        dir_v = in_center_v - rf.v
                        d_len = max(1e-4, math.hypot(dir_u, dir_v))
                        ax += (dir_u / d_len) * 0.85
                        ay += (dir_v / d_len) * 0.85
                    # Mild cushion near glass walls & moss
                    wall_pad = 0.055
                    if rf.u < in_min_u + wall_pad:
                        ax += ((in_min_u + wall_pad) - rf.u) * 4.5
                    elif rf.u > in_max_u - wall_pad:
                        ax -= (rf.u - (in_max_u - wall_pad)) * 4.5
                    if rf.v < in_min_v + 0.035:
                        ay += ((in_min_v + 0.035) - rf.v) * 3.5
                    elif rf.v > moss_top_y - 0.028:
                        ay -= (rf.v - (moss_top_y - 0.028)) * 5.0
                    # Gentle downward drift bias during first 70% of settling so fireflies reach
                    # naturally down near the moss instead of pooling in the upper half
                    if t_norm < 0.70 and rf.v < moss_top_y - 0.045:
                        ay += 0.065 * (1.0 - t_norm / 0.70)

                    # 3. Mild gentle separation from already-settled neighbors so they don't stack
                    sep_r = 0.055
                    sep_r2 = sep_r * sep_r
                    for ou, ov in sess.placed_return_points:
                        du_s = rf.u - ou
                        dv_s = rf.v - ov
                        d2 = du_s * du_s + dv_s * dv_s
                        if 1e-6 < d2 < sep_r2:
                            d_s = math.sqrt(d2)
                            push = (sep_r - d_s) / sep_r
                            ax += (du_s / d_s) * push * 0.35
                            ay += (dv_s / d_s) * push * 0.35

                rf.vx += ax * dt
                rf.vy += ay * dt

                # 4. Smooth exponential velocity damping into a calm hover
                damping = 0.72 + 1.15 * (t_norm * t_norm)
                damp_factor = math.exp(-damping * dt)
                rf.vx *= damp_factor
                rf.vy *= damp_factor

                # Integrate position safely inside glass (allow neck descent before polygon lock)
                cand_u = rf.u + rf.vx * dt
                cand_v = rf.v + rf.vy * dt
                if rf.v < in_min_v + 0.03:
                    rf.u = max(in_min_u + 0.05, min(in_max_u - 0.05, cand_u))
                    rf.v = max(my, min(moss_top_y - 0.015, cand_v))
                elif point_in_polygon(cand_u, cand_v, polygon) and cand_v <= moss_top_y - 0.012:
                    rf.u, rf.v = cand_u, cand_v
                else:
                    # Gently slide inward along glass curve instead of clipping outside
                    rf.vx *= -0.25
                    rf.vy *= -0.25
                    if not in_interior:
                        rf.u += (in_center_u - rf.u) * min(1.0, dt * 3.5)
                        rf.v += (in_center_v - rf.v) * min(1.0, dt * 3.5)

                # 5. Wherever it naturally comes to rest becomes its new persisted anchor!
                if t_norm >= 1.0:
                    final_u, final_v = rf.u, rf.v
                    if not (point_in_polygon(final_u, final_v, polygon) and final_v <= moss_top_y - 0.010):
                        # Soft fallback inside interior polygon near its resting spot
                        for step_alpha in (0.15, 0.35, 0.6, 1.0):
                            test_u = final_u * (1.0 - step_alpha) + in_center_u * step_alpha
                            test_v = final_v * (1.0 - step_alpha) + in_center_v * step_alpha
                            if point_in_polygon(test_u, test_v, polygon) and test_v <= moss_top_y - 0.010:
                                final_u, final_v = test_u, test_v
                                break
                    rf.u, rf.v = final_u, final_v
                    entry.firefly.u = final_u
                    entry.firefly.v = final_v
                    entry.firefly.target_u = final_u
                    entry.firefly.target_v = final_v
                    sess.placed_return_points.append((final_u, final_v))
                    self._drift_ramp_start[(jar.id, d)] = sim_time
                    rf.stage = "settled"
                continue

            # rf.stage == "settled": gently stay inside
            rf.is_outside = False

        if all_settled:
            sess.phase = "closing"
            sess.phase_elapsed = 0.0
            if self._on_positions_changed is not None:
                self._on_positions_changed(jar.id)

    def get_live_position(self, jar_id: str, entry: Entry) -> Point:
        """Return last rendered normalized position, falling back to persisted anchor."""
        return self._live_positions.get((jar_id, entry.date), (entry.firefly.u, entry.firefly.v))

    def start_entry_flight(
        self,
        jar_id: str,
        entry: Entry,
        mouth_point: Point,
        duration: float = 0.65,
    ) -> None:
        """Start glide animation from jar mouth into the new firefly's target spot."""
        self._glides[(jar_id, entry.date)] = _GlideTransition(
            start_u=mouth_point[0],
            start_v=mouth_point[1],
            end_u=entry.firefly.u,
            end_v=entry.firefly.v,
            duration=duration,
        )
        self._live_positions[(jar_id, entry.date)] = mouth_point

    def reposition_existing_on_add(
        self,
        jar: Jar,
        new_date: str,
        polygon: list[Point],
        moss_top_y: float,
        duration_range: tuple[float, float] = (2.6, 3.5),
    ) -> dict[str, Point]:
        """Randomly relocate existing fireflies to fresh well-spaced D1 spots when a new one joins.

        Updates each existing firefly's persisted (u, v) anchor immediately so saving
        persists the new non-overlapping layout, while queuing a smooth 2.6-3.5s glide
        from their previous visual positions.
        """
        live_entries = active_entries(jar)
        new_entry = get_active_entry(jar, new_date)
        placed_points: list[Point] = []
        if new_entry is not None:
            placed_points.append((new_entry.firefly.u, new_entry.firefly.v))

        existing_dates = [d for d in live_entries.keys() if d != new_date]
        self._rng.shuffle(existing_dates)

        relocated: dict[str, Point] = {}
        total_count = len(live_entries)

        for d in existing_dates:
            entry = live_entries[d]
            old_u, old_v = self.get_live_position(jar.id, entry)
            new_u, new_v = pick_best_candidate_spot(
                placed_points,
                polygon,
                moss_top_y,
                existing_count=total_count,
                rng=self._rng,
                candidates=36,
            )
            placed_points.append((new_u, new_v))

            # Commit new anchor immediately for persistence
            entry.firefly.u = new_u
            entry.firefly.v = new_v
            entry.firefly.target_u = new_u
            entry.firefly.target_v = new_v

            dur = self._rng.uniform(duration_range[0], duration_range[1])
            self._glides[(jar.id, d)] = _GlideTransition(
                start_u=old_u,
                start_v=old_v,
                end_u=new_u,
                end_v=new_v,
                duration=dur,
            )
            relocated[d] = (new_u, new_v)

        return relocated

    def trigger_midnight_rollover(self, jar_id: str, old_today: str, new_today: str) -> None:
        """Cross-fade yesterday's steady firefly into slow blinking over ~1.8s."""
        if old_today != new_today:
            self._rollovers[(jar_id, old_today)] = _RolloverTransition(duration=1.8, elapsed=0.0)

    def _maybe_start_quiet_wander(
        self,
        jar: Jar,
        sim_time: float,
        polygon: list[Point],
        moss_top_y: float,
        hovered_date: Optional[str],
    ) -> None:
        live_entries = active_entries(jar)
        if not live_entries:
            return
        next_t = self._next_wander_time.get(jar.id)
        if next_t is None:
            lo, hi = self._wander_interval_range
            self._next_wander_time[jar.id] = sim_time + self._rng.uniform(lo, hi)
            return

        if sim_time < next_t:
            return

        lo, hi = self._wander_interval_range
        self._next_wander_time[jar.id] = sim_time + self._rng.uniform(lo, hi)

        eligible = [
            d
            for d in live_entries.keys()
            if d != hovered_date and (jar.id, d) not in self._glides
        ]
        if not eligible:
            return

        # Smoothly wander 1-2 non-hovered fireflies over 4.2-5.8s for a calm, living feel
        num_to_wander = 2 if (len(eligible) >= 8 and self._rng.random() < 0.55) else 1
        chosen_dates = self._rng.sample(eligible, k=min(num_to_wander, len(eligible)))

        for chosen_date in chosen_dates:
            entry = live_entries[chosen_date]
            old_u, old_v = self.get_live_position(jar.id, entry)
            other_points = [
                (e.firefly.u, e.firefly.v) for d, e in live_entries.items() if d != chosen_date
            ]
            new_u, new_v = pick_best_candidate_spot(
                other_points,
                polygon,
                moss_top_y,
                existing_count=len(live_entries),
                rng=self._rng,
                candidates=28,
            )
            entry.firefly.u = new_u
            entry.firefly.v = new_v
            entry.firefly.target_u = new_u
            entry.firefly.target_v = new_v

            self._glides[(jar.id, chosen_date)] = _GlideTransition(
                start_u=old_u,
                start_v=old_v,
                end_u=new_u,
                end_v=new_v,
                duration=self._rng.uniform(4.2, 5.8),
            )
        if self._on_positions_changed is not None:
            self._on_positions_changed(jar.id)

    def step(
        self,
        jar: Jar,
        dt: float,
        sim_time: float,
        today: str,
        config: FireflyConfig,
        polygon: list[Point],
        moss_top_y: float,
        hovered_date: Optional[str] = None,
    ) -> list[FireflyRenderSample]:
        """Advance simulation for one jar and return render samples."""
        dt = max(0.0, min(dt, 0.25))
        release_sess = self._releases.get(jar.id)
        if release_sess is not None:
            self._step_release_session(release_sess, jar, dt, sim_time, polygon, moss_top_y)
            # Re-fetch in case closing just completed this tick
            release_sess = self._releases.get(jar.id)
        else:
            self._maybe_start_quiet_wander(jar, sim_time, polygon, moss_top_y, hovered_date)

        samples: list[FireflyRenderSample] = []

        for d, entry in sorted(active_entries(jar).items()):
            key = (jar.id, d)
            ff = entry.firefly
            is_hovered = d == hovered_date
            is_outside = False

            rf = release_sess.fireflies.get(d) if release_sess is not None else None
            if rf is not None and rf.stage in ("exiting", "roaming", "returning", "settling"):
                live_u, live_v = rf.u, rf.v
                is_outside = rf.is_outside
            else:
                # 1. Base position (either gliding or resting at anchor)
                glide = self._glides.get(key)
                if glide is not None:
                    if not is_hovered:
                        glide.elapsed += dt
                    base_u, base_v = glide.current()
                    if glide.is_done():
                        del self._glides[key]
                        base_u, base_v = ff.u, ff.v
                else:
                    base_u, base_v = ff.u, ff.v

                # 2. Graceful living drift (slow compound Lissajous / figure-8, frozen while hovered)
                if is_hovered:
                    live_u, live_v = self._live_positions.get(key, (base_u, base_v))
                else:
                    # Smooth 0.85s fade-in of living drift right after momentum-based settling (0px snap)
                    ramp_start = self._drift_ramp_start.get(key)
                    drift_weight = 1.0
                    if ramp_start is not None:
                        elapsed_ramp = sim_time - ramp_start
                        if elapsed_ramp >= 0.85:
                            del self._drift_ramp_start[key]
                        else:
                            drift_weight = _smoothstep(max(0.0, elapsed_ramp / 0.85))

                    t_drift = sim_time * ff.drift_speed
                    du = (
                        0.68 * math.sin(t_drift + ff.drift_phase_x)
                        + 0.32 * math.sin(t_drift * 0.53 + ff.drift_phase_y)
                    ) * self._drift_amp_u * drift_weight
                    dv = (
                        0.68 * math.cos(t_drift * 0.79 + ff.drift_phase_y)
                        + 0.32 * math.sin(t_drift * 0.41 + ff.drift_phase_x * 1.3)
                    ) * self._drift_amp_v * drift_weight

                    live_u, live_v = base_u, base_v
                    for damp in (1.0, 0.65, 0.35):
                        cand_u = base_u + du * damp
                        cand_v = base_v + dv * damp
                        if point_in_polygon(cand_u, cand_v, polygon) and cand_v <= moss_top_y:
                            live_u, live_v = cand_u, cand_v
                            break

            self._live_positions[key] = (live_u, live_v)

            # 3. Brightness & midnight rollover transition
            rollover = self._rollovers.get(key)
            rollover_blend: Optional[float] = None
            if rollover is not None:
                rollover.elapsed += dt
                rollover_blend = rollover.blend()
                if rollover.is_done():
                    del self._rollovers[key]

            brightness = compute_firefly_brightness(
                entry_date=d,
                today=today,
                firefly=ff,
                config=config,
                sim_time=sim_time,
                rollover_blend=rollover_blend,
            )

            is_today = d == today
            render_size = max(1.08, min(1.20, ff.size_scale)) if is_today else ff.size_scale
            samples.append(
                FireflyRenderSample(
                    date=d,
                    u=live_u,
                    v=live_v,
                    brightness=brightness,
                    glow_radius_pt=config.glow_radius_pt,
                    glow_intensity=config.glow_intensity,
                    size_scale=render_size,
                    hue_shift=ff.hue_shift,
                    is_today=is_today,
                    is_hovered=is_hovered,
                    is_outside=is_outside,
                )
            )

        return samples

    def find_nearest_firefly(
        self,
        jar: Jar,
        norm_x: float,
        norm_y: float,
        max_dist: float = 0.055,
    ) -> Optional[str]:
        """Return date key of the nearest firefly within max_dist (normalized), or None."""
        best_date: Optional[str] = None
        best_d2 = max_dist * max_dist
        for d, entry in active_entries(jar).items():
            u, v = self.get_live_position(jar.id, entry)
            d2 = (u - norm_x) ** 2 + (v - norm_y) ** 2
            if d2 <= best_d2:
                best_d2 = d2
                best_date = d
        return best_date

    def clear_jar(self, jar_id: str) -> None:
        """Remove cached runtime transitions for a deleted/hidden jar."""
        self._glides = {k: v for k, v in self._glides.items() if k[0] != jar_id}
        self._rollovers = {k: v for k, v in self._rollovers.items() if k[0] != jar_id}
        self._live_positions = {k: v for k, v in self._live_positions.items() if k[0] != jar_id}
        self._drift_ramp_start = {k: v for k, v in self._drift_ramp_start.items() if k[0] != jar_id}
        self._next_wander_time.pop(jar_id, None)
        self._releases.pop(jar_id, None)


def upsert_entry_atomic(
    storage: object,
    state: AppState,
    jar_id: str,
    target_date: str,
    text: str,
    polygon: list[Point],
    moss_top_y: float,
    engine: Optional[FireflyEngine] = None,
    mouth_point: Optional[Point] = None,
    today: Optional[str] = None,
    reposition_existing: bool = True,
) -> tuple[bool, Optional[str], bool]:
    """Create or update a jar entry atomically.

    Returns (ok, error_message, is_new_entry).
    Guarantees that if storage.save(state) fails, jar.entries is rolled back to its
    exact previous state and NO phantom firefly is created or animated.
    """
    cleaned = text.strip()
    if not cleaned:
        return (False, "내용을 한 줄 이상 적어 주세요.", False)

    jar = state.get_jar(jar_id)
    if jar is None:
        return (False, "유리병을 찾을 수 없어요.", False)

    cur_today = today or today_str()
    allowed, reason = can_record_date(jar, target_date, today=cur_today)
    if not allowed:
        return (False, reason, False)

    # Snapshot for rollback on atomic save failure
    entries_snapshot = copy.deepcopy(jar.entries)
    glides_backup = dict(engine._glides) if engine is not None else None
    now_iso = utc_now_iso()
    existing = jar.entries.get(target_date)
    is_new = existing is None or existing.is_deleted

    if is_new:
        live_entries = active_entries(jar)
        existing_pts = [(e.firefly.u, e.firefly.v) for e in live_entries.values()]
        rng = engine._rng if engine is not None else None
        ff = create_firefly_state(
            existing_points=existing_pts,
            polygon=polygon,
            moss_top_y=moss_top_y,
            config=state.firefly_config,
            rng=rng,
        )
        jar.entries[target_date] = Entry(
            date=target_date,
            text=cleaned,
            created_at=now_iso,
            updated_at=now_iso,
            firefly=ff,
            deleted_at=None,
        )
        # Pre-compute random repositioning anchors before saving so updated coords persist
        if reposition_existing and len(active_entries(jar)) > 1:
            temp_engine = engine or FireflyEngine()
            temp_engine.reposition_existing_on_add(jar, target_date, polygon, moss_top_y)
    else:
        entry = jar.entries[target_date]
        entry.text = cleaned
        entry.updated_at = now_iso
        entry.deleted_at = None

    ok, err = storage.save(state)  # type: ignore[attr-defined]
    if not ok:
        # Roll back completely so failed save NEVER creates a phantom firefly
        jar.entries = entries_snapshot
        if engine is not None and glides_backup is not None:
            engine._glides = glides_backup
        return (False, err or "저장에 실패했어요. 다시 시도해 주세요.", False)

    # Save succeeded: trigger mouth->interior entry flight for newly added firefly
    if is_new and engine is not None and mouth_point is not None:
        engine.start_entry_flight(jar.id, jar.entries[target_date], mouth_point=mouth_point)

    return (True, None, is_new)


def delete_entry_atomic(
    storage: object,
    state: AppState,
    jar_id: str,
    target_date: str,
    engine: Optional[FireflyEngine] = None,
) -> tuple[bool, Optional[str]]:
    """Soft-delete a single date's entry using a deleted_at tombstone for sync safety."""
    jar = state.get_jar(jar_id)
    if jar is None:
        return (False, "유리병을 찾을 수 없어요.")
    entry = get_active_entry(jar, target_date)
    if entry is None:
        return (False, "삭제할 기록을 찾을 수 없어요.")

    entries_snapshot = copy.deepcopy(jar.entries)
    now_iso = utc_now_iso()
    entry.text = ""
    entry.deleted_at = now_iso
    entry.updated_at = now_iso

    ok, err = storage.save(state)  # type: ignore[attr-defined]
    if not ok:
        jar.entries = entries_snapshot
        return (False, err or "삭제 저장에 실패했어요.")

    if engine is not None:
        engine._glides.pop((jar.id, target_date), None)
        engine._rollovers.pop((jar.id, target_date), None)
        engine._live_positions.pop((jar.id, target_date), None)
    return (True, None)
