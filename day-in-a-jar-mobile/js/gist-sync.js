// ============================================================================
// Deterministic State Merge & Private GitHub Gist Sync Client
// ============================================================================
import {
  GIST_FILENAME,
  SCHEMA_VERSION,
  defaultFireflyConfig,
  isDeletedEntry,
  migrateState,
  normalizeIsoUtc,
  utcNowIso,
} from "./state.js";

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
export function mergeAppStates(local, remote) {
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
      ...(normRemote.settings || {}),
      ...(normLocal.settings || {}),
      firefly: mergeFireflyConfigs(
        normLocal.settings && normLocal.settings.firefly,
        normRemote.settings && normRemote.settings.firefly
      ),
    },
    jars: mergedJars,
  };
}

function fireflyValuesKey(cfg) {
  const def = defaultFireflyConfig();
  const c = { ...def, ...(cfg || {}) };
  return [
    Number(c.todayBrightness).toFixed(4),
    Number(c.pastMaxBrightness).toFixed(4),
    Number(c.pastMinBrightness).toFixed(4),
    Number(c.glowRadiusPt).toFixed(2),
    Number(c.glowIntensity).toFixed(4),
    Number(c.minBlinkPeriodSec).toFixed(2),
    Number(c.maxBlinkPeriodSec).toFixed(2),
  ].join("|");
}

export function mergeFireflyConfigs(localCfg, remoteCfg) {
  if (!localCfg && !remoteCfg) return defaultFireflyConfig();
  if (!localCfg) return structuredClone(remoteCfg);
  if (!remoteCfg) return structuredClone(localCfg);

  const lTs = normalizeIsoUtc(localCfg.updatedAt);
  const rTs = normalizeIsoUtc(remoteCfg.updatedAt);
  if (rTs > lTs) return structuredClone(remoteCfg);
  if (lTs > rTs) return structuredClone(localCfg);

  const defKey = fireflyValuesKey(defaultFireflyConfig());
  if (fireflyValuesKey(localCfg) === defKey && fireflyValuesKey(remoteCfg) !== defKey) {
    return structuredClone(remoteCfg);
  }
  return structuredClone(localCfg);
}

export function canonicalJson(value) {
  const normalize = (v) => {
    if (Array.isArray(v)) return v.map(normalize);
    if (v && typeof v === "object") {
      const sorted = {};
      for (const k of Object.keys(v).sort()) {
        sorted[k] = normalize(v[k]);
      }
      return sorted;
    }
    return v;
  };
  return JSON.stringify(normalize(value));
}

function mapHttpError(status) {
  if (status === 401) return "GitHub 토큰(출입증)이 올바르지 않거나 만료되었습니다.";
  if (status === 403) return "GitHub 토큰에 gist 권한이 없거나 요청 한도를 초과했습니다.";
  if (status === 404) return "Gist ID를 찾을 수 없습니다. 비워 두고 새로 생성하거나 ID를 확인해 주세요.";
  return `동기화 오류가 발생했습니다 (HTTP ${status}).`;
}

export async function createPrivateGist(token, state) {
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

export async function syncWithGist(cfg, localState) {
  if (!cfg.token) throw new Error("GitHub 토큰(출입증)을 입력해 주세요.");
  let gistId = cfg.gistId;
  if (!gistId) {
    gistId = await createPrivateGist(cfg.token, localState);
    return { mergedState: localState, gistId, created: true };
  }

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
  let remoteValidObj = null;
  if (fileObj && typeof fileObj.content === "string" && fileObj.content.trim()) {
    try {
      const remoteState = JSON.parse(fileObj.content);
      if (remoteState && typeof remoteState === "object" && Array.isArray(remoteState.jars)) {
        remoteValidObj = remoteState;
        mergedState = mergeAppStates(localState, remoteState);
      }
    } catch {
      // If remote file is empty/corrupt, push local state cleanly
    }
  }

  if (remoteValidObj && canonicalJson(mergedState) === canonicalJson(remoteValidObj)) {
    return { mergedState, gistId, created: false, pushed: false };
  }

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
  return { mergedState, gistId, created: false, pushed: true };
}
