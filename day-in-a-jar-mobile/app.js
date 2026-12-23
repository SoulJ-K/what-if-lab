(() => {
  "use strict";

  // ============================================================================
  // Constants & v0.3 Jar Geometry (matches day-in-a-jar/assets/jar-skins/default)
  // ============================================================================
  const STORE_KEY = "day_in_a_jar_store_v1";
  const SYNC_CFG_KEY = "day_in_a_jar_sync_cfg";
  const UI_PREF_KEY = "day_in_a_jar_mobile_prefs";
  const GIST_FILENAME = "day-in-a-jar-store.json";

  const SKIN = {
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

  // ============================================================================
  // Date & Geometry Helpers
  // ============================================================================
  function todayStr() {
    const d = new Date();
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    return `${y}-${m}-${day}`;
  }

  function utcNowIso() {
    return new Date().toISOString().replace(/\.\d+Z$/, "Z");
  }

  function normalizeIsoUtc(value) {
    if (typeof value !== "string") return "";
    const s = value.trim();
    if (!s) return "";
    const d = new Date(s);
    if (Number.isNaN(d.getTime())) return s;
    return d.toISOString().replace(/\.\d+Z$/, "Z");
  }

  const SCHEMA_VERSION = 2;

  function isDeletedJar(jar) {
    return Boolean(jar && jar.deletedAt);
  }

  function isDeletedEntry(entry) {
    return Boolean(entry && entry.deletedAt);
  }

  function getActiveEntry(jar, iso) {
    const e = jar && jar.entries ? jar.entries[iso] : null;
    return e && !isDeletedEntry(e) ? e : null;
  }

  function activeEntriesList(jar) {
    const out = [];
    for (const [d, e] of Object.entries((jar && jar.entries) || {})) {
      if (!isDeletedEntry(e)) out.push([d, e]);
    }
    return out;
  }

  function migrateState(parsed) {
    const now = utcNowIso();
    const out = parsed && typeof parsed === "object" ? parsed : {};
    const rawVer = Number(out.schemaVersion || 1);
    out.schemaVersion = Math.max(Number.isFinite(rawVer) ? rawVer : 1, SCHEMA_VERSION);
    if (!out.settings || !out.settings.firefly) {
      out.settings = { ...(out.settings || {}), firefly: defaultFireflyConfig() };
    }
    if (!Array.isArray(out.jars)) out.jars = [];
    for (const jar of out.jars) {
      jar.createdAt = normalizeIsoUtc(jar.createdAt) || now;
      jar.archivedAt = jar.archivedAt ? normalizeIsoUtc(jar.archivedAt) : null;
      if (jar.deletedAt) {
        jar.deletedAt = normalizeIsoUtc(jar.deletedAt);
      } else {
        delete jar.deletedAt;
      }
      const latest = [jar.deletedAt || "", jar.archivedAt || "", jar.createdAt || ""].sort().pop();
      jar.updatedAt = jar.updatedAt ? normalizeIsoUtc(jar.updatedAt) : latest;
      if (!jar.entries || typeof jar.entries !== "object") jar.entries = {};
      for (const [d, entry] of Object.entries(jar.entries)) {
        if (!entry || typeof entry !== "object") continue;
        entry.date = entry.date || d;
        entry.createdAt = normalizeIsoUtc(entry.createdAt) || now;
        entry.updatedAt = normalizeIsoUtc(entry.updatedAt) || entry.createdAt;
        if (entry.deletedAt) {
          entry.deletedAt = normalizeIsoUtc(entry.deletedAt);
        } else {
          delete entry.deletedAt;
        }
      }
    }
    return out;
  }

  function parseDate(iso) {
    const [y, m, d] = iso.split("-").map(Number);
    return new Date(y, m - 1, d);
  }

  function formatDate(d) {
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  }

  function formatKoreanDate(iso, today) {
    const parts = iso.split("-");
    const base = parts.length === 3 ? `${parts[0]}.${parts[1]}.${parts[2]}` : iso;
    return iso === today ? `${base} 오늘` : base;
  }

  function clamp(v, lo, hi) {
    return Math.max(lo, Math.min(hi, v));
  }

  function easeInOut(t) {
    const x = clamp(t, 0, 1);
    return x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2;
  }

  function easeOut(t) {
    const x = clamp(t, 0, 1);
    return 1 - Math.pow(1 - x, 3);
  }

  function totalDays(jar) {
    if (!jar.endDate) return null;
    const ms = parseDate(jar.endDate) - parseDate(jar.startDate);
    return Math.floor(ms / 86400000) + 1;
  }

  function statusLabel(jar) {
    const count = activeEntriesList(jar).length;
    const total = totalDays(jar);
    return total !== null ? `${jar.name} · ${count} / ${total}` : `${jar.name} · ${count}일`;
  }

  function allowedDateBounds(jar, today) {
    const maxD = jar.endDate && jar.endDate < today ? jar.endDate : today;
    return [jar.startDate, maxD < jar.startDate ? jar.startDate : maxD];
  }

  function isPastEndDate(jar, today) {
    return Boolean(jar.endDate && today > jar.endDate);
  }

  function sortedEntryDates(jar) {
    return activeEntriesList(jar).map(([d]) => d).sort();
  }

  function pointInPolygon(x, y, poly) {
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

  function clampInsideInterior(u, v) {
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

  function pickBestCandidateSpot(existingPts) {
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

  function makeFireflyState(u, v, isToday) {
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

  function newJarId() {
    const hex = Array.from(crypto.getRandomValues(new Uint8Array(5)))
      .map((b) => b.toString(16).padStart(2, "0"))
      .join("");
    return `jar_${hex}`;
  }

  // ============================================================================
  // Store & Sync Config (100% schema-compatible with Mac day-in-a-jar)
  // ============================================================================
  function defaultFireflyConfig() {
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

  function defaultAppState() {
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

  function loadStore() {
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

  function saveStore(state) {
    localStorage.setItem(STORE_KEY, JSON.stringify(state));
  }

  function loadSyncConfig() {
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

  function saveSyncConfig(cfg) {
    localStorage.setItem(SYNC_CFG_KEY, JSON.stringify(cfg));
  }

  function loadPrefs() {
    try {
      return JSON.parse(localStorage.getItem(UI_PREF_KEY) || "{}") || {};
    } catch {
      return {};
    }
  }

  function savePrefs(prefs) {
    localStorage.setItem(UI_PREF_KEY, JSON.stringify(prefs));
  }

  function entryTimestamp(entry) {
    return (
      normalizeIsoUtc(entry.updatedAt) ||
      normalizeIsoUtc(entry.deletedAt) ||
      normalizeIsoUtc(entry.createdAt) ||
      ""
    );
  }

  function jarMetaTimestamp(jar) {
    const u = normalizeIsoUtc(jar.updatedAt);
    if (u) return u;
    const d = normalizeIsoUtc(jar.deletedAt);
    const a = normalizeIsoUtc(jar.archivedAt);
    const c = normalizeIsoUtc(jar.createdAt);
    return [d, a, c].sort().pop();
  }

  // Deterministic per-jar & per-date last-write-wins merge with tombstones (preserves Mac layout!)
  function mergeAppStates(local, remote) {
    const normLocal = migrateState(structuredClone(local));
    const normRemote = migrateState(structuredClone(remote));
    const localMap = new Map((normLocal.jars || []).map((j) => [j.id, j]));
    const remoteMap = new Map((normRemote.jars || []).map((j) => [j.id, j]));
    const seen = new Set();
    const mergedJars = [];

    const orderedIds = [
      ...(normLocal.jars || []).map((j) => j.id),
      ...(normRemote.jars || []).map((j) => j.id),
    ];

    for (const id of orderedIds) {
      if (seen.has(id)) continue;
      seen.add(id);
      const lj = localMap.get(id);
      const rj = remoteMap.get(id);
      if (lj && !rj) {
        mergedJars.push(structuredClone(lj));
      } else if (!lj && rj) {
        mergedJars.push(structuredClone(rj));
      } else if (lj && rj) {
        const lTime = jarMetaTimestamp(lj);
        const rTime = jarMetaTimestamp(rj);
        const useRemoteMeta = rTime > lTime;
        const metaSrc = useRemoteMeta ? rj : lj;

        const mergedEntries = {};
        const dates = new Set([
          ...Object.keys(lj.entries || {}),
          ...Object.keys(rj.entries || {}),
        ]);
        for (const d of Array.from(dates).sort()) {
          const le = lj.entries ? lj.entries[d] : null;
          const re = rj.entries ? rj.entries[d] : null;
          if (le && !re) mergedEntries[d] = structuredClone(le);
          else if (!le && re) mergedEntries[d] = structuredClone(re);
          else if (le && re) {
            if (entryTimestamp(re) > entryTimestamp(le)) {
              const winner = structuredClone(re);
              // Keep local firefly anchor when both sides are live entries
              if (!isDeletedEntry(winner) && !isDeletedEntry(le) && le.firefly) {
                winner.firefly = structuredClone(le.firefly);
              }
              mergedEntries[d] = winner;
            } else {
              mergedEntries[d] = structuredClone(le);
            }
          }
        }

        const mergedStatus = metaSrc.status;
        const mergedDeletedAt = metaSrc.deletedAt || null;
        const mergedVisible =
          mergedDeletedAt || mergedStatus === "archived"
            ? false
            : lj.status === "archived" && mergedStatus === "active"
              ? true
              : Boolean(lj.isVisible);
        const mergedUpdatedAt = (rTime > lTime ? rTime : lTime) || utcNowIso();
        const createdAt =
          lj.createdAt && rj.createdAt
            ? lj.createdAt < rj.createdAt
              ? lj.createdAt
              : rj.createdAt
            : lj.createdAt || rj.createdAt;

        const mergedJar = {
          id: lj.id,
          name: metaSrc.name,
          startDate: metaSrc.startDate,
          endDate: metaSrc.endDate,
          status: mergedStatus,
          isVisible: mergedVisible,
          glassTone: metaSrc.glassTone,
          skinId: lj.skinId || rj.skinId || "default",
          layout: lj.layout || rj.layout || { x: 120.0, y: 120.0, scale: 1.0, displayId: "main" },
          entries: mergedEntries,
          createdAt,
          archivedAt: metaSrc.archivedAt || null,
          updatedAt: mergedUpdatedAt,
        };
        if (mergedDeletedAt) mergedJar.deletedAt = mergedDeletedAt;
        mergedJars.push(mergedJar);
      }
    }

    return {
      schemaVersion: Math.max(normLocal.schemaVersion, normRemote.schemaVersion, SCHEMA_VERSION),
      settings: {
        firefly:
          (normLocal.settings && normLocal.settings.firefly) ||
          (normRemote.settings && normRemote.settings.firefly) ||
          defaultFireflyConfig(),
      },
      jars: mergedJars,
    };
  }

  // ============================================================================
  // Private GitHub Gist Sync Client (fetch API, zero hardcoded tokens)
  // ============================================================================
  function mapHttpError(status) {
    if (status === 401) return "GitHub 토큰(출입증)이 올바르지 않거나 만료되었습니다.";
    if (status === 403) return "GitHub 토큰에 gist 권한이 없거나 요청 한도를 초과했습니다.";
    if (status === 404) return "Gist ID를 찾을 수 없습니다. 비워 두고 새로 생성하거나 ID를 확인해 주세요.";
    return `동기화 오류가 발생했습니다 (HTTP ${status}).`;
  }

  async function createPrivateGist(token, state) {
    const res = await fetch("https://api.github.com/gists", {
      method: "POST",
      headers: {
        Accept: "application/vnd.github+json",
        Authorization: `Bearer ${token}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        description: "Day in a Jar (하루유리병) Private Sync Store",
        public: false,
        files: {
          [GIST_FILENAME]: { content: JSON.stringify(state, null, 2) },
        },
      }),
    });
    if (!res.ok) throw new Error(mapHttpError(res.status));
    const data = await res.json();
    return data.id;
  }

  async function syncWithGist(cfg, localState) {
    if (!cfg.token) throw new Error("GitHub 토큰(출입증)을 입력해 주세요.");
    let gistId = cfg.gistId;
    if (!gistId) {
      gistId = await createPrivateGist(cfg.token, localState);
      return { mergedState: localState, gistId, created: true };
    }

    // 1. Fetch remote Gist
    const getRes = await fetch(`https://api.github.com/gists/${encodeURIComponent(gistId)}`, {
      headers: {
        Accept: "application/vnd.github+json",
        Authorization: `Bearer ${cfg.token}`,
      },
    });
    if (!getRes.ok) throw new Error(mapHttpError(getRes.status));
    const gist = await getRes.json();
    const fileObj = gist.files && gist.files[GIST_FILENAME];
    let mergedState = localState;
    if (fileObj && fileObj.content) {
      try {
        const remoteState = JSON.parse(fileObj.content);
        if (remoteState && Array.isArray(remoteState.jars)) {
          mergedState = mergeAppStates(localState, remoteState);
        }
      } catch {
        // If remote file is empty/corrupt, push local state cleanly
      }
    }

    // 2. Push merged state back
    const patchRes = await fetch(`https://api.github.com/gists/${encodeURIComponent(gistId)}`, {
      method: "PATCH",
      headers: {
        Accept: "application/vnd.github+json",
        Authorization: `Bearer ${cfg.token}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        files: {
          [GIST_FILENAME]: { content: JSON.stringify(mergedState, null, 2) },
        },
      }),
    });
    if (!patchRes.ok) throw new Error(mapHttpError(patchRes.status));
    return { mergedState, gistId, created: false };
  }

  // ============================================================================
  // App Runtime State & Sprite Loader
  // ============================================================================
  let appState = loadStore();
  let syncCfg = loadSyncConfig();
  let prefs = loadPrefs();
  let activeJarId =
    prefs.activeJarId ||
    (appState.jars.find((j) => !isDeletedJar(j) && j.status === "active") ||
      appState.jars.find((j) => !isDeletedJar(j)))?.id;

  const sprites = {};
  const SPRITE_FILES = {
    jarFront: "./assets/jar_front.png",
    cork: "./assets/cork.png",
    moss: "./assets/moss.png",
    fireflyCore: "./assets/firefly_core.png",
    fireflyHalo: "./assets/firefly_halo.png",
  };
  for (const [k, src] of Object.entries(SPRITE_FILES)) {
    const img = new Image();
    img.src = src;
    sprites[k] = img;
  }

  function getActiveJar() {
    let jar = appState.jars.find((j) => !isDeletedJar(j) && j.id === activeJarId && j.status === "active");
    if (!jar) {
      jar = appState.jars.find((j) => !isDeletedJar(j) && j.status === "active");
      if (jar) {
        activeJarId = jar.id;
        prefs.activeJarId = jar.id;
        savePrefs(prefs);
      }
    }
    return jar || null;
  }

  // ============================================================================
  // Firefly Simulation (Living Drift + Organic Release & Seatless Return)
  // ============================================================================
  let simTime = 0;
  let lastFrameTs = performance.now();
  let releaseSession = null; // { jarId, phase, phaseT, corkLift, agents: Map }
  let condenseAnim = null;   // { elapsed, duration }
  let memoCorkOpen = false;
  let memoCorkLift = 0;
  let liveSamples = [];      // latest rendered samples for touch hit-testing
  let jarRectPx = { x: 0, y: 0, w: 220, h: 367 };

  function startRelease(jar) {
    if (releaseSession) return false; // block duplicate taps
    const dates = sortedEntryDates(jar);
    // Shuffle exit order
    for (let i = dates.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      [dates[i], dates[j]] = [dates[j], dates[i]];
    }
    const n = dates.length;
    const nScale = n <= 10 ? 0 : Math.pow(clamp((n - 10) / 98, 0, 1), 0.62);
    const maxDelay = Math.min(4.2, 0.25 + 0.038 * n);
    const roamMin = 6.0 + 8.0 * nScale;
    const roamMax = 9.0 + 12.0 * nScale;

    const agents = new Map();
    dates.forEach((d, idx) => {
      const e = jar.entries[d];
      const f = e.firefly;
      agents.set(d, {
        date: d,
        state: "waiting",
        delay: n <= 1 ? 0.05 : (idx / Math.max(1, n - 1)) * maxDelay + Math.random() * 0.25,
        t: 0,
        u: f.u,
        v: f.v,
        startU: f.u,
        startV: f.v,
        vx: 0,
        vy: 0,
        angle: -Math.PI * 0.5 + (Math.random() - 0.5) * 1.1,
        speed: 0.24 + Math.random() * 0.16,
        roamDur: roamMin + Math.random() * (roamMax - roamMin),
        settleDur: 2.2 + Math.random() * 1.8,
        wanderP1: Math.random() * Math.PI * 2,
        wanderP2: Math.random() * Math.PI * 2,
        isOutside: false,
      });
    });

    releaseSession = {
      jarId: jar.id,
      phase: "opening",
      phaseT: 0,
      corkLift: 0,
      agents,
    };
    return true;
  }

  function stepRelease(jar, dt) {
    const rs = releaseSession;
    if (!rs || rs.jarId !== jar.id) return;
    rs.phaseT += dt;

    if (rs.phase === "opening") {
      rs.corkLift = easeInOut(rs.phaseT / 0.55);
      if (rs.phaseT >= 0.55) {
        rs.corkLift = 1;
        rs.phase = rs.agents.size === 0 ? "empty_pause" : "active";
        rs.phaseT = 0;
      }
      return;
    }

    if (rs.phase === "empty_pause") {
      rs.corkLift = 1;
      if (rs.phaseT >= 1.1) {
        rs.phase = "closing";
        rs.phaseT = 0;
      }
      return;
    }

    if (rs.phase === "closing") {
      rs.corkLift = 1 - easeInOut(rs.phaseT / 0.55);
      if (rs.phaseT >= 0.55) {
        rs.corkLift = 0;
        releaseSession = null;
        saveStore(appState);
      }
      return;
    }

    // Active flight phase
    rs.corkLift = 1;
    const mx = SKIN.mouthEntry.x;
    const my = SKIN.mouthEntry.y;
    const n = rs.agents.size;
    const spread = n <= 10 ? 0.42 : 0.42 + 0.34 * clamp((n - 10) / 98, 0, 1);
    const uMin = -spread;
    const uMax = 1 + spread;
    const vMin = -0.32 - spread * 0.42;
    const vMax = 1.02 + spread * 0.14;

    let allSettled = true;
    const settledPts = [];
    for (const a of rs.agents.values()) {
      if (a.state === "done") settledPts.push([a.u, a.v]);
    }

    for (const a of rs.agents.values()) {
      if (a.state === "done") continue;
      allSettled = false;

      if (a.state === "waiting") {
        if (rs.phaseT >= a.delay) {
          a.state = "exiting";
          a.t = 0;
          a.startU = a.u;
          a.startV = a.v;
        }
      } else if (a.state === "exiting") {
        a.t += dt / 0.72;
        const p = easeInOut(a.t);
        const midU = (a.startU + mx) * 0.5 + Math.sin(a.wanderP1) * 0.08;
        const midV = (a.startV + my) * 0.5 - 0.04;
        const inv = 1 - p;
        a.u = inv * inv * a.startU + 2 * inv * p * midU + p * p * mx;
        a.v = inv * inv * a.startV + 2 * inv * p * midV + p * p * my;
        if (a.t >= 1) {
          a.state = "roaming";
          a.t = 0;
          a.isOutside = true;
          a.angle = -Math.PI * 0.5 + (Math.random() - 0.5) * 1.45;
          a.vx = Math.cos(a.angle) * a.speed;
          a.vy = Math.sin(a.angle) * a.speed;
        }
      } else if (a.state === "roaming") {
        a.t += dt;
        const turn =
          Math.sin(simTime * 1.15 + a.wanderP1) * 1.05 +
          Math.cos(simTime * 0.53 + a.wanderP2) * 0.72;
        a.angle += turn * dt;
        let ax = Math.cos(a.angle) * a.speed * 1.3;
        let ay = Math.sin(a.angle) * a.speed * 1.3;

        // Soft boundary steering (never bounces sharply)
        if (a.u < uMin + 0.14) ax += (uMin + 0.14 - a.u) * 3.8;
        if (a.u > uMax - 0.14) ax -= (a.u - (uMax - 0.14)) * 3.8;
        if (a.v < vMin + 0.14) ay += (vMin + 0.14 - a.v) * 3.8;
        if (a.v > vMax - 0.12) ay -= (a.v - (vMax - 0.12)) * 3.8;

        a.vx += (ax - a.vx) * Math.min(1, dt * 2.2);
        a.vy += (ay - a.vy) * Math.min(1, dt * 2.2);
        a.u += a.vx * dt;
        a.v += a.vy * dt;

        if (a.t >= a.roamDur) {
          a.state = "returning";
          a.t = 0;
          a.startU = a.u;
          a.startV = a.v;
        }
      } else if (a.state === "returning") {
        a.t += dt / 1.25;
        const p = easeInOut(a.t);
        const ctrlU = (a.startU + mx) * 0.5 + Math.cos(a.wanderP2) * 0.10;
        const ctrlV = Math.min(a.startV, my) - 0.10;
        const inv = 1 - p;
        a.u = inv * inv * a.startU + 2 * inv * p * ctrlU + p * p * mx;
        a.v = inv * inv * a.startV + 2 * inv * p * ctrlV + p * p * my;
        if (a.t >= 1) {
          a.state = "settling";
          a.t = 0;
          a.isOutside = false;
          // Seatless organic momentum-based downward entry into jar
          const entryAngle = (52 + Math.random() * 76) * (Math.PI / 180);
          const entrySpeed = 0.30 + Math.random() * 0.22;
          a.vx = Math.cos(entryAngle) * entrySpeed;
          a.vy = Math.sin(entryAngle) * entrySpeed;
        }
      } else if (a.state === "settling") {
        a.t += dt;
        const progress = clamp(a.t / a.settleDur, 0, 1);
        const wander =
          Math.sin(simTime * 1.4 + a.wanderP1) * 0.14 +
          Math.cos(simTime * 0.7 + a.wanderP2) * 0.10;
        a.vx += Math.cos(wander * 4) * 0.12 * dt;
        a.vy += (progress < 0.65 ? 0.055 : 0.0) * dt;

        // Soft wall & moss containment + mild neighbor separation
        if (a.v > SKIN.mossTopY - 0.05) a.vy -= (a.v - (SKIN.mossTopY - 0.05)) * 4.5 * dt;
        if (a.v < 0.42) a.vy += (0.42 - a.v) * 4.0 * dt;
        if (a.u < 0.23) a.vx += (0.23 - a.u) * 4.0 * dt;
        if (a.u > 0.77) a.vx -= (a.u - 0.77) * 4.0 * dt;
        for (const sp of settledPts) {
          const dx = a.u - sp[0];
          const dy = a.v - sp[1];
          const dist = Math.hypot(dx, dy);
          if (dist > 0.001 && dist < 0.055) {
            const push = (0.055 - dist) * 2.2 * dt;
            a.vx += (dx / dist) * push;
            a.vy += (dy / dist) * push;
          }
        }

        const damp = Math.exp(-1.15 * dt);
        a.vx *= damp;
        a.vy *= damp;
        const [nu, nv] = clampInsideInterior(a.u + a.vx * dt, a.v + a.vy * dt);
        a.u = nu;
        a.v = nv;

        if (a.t >= a.settleDur) {
          a.state = "done";
          const entry = jar.entries[a.date];
          if (entry && entry.firefly) {
            entry.firefly.u = Number(a.u.toFixed(5));
            entry.firefly.v = Number(a.v.toFixed(5));
            entry.firefly.targetU = entry.firefly.u;
            entry.firefly.targetV = entry.firefly.v;
          }
          settledPts.push([a.u, a.v]);
        }
      }
    }

    if (allSettled) {
      rs.phase = "closing";
      rs.phaseT = 0;
    }
  }

  function computeSamples(jar, dt) {
    const cfg = (appState.settings && appState.settings.firefly) || defaultFireflyConfig();
    const today = todayStr();
    const samples = [];

    if (releaseSession && releaseSession.jarId === jar.id) {
      stepRelease(jar, dt);
    }

    const rs = releaseSession && releaseSession.jarId === jar.id ? releaseSession : null;
    for (const [dateKey, entry] of activeEntriesList(jar)) {
      const f = entry.firefly;
      const isToday = dateKey === today;
      let u = f.u;
      let v = f.v;
      let isOutside = false;

      if (rs && rs.agents.has(dateKey)) {
        const a = rs.agents.get(dateKey);
        if (a.state !== "done") {
          u = a.u;
          v = a.v;
          isOutside = a.isOutside;
        }
      }

      if (!isOutside && (!rs || !rs.agents.has(dateKey) || rs.agents.get(dateKey).state === "done")) {
        // Gentle living drift inside jar
        const speed = f.driftSpeed || 0.6;
        const du =
          Math.sin(simTime * speed + (f.driftPhaseX || 0)) * 0.018 +
          Math.cos(simTime * speed * 0.52 + (f.driftPhaseY || 1.2)) * 0.008;
        const dv =
          Math.cos(simTime * speed * 0.85 + (f.driftPhaseY || 1.2)) * 0.015 +
          Math.sin(simTime * speed * 0.44 + (f.driftPhaseX || 0)) * 0.006;
        [u, v] = clampInsideInterior(u + du, v + dv);
      }

      // Independent slow blink below upper bound for past; steady upper bound for today
      let brightness;
      if (isToday) {
        brightness = cfg.todayBrightness;
      } else {
        const period = f.blinkPeriodSec || 7.2;
        const wave = 0.5 + 0.5 * Math.sin((simTime / period) * Math.PI * 2 + (f.blinkPhaseRad || 0));
        const depthFactor = 0.84 + 0.16 * clamp(((f.sizeScale || 1) - 0.72) / 0.63, 0, 1);
        brightness =
          cfg.pastMinBrightness + (cfg.pastMaxBrightness - cfg.pastMinBrightness) * wave * depthFactor;
      }

      samples.push({
        date: dateKey,
        u,
        v,
        brightness,
        sizeScale: f.sizeScale || 1.0,
        glowRadiusPt: cfg.glowRadiusPt || 14.0,
        glowIntensity: cfg.glowIntensity || 0.72,
        isToday,
        isOutside,
      });
    }
    return samples;
  }

  // ============================================================================
  // Canvas Renderer (Exact v0.3 drawOrder, Retina DPR)
  // ============================================================================
  const canvas = document.getElementById("jar-canvas");
  const ctx = canvas.getContext("2d");

  function resizeCanvas() {
    const dpr = Math.min(window.devicePixelRatio || 1, 3);
    const rect = canvas.getBoundingClientRect();
    canvas.width = Math.max(1, Math.round(rect.width * dpr));
    canvas.height = Math.max(1, Math.round(rect.height * dpr));
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    // Center jar with generous breathing room around it for cork lift & firefly release
    const maxJarH = Math.min(rect.height * 0.66, 460);
    const maxJarW = Math.min(rect.width * 0.68, 280);
    const aspect = SKIN.canvasH / SKIN.canvasW;
    let jw = maxJarW;
    let jh = jw * aspect;
    if (jh > maxJarH) {
      jh = maxJarH;
      jw = jh / aspect;
    }
    jarRectPx = {
      x: (rect.width - jw) * 0.5,
      y: (rect.height - jh) * 0.5 + 10,
      w: jw,
      h: jh,
    };
  }

  function drawFireflies(samples) {
    const { x, y, w, h } = jarRectPx;
    const haloImg = sprites.fireflyHalo;
    const coreImg = sprites.fireflyCore;
    const hasSprites =
      haloImg && haloImg.complete && haloImg.naturalWidth > 0 &&
      coreImg && coreImg.complete && coreImg.naturalWidth > 0;

    for (const s of samples) {
      const cx = x + s.u * w;
      const cy = y + s.v * h;
      const radiusFactor = clamp(s.glowRadiusPt / 14.0, 0.5, 2.2);
      const haloSize = Math.max(16, (76 / 600) * w * s.sizeScale * radiusFactor);
      const coreSize = Math.max(6, (22 / 600) * w * s.sizeScale);

      ctx.save();
      if (hasSprites) {
        ctx.globalCompositeOperation = "screen";
        ctx.globalAlpha = clamp(s.brightness * s.glowIntensity * 0.92, 0.08, 1.0);
        ctx.drawImage(haloImg, cx - haloSize * 0.5, cy - haloSize * 0.5, haloSize, haloSize);

        ctx.globalCompositeOperation = "source-over";
        ctx.globalAlpha = clamp(s.brightness * 0.98, 0.25, 1.0);
        ctx.drawImage(coreImg, cx - coreSize * 0.5, cy - coreSize * 0.5, coreSize, coreSize);
      }

      // Crisp warm ivory pinpoint heart
      const pinR = Math.max(1.5, coreSize * 0.24);
      const grad = ctx.createRadialGradient(cx, cy, 0, cx, cy, pinR * 1.9);
      grad.addColorStop(0, `rgba(255, 254, 240, ${clamp(s.brightness * 0.92, 0.2, 0.96)})`);
      grad.addColorStop(0.55, `rgba(255, 245, 175, ${clamp(s.brightness * 0.45, 0.08, 0.55)})`);
      grad.addColorStop(1, "rgba(255, 240, 140, 0)");
      ctx.fillStyle = grad;
      ctx.beginPath();
      ctx.arc(cx, cy, pinR * 1.9, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    }
  }

  function drawCondensationOrb() {
    if (!condenseAnim) return;
    const { x, y, w, h } = jarRectPx;
    const t = clamp(condenseAnim.elapsed / condenseAnim.duration, 0, 1);
    const eased = easeInOut(t);
    const cx = x + SKIN.mouthEntry.x * w;
    const cy = y + (SKIN.mouthEntry.y - 0.14 * (1 - eased)) * h;
    const r = (26 * (1 - eased) + 8);

    ctx.save();
    const g = ctx.createRadialGradient(cx, cy, 0, cx, cy, r);
    g.addColorStop(0, `rgba(255, 250, 210, ${0.95})`);
    g.addColorStop(0.45, `rgba(255, 224, 118, ${0.65 * (0.5 + 0.5 * eased)})`);
    g.addColorStop(1, "rgba(255, 210, 90, 0)");
    ctx.fillStyle = g;
    ctx.beginPath();
    ctx.arc(cx, cy, r, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  }

  function renderFrame(ts) {
    const dt = clamp((ts - lastFrameTs) / 1000, 0.001, 0.08);
    lastFrameTs = ts;
    simTime += dt;

    const rect = canvas.getBoundingClientRect();
    ctx.clearRect(0, 0, rect.width, rect.height);

    const jar = getActiveJar();
    if (!jar) {
      requestAnimationFrame(renderFrame);
      return;
    }

    // Memo cork lift easing
    const targetMemoLift = memoCorkOpen ? 1 : 0;
    if (Math.abs(targetMemoLift - memoCorkLift) > 0.002) {
      memoCorkLift += Math.sign(targetMemoLift - memoCorkLift) * Math.min(Math.abs(targetMemoLift - memoCorkLift), dt / 0.30);
    }
    if (condenseAnim) {
      condenseAnim.elapsed += dt;
      if (condenseAnim.elapsed >= condenseAnim.duration) {
        condenseAnim = null;
        memoCorkOpen = false;
      }
    }

    liveSamples = computeSamples(jar, dt);
    const inside = liveSamples.filter((s) => !s.isOutside);
    const outside = liveSamples.filter((s) => s.isOutside);

    const { x, y, w, h } = jarRectPx;

    // 1. Contact shadow
    ctx.save();
    const shGrad = ctx.createRadialGradient(x + w * 0.5, y + h * 0.945, 2, x + w * 0.5, y + h * 0.945, w * 0.36);
    shGrad.addColorStop(0, "rgba(0, 0, 0, 0.30)");
    shGrad.addColorStop(1, "rgba(0, 0, 0, 0)");
    ctx.fillStyle = shGrad;
    ctx.beginPath();
    ctx.ellipse(x + w * 0.5, y + h * 0.945, w * 0.36, h * 0.025, 0, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();

    // 2. Optional smoked glass tint
    if (jar.glassTone === "smoked") {
      ctx.save();
      ctx.beginPath();
      SKIN.jarBodyPoly.forEach(([px, py], i) => {
        if (i === 0) ctx.moveTo(x + px * w, y + py * h);
        else ctx.lineTo(x + px * w, y + py * h);
      });
      ctx.closePath();
      ctx.fillStyle = "rgba(18, 22, 30, 0.24)";
      ctx.fill();
      ctx.restore();
    }

    // 3. Moss
    if (sprites.moss.complete && sprites.moss.naturalWidth > 0) {
      ctx.drawImage(sprites.moss, x, y, w, h);
    }

    // 4. Inside fireflies
    drawFireflies(inside);

    // 5. Cork (drawn behind jar_front lip per v0.3 drawOrder)
    if (sprites.cork.complete && sprites.cork.naturalWidth > 0) {
      const lift =
        releaseSession && releaseSession.jarId === jar.id
          ? releaseSession.corkLift
          : easeOut(memoCorkLift);
      ctx.save();
      const pivotX = x + w * 0.5;
      const pivotY = y + h * 0.18;
      ctx.translate(
        pivotX + SKIN.corkLiftOffset.dx * w * lift,
        pivotY + SKIN.corkLiftOffset.dy * h * lift
      );
      ctx.rotate((SKIN.corkLiftOffset.rotateDeg * lift * Math.PI) / 180);
      ctx.drawImage(sprites.cork, -w * 0.5, -h * 0.18, w, h);
      ctx.restore();
    }

    // 6. Jar Front Glass + Twine
    if (sprites.jarFront.complete && sprites.jarFront.naturalWidth > 0) {
      ctx.drawImage(sprites.jarFront, x, y, w, h);
    }

    // 7. Condensation orb
    drawCondensationOrb();

    // 8. Outside released fireflies (in front of glass)
    drawFireflies(outside);

    requestAnimationFrame(renderFrame);
  }

  // ============================================================================
  // Touch / Pointer Hit-Testing on Canvas
  // ============================================================================
  const statusPillEl = document.getElementById("status-pill");
  let statusPillTimer = null;

  function showStatusPill(jar) {
    statusPillEl.textContent = statusLabel(jar);
    statusPillEl.classList.remove("hidden");
    clearTimeout(statusPillTimer);
    statusPillTimer = setTimeout(() => statusPillEl.classList.add("hidden"), 2600);
  }

  function toggleStatusPill(jar) {
    if (!statusPillEl.classList.contains("hidden")) {
      statusPillEl.classList.add("hidden");
      clearTimeout(statusPillTimer);
    } else {
      showStatusPill(jar);
    }
  }

  canvas.addEventListener("pointerup", (ev) => {
    const jar = getActiveJar();
    if (!jar) return;
    const rect = canvas.getBoundingClientRect();
    const px = ev.clientX - rect.left;
    const py = ev.clientY - rect.top;
    const u = (px - jarRectPx.x) / jarRectPx.w;
    const v = (py - jarRectPx.y) / jarRectPx.h;

    // 1. Cork tap -> Firefly Release & Return
    const cr = SKIN.corkHitRect;
    if (u >= cr.x && u <= cr.x + cr.w && v >= cr.y && v <= cr.y + cr.h) {
      statusPillEl.classList.add("hidden");
      startRelease(jar);
      return;
    }

    // 2. Nearest Firefly tap -> Detail / Edit sheet (generous touch radius)
    if (!releaseSession) {
      let bestDate = null;
      let bestDist = 0.085;
      for (const s of liveSamples) {
        const d = Math.hypot(u - s.u, v - s.v);
        if (d < bestDist) {
          bestDist = d;
          bestDate = s.date;
        }
      }
      if (bestDate) {
        openDetailSheet(jar, bestDate);
        return;
      }
    }

    // 3. Jar Body tap -> Toggle Status Pill
    if (pointInPolygon(u, v, SKIN.jarBodyPoly)) {
      toggleStatusPill(jar);
      return;
    }

    // Outside tap hides status pill
    statusPillEl.classList.add("hidden");
  });

  // ============================================================================
  // Toast & Sheet Helpers
  // ============================================================================
  const backdropEl = document.getElementById("sheet-backdrop");
  const toastEl = document.getElementById("toast");
  let toastTimer = null;
  let openSheetEl = null;

  function showToast(msg) {
    toastEl.textContent = msg;
    toastEl.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toastEl.classList.add("hidden"), 2400);
  }

  function openSheet(el) {
    closeAllSheets();
    openSheetEl = el;
    backdropEl.classList.remove("hidden");
    el.classList.remove("hidden");
  }

  function closeAllSheets() {
    if (openSheetEl) openSheetEl.classList.add("hidden");
    openSheetEl = null;
    backdropEl.classList.add("hidden");
    if (!condenseAnim) memoCorkOpen = false;
  }

  backdropEl.addEventListener("click", closeAllSheets);

  // ============================================================================
  // 1. Memo Compose Sheet + Inline Mini Calendar
  // ============================================================================
  const sheetMemo = document.getElementById("sheet-memo");
  const memoDateChip = document.getElementById("memo-date-chip");
  const memoModeBadge = document.getElementById("memo-mode-badge");
  const memoPastNotice = document.getElementById("memo-past-notice");
  const miniCal = document.getElementById("mini-calendar");
  const calTitle = document.getElementById("cal-title");
  const calGrid = document.getElementById("cal-grid");
  const memoTextarea = document.getElementById("memo-textarea");
  const memoError = document.getElementById("memo-error");

  let memoTargetDate = todayStr();
  let memoLockedToday = todayStr();
  let calYear = new Date().getFullYear();
  let calMonth = new Date().getMonth();

  function renderMiniCalendar(jar) {
    const [minD, maxD] = allowedDateBounds(jar, memoLockedToday);
    calTitle.textContent = `${calYear}년 ${calMonth + 1}월`;
    calGrid.innerHTML = "";

    const firstDay = new Date(calYear, calMonth, 1).getDay();
    const daysInMonth = new Date(calYear, calMonth + 1, 0).getDate();

    for (let i = 0; i < firstDay; i++) {
      const spacer = document.createElement("span");
      calGrid.appendChild(spacer);
    }

    for (let d = 1; d <= daysInMonth; d++) {
      const iso = `${calYear}-${String(calMonth + 1).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "cal-day";
      btn.textContent = String(d);
      const allowed = iso >= minD && iso <= maxD;
      btn.disabled = !allowed;
      if (iso === memoTargetDate) btn.classList.add("selected");
      if (getActiveEntry(jar, iso)) btn.classList.add("has-entry");
      btn.addEventListener("click", () => {
        loadMemoDate(jar, iso);
        miniCal.classList.add("hidden");
        memoTextarea.focus();
      });
      calGrid.appendChild(btn);
    }
  }

  function loadMemoDate(jar, iso) {
    memoTargetDate = iso;
    const dObj = parseDate(iso);
    calYear = dObj.getFullYear();
    calMonth = dObj.getMonth();
    memoDateChip.textContent = `${formatKoreanDate(iso, memoLockedToday)} ▾`;
    const existing = getActiveEntry(jar, iso);
    if (existing) {
      memoTextarea.value = existing.text || "";
      memoModeBadge.textContent = "수정 모드";
    } else {
      memoTextarea.value = "";
      memoModeBadge.textContent = "새 반딧불이";
    }
    memoError.classList.add("hidden");
    renderMiniCalendar(jar);
  }

  function openMemoSheet() {
    const jar = getActiveJar();
    if (!jar) {
      showToast("먼저 유리병을 만들어 주세요.");
      openJarsSheet();
      return;
    }
    if (releaseSession) releaseSession = null;
    memoCorkOpen = true;
    memoLockedToday = todayStr();
    const [minD, maxD] = allowedDateBounds(jar, memoLockedToday);
    const pastEnd = isPastEndDate(jar, memoLockedToday);
    memoPastNotice.classList.toggle("hidden", !pastEnd);
    miniCal.classList.add("hidden");

    let initialDate = memoLockedToday <= maxD && memoLockedToday >= minD ? memoLockedToday : maxD;
    if (pastEnd) {
      // Pick latest unrecorded date within [minD, maxD]
      let cur = parseDate(maxD);
      const low = parseDate(minD);
      while (cur >= low) {
        const iso = formatDate(cur);
        if (!getActiveEntry(jar, iso)) {
          initialDate = iso;
          break;
        }
        cur.setDate(cur.getDate() - 1);
      }
    }

    loadMemoDate(jar, initialDate);
    openSheet(sheetMemo);
    setTimeout(() => memoTextarea.focus(), 120);
  }

  memoDateChip.addEventListener("click", () => {
    const jar = getActiveJar();
    if (!jar) return;
    renderMiniCalendar(jar);
    miniCal.classList.toggle("hidden");
  });

  document.getElementById("cal-prev").addEventListener("click", () => {
    const jar = getActiveJar();
    if (!jar) return;
    calMonth -= 1;
    if (calMonth < 0) {
      calMonth = 11;
      calYear -= 1;
    }
    renderMiniCalendar(jar);
  });

  document.getElementById("cal-next").addEventListener("click", () => {
    const jar = getActiveJar();
    if (!jar) return;
    calMonth += 1;
    if (calMonth > 11) {
      calMonth = 0;
      calYear += 1;
    }
    renderMiniCalendar(jar);
  });

  document.getElementById("memo-cancel").addEventListener("click", closeAllSheets);

  document.getElementById("memo-save").addEventListener("click", () => {
    const jar = getActiveJar();
    if (!jar) return;
    const text = memoTextarea.value.trim();
    if (!text) {
      memoError.textContent = "내용을 한 줄 이상 입력해 주세요.";
      memoError.classList.remove("hidden");
      return;
    }

    const now = utcNowIso();
    const existingEntry = getActiveEntry(jar, memoTargetDate);
    const isNew = !existingEntry;
    if (isNew) {
      const existingPts = activeEntriesList(jar).map(([, e]) => [e.firefly.u, e.firefly.v]);
      const [u, v] = pickBestCandidateSpot(existingPts);
      jar.entries[memoTargetDate] = {
        date: memoTargetDate,
        text,
        createdAt: now,
        updatedAt: now,
        firefly: makeFireflyState(u, v, memoTargetDate === memoLockedToday),
      };
      // Gently reposition existing active fireflies to fresh organic spots
      const freshPts = [[u, v]];
      for (const [d, entry] of activeEntriesList(jar)) {
        if (d === memoTargetDate) continue;
        const [nu, nv] = pickBestCandidateSpot(freshPts);
        entry.firefly.u = Number(nu.toFixed(5));
        entry.firefly.v = Number(nv.toFixed(5));
        entry.firefly.targetU = entry.firefly.u;
        entry.firefly.targetV = entry.firefly.v;
        freshPts.push([nu, nv]);
      }
      condenseAnim = { elapsed: 0, duration: 0.42 };
    } else {
      existingEntry.text = text;
      existingEntry.updatedAt = now;
      delete existingEntry.deletedAt;
    }

    saveStore(appState);
    closeAllSheets();
    showToast(isNew ? "✨ 반딧불이가 유리병에 담겼어요" : "기록을 수정했어요");
    maybeAutoSync();
  });

  // ============================================================================
  // 2. Firefly Detail / Edit / Delete Sheet
  // ============================================================================
  const sheetDetail = document.getElementById("sheet-detail");
  const detailDateLabel = document.getElementById("detail-date-label");
  const detailTextarea = document.getElementById("detail-textarea");
  const detailError = document.getElementById("detail-error");
  const detailPrev = document.getElementById("detail-prev");
  const detailNext = document.getElementById("detail-next");
  let detailDate = null;

  function loadDetailDate(jar, iso) {
    detailDate = iso;
    const dates = sortedEntryDates(jar);
    const idx = dates.indexOf(iso);
    detailPrev.disabled = idx <= 0;
    detailNext.disabled = idx < 0 || idx >= dates.length - 1;
    detailDateLabel.textContent = formatKoreanDate(iso, todayStr());
    const active = getActiveEntry(jar, iso);
    detailTextarea.value = active ? active.text : "";
    detailError.classList.add("hidden");
  }

  function openDetailSheet(jar, iso) {
    loadDetailDate(jar, iso);
    openSheet(sheetDetail);
  }

  detailPrev.addEventListener("click", () => {
    const jar = getActiveJar();
    if (!jar || !detailDate) return;
    const dates = sortedEntryDates(jar);
    const idx = dates.indexOf(detailDate);
    if (idx > 0) loadDetailDate(jar, dates[idx - 1]);
  });

  detailNext.addEventListener("click", () => {
    const jar = getActiveJar();
    if (!jar || !detailDate) return;
    const dates = sortedEntryDates(jar);
    const idx = dates.indexOf(detailDate);
    if (idx >= 0 && idx < dates.length - 1) loadDetailDate(jar, dates[idx + 1]);
  });

  document.getElementById("detail-close").addEventListener("click", closeAllSheets);

  document.getElementById("detail-save").addEventListener("click", () => {
    const jar = getActiveJar();
    const entry = jar && detailDate ? getActiveEntry(jar, detailDate) : null;
    if (!jar || !entry) return;
    const text = detailTextarea.value.trim();
    if (!text) {
      detailError.textContent = "내용을 한 줄 이상 입력해 주세요.";
      detailError.classList.remove("hidden");
      return;
    }
    entry.text = text;
    entry.updatedAt = utcNowIso();
    delete entry.deletedAt;
    saveStore(appState);
    closeAllSheets();
    showToast("기록을 저장했어요");
    maybeAutoSync();
  });

  document.getElementById("detail-delete").addEventListener("click", () => {
    const jar = getActiveJar();
    const entry = jar && detailDate ? getActiveEntry(jar, detailDate) : null;
    if (!jar || !entry) return;
    if (!window.confirm(`${detailDate} 기록과 반딧불이를 삭제할까요?`)) return;
    const now = utcNowIso();
    entry.text = "";
    entry.deletedAt = now;
    entry.updatedAt = now;
    saveStore(appState);
    closeAllSheets();
    showToast("기록을 삭제했어요");
    maybeAutoSync();
  });

  // ============================================================================
  // 3. Jars Management Sheet
  // ============================================================================
  const sheetJars = document.getElementById("sheet-jars");
  const activeListEl = document.getElementById("jars-active-list");
  const archivedListEl = document.getElementById("jars-archived-list");
  const archivedSummaryEl = document.getElementById("archived-summary");
  const jarForm = document.getElementById("jar-form");
  const jarFormTitle = document.getElementById("jar-form-title");
  const jfName = document.getElementById("jf-name");
  const jfStart = document.getElementById("jf-start");
  const jfEnd = document.getElementById("jf-end");
  const jfTone = document.getElementById("jf-tone");
  const jfError = document.getElementById("jf-error");
  let editingJarId = null;

  function renderJarsSheet() {
    const activeJars = appState.jars.filter((j) => !isDeletedJar(j) && j.status === "active");
    const archivedJars = appState.jars.filter((j) => !isDeletedJar(j) && j.status === "archived");

    activeListEl.innerHTML = "";
    if (activeJars.length === 0) {
      activeListEl.innerHTML = '<p class="field-hint">활성 유리병이 없습니다. "+ 새 병"을 눌러 만들어 보세요.</p>';
    } else {
      for (const jar of activeJars) {
        const card = document.createElement("div");
        card.className = "jar-card" + (jar.id === activeJarId ? " active-jar" : "");

        const meta = document.createElement("div");
        meta.className = "jar-meta";
        const periodTxt = jar.endDate ? `${jar.startDate} ~ ${jar.endDate}` : `${jar.startDate} ~ 계속`;
        meta.innerHTML = `
          <div class="jar-name">${escapeHtml(statusLabel(jar))}</div>
          <div class="jar-sub">${periodTxt} · ${jar.glassTone === "smoked" ? "스모크 유리" : "투명 유리"}</div>
        `;
        meta.addEventListener("click", () => {
          activeJarId = jar.id;
          prefs.activeJarId = jar.id;
          savePrefs(prefs);
          releaseSession = null;
          renderJarsSheet();
          closeAllSheets();
          showStatusPill(jar);
        });

        const acts = document.createElement("div");
        acts.className = "jar-card-actions";
        const editBtn = document.createElement("button");
        editBtn.type = "button";
        editBtn.className = "icon-chip";
        editBtn.textContent = "수정";
        editBtn.addEventListener("click", () => openJarForm(jar));

        const archBtn = document.createElement("button");
        archBtn.type = "button";
        archBtn.className = "icon-chip";
        archBtn.textContent = "보관";
        archBtn.addEventListener("click", () => {
          const now = utcNowIso();
          jar.status = "archived";
          jar.isVisible = false;
          jar.archivedAt = now;
          jar.updatedAt = now;
          saveStore(appState);
          renderJarsSheet();
          maybeAutoSync();
        });

        acts.append(editBtn, archBtn);
        card.append(meta, acts);
        activeListEl.appendChild(card);
      }
    }

    archivedSummaryEl.textContent = `보관한 병 (${archivedJars.length})`;
    archivedListEl.innerHTML = "";
    for (const jar of archivedJars) {
      const card = document.createElement("div");
      card.className = "jar-card";
      card.innerHTML = `
        <div class="jar-meta">
          <div class="jar-name">${escapeHtml(statusLabel(jar))}</div>
          <div class="jar-sub">${jar.startDate}${jar.endDate ? ` ~ ${jar.endDate}` : " ~ 계속"}</div>
        </div>
      `;
      const acts = document.createElement("div");
      acts.className = "jar-card-actions";

      const restoreBtn = document.createElement("button");
      restoreBtn.type = "button";
      restoreBtn.className = "icon-chip";
      restoreBtn.textContent = "복원";
      restoreBtn.addEventListener("click", () => {
        jar.status = "active";
        jar.isVisible = true;
        jar.archivedAt = null;
        jar.updatedAt = utcNowIso();
        activeJarId = jar.id;
        prefs.activeJarId = jar.id;
        savePrefs(prefs);
        saveStore(appState);
        renderJarsSheet();
        maybeAutoSync();
      });

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "icon-chip";
      delBtn.textContent = "삭제";
      delBtn.addEventListener("click", () => {
        const count = activeEntriesList(jar).length;
        if (!window.confirm(`'${jar.name}' 병과 기록 ${count}개를 영구 삭제할까요?`)) return;
        const now = utcNowIso();
        jar.deletedAt = now;
        jar.updatedAt = now;
        jar.isVisible = false;
        saveStore(appState);
        renderJarsSheet();
        maybeAutoSync();
      });

      acts.append(restoreBtn, delBtn);
      card.appendChild(acts);
      archivedListEl.appendChild(card);
    }
  }

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  function openJarForm(jar) {
    editingJarId = jar ? jar.id : null;
    jarFormTitle.textContent = jar ? "유리병 정보 수정" : "새 유리병 만들기";
    jfName.value = jar ? jar.name : "";
    jfStart.value = jar ? jar.startDate : todayStr();
    jfEnd.value = jar && jar.endDate ? jar.endDate : "";
    jfTone.value = jar ? jar.glassTone : "clear";
    jfError.classList.add("hidden");
    jarForm.classList.remove("hidden");
    jfName.focus();
  }

  function openJarsSheet() {
    jarForm.classList.add("hidden");
    renderJarsSheet();
    openSheet(sheetJars);
  }

  document.getElementById("btn-new-jar").addEventListener("click", () => openJarForm(null));
  document.getElementById("jf-cancel").addEventListener("click", () => jarForm.classList.add("hidden"));

  jarForm.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const name = jfName.value.trim();
    const startDate = jfStart.value;
    const endDate = jfEnd.value || null;
    const glassTone = jfTone.value === "smoked" ? "smoked" : "clear";

    if (!name || !startDate) {
      jfError.textContent = "병 이름과 시작일을 입력해 주세요.";
      jfError.classList.remove("hidden");
      return;
    }
    if (endDate && endDate < startDate) {
      jfError.textContent = "종료일은 시작일보다 빠를 수 없습니다.";
      jfError.classList.remove("hidden");
      return;
    }

    if (editingJarId) {
      const jar = appState.jars.find((j) => !isDeletedJar(j) && j.id === editingJarId);
      if (jar) {
        jar.name = name;
        jar.startDate = startDate;
        jar.endDate = endDate;
        jar.glassTone = glassTone;
        jar.updatedAt = utcNowIso();
      }
    } else {
      const now = utcNowIso();
      const created = {
        id: newJarId(),
        name,
        startDate,
        endDate,
        status: "active",
        isVisible: true,
        glassTone,
        skinId: "default",
        layout: { x: 140.0, y: 140.0, scale: 1.0, displayId: "main" },
        entries: {},
        createdAt: now,
        archivedAt: null,
        updatedAt: now,
      };
      appState.jars.push(created);
      activeJarId = created.id;
      prefs.activeJarId = created.id;
      savePrefs(prefs);
    }

    saveStore(appState);
    jarForm.classList.add("hidden");
    renderJarsSheet();
    maybeAutoSync();
  });

  // Background mood switcher
  function applyBgMood(mood) {
    document.body.classList.remove("bg-charcoal", "bg-night", "bg-light");
    document.body.classList.add(`bg-${mood}`);
    document.querySelectorAll("#bg-switcher .seg-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.bg === mood);
    });
    prefs.bgMood = mood;
    savePrefs(prefs);
  }

  document.getElementById("bg-switcher").addEventListener("click", (ev) => {
    const btn = ev.target.closest(".seg-btn");
    if (btn && btn.dataset.bg) applyBgMood(btn.dataset.bg);
  });

  // ============================================================================
  // 4. Private GitHub Gist Sync Sheet
  // ============================================================================
  const sheetSync = document.getElementById("sheet-sync");
  const syncGistInput = document.getElementById("sync-gist-id");
  const syncTokenInput = document.getElementById("sync-token");
  const syncAutoInput = document.getElementById("sync-auto");
  const syncStatusEl = document.getElementById("sync-status");
  const syncNowBtn = document.getElementById("sync-now");
  let syncInFlight = false;

  function renderSyncStatus(customMsg) {
    if (customMsg) {
      syncStatusEl.textContent = customMsg;
      return;
    }
    if (!syncCfg.token) {
      syncStatusEl.textContent = "연결되지 않음 (로컬 오프라인 모드)";
      return;
    }
    const when = syncCfg.lastSyncedAt
      ? new Date(syncCfg.lastSyncedAt).toLocaleString("ko-KR")
      : "아직 동기화 전";
    syncStatusEl.textContent = `연결됨 · Gist ${syncCfg.gistId || "(자동 생성 예정)"} · 마지막 동기화: ${when}`;
  }

  function openSyncSheet() {
    syncGistInput.value = syncCfg.gistId;
    syncTokenInput.value = syncCfg.token;
    syncAutoInput.checked = syncCfg.enabled;
    renderSyncStatus();
    openSheet(sheetSync);
  }

  async function runSync(silent = false) {
    if (syncInFlight) return;
    if (!syncCfg.token) return;
    syncInFlight = true;
    syncNowBtn.disabled = true;
    if (!silent) renderSyncStatus("동기화 중...");
    try {
      const { mergedState, gistId, created } = await syncWithGist(syncCfg, appState);
      appState = mergedState;
      saveStore(appState);
      syncCfg.gistId = gistId;
      syncCfg.lastSyncedAt = utcNowIso();
      saveSyncConfig(syncCfg);
      syncGistInput.value = gistId;
      const msg = created
        ? `새 비공개 Gist(${gistId})를 생성하고 동기화했습니다.`
        : "방금 맥북·아이폰 기록을 동기화했습니다.";
      renderSyncStatus(msg);
      if (!silent) showToast("🔄 동기화 완료");
    } catch (err) {
      const msg = err && err.message ? err.message : "네트워크 오류로 동기화에 실패했습니다.";
      renderSyncStatus(`⚠️ ${msg}`);
      if (!silent) showToast("동기화 실패");
    } finally {
      syncInFlight = false;
      syncNowBtn.disabled = false;
    }
  }

  function maybeAutoSync() {
    if (syncCfg.enabled && syncCfg.token) {
      runSync(true);
    }
  }

  syncNowBtn.addEventListener("click", () => {
    syncCfg.gistId = syncGistInput.value.trim();
    syncCfg.token = syncTokenInput.value.trim();
    syncCfg.enabled = syncAutoInput.checked || Boolean(syncCfg.token);
    syncAutoInput.checked = syncCfg.enabled;
    saveSyncConfig(syncCfg);
    runSync(false);
  });

  syncAutoInput.addEventListener("change", () => {
    syncCfg.enabled = syncAutoInput.checked;
    saveSyncConfig(syncCfg);
  });

  document.getElementById("sync-disconnect").addEventListener("click", () => {
    syncCfg = { enabled: false, gistId: "", token: "", lastSyncedAt: null };
    saveSyncConfig(syncCfg);
    syncGistInput.value = "";
    syncTokenInput.value = "";
    syncAutoInput.checked = false;
    renderSyncStatus();
    showToast("동기화 연결을 해제했어요");
  });

  // ============================================================================
  // Bottom Bar & Bootstrap
  // ============================================================================
  document.getElementById("btn-write").addEventListener("click", openMemoSheet);
  document.getElementById("btn-jars").addEventListener("click", openJarsSheet);
  document.getElementById("btn-sync").addEventListener("click", openSyncSheet);

  window.addEventListener("resize", resizeCanvas);
  applyBgMood(prefs.bgMood || "charcoal");
  resizeCanvas();
  requestAnimationFrame(renderFrame);

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("./sw.js").catch(() => {});
  }

  // Quiet auto-sync on app open if configured
  maybeAutoSync();
})();
