const $ = (selector) => document.querySelector(selector);
const player = $("#player");
const clipEditorPlayer = $("#clip-editor-player");
const CLIP_EDIT_PAD_SECONDS = 30;
const CLIP_MIN_DURATION_SECONDS = 0.5;
let mediaId = null;
let mediaDuration = 0;
let currentVideoKey = null;
let currentVideoName = null;
let saveMarkingsTimer = null;
let clips = [];
let nextClipId = 1;
let hasCustomClipOrder = false;
let selectionMode = false;
let selectedClipIds = new Set();
let exportingClipIds = new Set();
let renamingClipId = null;
let activeReorder = null;
let recentExports = [];
let exportStatusTimer = null;

function clearExportStatusTimer() {
  if (exportStatusTimer !== null) {
    clearTimeout(exportStatusTimer);
    exportStatusTimer = null;
  }
  const el = $("#export-status");
  if (el) {
    el.classList.remove("export-ready-toast");
    el.removeAttribute("title");
  }
}
let pendingStart = null;
let pendingMarkTarget = null;
let markingMode = "clip";
let analysisPeriods = [];
let busy = false;
let autoResult = null; // última análise automática: { mediaId, shirtKey, periodsKey, suggestions }
let pickingShirt = false;
let pickedShirtColors = []; // [[r, g, b], ...] clicadas na camisa de jogadores do meu time
let editingClip = null;
let editWinStart = 0;
let editWinEnd = 0;
let editDraftStart = 0;
let editDraftEnd = 0;
let activeTrimDrag = null;

function createClip({ start, end, auto = false, name = null }) {
  const cleanName = typeof name === "string" ? name.trim() : "";
  return {
    id: nextClipId++,
    start: Number(start),
    end: Number(end),
    auto: Boolean(auto),
    name: cleanName || null,
  };
}

function clipDisplayName(clip, index) {
  const custom = clip && typeof clip.name === "string" ? clip.name.trim() : "";
  return custom || `Lance ${String(index + 1).padStart(2, "0")}`;
}

function sortClipsIfDefault(list = clips) {
  if (!hasCustomClipOrder) {
    list.sort((a, b) => a.start - b.start);
  }
  return list;
}

function reorderClipsList(list, fromIndex, toIndex) {
  if (
    fromIndex < 0 ||
    fromIndex >= list.length ||
    toIndex < 0 ||
    toIndex >= list.length ||
    fromIndex === toIndex
  ) {
    return false;
  }
  const [moved] = list.splice(fromIndex, 1);
  list.splice(toIndex, 0, moved);
  return true;
}

function resolveClipsToExport(allClips, isSelectionMode, selectedIds) {
  if (isSelectionMode) {
    return allClips.filter((clip) => selectedIds.has(clip.id));
  }
  return [...allClips];
}

function isClipLockedForExport(clip, lockedIds = exportingClipIds) {
  return Boolean(clip && lockedIds.has(clip.id));
}

function serializeMarkingsState(
  allClips,
  customOrder,
  periods,
  videoName = null,
) {
  const cleanClips = [];
  for (const clip of allClips || []) {
    const start = Number(clip && clip.start);
    const end = Number(clip && clip.end);
    if (!Number.isFinite(start) || !Number.isFinite(end)) continue;
    if (start < 0 || end <= start) continue;
    const rawName = typeof clip.name === "string" ? clip.name.trim() : "";
    cleanClips.push({
      start: Number(start.toFixed(3)),
      end: Number(end.toFixed(3)),
      auto: Boolean(clip.auto),
      name: rawName ? rawName.slice(0, 80) : null,
    });
  }

  const cleanPeriods = [];
  for (const period of periods || []) {
    const start = Number(period && period.start);
    const end = Number(period && period.end);
    if (!Number.isFinite(start) || !Number.isFinite(end)) continue;
    if (start < 0 || end <= start) continue;
    cleanPeriods.push({
      start: Number(start.toFixed(3)),
      end: Number(end.toFixed(3)),
    });
  }
  cleanPeriods.sort((a, b) => a.start - b.start || a.end - b.end);

  const payload = {
    version: 1,
    has_custom_order: Boolean(customOrder && cleanClips.length > 0),
    clips: cleanClips,
    analysis_periods: cleanPeriods,
  };
  if (typeof videoName === "string" && videoName.trim()) {
    payload.video_name = videoName.trim().slice(0, 200);
  }
  return payload;
}

function hydrateMarkingsState(saved, clipFactory = createClip) {
  const restoredClips = [];
  const rawClips =
    saved && Array.isArray(saved.clips) ? saved.clips : [];
  for (const item of rawClips) {
    const start = Number(item && item.start);
    const end = Number(item && item.end);
    if (!Number.isFinite(start) || !Number.isFinite(end)) continue;
    if (start < 0 || end <= start) continue;
    restoredClips.push(
      clipFactory({
        start,
        end,
        auto: Boolean(item.auto),
        name: typeof item.name === "string" ? item.name : null,
      }),
    );
  }

  const customOrder = Boolean(
    saved && saved.has_custom_order && restoredClips.length > 0,
  );
  if (!customOrder) {
    restoredClips.sort((a, b) => a.start - b.start);
  }

  const restoredPeriods = [];
  const rawPeriods =
    saved && Array.isArray(saved.analysis_periods)
      ? saved.analysis_periods
      : [];
  for (const item of rawPeriods) {
    const start = Number(item && item.start);
    const end = Number(item && item.end);
    if (!Number.isFinite(start) || !Number.isFinite(end)) continue;
    if (start < 0 || end <= start) continue;
    restoredPeriods.push({ start, end });
  }
  restoredPeriods.sort((a, b) => a.start - b.start || a.end - b.end);

  return {
    clips: restoredClips,
    hasCustomClipOrder: customOrder,
    analysisPeriods: restoredPeriods,
  };
}

const UPDATE_DISMISS_STORAGE_KEY = "handcut_dismissed_update_version";
const DEFAULT_UPDATE_URL = "https://github.com/mateusfb1103/handcut/releases/latest";

function resolveUpdateBannerState(data, dismissedVersion = null) {
  if (!data || !data.checked || !data.update_available || !data.latest_version) {
    return { visible: false, version: null, message: "", href: DEFAULT_UPDATE_URL };
  }
  const latest = String(data.latest_version).trim().replace(/^v/i, "");
  if (!latest) {
    return { visible: false, version: null, message: "", href: DEFAULT_UPDATE_URL };
  }
  const dismissed =
    typeof dismissedVersion === "string"
      ? dismissedVersion.trim().replace(/^v/i, "")
      : "";
  if (dismissed && dismissed === latest) {
    return { visible: false, version: latest, message: "", href: DEFAULT_UPDATE_URL };
  }
  const current = String(data.current_version || "").trim().replace(/^v/i, "");
  const candidateUrl = String(data.download_url || data.release_url || "").trim();
  const href = candidateUrl.startsWith("https://github.com/mateusfb1103/handcut/")
    ? candidateUrl
    : DEFAULT_UPDATE_URL;
  const suffix = current ? ` (você está na v${current})` : "";
  return {
    visible: true,
    version: latest,
    message: `Nova versão v${latest} disponível${suffix}.`,
    href,
  };
}

function formatTime(seconds) {
  const value = Math.max(0, Math.floor(Number(seconds) || 0));
  const hours = Math.floor(value / 3600);
  const minutes = Math.floor((value % 3600) / 60);
  const secs = value % 60;
  return hours
    ? `${hours}:${String(minutes).padStart(2, "0")}:${String(secs).padStart(2, "0")}`
    : `${minutes}:${String(secs).padStart(2, "0")}`;
}
function setStatus(target, message, type = "") {
  target.textContent = message;
  target.className = `status ${type}`;
}

function showTransientExportNotice(message, durationMs = 3000) {
  clearExportStatusTimer();
  const statusEl = $("#export-status");
  if (!statusEl) return;
  setStatus(statusEl, message, "success export-ready-toast");
  statusEl.title = message;
  exportStatusTimer = setTimeout(() => {
    exportStatusTimer = null;
    if (!busy && statusEl.classList.contains("export-ready-toast")) {
      setStatus(statusEl, "", "");
      statusEl.removeAttribute("title");
    }
  }, durationMs);
}

function persistMarkingsNow(keepalive = false) {
  if (saveMarkingsTimer !== null) {
    clearTimeout(saveMarkingsTimer);
    saveMarkingsTimer = null;
  }
  const key = currentVideoKey;
  if (!key) return;
  const payload = serializeMarkingsState(
    clips,
    hasCustomClipOrder,
    analysisPeriods,
    currentVideoName,
  );
  fetch(`/api/markings/${encodeURIComponent(key)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    keepalive: Boolean(keepalive),
  }).catch(() => {});
}

function scheduleSaveMarkings() {
  if (!currentVideoKey) return;
  if (saveMarkingsTimer !== null) {
    clearTimeout(saveMarkingsTimer);
  }
  saveMarkingsTimer = setTimeout(() => {
    saveMarkingsTimer = null;
    persistMarkingsNow(false);
  }, 350);
}

window.addEventListener("pagehide", () => {
  if (saveMarkingsTimer !== null) {
    persistMarkingsNow(true);
  }
});
async function readError(response) {
  const data = await response.json().catch(() => ({}));
  if (!response.ok)
    throw new Error(data.error || "Não foi possível concluir a operação.");
  return data;
}
function updateResolutionOptions(sourceHeight, maxHeight) {
  // Nunca amplia o vídeo. Em vídeos do YouTube, a edição é em 480p, mas a exportação pode
  // baixar de novo os trechos marcados em qualquer altura até maxHeight.
  const select = $("#resolution");
  const best = Math.max(sourceHeight || 0, maxHeight || 0);
  for (const option of select.options) {
    if (option.value === "original") {
      option.textContent = best ? `Original (${best}p)` : "Original";
      continue;
    }
    const target = Number(option.value);
    const unavailable =
      best > 0 &&
      (target > best || (target === best && target === sourceHeight));
    const note = target === best ? "igual à origem" : "maior que a origem";
    option.disabled = unavailable;
    option.textContent = unavailable ? `${target}p (${note})` : `${target}p`;
  }
  if (select.selectedOptions[0]?.disabled) select.value = "original";
}

function setSourceCollapsed(collapsed) {
  const source = $("#source-panel");
  source.classList.toggle("collapsed", collapsed);
  $("#source-toggle").setAttribute("aria-expanded", String(!collapsed));
  $("#source-toggle").setAttribute(
    "aria-label",
    collapsed ? "Abrir escolha da gravação" : "Recolher escolha da gravação",
  );
}

$("#source-toggle").addEventListener("click", (event) => {
  event.stopPropagation();
  setSourceCollapsed(!$("#source-panel").classList.contains("collapsed"));
});

$("#source-panel").addEventListener("click", (event) => {
  if (!$("#source-panel").classList.contains("collapsed")) return;
  if (event.target.closest("#source-toggle")) return;
  setSourceCollapsed(false);
});

function setMarkingCollapsed(collapsed) {
  const main = $("#editor-main");
  if (!main) return;
  main.classList.toggle("collapsed", collapsed);
  $("#marking-toggle").setAttribute("aria-expanded", String(!collapsed));
  $("#marking-toggle").setAttribute(
    "aria-label",
    collapsed ? "Abrir marcação de lances" : "Recolher marcação de lances",
  );
}

$("#marking-toggle").addEventListener("click", (event) => {
  event.stopPropagation();
  setMarkingCollapsed(!$("#editor-main").classList.contains("collapsed"));
  event.currentTarget.blur();
});

$("#editor-main").addEventListener("click", (event) => {
  if (!$("#editor-main").classList.contains("collapsed")) return;
  if (event.target.closest("#marking-toggle")) return;
  setMarkingCollapsed(false);
});

function enterEditor(data) {
  if (saveMarkingsTimer !== null) {
    persistMarkingsNow(false);
  }
  mediaId = data.media_id;
  mediaDuration = Number(data.duration) || 0;
  currentVideoKey = data.video_key || null;
  currentVideoName = data.name || null;
  const restored = hydrateMarkingsState(data.saved_markings);
  clips = restored.clips;
  hasCustomClipOrder = restored.hasCustomClipOrder;
  selectionMode = false;
  selectedClipIds.clear();
  renamingClipId = null;
  activeReorder = null;
  pendingStart = null;
  pendingMarkTarget = null;
  markingMode = "clip";
  analysisPeriods = restored.analysisPeriods;
  autoResult = null;
  pickedShirtColors = [];
  setPickingShirt(false);
  renderShirtPicks();
  setStatus($("#auto-status"), "", "");
  clearExportStatusTimer();
  setStatus($("#export-status"), "", "");
  clipEditorPlayer.pause();
  clipEditorPlayer.removeAttribute("src");
  clipEditorPlayer.removeAttribute("data-media-id");
  clipEditorPlayer.load();
  closeClipEditor();
  $("#editor").classList.remove("hidden");
  $(".shell").classList.add("editor-layout");
  setSourceCollapsed(true);
  $("#loaded-name").textContent = data.name;
  $("#video-dimensions").textContent =
    `${data.width} × ${data.height} · ${formatTime(data.duration)}`;
  $("#total-time").textContent = formatTime(data.duration);
  updateResolutionOptions(Number(data.height), Number(data.max_height));
  player.src = `/api/media/${mediaId}`;
  renderClips();
  renderAnalysisPeriods();
  updateMarkingMode();
  refreshExports();
  if (clips.length > 0 || analysisPeriods.length > 0) {
    const parts = [];
    if (clips.length > 0) parts.push(`${clips.length} lance(s)`);
    if (analysisPeriods.length > 0) {
      parts.push(`${analysisPeriods.length} período(s) de análise`);
    }
    showTransientExportNotice(`Marcações restauradas: ${parts.join(" e ")}.`);
  }
  $("#editor").scrollIntoView({ behavior: "smooth", block: "start" });
}

$("#video-file").addEventListener("change", async (event) => {
  const file = event.target.files[0];
  if (!file) return;
  $("#file-name").textContent = file.name;
  setStatus(
    $("#source-status"),
    "Carregando e verificando o vídeo…",
    "working",
  );
  const body = new FormData();
  body.append("video", file);
  try {
    const data = await readError(
      await fetch("/api/upload", { method: "POST", body }),
    );
    setStatus(
      $("#source-status"),
      "Vídeo carregado. Já pode marcar os lances.",
      "success",
    );
    enterEditor(data);
  } catch (error) {
    setStatus($("#source-status"), error.message, "error");
  }
});

try {
  $("#youtube-cookies").value = localStorage.getItem("handcut-cookies") || "";
} catch (_) {}
$("#youtube-cookies").addEventListener("change", (event) => {
  try {
    localStorage.setItem("handcut-cookies", event.target.value);
  } catch (_) {}
});

$("#youtube-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.currentTarget.querySelector("button");
  button.disabled = true;
  setStatus($("#source-status"), "Iniciando download…", "working");
  try {
    const { job_id } = await readError(
      await fetch("/api/download", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          url: $("#youtube-url").value,
          cookies: $("#youtube-cookies").value,
        }),
      }),
    );
    await pollJob(
      job_id,
      (job) => {
        setStatus(
          $("#source-status"),
          job.message,
          job.status === "error" ? "error" : "working",
        );
        if (job.detail)
          setStatus(
            $("#source-status"),
            `${job.message} ${job.detail}`,
            "error",
          );
      },
      (job) => {
        setStatus($("#source-status"), job.message, "success");
        enterEditor({
          media_id: job.media_id,
          name: job.name,
          duration: job.duration,
          width: job.width,
          height: job.height,
          max_height: job.max_height,
          video_key: job.video_key,
          saved_markings: job.saved_markings,
        });
      },
    );
  } catch (error) {
    setStatus($("#source-status"), error.message, "error");
  } finally {
    button.disabled = false;
  }
});

// ---- Seletor de arquivos nativo (janela pywebview): lê o vídeo onde ele está, sem copiar ----
function hasNativePicker() {
  return Boolean(
    window.pywebview &&
    window.pywebview.api &&
    window.pywebview.api.choose_video,
  );
}
$("#video-file").addEventListener("click", async (event) => {
  if (!hasNativePicker()) return; // no navegador comum, vale o seletor padrão (envia uma cópia)
  event.preventDefault();
  const path = await window.pywebview.api.choose_video();
  if (!path) return;
  $("#file-name").textContent = path.split(/[\\/]/).pop();
  setStatus($("#source-status"), "Verificando o vídeo…", "working");
  try {
    const data = await readError(
      await fetch("/api/open-path", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path }),
      }),
    );
    setStatus(
      $("#source-status"),
      "Vídeo aberto. Já pode marcar os lances.",
      "success",
    );
    enterEditor(data);
  } catch (error) {
    setStatus($("#source-status"), error.message, "error");
  }
});

function markStart() {
  if (!mediaId || !Number.isFinite(player.currentTime)) return;
  pendingStart = player.currentTime;
  pendingMarkTarget = markingMode;
  const target = markingMode === "analysis" ? "período de análise" : "lance";
  $("#pending-text").textContent =
    `Início do ${target} em ${formatTime(pendingStart)} · marque o fim com O`;
  $(".pending-dot").classList.add("active");
}
function markEnd() {
  if (pendingStart === null) {
    setStatus(
      $("#export-status"),
      "Marque o início com I antes de marcar o fim.",
      "error",
    );
    return;
  }
  const end = player.currentTime;
  if (end <= pendingStart) {
    setStatus(
      $("#export-status"),
      "O fim precisa estar depois do início. Volte a reproduzir e tente novamente.",
      "error",
    );
    return;
  }
  if (pendingMarkTarget === "analysis") {
    analysisPeriods.push({ start: pendingStart, end });
    analysisPeriods.sort((a, b) => a.start - b.start);
    autoResult = null;
    renderAnalysisPeriods();
    scheduleSaveMarkings();
  } else {
    clips.push(createClip({ start: pendingStart, end }));
    sortClipsIfDefault();
    renderClips();
    scheduleSaveMarkings();
  }
  pendingStart = null;
  pendingMarkTarget = null;
  $("#pending-text").textContent = "Nenhum início marcado";
  $(".pending-dot").classList.remove("active");
  if ($("#export-status").classList.contains("error")) {
    setStatus($("#export-status"), "", "");
  }
}
$("#mark-start").addEventListener("click", markStart);
$("#mark-end").addEventListener("click", markEnd);

function resetPendingMark() {
  pendingStart = null;
  pendingMarkTarget = null;
  $("#pending-text").textContent = "Nenhum início marcado";
  $(".pending-dot").classList.remove("active");
}

function updateMarkingMode() {
  const isAnalysis = markingMode === "analysis";
  $("#analysis-mode-toggle").textContent = isAnalysis
    ? "Marcando períodos de análise"
    : "Marcar períodos de análise";
  $("#analysis-mode-toggle").classList.toggle("active", isAnalysis);
  $("#analysis-mode-toggle").setAttribute("aria-pressed", String(isAnalysis));
  $("#mark-start-detail").textContent = isAnalysis
    ? "do período de análise"
    : "do lance";
  $("#mark-end-detail").textContent = isAnalysis
    ? "do período de análise"
    : "do lance";
}

$("#analysis-mode-toggle").addEventListener("click", (event) => {
  markingMode = markingMode === "analysis" ? "clip" : "analysis";
  resetPendingMark();
  updateMarkingMode();
  event.currentTarget.blur();
});

function renderAnalysisPeriods() {
  const list = $("#analysis-period-list");
  list.replaceChildren();
  $("#analysis-period-count").textContent = analysisPeriods.length;
  $("#analysis-period-empty").classList.toggle(
    "hidden",
    analysisPeriods.length > 0,
  );
  analysisPeriods.forEach((period, index) => {
    const item = document.createElement("li");
    item.className = "analysis-period-item";
    const play = document.createElement("button");
    play.className = "clip-play";
    play.textContent = "▶";
    play.title = "Ir para o início deste período";
    play.addEventListener("click", () => {
      player.currentTime = period.start;
      player.play();
    });
    const label = document.createElement("span");
    label.className = "clip-label";
    label.textContent = `Período ${String(index + 1).padStart(2, "0")}`;
    const time = document.createElement("span");
    time.className = "clip-time";
    time.textContent = `${formatTime(period.start)} — ${formatTime(period.end)} · ${formatTime(period.end - period.start)}`;
    const remove = document.createElement("button");
    remove.className = "clip-remove";
    remove.textContent = "Remover";
    remove.addEventListener("click", () => {
      analysisPeriods.splice(index, 1);
      autoResult = null;
      renderAnalysisPeriods();
      scheduleSaveMarkings();
    });
    item.append(play, label, time, remove);
    list.append(item);
  });
}

function analysisPeriodsKey(periods = analysisPeriods) {
  return periods
    .map((period) => `${period.start.toFixed(3)}:${period.end.toFixed(3)}`)
    .join("|");
}

function computeClipEditWindow(
  allClips,
  targetClip,
  totalDuration,
  padSeconds = CLIP_EDIT_PAD_SECONDS,
) {
  const maxDur = Math.max(Number(totalDuration) || 0, targetClip.end);
  let winStart = Math.max(0, targetClip.start - padSeconds);
  let winEnd = Math.min(maxDur, targetClip.end + padSeconds);

  for (const other of allClips) {
    if (other === targetClip) continue;
    if (other.end <= targetClip.start && other.end >= winStart) {
      winStart = Math.max(winStart, Math.min(targetClip.start, other.end + 1));
    } else if (other.start >= targetClip.end && other.start <= winEnd) {
      winEnd = Math.min(winEnd, Math.max(targetClip.end, other.start - 1));
    } else {
      if (other.start < targetClip.start && other.end > targetClip.start) {
        winStart = Math.max(winStart, targetClip.start);
      }
      if (other.start < targetClip.end && other.end > targetClip.end) {
        winEnd = Math.min(winEnd, targetClip.end);
      }
    }
  }

  winStart = Math.min(winStart, targetClip.start);
  winEnd = Math.max(winEnd, targetClip.end);
  return { winStart, winEnd };
}

function createSvgIcon(pathD) {
  const svgNs = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(svgNs, "svg");
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(svgNs, "path");
  path.setAttribute("d", pathD);
  svg.append(path);
  return svg;
}

function createPencilIcon() {
  return createSvgIcon(
    "M11.8 2.2a1.4 1.4 0 0 1 2 2L5.3 12.7l-3 .8.8-3z",
  );
}

function createCloseIcon() {
  return createSvgIcon("M4 4l8 8M12 4l-8 8");
}

function createReorderIcon() {
  return createSvgIcon("M2.5 3.5h11M2.5 6.5h11M2.5 9.5h11M2.5 12.5h11");
}

function createDownloadIcon() {
  return createSvgIcon("M8 2.5v7.5M5 7.2l3 3 3-3M3 12.8h10");
}

function createTrashIcon() {
  return createSvgIcon("M3 4.5h10M6 4.5V3h4v1.5M4.5 4.5l.7 8.5h5.6l.7-8.5");
}

function renderClipTrimUI() {
  if (!editingClip) return;
  const span = Math.max(0.01, editWinEnd - editWinStart);
  const startPct = ((editDraftStart - editWinStart) / span) * 100;
  const endPct = ((editDraftEnd - editWinStart) / span) * 100;
  const curRaw = Number.isFinite(clipEditorPlayer.currentTime)
    ? clipEditorPlayer.currentTime
    : editDraftStart;
  const cur = Math.min(editWinEnd, Math.max(editWinStart, curRaw));
  const curPct = ((cur - editWinStart) / span) * 100;

  $("#clip-trim-range").style.left = `${startPct}%`;
  $("#clip-trim-range").style.width = `${Math.max(0, endPct - startPct)}%`;
  $("#clip-trim-handle-start").style.left = `${startPct}%`;
  $("#clip-trim-handle-end").style.left = `${endPct}%`;
  $("#clip-trim-handle-start").setAttribute(
    "aria-valuenow",
    String(Math.round(editDraftStart)),
  );
  $("#clip-trim-handle-end").setAttribute(
    "aria-valuenow",
    String(Math.round(editDraftEnd)),
  );
  $("#clip-trim-playhead").style.left = `${curPct}%`;

  $("#clip-editor-win-start").textContent = formatTime(editWinStart);
  $("#clip-editor-win-end").textContent = formatTime(editWinEnd);
  $("#clip-editor-window-info").textContent =
    `Janela do editor: ${formatTime(editWinStart)} — ${formatTime(editWinEnd)}`;
  $("#clip-editor-range-info").textContent =
    `Lance: ${formatTime(editDraftStart)} — ${formatTime(editDraftEnd)} · ${formatTime(editDraftEnd - editDraftStart)}`;
  $("#clip-editor-current").textContent = `Posição: ${formatTime(cur)}`;
  $("#clip-editor-play").textContent = clipEditorPlayer.paused ? "▶" : "⏸";
}

function seekClipEditor(targetTime) {
  const clamped = Math.min(editWinEnd, Math.max(editWinStart, targetTime));
  if (clipEditorPlayer.readyState >= 1) {
    clipEditorPlayer.currentTime = clamped;
  } else {
    clipEditorPlayer.addEventListener(
      "loadedmetadata",
      () => {
        if (editingClip) clipEditorPlayer.currentTime = clamped;
      },
      { once: true },
    );
  }
}

function openClipEditor(clip) {
  if (!mediaId || isClipLockedForExport(clip)) return;
  if (!player.paused) player.pause();
  setPickingShirt(false);
  editingClip = clip;
  const knownDuration =
    mediaDuration ||
    (Number.isFinite(player.duration) ? player.duration : clip.end + 30);
  const { winStart, winEnd } = computeClipEditWindow(
    clips,
    clip,
    knownDuration,
  );
  editWinStart = winStart;
  editWinEnd = winEnd;
  editDraftStart = clip.start;
  editDraftEnd = clip.end;

  setMarkingCollapsed(true);
  $("#clip-editor-panel").classList.remove("hidden");
  const idx = clips.indexOf(clip);
  $("#clip-editor-title").textContent = `Editar ${clipDisplayName(clip, Math.max(0, idx))}`;

  if (clipEditorPlayer.dataset.mediaId !== String(mediaId)) {
    clipEditorPlayer.dataset.mediaId = String(mediaId);
    clipEditorPlayer.src = `/api/media/${mediaId}`;
  }
  clipEditorPlayer.pause();
  seekClipEditor(editDraftStart);
  renderClips();
  renderClipTrimUI();
  $("#clip-editor-panel").scrollIntoView({
    behavior: "smooth",
    block: "nearest",
  });
}

function closeClipEditor() {
  if (clipEditorPlayer && !clipEditorPlayer.paused) clipEditorPlayer.pause();
  editingClip = null;
  activeTrimDrag = null;
  $("#clip-trim-handle-start")?.classList.remove("dragging");
  $("#clip-trim-handle-end")?.classList.remove("dragging");
  $("#clip-editor-panel")?.classList.add("hidden");
  setMarkingCollapsed(false);
  renderClips();
}

function toggleClipEditorPlay() {
  if (!editingClip) return;
  if (clipEditorPlayer.paused) {
    if (
      clipEditorPlayer.currentTime < editWinStart ||
      clipEditorPlayer.currentTime >= editWinEnd - 0.15
    ) {
      clipEditorPlayer.currentTime = editDraftStart;
    }
    clipEditorPlayer.play().catch(() => {});
  } else {
    clipEditorPlayer.pause();
  }
}

function updateExportButtonsUI() {
  const selectBtn = $("#select-clips-button");
  const exportBtn = $("#export-button");
  if (!selectBtn || !exportBtn) return;

  selectBtn.disabled = busy || (clips.length === 0 && !selectionMode);
  selectBtn.textContent = selectionMode
    ? "Cancelar seleção"
    : "Selecionar lances";
  selectBtn.classList.toggle("active", selectionMode);

  if (busy) {
    exportBtn.disabled = true;
    exportBtn.textContent = "Montando…";
  } else if (selectionMode) {
    exportBtn.innerHTML = "Exportar separadamente <span>→</span>";
    exportBtn.disabled = selectedClipIds.size === 0;
  } else {
    exportBtn.innerHTML = "Exportar vídeo <span>→</span>";
    exportBtn.disabled = clips.length === 0;
  }
}

function clearDropIndicators(listEl) {
  listEl
    .querySelectorAll(".drop-before, .drop-after")
    .forEach((el) => el.classList.remove("drop-before", "drop-after"));
}

function computeDropTargetFromPointer(listEl, fromIndex, clientY) {
  const items = [...listEl.querySelectorAll(".clip-item")];
  if (items.length < 2) return { toIndex: fromIndex, indicatorEl: null, pos: null };

  const listRect = listEl.getBoundingClientRect();
  if (clientY < listRect.top + 26) {
    listEl.scrollTop -= 10;
  } else if (clientY > listRect.bottom - 26) {
    listEl.scrollTop += 10;
  }

  let insertSlot = items.length;
  for (let i = 0; i < items.length; i += 1) {
    const rect = items[i].getBoundingClientRect();
    if (clientY < rect.top + rect.height / 2) {
      insertSlot = i;
      break;
    }
  }
  const toIndex = insertSlot > fromIndex ? insertSlot - 1 : insertSlot;
  if (toIndex === fromIndex) {
    return { toIndex: fromIndex, indicatorEl: null, pos: null };
  }
  if (insertSlot < items.length) {
    return { toIndex, indicatorEl: items[insertSlot], pos: "drop-before" };
  }
  return { toIndex, indicatorEl: items[items.length - 1], pos: "drop-after" };
}

function attachReorderHandlers(handle, item, clip, index, listEl) {
  handle.addEventListener("pointerdown", (event) => {
    if (event.button !== 0 || clips.length < 2) return;
    if (renamingClipId !== null) {
      renamingClipId = null;
      renderClips();
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    activeReorder = {
      clipId: clip.id,
      fromIndex: index,
      toIndex: index,
      pointerId: event.pointerId,
    };
    item.classList.add("reordering");
    handle.setPointerCapture(event.pointerId);
  });

  handle.addEventListener("pointermove", (event) => {
    if (!activeReorder || activeReorder.pointerId !== event.pointerId) return;
    clearDropIndicators(listEl);
    const { toIndex, indicatorEl, pos } = computeDropTargetFromPointer(
      listEl,
      activeReorder.fromIndex,
      event.clientY,
    );
    activeReorder.toIndex = toIndex;
    if (indicatorEl && pos) indicatorEl.classList.add(pos);
  });

  const finishReorder = (event, cancelled) => {
    if (!activeReorder || activeReorder.pointerId !== event.pointerId) return;
    const { fromIndex, toIndex } = activeReorder;
    activeReorder = null;
    item.classList.remove("reordering");
    clearDropIndicators(listEl);
    if (!cancelled && reorderClipsList(clips, fromIndex, toIndex)) {
      hasCustomClipOrder = true;
      if (editingClip) {
        const editIdx = clips.indexOf(editingClip);
        $("#clip-editor-title").textContent =
          `Editar ${clipDisplayName(editingClip, Math.max(0, editIdx))}`;
      }
      renderClips();
      scheduleSaveMarkings();
    }
  };

  handle.addEventListener("pointerup", (e) => finishReorder(e, false));
  handle.addEventListener("pointercancel", (e) => finishReorder(e, true));
}

function renderClips() {
  const list = $("#clips-list");
  list.replaceChildren();
  $("#clip-count").textContent = clips.length;
  $("#empty-clips").classList.toggle("hidden", clips.length > 0);
  let inputToFocus = null;

  clips.forEach((clip, index) => {
    const displayName = clipDisplayName(clip, index);
    const locked = isClipLockedForExport(clip);
    const item = document.createElement("li");
    item.className = "clip-item";
    if (clip === editingClip) item.classList.add("editing");
    if (locked) item.classList.add("exporting-locked");

    if (selectionMode) {
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.className = "clip-select-checkbox";
      checkbox.checked = selectedClipIds.has(clip.id);
      checkbox.title = "Selecionar este lance para exportar separadamente";
      checkbox.setAttribute("aria-label", `Selecionar ${displayName}`);
      checkbox.addEventListener("change", () => {
        if (checkbox.checked) selectedClipIds.add(clip.id);
        else selectedClipIds.delete(clip.id);
        updateExportButtonsUI();
      });
      item.append(checkbox);
    }

    const dragHandle = document.createElement("button");
    dragHandle.type = "button";
    dragHandle.className = "clip-drag-handle";
    dragHandle.title = "Clique e segure para reordenar este lance";
    dragHandle.setAttribute("aria-label", `Reordenar ${displayName}`);
    dragHandle.append(createReorderIcon());
    attachReorderHandlers(dragHandle, item, clip, index, list);

    const play = document.createElement("button");
    play.type = "button";
    play.className = "clip-play";
    play.textContent = "▶";
    play.title = "Reproduzir este intervalo";
    play.addEventListener("click", () => {
      if (clip === editingClip) {
        seekClipEditor(editDraftStart);
        clipEditorPlayer.play().catch(() => {});
        return;
      }
      if (!clipEditorPlayer.paused) clipEditorPlayer.pause();
      setMarkingCollapsed(false);
      player.currentTime = clip.start;
      player.play();
    });

    let labelEl;
    if (renamingClipId === clip.id) {
      const input = document.createElement("input");
      input.type = "text";
      input.className = "clip-label-input";
      input.maxLength = 80;
      input.value = displayName;
      input.setAttribute("aria-label", "Novo nome do lance");
      let committed = false;
      const finishRename = (save) => {
        if (committed) return;
        committed = true;
        let changed = false;
        if (save) {
          const trimmed = input.value.trim();
          const nextName =
            !trimmed || (!clip.name && trimmed === displayName)
              ? null
              : trimmed;
          if (clip.name !== nextName) {
            clip.name = nextName;
            changed = true;
          }
        }
        renamingClipId = null;
        if (editingClip === clip) {
          $("#clip-editor-title").textContent =
            `Editar ${clipDisplayName(clip, clips.indexOf(clip))}`;
        }
        renderClips();
        if (changed) scheduleSaveMarkings();
      };
      input.addEventListener("keydown", (event) => {
        event.stopPropagation();
        if (event.key === "Enter") {
          event.preventDefault();
          finishRename(true);
        } else if (event.key === "Escape") {
          event.preventDefault();
          finishRename(false);
        }
      });
      input.addEventListener("keyup", (event) => event.stopPropagation());
      input.addEventListener("blur", () => finishRename(true));
      labelEl = input;
      inputToFocus = input;
    } else {
      const label = document.createElement("span");
      label.className = "clip-label";
      label.textContent = displayName;
      label.title = `${displayName} (clique para editar o nome)`;
      label.addEventListener("click", (event) => {
        event.stopPropagation();
        renamingClipId = clip.id;
        renderClips();
      });
      labelEl = label;
    }

    const tag = document.createElement("span");
    tag.className = "clip-tag";
    tag.textContent = "sugerido";
    tag.hidden = !clip.auto;

    const time = document.createElement("span");
    time.className = "clip-time";
    time.textContent = `${formatTime(clip.start)} — ${formatTime(clip.end)} · ${formatTime(clip.end - clip.start)}`;

    const actions = document.createElement("div");
    actions.className = "clip-actions";

    const edit = document.createElement("button");
    edit.type = "button";
    edit.className = "clip-icon-btn clip-edit";
    edit.disabled = locked;
    edit.title = locked
      ? "Este lance está sendo exportado no momento"
      : "Editar início e fim deste lance";
    edit.setAttribute("aria-label", `Editar ${displayName}`);
    edit.append(createPencilIcon());
    edit.addEventListener("click", () => {
      if (locked) return;
      openClipEditor(clip);
    });

    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "clip-icon-btn clip-delete";
    remove.disabled = locked;
    remove.title = locked
      ? "Este lance está sendo exportado no momento"
      : "Remover este lance";
    remove.setAttribute("aria-label", `Remover ${displayName}`);
    remove.append(createCloseIcon());
    remove.addEventListener("click", () => {
      if (locked) return;
      const removed = clips.splice(index, 1)[0];
      selectedClipIds.delete(removed.id);
      if (clips.length === 0) {
        hasCustomClipOrder = false;
        if (selectionMode) {
          selectionMode = false;
          selectedClipIds.clear();
        }
      }
      scheduleSaveMarkings();
      if (removed === editingClip) {
        closeClipEditor();
        return;
      }
      if (editingClip) {
        const knownDuration =
          mediaDuration ||
          (Number.isFinite(player.duration)
            ? player.duration
            : editingClip.end + 30);
        const win = computeClipEditWindow(clips, editingClip, knownDuration);
        editWinStart = win.winStart;
        editWinEnd = win.winEnd;
        editDraftStart = Math.max(editWinStart, editDraftStart);
        editDraftEnd = Math.min(editWinEnd, editDraftEnd);
        renderClipTrimUI();
      }
      renderClips();
    });

    actions.append(edit, remove);
    item.append(dragHandle, play, labelEl, tag, time, actions);
    list.append(item);
  });

  if (inputToFocus) {
    queueMicrotask(() => {
      inputToFocus.focus();
      inputToFocus.select();
    });
  }
  updateExportButtonsUI();
}

clipEditorPlayer.addEventListener("click", toggleClipEditorPlay);
$("#clip-editor-play").addEventListener("click", (event) => {
  toggleClipEditorPlay();
  event.currentTarget.blur();
});
clipEditorPlayer.addEventListener("play", renderClipTrimUI);
clipEditorPlayer.addEventListener("pause", renderClipTrimUI);
clipEditorPlayer.addEventListener("timeupdate", () => {
  if (!editingClip) return;
  if (clipEditorPlayer.currentTime < editWinStart) {
    clipEditorPlayer.currentTime = editWinStart;
  } else if (clipEditorPlayer.currentTime >= editWinEnd) {
    clipEditorPlayer.pause();
    clipEditorPlayer.currentTime = editWinEnd;
  }
  renderClipTrimUI();
});

function timeFromTrimPointer(clientX) {
  const rect = $("#clip-trim-bar").getBoundingClientRect();
  const frac = Math.min(
    1,
    Math.max(0, (clientX - rect.left) / Math.max(1, rect.width)),
  );
  return editWinStart + frac * (editWinEnd - editWinStart);
}

function applyTrimDrag(clientX) {
  if (!editingClip || !activeTrimDrag) return;
  const target = timeFromTrimPointer(clientX);
  if (activeTrimDrag === "start") {
    editDraftStart = Math.min(
      target,
      editDraftEnd - CLIP_MIN_DURATION_SECONDS,
    );
    editDraftStart = Math.max(editWinStart, editDraftStart);
    clipEditorPlayer.currentTime = editDraftStart;
  } else if (activeTrimDrag === "end") {
    editDraftEnd = Math.max(
      target,
      editDraftStart + CLIP_MIN_DURATION_SECONDS,
    );
    editDraftEnd = Math.min(editWinEnd, editDraftEnd);
    clipEditorPlayer.currentTime = editDraftEnd;
  } else {
    clipEditorPlayer.currentTime = target;
  }
  renderClipTrimUI();
}

$("#clip-trim-handle-start").addEventListener("pointerdown", (event) => {
  if (!editingClip) return;
  event.preventDefault();
  event.stopPropagation();
  activeTrimDrag = "start";
  clipEditorPlayer.pause();
  event.currentTarget.classList.add("dragging");
  $("#clip-trim-bar").setPointerCapture(event.pointerId);
});

$("#clip-trim-handle-end").addEventListener("pointerdown", (event) => {
  if (!editingClip) return;
  event.preventDefault();
  event.stopPropagation();
  activeTrimDrag = "end";
  clipEditorPlayer.pause();
  event.currentTarget.classList.add("dragging");
  $("#clip-trim-bar").setPointerCapture(event.pointerId);
});

$("#clip-trim-bar").addEventListener("pointerdown", (event) => {
  if (!editingClip || event.target.closest(".clip-trim-handle")) return;
  event.preventDefault();
  activeTrimDrag = "seek";
  $("#clip-trim-bar").setPointerCapture(event.pointerId);
  applyTrimDrag(event.clientX);
});

$("#clip-trim-bar").addEventListener("pointermove", (event) => {
  if (!activeTrimDrag) return;
  applyTrimDrag(event.clientX);
});

function stopTrimDrag() {
  if (!activeTrimDrag) return;
  activeTrimDrag = null;
  $("#clip-trim-handle-start").classList.remove("dragging");
  $("#clip-trim-handle-end").classList.remove("dragging");
}
$("#clip-trim-bar").addEventListener("pointerup", stopTrimDrag);
$("#clip-trim-bar").addEventListener("pointercancel", stopTrimDrag);

function nudgeTrimHandle(edge, event) {
  if (!editingClip || (event.key !== "ArrowLeft" && event.key !== "ArrowRight"))
    return;
  event.preventDefault();
  event.stopPropagation();
  const step = (event.shiftKey ? 0.5 : 1.0) * (event.key === "ArrowRight" ? 1 : -1);
  clipEditorPlayer.pause();
  if (edge === "start") {
    editDraftStart = Math.max(
      editWinStart,
      Math.min(editDraftEnd - CLIP_MIN_DURATION_SECONDS, editDraftStart + step),
    );
    clipEditorPlayer.currentTime = editDraftStart;
  } else {
    editDraftEnd = Math.min(
      editWinEnd,
      Math.max(editDraftStart + CLIP_MIN_DURATION_SECONDS, editDraftEnd + step),
    );
    clipEditorPlayer.currentTime = editDraftEnd;
  }
  renderClipTrimUI();
}
$("#clip-trim-handle-start").addEventListener("keydown", (e) =>
  nudgeTrimHandle("start", e),
);
$("#clip-trim-handle-end").addEventListener("keydown", (e) =>
  nudgeTrimHandle("end", e),
);

$("#clip-editor-cancel").addEventListener("click", closeClipEditor);
$("#clip-editor-confirm").addEventListener("click", () => {
  if (!editingClip) return;
  editingClip.start = Number(editDraftStart.toFixed(2));
  editingClip.end = Number(editDraftEnd.toFixed(2));
  sortClipsIfDefault();
  closeClipEditor();
  scheduleSaveMarkings();
});

// Depois de um clique nos controles nativos do player, o teclado passa a valer só para eles
// (as setas pulam outro valor e I, O e espaço deixam de funcionar). Tirar o foco do player
// devolve os atalhos do app.
player.addEventListener("focus", () => player.blur());

player.addEventListener("timeupdate", () => {
  $("#current-time").textContent = formatTime(player.currentTime);
  if (Number.isFinite(player.duration) && player.duration > 0)
    $("#seek").value = Math.round(
      (player.currentTime / player.duration) * 1000,
    );
});
$("#seek").addEventListener("input", (event) => {
  if (Number.isFinite(player.duration))
    player.currentTime = (Number(event.target.value) / 1000) * player.duration;
});
function isShortcutInput(target) {
  // A barra de progresso (input range) fica de fora: depois de clicar nela, os atalhos
  // continuam valendo e as setas não movem a barra por conta própria.
  return (
    target instanceof Element &&
    target.matches(
      'input:not([type="range"]),textarea,select,button,[contenteditable="true"]',
    )
  );
}

function handlePlayerShortcut(event) {
  if (!mediaId) return;
  if (
    event.target instanceof Element &&
    event.target.closest(".clip-label-input")
  ) {
    return;
  }
  if (editingClip) {
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      if (event.type === "keydown") closeClipEditor();
      return;
    }
    if (event.target instanceof Element && event.target.closest(".clip-trim-handle"))
      return;
    if (isShortcutInput(event.target)) return;
    const isNav =
      event.code === "Space" ||
      event.key === "ArrowLeft" ||
      event.key === "ArrowRight";
    if (!isNav) return;
    event.preventDefault();
    event.stopPropagation();
    event.stopImmediatePropagation();
    if (event.type === "keyup" || event.repeat) return;
    if (event.code === "Space") {
      toggleClipEditorPlay();
    } else if (event.key === "ArrowLeft") {
      clipEditorPlayer.currentTime = Math.max(
        editWinStart,
        clipEditorPlayer.currentTime - 5,
      );
      renderClipTrimUI();
    } else if (event.key === "ArrowRight") {
      clipEditorPlayer.currentTime = Math.min(
        editWinEnd,
        clipEditorPlayer.currentTime + 5,
      );
      renderClipTrimUI();
    }
    return;
  }
  if (isShortcutInput(event.target)) return;
  const isPlayerShortcut =
    event.code === "Space" ||
    event.key === "ArrowLeft" ||
    event.key === "ArrowRight" ||
    event.key.toLowerCase() === "i" ||
    event.key.toLowerCase() === "o";
  if (!isPlayerShortcut) return;

  // Capture before native video controls so they don't also seek or toggle
  // playback on keydown/keyup when the player has focus.
  event.preventDefault();
  event.stopPropagation();
  event.stopImmediatePropagation();

  if (event.type === "keyup" || event.repeat) return;
  if (event.code === "Space") {
    if (player.paused) player.play().catch(() => {});
    else player.pause();
  } else if (event.key === "ArrowLeft") {
    player.currentTime = Math.max(0, player.currentTime - 5);
  } else if (event.key === "ArrowRight") {
    player.currentTime = Math.min(
      player.duration || Infinity,
      player.currentTime + 5,
    );
  } else if (event.key.toLowerCase() === "i") {
    markStart();
  } else if (event.key.toLowerCase() === "o") {
    markEnd();
  }
}

window.addEventListener("keydown", handlePlayerShortcut, { capture: true });
window.addEventListener("keyup", handlePlayerShortcut, { capture: true });

async function pollJob(jobId, onProgress, onDone) {
  while (true) {
    const job = await readError(await fetch(`/api/jobs/${jobId}`));
    onProgress(job);
    if (job.status === "error")
      throw new Error(
        job.detail ? `${job.message} ${job.detail}` : job.message,
      );
    if (job.status === "done") {
      onDone(job);
      return job;
    }
    await new Promise((resolve) => setTimeout(resolve, 1200));
  }
}

function renderExports() {
  const panel = $("#exports-panel");
  const list = $("#exports-list");
  if (!panel || !list) return;
  list.replaceChildren();
  $("#exports-count").textContent = recentExports.length;
  panel.classList.toggle("hidden", recentExports.length === 0);

  recentExports.forEach((exp, index) => {
    const item = document.createElement("li");
    item.className = "export-item";

    const num = document.createElement("span");
    num.className = "export-index";
    num.textContent = String(index + 1);

    const name = document.createElement("span");
    name.className = "export-name";
    name.textContent = exp.name;
    name.title = exp.name;

    const size = document.createElement("span");
    size.className = "export-size";
    size.textContent = exp.size;

    const actions = document.createElement("div");
    actions.className = "export-item-actions";

    const downloadLink = document.createElement("a");
    downloadLink.className = "clip-icon-btn export-download";
    downloadLink.href = exp.download_url;
    downloadLink.download = exp.name;
    downloadLink.title = `Baixar ${exp.name}`;
    downloadLink.setAttribute("aria-label", `Baixar ${exp.name}`);
    downloadLink.append(createDownloadIcon());

    const removeBtn = document.createElement("button");
    removeBtn.type = "button";
    removeBtn.className = "clip-icon-btn clip-delete";
    removeBtn.title = `Excluir ${exp.name}`;
    removeBtn.setAttribute("aria-label", `Excluir ${exp.name}`);
    removeBtn.append(createTrashIcon());
    removeBtn.addEventListener("click", async () => {
      const confirmed = window.confirm(
        `Deseja apagar "${exp.name}" permanentemente da pasta de exportações?`,
      );
      if (!confirmed) return;
      removeBtn.disabled = true;
      try {
        const data = await readError(
          await fetch(`/api/exports/${encodeURIComponent(exp.name)}`, {
            method: "DELETE",
          }),
        );
        recentExports = data.exports || [];
        renderExports();
        refreshMaintenance();
      } catch (error) {
        clearExportStatusTimer();
        setStatus($("#export-status"), error.message, "error");
        removeBtn.disabled = false;
      }
    });

    actions.append(downloadLink, removeBtn);
    item.append(num, name, size, actions);
    list.append(item);
  });
}

async function refreshExports() {
  try {
    const data = await readError(await fetch("/api/exports"));
    recentExports = data.exports || [];
    renderExports();
  } catch {
    // Mantém o estado visual atual caso a leitura falhe pontualmente
  }
}

$("#select-clips-button").addEventListener("click", (event) => {
  if (busy) return;
  if (selectionMode) {
    selectionMode = false;
    selectedClipIds.clear();
  } else {
    selectionMode = true;
    selectedClipIds.clear();
  }
  renderClips();
  event.currentTarget.blur();
});

$("#export-button").addEventListener("click", async () => {
  const targetClips = resolveClipsToExport(
    clips,
    selectionMode,
    selectedClipIds,
  );
  if (!targetClips.length || busy) return;

  if (editingClip && targetClips.some((clip) => clip.id === editingClip.id)) {
    closeClipEditor();
  }
  const segmentsPayload = targetClips.map((clip) => ({
    start: clip.start,
    end: clip.end,
  }));
  exportingClipIds = new Set(targetClips.map((clip) => clip.id));
  selectionMode = false;
  selectedClipIds.clear();
  busy = true;
  renderClips();
  clearExportStatusTimer();
  setStatus($("#export-status"), "Preparando os cortes no FFmpeg…", "working");
  try {
    const { job_id } = await readError(
      await fetch("/api/export", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          media_id: mediaId,
          segments: segmentsPayload,
          margin: $("#margin").value,
          resolution: $("#resolution").value,
        }),
      }),
    );
    await pollJob(
      job_id,
      (job) => {
        clearExportStatusTimer();
        setStatus(
          $("#export-status"),
          job.message,
          job.status === "error" ? "error" : "working",
        );
      },
      async (job) => {
        showTransientExportNotice(
          `Vídeo "${job.name}" pronto e disponível para baixar abaixo.`,
        );
        await refreshExports();
      },
    );
  } catch (error) {
    clearExportStatusTimer();
    setStatus($("#export-status"), error.message, "error");
  } finally {
    busy = false;
    exportingClipIds.clear();
    renderClips();
    refreshExports();
    refreshMaintenance();
  }
});

// ---- Sugestão automática (Fase 2) ----
function medianChannel(values) {
  const sorted = [...values].sort((a, b) => a - b);
  return sorted[Math.floor(sorted.length / 2)] || 0;
}

function samplePlayerColor(event) {
  if (!player.videoWidth || !player.videoHeight) return null;
  const rect = player.getBoundingClientRect();
  // Ignora cliques na barra inferior de controles nativos do player.
  if (event.clientY > rect.bottom - 44) return null;
  const videoRatio = player.videoWidth / player.videoHeight;
  const boxRatio = rect.width / rect.height;
  let drawW = rect.width;
  let drawH = rect.height;
  let offsetX = 0;
  let offsetY = 0;
  if (boxRatio > videoRatio) {
    drawW = rect.height * videoRatio;
    offsetX = (rect.width - drawW) / 2;
  } else {
    drawH = rect.width / videoRatio;
    offsetY = (rect.height - drawH) / 2;
  }
  const relX = (event.clientX - rect.left - offsetX) / drawW;
  const relY = (event.clientY - rect.top - offsetY) / drawH;
  if (relX < 0 || relX > 1 || relY < 0 || relY > 1) return null;

  const canvas = document.createElement("canvas");
  const scale = Math.min(1, 854 / player.videoWidth);
  canvas.width = Math.max(1, Math.round(player.videoWidth * scale));
  canvas.height = Math.max(1, Math.round(player.videoHeight * scale));
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  ctx.drawImage(player, 0, 0, canvas.width, canvas.height);

  const cx = Math.min(canvas.width - 1, Math.max(0, Math.round(relX * canvas.width)));
  const cy = Math.min(canvas.height - 1, Math.max(0, Math.round(relY * canvas.height)));
  const x0 = Math.max(0, cx - 3);
  const y0 = Math.max(0, cy - 3);
  const w = Math.min(canvas.width - x0, 7);
  const h = Math.min(canvas.height - y0, 7);
  const pixels = ctx.getImageData(x0, y0, w, h).data;
  const rs = [];
  const gs = [];
  const bs = [];
  for (let i = 0; i < pixels.length; i += 4) {
    rs.push(pixels[i]);
    gs.push(pixels[i + 1]);
    bs.push(pixels[i + 2]);
  }
  return [medianChannel(rs), medianChannel(gs), medianChannel(bs)];
}

function setPickingShirt(active) {
  pickingShirt = Boolean(active);
  if (pickingShirt && !player.paused) player.pause();
  player.classList.toggle("picking-shirt", pickingShirt);
  const toggle = $("#pick-shirt-toggle");
  toggle.classList.toggle("active", pickingShirt);
  toggle.setAttribute("aria-pressed", String(pickingShirt));
  toggle.textContent = pickingShirt
    ? "Concluir seleção no vídeo"
    : "Clicar na camisa no vídeo";
  renderShirtPicks();
}

function renderShirtPicks() {
  const bar = $("#shirt-picker-bar");
  const swatches = $("#shirt-swatches");
  const hint = $("#pick-shirt-hint");
  const clear = $("#clear-shirt-picks");
  const hasPicks = pickedShirtColors.length > 0;
  bar.classList.toggle("hidden", !pickingShirt && !hasPicks);
  hint.hidden = !pickingShirt && hasPicks;
  clear.hidden = !hasPicks;
  clear.classList.toggle("hidden", !hasPicks);
  swatches.replaceChildren();
  pickedShirtColors.forEach((rgb, index) => {
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "shirt-swatch";
    chip.style.backgroundColor = `rgb(${rgb[0]}, ${rgb[1]}, ${rgb[2]})`;
    chip.title = `Amostra ${index + 1} (clique para remover)`;
    chip.textContent = "×";
    chip.addEventListener("click", () => {
      pickedShirtColors.splice(index, 1);
      autoResult = null;
      renderShirtPicks();
    });
    swatches.append(chip);
  });
  if (hasPicks && !pickingShirt) {
    const note = document.createElement("span");
    note.className = "shirt-swatch-note";
    note.textContent = `${pickedShirtColors.length} amostra(s) clicada(s) — têm prioridade sobre "Meu time veste"`;
    swatches.append(note);
  }
}

$("#pick-shirt-toggle").addEventListener("click", (event) => {
  if (!mediaId) return;
  setPickingShirt(!pickingShirt);
  event.currentTarget.blur();
});

$("#clear-shirt-picks").addEventListener("click", (event) => {
  pickedShirtColors = [];
  autoResult = null;
  renderShirtPicks();
  event.currentTarget.blur();
});

player.addEventListener(
  "click",
  (event) => {
    if (!pickingShirt || !mediaId) return;
    const rgb = samplePlayerColor(event);
    if (!rgb) return;
    event.preventDefault();
    event.stopPropagation();
    if (pickedShirtColors.length >= 10) pickedShirtColors.shift();
    pickedShirtColors.push(rgb);
    autoResult = null;
    renderShirtPicks();
  },
  { capture: true },
);

function shirtConfigKey(shirt, shirtColors) {
  if (shirtColors.length) {
    return "clicks:" + shirtColors.map((c) => c.join(",")).join(";");
  }
  return `select:${shirt}`;
}

function addSuggestedClips(kind, suggestions) {
  let added = 0;
  for (const item of suggestions[kind] || []) {
    // Não repete um trecho que já está na lista (por exemplo, ao pedir a sugestão duas vezes).
    if (clips.some((clip) => clip.start < item.end && item.start < clip.end))
      continue;
    clips.push(createClip({ start: item.start, end: item.end, auto: true }));
    added += 1;
  }
  sortClipsIfDefault();
  renderClips();
  if (added > 0) scheduleSaveMarkings();
  return added;
}

$("#auto-button").addEventListener("click", async () => {
  if (!mediaId) return;
  setPickingShirt(false);
  const button = $("#auto-button");
  const status = $("#auto-status");
  const analyzed = mediaId;
  const shirt = $("#auto-shirt").value;
  const shirtColors = pickedShirtColors.map((c) => [...c]);
  const shirtKey = shirtConfigKey(shirt, shirtColors);
  const kind = $("#auto-kind").value;
  const periods = analysisPeriods.map((period) => ({ ...period }));
  const periodsKey = analysisPeriodsKey(periods);
  button.disabled = true;
  button.blur(); // devolve os atalhos do teclado (I, O, espaço, setas) ao player
  try {
    // A análise é a parte lenta e serve para ataques e defesas. Se já foi feita para este
    // vídeo e esta cor de camisa, só reaproveita o resultado.
    if (
      !autoResult ||
      autoResult.mediaId !== analyzed ||
      autoResult.shirtKey !== shirtKey ||
      autoResult.periodsKey !== periodsKey
    ) {
      setStatus(status, "Iniciando a análise…", "working");
      const { job_id } = await readError(
        await fetch("/api/suggest", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            media_id: analyzed,
            shirt,
            shirt_colors: shirtColors,
            periods,
          }),
        }),
      );
      const job = await pollJob(
        job_id,
        (job) =>
          setStatus(
            status,
            job.message,
            job.status === "error" ? "error" : "working",
          ),
        () => {},
      );
      autoResult = {
        mediaId: analyzed,
        shirtKey,
        periodsKey,
        suggestions: job.suggestions,
        warnings: job.warnings || [],
      };
    }
    if (mediaId !== analyzed) return; // a pessoa trocou de vídeo durante a análise
    if (analysisPeriodsKey() !== periodsKey) {
      setStatus(
        status,
        "Os períodos foram alterados durante a análise. Clique em sugerir novamente.",
        "working",
      );
      return;
    }
    const found = (autoResult.suggestions[kind] || []).length;
    const added = addSuggestedClips(kind, autoResult.suggestions);
    const name = kind === "ataque" ? "ataque(s)" : "defesa(s)";
    const warnings = autoResult.warnings || [];
    const warnSuffix = warnings.length ? ` Aviso: ${warnings.join(" ")}` : "";
    if (added) {
      setStatus(
        status,
        `${added} ${name} sugerido(s) e adicionado(s) à lista. Confira cada um no ▶ antes de exportar.${warnSuffix}`,
        warnings.length ? "working" : "success",
      );
    } else if (found) {
      setStatus(
        status,
        `Os ${found} ${name} encontrado(s) já estão na lista.${warnSuffix}`,
        warnings.length ? "working" : "success",
      );
    } else if (warnings.length) {
      setStatus(
        status,
        `Não encontrei ${name} neste trecho. ${warnings.join(" ")}`,
        "error",
      );
    } else {
      setStatus(
        status,
        `Não encontrei ${name} neste vídeo. Confira se a cor da camisa está certa.`,
        "error",
      );
    }
  } catch (error) {
    setStatus(status, error.message, "error");
  } finally {
    button.disabled = false;
  }
});

// Tira o foco do seletor para os atalhos I, O, espaço e setas voltarem a funcionar.
$("#resolution").addEventListener("change", (event) => event.target.blur());
$("#auto-shirt").addEventListener("change", (event) => {
  autoResult = null;
  if (pickedShirtColors.length) {
    setStatus(
      $("#auto-status"),
      `Você ainda tem ${pickedShirtColors.length} amostra(s) clicada(s) no vídeo (têm prioridade). Clique em "Limpar amostras" se quiser usar só o seletor.`,
      "working",
    );
  }
  event.target.blur();
});
$("#auto-kind").addEventListener("change", (event) => event.target.blur());

$("#change-video").addEventListener("click", () => {
  if (saveMarkingsTimer !== null) {
    persistMarkingsNow(false);
  }
  player.pause();
  player.removeAttribute("src");
  player.load();
  clipEditorPlayer.pause();
  clipEditorPlayer.removeAttribute("src");
  clipEditorPlayer.removeAttribute("data-media-id");
  clipEditorPlayer.load();
  mediaId = null;
  mediaDuration = 0;
  currentVideoKey = null;
  currentVideoName = null;
  clips = [];
  hasCustomClipOrder = false;
  selectionMode = false;
  selectedClipIds.clear();
  renamingClipId = null;
  activeReorder = null;
  closeClipEditor();
  resetPendingMark();
  markingMode = "clip";
  analysisPeriods = [];
  autoResult = null;
  pickedShirtColors = [];
  setPickingShirt(false);
  renderShirtPicks();
  setStatus($("#auto-status"), "", "");
  renderAnalysisPeriods();
  updateMarkingMode();
  $("#editor").classList.add("hidden");
  $(".shell").classList.remove("editor-layout");
  setSourceCollapsed(false);
  $("#video-file").value = "";
  $("#file-name").textContent = "Nenhum arquivo selecionado";
  window.scrollTo({ top: 0, behavior: "smooth" });
});

// ---- Manutenção: versão do yt-dlp, atualização e limpeza ----
async function refreshMaintenance() {
  try {
    const data = await readError(await fetch("/api/maintenance"));
    $("#ytdlp-version").textContent =
      `yt-dlp ${data.ytdlp_version} · ${data.used} em uso`;
  } catch {
    $("#ytdlp-version").textContent = "";
  }
}

async function runMaintenance(button, start) {
  const status = $("#maintenance-status");
  button.disabled = true;
  try {
    await start(status);
  } catch (error) {
    setStatus(status, error.message, "error");
  } finally {
    button.disabled = false;
    refreshMaintenance();
  }
}

$("#update-ytdlp").addEventListener("click", (event) =>
  runMaintenance(event.currentTarget, async (status) => {
    setStatus(status, "Procurando atualização do yt-dlp…", "working");
    const { job_id } = await readError(
      await fetch("/api/update-ytdlp", { method: "POST" }),
    );
    await pollJob(
      job_id,
      (job) =>
        setStatus(
          status,
          job.message,
          job.status === "error" ? "error" : "working",
        ),
      (job) => setStatus(status, job.message, "success"),
    );
  }),
);

$("#cleanup").addEventListener("click", (event) => {
  const message =
    "Apagar os vídeos baixados do YouTube, os arquivos temporários e os vídeos exportados? " +
    "Exportações que você ainda não baixou serão perdidas. " +
    "O vídeo aberto agora e os arquivos escolhidos no seu computador não serão apagados.";
  if (!window.confirm(message)) return;
  runMaintenance(event.currentTarget, async (status) => {
    const result = await readError(
      await fetch("/api/cleanup", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ keep_media_id: mediaId }),
      }),
    );
    setStatus(
      status,
      `Limpeza concluída: ${result.removed} item(ns), ${result.freed} liberados.`,
      "success",
    );
    await refreshExports();
  });
});

let latestUpdateVersion = null;

function readDismissedUpdateVersion() {
  try {
    return window.sessionStorage.getItem(UPDATE_DISMISS_STORAGE_KEY);
  } catch {
    return null;
  }
}

function saveDismissedUpdateVersion(version) {
  try {
    if (version) {
      window.sessionStorage.setItem(UPDATE_DISMISS_STORAGE_KEY, version);
    }
  } catch {
    // Ignora caso sessionStorage não esteja disponível
  }
}

function applyUpdateBanner(data) {
  const banner = $("#update-banner");
  const textEl = $("#update-banner-text");
  const linkEl = $("#update-banner-link");
  if (!banner || !textEl || !linkEl) return;

  const state = resolveUpdateBannerState(data, readDismissedUpdateVersion());
  latestUpdateVersion = state.version;
  if (!state.visible) {
    banner.classList.add("hidden");
    return;
  }
  textEl.textContent = state.message;
  linkEl.href = state.href;
  banner.classList.remove("hidden");
}

async function checkAppUpdate() {
  try {
    const response = await fetch("/api/version-check", { cache: "no-store" });
    if (!response.ok) return;
    const data = await response.json();
    applyUpdateBanner(data);
  } catch {
    // Falha silenciosa sem internet ou erro de rede
  }
}

const updateDismissButton = $("#update-banner-dismiss");
if (updateDismissButton) {
  updateDismissButton.addEventListener("click", () => {
    const banner = $("#update-banner");
    if (banner) banner.classList.add("hidden");
    saveDismissedUpdateVersion(latestUpdateVersion);
  });
}

refreshMaintenance();
refreshExports();
checkAppUpdate();
