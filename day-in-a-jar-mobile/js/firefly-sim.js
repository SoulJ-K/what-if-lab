// ============================================================================
// Firefly Simulation (Living Drift + Organic Release & Seatless Return)
// ============================================================================
import {
  SKIN,
  activeEntriesList,
  clamp,
  clampInsideInterior,
  defaultFireflyConfig,
  easeInOut,
  sortedEntryDates,
  todayStr,
} from "./state.js";

export function createFireflySim(onPersist) {
  const sim = {
    simTime: 0,
    releaseSession: null, // { jarId, phase, phaseT, corkLift, agents: Map }
    condenseAnim: null,   // { elapsed, duration }
    memoCorkOpen: false,
    memoCorkLift: 0,
  };

  function advanceClock(dt) {
    sim.simTime += dt;
    const targetMemoLift = sim.memoCorkOpen ? 1 : 0;
    if (Math.abs(targetMemoLift - sim.memoCorkLift) > 0.002) {
      sim.memoCorkLift +=
        Math.sign(targetMemoLift - sim.memoCorkLift) *
        Math.min(Math.abs(targetMemoLift - sim.memoCorkLift), dt / 0.30);
    }
    if (sim.condenseAnim) {
      sim.condenseAnim.elapsed += dt;
      if (sim.condenseAnim.elapsed >= sim.condenseAnim.duration) {
        sim.condenseAnim = null;
        sim.memoCorkOpen = false;
      }
    }
  }

  function startRelease(jar) {
    if (sim.releaseSession) return false;
    const dates = sortedEntryDates(jar);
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

    sim.releaseSession = {
      jarId: jar.id,
      phase: "opening",
      phaseT: 0,
      corkLift: 0,
      agents,
    };
    return true;
  }

  function stepRelease(jar, dt) {
    const rs = sim.releaseSession;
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
        sim.releaseSession = null;
        if (onPersist) onPersist();
      }
      return;
    }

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
          Math.sin(sim.simTime * 1.15 + a.wanderP1) * 1.05 +
          Math.cos(sim.simTime * 0.53 + a.wanderP2) * 0.72;
        a.angle += turn * dt;
        let ax = Math.cos(a.angle) * a.speed * 1.3;
        let ay = Math.sin(a.angle) * a.speed * 1.3;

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
          const entryAngle = (52 + Math.random() * 76) * (Math.PI / 180);
          const entrySpeed = 0.30 + Math.random() * 0.22;
          a.vx = Math.cos(entryAngle) * entrySpeed;
          a.vy = Math.sin(entryAngle) * entrySpeed;
        }
      } else if (a.state === "settling") {
        a.t += dt;
        const progress = clamp(a.t / a.settleDur, 0, 1);
        const wander =
          Math.sin(sim.simTime * 1.4 + a.wanderP1) * 0.14 +
          Math.cos(sim.simTime * 0.7 + a.wanderP2) * 0.10;
        a.vx += Math.cos(wander * 4) * 0.12 * dt;
        a.vy += (progress < 0.65 ? 0.055 : 0.0) * dt;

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

  function computeSamples(appState, jar, dt) {
    const cfg = (appState.settings && appState.settings.firefly) || defaultFireflyConfig();
    const today = todayStr();
    const samples = [];

    if (sim.releaseSession && sim.releaseSession.jarId === jar.id) {
      stepRelease(jar, dt);
    }

    const rs = sim.releaseSession && sim.releaseSession.jarId === jar.id ? sim.releaseSession : null;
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
        const speed = f.driftSpeed || 0.6;
        const du =
          Math.sin(sim.simTime * speed + (f.driftPhaseX || 0)) * 0.018 +
          Math.cos(sim.simTime * speed * 0.52 + (f.driftPhaseY || 1.2)) * 0.008;
        const dv =
          Math.cos(sim.simTime * speed * 0.85 + (f.driftPhaseY || 1.2)) * 0.015 +
          Math.sin(sim.simTime * speed * 0.44 + (f.driftPhaseX || 0)) * 0.006;
        [u, v] = clampInsideInterior(u + du, v + dv);
      }

      let brightness;
      if (isToday) {
        brightness = cfg.todayBrightness;
      } else {
        const period = f.blinkPeriodSec || 7.2;
        const wave = 0.5 + 0.5 * Math.sin((sim.simTime / period) * Math.PI * 2 + (f.blinkPhaseRad || 0));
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

  return {
    sim,
    advanceClock,
    startRelease,
    computeSamples,
  };
}
