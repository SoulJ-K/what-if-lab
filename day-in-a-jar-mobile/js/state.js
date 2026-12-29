// ============================================================================
// Constants, v0.3 Jar Geometry, Date/Geometry Helpers & Local Persistence
// ============================================================================
export const STORE_KEY = "day_in_a_jar_store_v1";
export const SKIPPED_ARCHIVE_KEY = "day_in_a_jar_skipped_archive_v1";
export const SYNC_CFG_KEY = "day_in_a_jar_sync_cfg";
export const UI_PREF_KEY = "day_in_a_jar_mobile_prefs";
export const GIST_FILENAME = "day-in-a-jar-store.json";
export const SCHEMA_VERSION = 2;

export const SKIN = {
  canvasW: 900,
  canvasH: 1500,
  corkHitRect: { x: 0.24, y: 0.08, w: 0.52, h: 0.20 },
  corkLiftOffset: { dx: 0.0, dy: -0.084, rotateDeg: -5.5 },
  mouthEntry: { x: 0.50, y: 0.25 },
  mossTopY: 0.845,
  interiorPoly: [
    [0.31, 0.40],
    [0.69, 0.40],
    [0.80, 0.47],
    [0.83, 0.56],
    [0.83, 0.78],
    [0.78, 0.838],
    [0.65, 0.818],
    [0.50, 0.802],
    [0.35, 0.818],
    [0.22, 0.838],
    [0.17, 0.78],
    [0.17, 0.56],
    [0.20, 0.47],
  ],
  jarBodyPoly: [
    [0.29, 0.24],
    [0.71, 0.24],
    [0.73, 0.34],
    [0.86, 0.44],
    [0.89, 0.55],
    [0.89, 0.85],
    [0.80, 0.94],
    [0.20, 0.94],
    [0.11, 0.85],
    [0.11, 0.55],
    [0.14, 0.44],
    [0.27, 0.34],
  ],
};

export function todayStr() {
  const d = new Date();
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

export function utcNowIso() {
  return new Date().toISOString().replace(/\.\d+Z$/, "Z");
}

export function normalizeIsoUtc(value) {
  if (typeof value !== "string") return "";
  const s = value.trim();
  if (!s) return "";
  const d = new Date(s);
  if (Number.isNaN(d.getTime())) return s;
  return d.toISOString().replace(/\.\d+Z$/, "Z");
}

export function isDeletedJar(jar) {
  return Boolean(jar && jar.deletedAt);
}

export function isDeletedEntry(entry) {
  return Boolean(entry && entry.deletedAt);
}

export function getActiveEntry(jar, iso) {
  const e = jar && jar.entries ? jar.entries[iso] : null;
  return e && !isDeletedEntry(e) ? e : null;
}

export function activeEntriesList(jar) {
  const out = [];
  for (const [d, e] of Object.entries((jar && jar.entries) || {})) {
    if (!isDeletedEntry(e)) out.push([d, e]);
  }
  return out;
}

export function defaultFireflyConfig() {
  return {
    todayBrightness: 1.0,
    pastMaxBrightness: 0.92,
    pastMinBrightness: 0.30,
    glowRadiusPt: 14.0,
    glowIntensity: 0.72,
    minBlinkPeriodSec: 5.0,
    maxBlinkPeriodSec: 10.5,
  };
}

export function isValidIsoDate(iso) {
  if (typeof iso !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(iso)) return false;
  const [y, m, d] = iso.split("-").map(Number);
  const dt = new Date(y, m - 1, d);
  return dt.getFullYear() === y && dt.getMonth() === m - 1 && dt.getDate() === d;
}

function archiveSkippedItemsInLocalStorage(skipped) {
  if (!skipped || skipped.length === 0 || typeof localStorage === "undefined") return;
  try {
    const existing = JSON.parse(localStorage.getItem(SKIPPED_ARCHIVE_KEY) || "[]");
    const list = Array.isArray(existing) ? existing : [];
    list.push({ archivedAt: utcNowIso(), items: skipped });
    while (list.length > 20) list.shift();
    localStorage.setItem(SKIPPED_ARCHIVE_KEY, JSON.stringify(list));
  } catch {
    // Never fail state loading on archive write error
  }
}

export function migrateState(parsed, skippedOut = null) {
  const now = utcNowIso();
  const out = parsed && typeof parsed === "object" ? parsed : {};
  const rawVer = Number(out.schemaVersion || 1);
  out.schemaVersion = Math.max(Number.isFinite(rawVer) ? rawVer : 1, SCHEMA_VERSION);
  if (!out.settings || !out.settings.firefly || typeof out.settings.firefly !== "object") {
    out.settings = { ...(out.settings || {}), firefly: defaultFireflyConfig() };
  } else {
    const def = defaultFireflyConfig();
    const fc = { ...def, ...out.settings.firefly };
    if (fc.updatedAt) {
      fc.updatedAt = normalizeIsoUtc(fc.updatedAt);
    } else {
      delete fc.updatedAt;
    }
    out.settings = { ...out.settings, firefly: fc };
  }
  if (!Array.isArray(out.jars)) out.jars = [];
  const validJars = [];
  const skipped = Array.isArray(skippedOut) ? skippedOut : [];

  for (let idx = 0; idx < out.jars.length; idx++) {
    const jar = out.jars[idx];
    if (!jar || typeof jar !== "object" || !isValidIsoDate(jar.startDate)) {
      skipped.push({ kind: "jar", index: idx, reason: "invalid startDate", raw: jar });
      continue;
    }
    if (jar.endDate != null && (!isValidIsoDate(jar.endDate) || jar.endDate < jar.startDate)) {
      skipped.push({ kind: "jar", index: idx, jarId: jar.id, reason: "invalid endDate", raw: jar });
      continue;
    }
    jar.createdAt = normalizeIsoUtc(jar.createdAt) || now;
    jar.archivedAt = jar.archivedAt ? normalizeIsoUtc(jar.archivedAt) : null;
    if (jar.deletedAt) {
      jar.deletedAt = normalizeIsoUtc(jar.deletedAt);
    } else {
      delete jar.deletedAt;
    }
    const latest = [jar.deletedAt || "", jar.archivedAt || "", jar.createdAt || ""].sort().pop();
    jar.updatedAt = jar.updatedAt ? normalizeIsoUtc(jar.updatedAt) : latest;
    const rawEntries = jar.entries;
    const validEntries = {};
    if (rawEntries && typeof rawEntries === "object" && !Array.isArray(rawEntries)) {
      for (const [d, entry] of Object.entries(rawEntries)) {
        if (!entry || typeof entry !== "object") {
          skipped.push({ kind: "entry", jarId: jar.id, date: d, reason: "entry not object", raw: entry });
          continue;
        }
        const dateVal = entry.date || d;
        if (!isValidIsoDate(dateVal)) {
          skipped.push({ kind: "entry", jarId: jar.id, date: d, reason: "invalid entry date", raw: entry });
          continue;
        }
        entry.date = dateVal;
        entry.createdAt = normalizeIsoUtc(entry.createdAt) || now;
        entry.updatedAt = normalizeIsoUtc(entry.updatedAt) || entry.createdAt;
        if (entry.deletedAt) {
          entry.deletedAt = normalizeIsoUtc(entry.deletedAt);
        } else {
          delete entry.deletedAt;
        }
        if (!entry.firefly || typeof entry.firefly !== "object" || !Number.isFinite(Number(entry.firefly.u))) {
          entry.firefly = makeFireflyState(0.5, 0.62, false);
        }
        validEntries[dateVal] = entry;
      }
    } else if (rawEntries != null) {
      skipped.push({ kind: "entries", jarId: jar.id, reason: "entries not object", raw: rawEntries });
    }
    jar.entries = validEntries;
    validJars.push(jar);
  }

  out.jars = validJars;
  if (skipped.length > 0) {
    archiveSkippedItemsInLocalStorage(skipped);
  }
  return out;
}

export function parseDate(iso) {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(y, m - 1, d);
}

export function formatDate(d) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

export function formatKoreanDate(iso, today) {
  const parts = iso.split("-");
  const base = parts.length === 3 ? `${parts[0]}.${parts[1]}.${parts[2]}` : iso;
  return iso === today ? `${base} 오늘` : base;
}

export function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v));
}

export function easeInOut(t) {
  const x = clamp(t, 0, 1);
  return x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2;
}

export function easeOut(t) {
  const x = clamp(t, 0, 1);
  return 1 - Math.pow(1 - x, 3);
}

export function totalDays(jar) {
  if (!jar.endDate) return null;
  const ms = parseDate(jar.endDate) - parseDate(jar.startDate);
  return Math.floor(ms / 86400000) + 1;
}

export function statusLabel(jar) {
  const count = activeEntriesList(jar).length;
  const total = totalDays(jar);
  return total !== null ? `${jar.name} · ${count} / ${total}` : `${jar.name} · ${count}일`;
}

export function allowedDateBounds(jar, today) {
  const maxD = jar.endDate && jar.endDate < today ? jar.endDate : today;
  return [jar.startDate, maxD < jar.startDate ? jar.startDate : maxD];
}

export function isPastEndDate(jar, today) {
  return Boolean(jar.endDate && today > jar.endDate);
}

export function sortedEntryDates(jar) {
  return activeEntriesList(jar).map(([d]) => d).sort();
}

export function pointInPolygon(x, y, poly) {
  let inside = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const xi = poly[i][0];
    const yi = poly[i][1];
    const xj = poly[j][0];
    const yj = poly[j][1];
    const intersect = yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi + 1e-12) + xi;
    if (intersect) inside = !inside;
  }
  return inside;
}

export function clampInsideInterior(u, v) {
  if (v <= SKIN.mossTopY && pointInPolygon(u, v, SKIN.interiorPoly)) return [u, v];
  const cu = 0.5;
  const cv = 0.62;
  let lo = 0;
  let hi = 1;
  for (let i = 0; i < 10; i++) {
    const mid = (lo + hi) * 0.5;
    const tu = cu + (u - cu) * mid;
    const tv = cv + (v - cv) * mid;
    if (tv <= SKIN.mossTopY && pointInPolygon(tu, tv, SKIN.interiorPoly)) lo = mid;
    else hi = mid;
  }
  return [cu + (u - cu) * lo, cv + (v - cv) * lo];
}

export function pickBestCandidateSpot(existingPts) {
  let best = [0.5, 0.64];
  let bestScore = -1;
  for (let i = 0; i < 42; i++) {
    const u = 0.20 + Math.random() * 0.60;
    const v = 0.42 + Math.pow(Math.random(), 0.85) * (SKIN.mossTopY - 0.43);
    if (!pointInPolygon(u, v, SKIN.interiorPoly)) continue;
    let minDist = 1.0;
    for (const p of existingPts) {
      const d = Math.hypot(u - p[0], v - p[1]);
      if (d < minDist) minDist = d;
    }
    const jitter = (Math.random() - 0.5) * 0.02;
    if (minDist + jitter > bestScore) {
      bestScore = minDist + jitter;
      best = [u, v];
    }
  }
  return clampInsideInterior(best[0], best[1]);
}

export function makeFireflyState(u, v, isToday) {
  const sizeScale = isToday
    ? 1.08 + Math.random() * 0.14
    : Math.random() < 0.62
      ? 0.78 + Math.random() * 0.22
      : 1.00 + Math.random() * 0.26;
  return {
    u: Number(u.toFixed(5)),
    v: Number(v.toFixed(5)),
    targetU: Number(u.toFixed(5)),
    targetV: Number(v.toFixed(5)),
    sizeScale: Number(clamp(sizeScale, 0.72, 1.35).toFixed(4)),
    blinkPeriodSec: Number((5.0 + Math.random() * 5.5).toFixed(3)),
    blinkPhaseRad: Number((Math.random() * Math.PI * 2).toFixed(4)),
    hueShift: Number(((Math.random() - 0.5) * 0.8).toFixed(4)),
    driftPhaseX: Number((Math.random() * Math.PI * 2).toFixed(4)),
    driftPhaseY: Number((Math.random() * Math.PI * 2).toFixed(4)),
    driftSpeed: Number((0.45 + Math.random() * 0.40).toFixed(4)),
  };
}

export function newJarId() {
  const hex = Array.from(crypto.getRandomValues(new Uint8Array(5)))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
  return `jar_${hex}`;
}

export function defaultAppState() {
  const now = utcNowIso();
  return {
    schemaVersion: SCHEMA_VERSION,
    settings: { firefly: defaultFireflyConfig() },
    jars: [
      {
        id: "jar_crm_2026",
        name: "CRM 과정",
        startDate: "2026-12-14",
        endDate: "2027-03-31",
        status: "active",
        isVisible: true,
        glassTone: "clear",
        skinId: "default",
        layout: { x: 120.0, y: 120.0, scale: 1.0, displayId: "main" },
        entries: {},
        createdAt: now,
        archivedAt: null,
        updatedAt: now,
      },
    ],
  };
}

export function loadStore() {
  try {
    const raw = localStorage.getItem(STORE_KEY);
    if (!raw) {
      const seeded = defaultAppState();
      saveStore(seeded);
      return seeded;
    }
    const parsed = JSON.parse(raw);
    if (!parsed || !Array.isArray(parsed.jars)) throw new Error("invalid");
    return migrateState(parsed);
  } catch {
    const seeded = defaultAppState();
    saveStore(seeded);
    return seeded;
  }
}

export function saveStore(state) {
  localStorage.setItem(STORE_KEY, JSON.stringify(state));
}

export function loadSyncConfig() {
  try {
    const raw = localStorage.getItem(SYNC_CFG_KEY);
    if (!raw) return { enabled: false, gistId: "", token: "", lastSyncedAt: null };
    const p = JSON.parse(raw);
    return {
      enabled: Boolean(p.enabled),
      gistId: String(p.gistId || "").trim(),
      token: String(p.token || "").trim(),
      lastSyncedAt: p.lastSyncedAt || null,
    };
  } catch {
    return { enabled: false, gistId: "", token: "", lastSyncedAt: null };
  }
}

export function saveSyncConfig(cfg) {
  localStorage.setItem(SYNC_CFG_KEY, JSON.stringify(cfg));
}

export function loadPrefs() {
  try {
    return JSON.parse(localStorage.getItem(UI_PREF_KEY) || "{}") || {};
  } catch {
    return {};
  }
}

export function savePrefs(prefs) {
  localStorage.setItem(UI_PREF_KEY, JSON.stringify(prefs));
}
