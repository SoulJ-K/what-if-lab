"""Core data models, validation helpers, and defaults for day-in-a-jar."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any, Optional
import uuid


SCHEMA_VERSION = 2
VALID_JAR_STATUSES = ("active", "archived")
VALID_GLASS_TONES = ("clear", "smoked")


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format (YYYY-MM-DDTHH:MM:SSZ)."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def normalize_iso_utc(value: Optional[str]) -> Optional[str]:
    """Normalize ISO-8601 timestamp string to YYYY-MM-DDTHH:MM:SSZ (no milliseconds)."""
    if not isinstance(value, str):
        return None
    s = value.strip()
    if not s:
        return None
    try:
        iso = s[:-1] + "+00:00" if s.endswith("Z") else s
        dt = datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        else:
            dt = dt.astimezone(timezone.utc)
        return dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")
    except ValueError:
        return s


def parse_date(date_str: str) -> date:
    """Parse strict YYYY-MM-DD date string."""
    if not isinstance(date_str, str) or len(date_str) != 10:
        raise ValueError(f"Invalid date format (expected YYYY-MM-DD): {date_str!r}")
    return date.fromisoformat(date_str)


def format_date(d: date) -> str:
    """Format date object as YYYY-MM-DD."""
    return d.isoformat()


def today_str(now: Optional[date] = None) -> str:
    """Return local today's date as YYYY-MM-DD."""
    return (now or date.today()).isoformat()


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(value)))


@dataclass
class FireflyConfig:
    """Independent brightness, glow radius, and blinking configuration."""

    today_brightness: float = 1.0
    past_max_brightness: float = 0.92
    past_min_brightness: float = 0.30
    glow_radius_pt: float = 14.0
    glow_intensity: float = 0.72
    min_blink_period_sec: float = 5.0
    max_blink_period_sec: float = 10.5

    def __post_init__(self) -> None:
        self.normalize()

    def normalize(self) -> None:
        self.today_brightness = _clamp(self.today_brightness, 0.3, 1.0)
        # Keep past max ~5-10% below today's upper bound if caller sets it too high.
        max_allowed_past = max(0.2, self.today_brightness * 0.95)
        self.past_max_brightness = _clamp(self.past_max_brightness, 0.15, max_allowed_past)
        # Never completely dark (> 0).
        self.past_min_brightness = _clamp(
            self.past_min_brightness, 0.08, max(0.08, self.past_max_brightness - 0.05)
        )
        self.glow_radius_pt = _clamp(self.glow_radius_pt, 4.0, 40.0)
        self.glow_intensity = _clamp(self.glow_intensity, 0.1, 1.0)
        self.min_blink_period_sec = _clamp(self.min_blink_period_sec, 2.5, 20.0)
        self.max_blink_period_sec = _clamp(
            self.max_blink_period_sec, self.min_blink_period_sec + 0.5, 30.0
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "todayBrightness": round(self.today_brightness, 4),
            "pastMaxBrightness": round(self.past_max_brightness, 4),
            "pastMinBrightness": round(self.past_min_brightness, 4),
            "glowRadiusPt": round(self.glow_radius_pt, 2),
            "glowIntensity": round(self.glow_intensity, 4),
            "minBlinkPeriodSec": round(self.min_blink_period_sec, 2),
            "maxBlinkPeriodSec": round(self.max_blink_period_sec, 2),
        }

    @classmethod
    def from_dict(cls, data: Optional[dict[str, Any]]) -> "FireflyConfig":
        if not isinstance(data, dict):
            return cls()
        return cls(
            today_brightness=float(data.get("todayBrightness", 1.0)),
            past_max_brightness=float(data.get("pastMaxBrightness", 0.92)),
            past_min_brightness=float(data.get("pastMinBrightness", 0.30)),
            glow_radius_pt=float(data.get("glowRadiusPt", 14.0)),
            glow_intensity=float(data.get("glowIntensity", 0.72)),
            min_blink_period_sec=float(data.get("minBlinkPeriodSec", 5.0)),
            max_blink_period_sec=float(data.get("maxBlinkPeriodSec", 10.5)),
        )


@dataclass
class FireflyState:
    """Persisted normalized position & visual parameters for one firefly."""

    u: float
    v: float
    target_u: Optional[float] = None
    target_v: Optional[float] = None
    size_scale: float = 1.0
    blink_period_sec: float = 7.2
    blink_phase_rad: float = 0.0
    hue_shift: float = 0.0
    drift_phase_x: float = 0.0
    drift_phase_y: float = 1.57
    drift_speed: float = 0.62

    def __post_init__(self) -> None:
        self.u = _clamp(self.u, 0.0, 1.0)
        self.v = _clamp(self.v, 0.0, 1.0)
        if self.target_u is None:
            self.target_u = self.u
        else:
            self.target_u = _clamp(self.target_u, 0.0, 1.0)
        if self.target_v is None:
            self.target_v = self.v
        else:
            self.target_v = _clamp(self.target_v, 0.0, 1.0)
        self.size_scale = _clamp(self.size_scale, 0.72, 1.35)
        self.blink_period_sec = _clamp(self.blink_period_sec, 2.5, 30.0)
        self.drift_speed = _clamp(self.drift_speed, 0.25, 1.5)

    def to_dict(self) -> dict[str, Any]:
        return {
            "u": round(self.u, 5),
            "v": round(self.v, 5),
            "targetU": round(self.target_u if self.target_u is not None else self.u, 5),
            "targetV": round(self.target_v if self.target_v is not None else self.v, 5),
            "sizeScale": round(self.size_scale, 4),
            "blinkPeriodSec": round(self.blink_period_sec, 3),
            "blinkPhaseRad": round(self.blink_phase_rad, 4),
            "hueShift": round(self.hue_shift, 4),
            "driftPhaseX": round(self.drift_phase_x, 4),
            "driftPhaseY": round(self.drift_phase_y, 4),
            "driftSpeed": round(self.drift_speed, 4),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "FireflyState":
        u = float(data.get("u", 0.5))
        v = float(data.get("v", 0.62))
        return cls(
            u=u,
            v=v,
            target_u=float(data.get("targetU", u)),
            target_v=float(data.get("targetV", v)),
            size_scale=float(data.get("sizeScale", 1.0)),
            blink_period_sec=float(data.get("blinkPeriodSec", 7.2)),
            blink_phase_rad=float(data.get("blinkPhaseRad", 0.0)),
            hue_shift=float(data.get("hueShift", 0.0)),
            drift_phase_x=float(data.get("driftPhaseX", 0.0)),
            drift_phase_y=float(data.get("driftPhaseY", 1.57)),
            drift_speed=float(data.get("driftSpeed", 0.62)),
        )


@dataclass
class Entry:
    """Single day's memo linked 1:1 with a firefly (supports deleted_at tombstone for sync)."""

    date: str
    text: str
    created_at: str
    updated_at: str
    firefly: FireflyState
    deleted_at: Optional[str] = None

    def __post_init__(self) -> None:
        parse_date(self.date)
        self.created_at = normalize_iso_utc(self.created_at) or utc_now_iso()
        self.updated_at = normalize_iso_utc(self.updated_at) or self.created_at
        self.deleted_at = normalize_iso_utc(self.deleted_at) if self.deleted_at else None

    @property
    def is_deleted(self) -> bool:
        return bool(self.deleted_at)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "date": self.date,
            "text": self.text,
            "createdAt": self.created_at,
            "updatedAt": self.updated_at,
            "firefly": self.firefly.to_dict(),
        }
        if self.deleted_at:
            payload["deletedAt"] = self.deleted_at
        return payload

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Entry":
        now = utc_now_iso()
        created = normalize_iso_utc(data.get("createdAt")) or now
        updated = normalize_iso_utc(data.get("updatedAt")) or created
        deleted = normalize_iso_utc(data.get("deletedAt")) if data.get("deletedAt") else None
        return cls(
            date=str(data["date"]),
            text=str(data.get("text", "")),
            created_at=created,
            updated_at=updated,
            firefly=FireflyState.from_dict(data.get("firefly", {})),
            deleted_at=deleted,
        )


@dataclass
class JarLayout:
    """Desktop window placement and scale for a jar."""

    x: float = 120.0
    y: float = 120.0
    scale: float = 1.0
    display_id: str = "main"

    def __post_init__(self) -> None:
        self.scale = _clamp(self.scale, 0.6, 5.5)

    def to_dict(self) -> dict[str, Any]:
        return {
            "x": round(float(self.x), 2),
            "y": round(float(self.y), 2),
            "scale": round(float(self.scale), 3),
            "displayId": str(self.display_id),
        }

    @classmethod
    def from_dict(cls, data: Optional[dict[str, Any]]) -> "JarLayout":
        if not isinstance(data, dict):
            return cls()
        return cls(
            x=float(data.get("x", 120.0)),
            y=float(data.get("y", 120.0)),
            scale=float(data.get("scale", 1.0)),
            display_id=str(data.get("displayId", "main")),
        )


@dataclass
class Jar:
    """A single glass jar collecting daily firefly entries."""

    id: str
    name: str
    start_date: str
    end_date: Optional[str] = None
    status: str = "active"
    is_visible: bool = True
    glass_tone: str = "clear"
    skin_id: str = "default"
    layout: JarLayout = field(default_factory=JarLayout)
    entries: dict[str, Entry] = field(default_factory=dict)
    created_at: str = field(default_factory=utc_now_iso)
    archived_at: Optional[str] = None
    updated_at: Optional[str] = None
    deleted_at: Optional[str] = None

    def __post_init__(self) -> None:
        self.name = self.name.strip() or "이름 없는 병"
        start = parse_date(self.start_date)
        if self.end_date is not None:
            end = parse_date(self.end_date)
            if end < start:
                raise ValueError(f"end_date ({self.end_date}) cannot be before start_date ({self.start_date})")
        if self.status not in VALID_JAR_STATUSES:
            self.status = "active"
        if self.glass_tone not in VALID_GLASS_TONES:
            self.glass_tone = "clear"
        self.created_at = normalize_iso_utc(self.created_at) or utc_now_iso()
        self.archived_at = normalize_iso_utc(self.archived_at) if self.archived_at else None
        self.deleted_at = normalize_iso_utc(self.deleted_at) if self.deleted_at else None
        norm_updated = normalize_iso_utc(self.updated_at) if self.updated_at else None
        self.updated_at = norm_updated or max(self.deleted_at or "", self.archived_at or "", self.created_at)

    @property
    def is_deleted(self) -> bool:
        return bool(self.deleted_at)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "startDate": self.start_date,
            "endDate": self.end_date,
            "status": self.status,
            "isVisible": bool(self.is_visible),
            "glassTone": self.glass_tone,
            "skinId": self.skin_id,
            "layout": self.layout.to_dict(),
            "entries": {k: v.to_dict() for k, v in sorted(self.entries.items())},
            "createdAt": self.created_at,
            "archivedAt": self.archived_at,
            "updatedAt": self.updated_at,
        }
        if self.deleted_at:
            payload["deletedAt"] = self.deleted_at
        return payload

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Jar":
        raw_entries = data.get("entries", {})
        entries: dict[str, Entry] = {}
        if isinstance(raw_entries, dict):
            for date_key, entry_data in raw_entries.items():
                if isinstance(entry_data, dict):
                    entry_copy = dict(entry_data)
                    entry_copy.setdefault("date", date_key)
                    entry = Entry.from_dict(entry_copy)
                    entries[entry.date] = entry
        created = normalize_iso_utc(data.get("createdAt")) or utc_now_iso()
        archived = normalize_iso_utc(data.get("archivedAt")) if data.get("archivedAt") else None
        deleted = normalize_iso_utc(data.get("deletedAt")) if data.get("deletedAt") else None
        # Legacy migration: derive updatedAt from deletedAt/archivedAt/createdAt when absent
        updated = (
            normalize_iso_utc(data.get("updatedAt"))
            if data.get("updatedAt")
            else max(deleted or "", archived or "", created)
        )
        return cls(
            id=str(data.get("id") or f"jar_{uuid.uuid4().hex[:10]}"),
            name=str(data.get("name", "이름 없는 병")),
            start_date=str(data["startDate"]),
            end_date=data.get("endDate"),
            status=str(data.get("status", "active")),
            is_visible=bool(data.get("isVisible", True)),
            glass_tone=str(data.get("glassTone", "clear")),
            skin_id=str(data.get("skinId", "default")),
            layout=JarLayout.from_dict(data.get("layout")),
            entries=entries,
            created_at=created,
            archived_at=archived,
            updated_at=updated,
            deleted_at=deleted,
        )


@dataclass
class AppState:
    """Top-level persisted application state."""

    schema_version: int = SCHEMA_VERSION
    firefly_config: FireflyConfig = field(default_factory=FireflyConfig)
    jars: list[Jar] = field(default_factory=list)
    show_menubar_icon: bool = True

    def get_jar(self, jar_id: str) -> Optional[Jar]:
        for jar in self.jars:
            if jar.id == jar_id and not jar.is_deleted:
                return jar
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "schemaVersion": self.schema_version,
            "settings": {
                "firefly": self.firefly_config.to_dict(),
                "showMenubarIcon": bool(self.show_menubar_icon),
            },
            "jars": [jar.to_dict() for jar in self.jars],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AppState":
        settings = data.get("settings", {}) if isinstance(data, dict) else {}
        firefly_cfg = FireflyConfig.from_dict(
            settings.get("firefly") if isinstance(settings, dict) else None
        )
        show_icon = bool(settings.get("showMenubarIcon", True)) if isinstance(settings, dict) else True
        raw_jars = data.get("jars", []) if isinstance(data, dict) else []
        jars = [Jar.from_dict(item) for item in raw_jars if isinstance(item, dict)]
        raw_version = int(data.get("schemaVersion", 1)) if isinstance(data, dict) else SCHEMA_VERSION
        return cls(
            schema_version=max(raw_version, SCHEMA_VERSION),
            firefly_config=firefly_cfg,
            jars=jars,
            show_menubar_icon=show_icon,
        )


def new_jar_id() -> str:
    return f"jar_{uuid.uuid4().hex[:10]}"


def create_jar(
    name: str,
    start_date: str,
    end_date: Optional[str] = None,
    glass_tone: str = "clear",
    layout: Optional[JarLayout] = None,
    skin_id: str = "default",
) -> Jar:
    """Create a generic new Jar instance."""
    return Jar(
        id=new_jar_id(),
        name=name,
        start_date=start_date,
        end_date=end_date,
        status="active",
        is_visible=True,
        glass_tone=glass_tone,
        skin_id=skin_id,
        layout=layout or JarLayout(),
    )


def create_default_first_jar() -> Jar:
    """Seed the initial first jar when initializing an empty production store.

    Used ONLY on first-run empty store initialization; the app never hardcodes
    to this jar in business logic.
    """
    return Jar(
        id="jar_crm_2026",
        name="CRM 과정",
        start_date="2026-12-14",
        end_date="2027-03-31",
        status="active",
        is_visible=True,
        glass_tone="clear",
        skin_id="default",
        layout=JarLayout(x=120.0, y=140.0, scale=1.0, display_id="main"),
    )


def total_days(jar: Jar) -> Optional[int]:
    """Return inclusive total days for a bounded jar, or None for ongoing jars."""
    if jar.end_date is None:
        return None
    start = parse_date(jar.start_date)
    end = parse_date(jar.end_date)
    return (end - start).days + 1


def active_entries(jar: Jar) -> dict[str, Entry]:
    """Return only non-deleted (visible) entries for a jar."""
    return {k: v for k, v in jar.entries.items() if not v.is_deleted}


def get_active_entry(jar: Jar, date_str: str) -> Optional[Entry]:
    """Return active (non-deleted) entry for date_str, or None."""
    entry = jar.entries.get(date_str)
    if entry is None or entry.is_deleted:
        return None
    return entry


def status_label(jar: Jar) -> str:
    """Return status pill string: 'CRM 과정 · 2 / 108' or '이름 · N일'."""
    count = len(active_entries(jar))
    total = total_days(jar)
    if total is None:
        return f"{jar.name} · {count}일"
    return f"{jar.name} · {count} / {total}"


def is_past_end_date(jar: Jar, today: Optional[str] = None) -> bool:
    """Return True if today is strictly after jar.end_date."""
    if jar.end_date is None:
        return False
    today_d = parse_date(today or today_str())
    return today_d > parse_date(jar.end_date)


def allowed_date_bounds(jar: Jar, today: Optional[str] = None) -> tuple[str, str]:
    """Return (min_date, max_date) allowed for recording in this jar."""
    today_d = parse_date(today or today_str())
    start_d = parse_date(jar.start_date)
    max_d = today_d
    if jar.end_date is not None:
        end_d = parse_date(jar.end_date)
        if end_d < max_d:
            max_d = end_d
    return (format_date(start_d), format_date(max_d))


def can_record_date(jar: Jar, target_date: str, today: Optional[str] = None) -> tuple[bool, str]:
    """Validate whether target_date can be recorded in jar.

    Rules:
    - Valid YYYY-MM-DD required
    - Future dates (> today) are blocked
    - Dates before jar.start_date are blocked
    - Dates after jar.end_date (when set) are blocked
    - Retroactive past dates within [start_date, min(today, end_date)] are allowed
    """
    try:
        target_d = parse_date(target_date)
    except ValueError:
        return (False, "올바른 날짜 형식(YYYY-MM-DD)이 아니에요.")

    today_d = parse_date(today or today_str())
    start_d = parse_date(jar.start_date)

    if target_d > today_d:
        return (False, "미래 날짜에는 기록할 수 없어요.")
    if target_d < start_d:
        return (False, f"시작일({jar.start_date}) 이전 날짜에는 기록할 수 없어요.")
    if jar.end_date is not None:
        end_d = parse_date(jar.end_date)
        if target_d > end_d:
            return (False, f"종료일({jar.end_date}) 이후 날짜에는 기록할 수 없어요.")
    return (True, "")


def sorted_entry_dates(jar: Jar) -> list[str]:
    """Return chronological list of active (non-deleted) recorded entry dates for a jar."""
    return sorted(active_entries(jar).keys())
