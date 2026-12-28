// ============================================================================
// 하루유리병 (Day in a Jar) — Mobile PWA Entrypoint
// Bottom sheets, touch hit-testing, and event wiring over ./js/* ES modules
// ============================================================================
import {
  SKIN,
  activeEntriesList,
  allowedDateBounds,
  formatDate,
  formatKoreanDate,
  getActiveEntry,
  isDeletedJar,
  isPastEndDate,
  loadPrefs,
  loadStore,
  loadSyncConfig,
  makeFireflyState,
  newJarId,
  parseDate,
  pickBestCandidateSpot,
  pointInPolygon,
  savePrefs,
  saveStore,
  saveSyncConfig,
  sortedEntryDates,
  statusLabel,
  todayStr,
  utcNowIso,
} from "./js/state.js";
import { syncWithGist } from "./js/gist-sync.js";
import { createFireflySim } from "./js/firefly-sim.js";
import { loadSprites, renderJarFrame, resizeCanvasAndRect } from "./js/renderer.js";

// ============================================================================
// App Runtime State & Module Instances
// ============================================================================
let appState = loadStore();
let syncCfg = loadSyncConfig();
let prefs = loadPrefs();
let activeJarId =
  prefs.activeJarId ||
  (appState.jars.find((j) => !isDeletedJar(j) && j.status === "active") ||
    appState.jars.find((j) => !isDeletedJar(j)))?.id;

const sprites = loadSprites();
const firefly = createFireflySim(() => saveStore(appState));

const canvas = document.getElementById("jar-canvas");
const ctx = canvas.getContext("2d");

let lastFrameTs = performance.now();
let liveSamples = [];
let jarRectPx = { x: 0, y: 0, w: 220, h: 367 };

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

function resizeCanvas() {
  jarRectPx = resizeCanvasAndRect(canvas, ctx);
}

function renderFrame(ts) {
  const dt = Math.min(0.08, Math.max(0.001, (ts - lastFrameTs) / 1000));
  lastFrameTs = ts;

  const rect = canvas.getBoundingClientRect();
  ctx.clearRect(0, 0, rect.width, rect.height);

  const jar = getActiveJar();
  if (!jar) {
    requestAnimationFrame(renderFrame);
    return;
  }

  firefly.advanceClock(dt);
  liveSamples = firefly.computeSamples(appState, jar, dt);
  renderJarFrame(ctx, sprites, jarRectPx, jar, liveSamples, firefly.sim);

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
    firefly.startRelease(jar);
    return;
  }

  // 2. Nearest Firefly tap -> Detail / Edit sheet (generous touch radius)
  if (!firefly.sim.releaseSession) {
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
  if (!firefly.sim.condenseAnim) firefly.sim.memoCorkOpen = false;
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
  if (firefly.sim.releaseSession) firefly.sim.releaseSession = null;
  firefly.sim.memoCorkOpen = true;
  memoLockedToday = todayStr();
  const [minD, maxD] = allowedDateBounds(jar, memoLockedToday);
  const pastEnd = isPastEndDate(jar, memoLockedToday);
  memoPastNotice.classList.toggle("hidden", !pastEnd);
  miniCal.classList.add("hidden");

  let initialDate = memoLockedToday <= maxD && memoLockedToday >= minD ? memoLockedToday : maxD;
  if (pastEnd) {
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
    firefly.sim.condenseAnim = { elapsed: 0, duration: 0.42 };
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

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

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
        firefly.sim.releaseSession = null;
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

maybeAutoSync();
