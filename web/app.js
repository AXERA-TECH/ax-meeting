const $ = (id) => document.getElementById(id);

const fileInput = $("fileInput");
const fileName = $("fileName");
const numSpeakers = $("numSpeakers");
const startBtn = $("startBtn");
const clearBtn = $("clearBtn");
const exportBtn = $("exportBtn");
const summaryBtn = $("summaryBtn");
const transcriptEl = $("transcript");
const transcriptMeta = $("transcriptMeta");
const metaEl = $("meta");
const tabTranscript = $("tabTranscript");
const tabSummary = $("tabSummary");
const viewTranscript = $("viewTranscript");
const viewSummary = $("viewSummary");
const summaryBody = $("summaryBody");
const summaryMeta = $("summaryMeta");
const summaryInfo = $("summaryInfo");
const summaryBadge = $("summaryBadge");
const copySummaryBtn = $("copySummaryBtn");
const exportSummaryBtn = $("exportSummaryBtn");
const exportFullBtn = $("exportFullBtn");
const exportSrtBtn = $("exportSrtBtn");
const subtitleStage = $("subtitleStage");
const subtitleLines = $("subtitleLines");
const subtitleToggleBtn = $("subtitleToggleBtn");
const tabDevice = $("tabDevice");
const tabHistory = $("tabHistory");
const viewDevice = $("viewDevice");
const viewHistory = $("viewHistory");
const deviceMeta = $("deviceMeta");
const deviceGrid = $("deviceGrid");
const historyMeta = $("historyMeta");
const historyList = $("historyList");
const refreshHistoryBtn = $("refreshHistoryBtn");
let deviceData = null;
const progressFill = $("progressFill");
const progressText = $("progressText");
const statusText = $("statusText");
const mossChip = $("mossChip");
const asrChip = $("asrChip");
const llmChip = $("llmChip");
const toastEl = $("toast");

const SPEAKER_COLORS = ["#4fd6ff", "#29f5c2", "#ffd479", "#ff8fb1", "#b9a6ff", "#8cfd8c", "#ffb36b", "#7dd3fc"];
let selectedFile = null;
let pollTimer = null;
let currentJobId = null;
let currentDuration = 0;
let lastResult = null;
let lastPartialKey = "";
let transcriptRendered = false;
let renderedAsrCount = 0;
let lastSummary = "";
let lastSummaryResult = null;
let subtitleEnabled = true;
let subtitleQueue = [];
let speakerOrder = [];

function toast(message, isError = false) {
  toastEl.textContent = message;
  toastEl.className = "toast show" + (isError ? " error" : "");
  clearTimeout(toast._timer);
  toast._timer = setTimeout(() => { toastEl.className = "toast"; }, 3200);
}

function fmtDuration(seconds) {
  seconds = Math.max(0, Math.round(seconds || 0));
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = seconds % 60;
  if (h > 0) return `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

function fmtTime(seconds) { return fmtDuration(seconds); }

function speakerColor(index) {
  return SPEAKER_COLORS[index % SPEAKER_COLORS.length];
}

function resetPipeline() {
  for (const id of ["nodeUpload", "nodeAsr", "nodeSpk", "nodeAlign", "nodeSummary"]) {
    $(id).classList.remove("active", "done");
  }
  for (const id of ["wire1", "wire2", "wire3", "wire4"]) {
    $(id).classList.remove("active", "done");
  }
}

function setStage(stage, progress, message) {
  const p = Math.max(0, Math.min(100, progress || 0));
  progressFill.style.width = p + "%";
  progressText.textContent = `${message || stage} · ${p}%`;

  resetPipeline();
  if (stage === "moss") {
    $("nodeUpload").classList.add("done");
    $("wire1").classList.add("done");
    $("nodeAsr").classList.add("active");
    $("wire2").classList.add("active");
    $("nodeSpk").classList.add("active");
    $("wire3").classList.add("active");
    return;
  }

  const order = ["upload", "asr", "diarization", "align", "summary", "done"];
  const idx = order.indexOf(stage);
  const doneThrough = (name) => {
    const target = order.indexOf(name);
    return idx >= 0 && target >= 0 && target < idx;
  };

  $("nodeUpload").classList.toggle("done", stage !== "upload");
  $("nodeUpload").classList.toggle("active", stage === "upload");
  $("nodeAsr").classList.toggle("done", doneThrough("asr"));
  $("nodeAsr").classList.toggle("active", stage === "asr");
  $("nodeSpk").classList.toggle("done", doneThrough("diarization"));
  $("nodeSpk").classList.toggle("active", stage === "diarization");
  $("nodeAlign").classList.toggle("done", doneThrough("align"));
  $("nodeAlign").classList.toggle("active", stage === "align");
  $("nodeSummary").classList.toggle("done", stage === "done");
  $("nodeSummary").classList.toggle("active", stage === "summary");

  $("wire1").classList.toggle("done", stage !== "upload");
  $("wire1").classList.toggle("active", stage === "upload");
  $("wire2").classList.toggle("done", doneThrough("asr"));
  $("wire2").classList.toggle("active", stage === "asr");
  $("wire3").classList.toggle("done", doneThrough("diarization"));
  $("wire3").classList.toggle("active", stage === "diarization");
  $("wire4").classList.toggle("done", doneThrough("align"));
  $("wire4").classList.toggle("active", stage === "align");
}

function emptyTranscript() {
  transcriptEl.innerHTML = `
    <div class="empty">
      <div class="empty-logo">AM</div>
      <p>上传一段会议音频，实时查看转写，分析完成后生成会议纪要。</p>
      <p class="hint">支持 WAV / FLAC / OGG / MP3 / M4A / AAC / WEBM，单文件最大 200MB。</p>
    </div>`;
  transcriptMeta.textContent = "等待上传";
  exportBtn.disabled = true;
  exportSrtBtn.disabled = true;
}

function appendTurn({ speaker, start, text, color, live = false }) {
  const el = document.createElement("div");
  el.className = "turn" + (live ? " asr" : "");
  el.style.setProperty("--speaker", color || speakerColor(0));
  const badge = document.createElement("span");
  badge.className = "speaker";
  badge.textContent = speaker;
  const time = document.createElement("span");
  time.className = "time";
  time.textContent = `[${fmtTime(start)}]`;
  const body = document.createElement("div");
  body.className = "text";
  body.textContent = text;
  el.appendChild(badge);
  el.appendChild(time);
  el.appendChild(body);
  transcriptEl.appendChild(el);
}

function renderLiveASR(segments) {
  if (renderedAsrCount === 0) transcriptEl.innerHTML = "";
  for (let i = renderedAsrCount; i < segments.length; i++) {
    const seg = segments[i];
    appendTurn({
      speaker: "ASR",
      start: seg.start,
      text: seg.text,
      color: "#4fd6ff",
      live: true,
    });
  }
  renderedAsrCount = segments.length;
  transcriptMeta.textContent = `ASR 识别中 · ${segments.length} 段 · ${fmtDuration(currentDuration)}`;
  transcriptEl.scrollTop = transcriptEl.scrollHeight;
}

function renderTranscript(transcript, duration, scrollTop = true) {
  if (!transcript || transcript.length === 0) {
    transcriptEl.innerHTML = `<div class="empty"><p>没有识别到语音内容。</p></div>`;
    transcriptMeta.textContent = "0 段";
    exportBtn.disabled = true;
    exportSrtBtn.disabled = true;
    return;
  }
  const speakers = [...new Set(transcript.map((t) => t.speaker))];
  const speakerIndex = new Map(speakers.map((s, i) => [s, i]));
  transcriptEl.innerHTML = "";
  for (const turn of transcript) {
    appendTurn({
      speaker: turn.speaker,
      start: turn.start,
      text: turn.text,
      color: speakerColor(speakerIndex.get(turn.speaker) || 0),
    });
  }
  transcriptMeta.textContent = `${transcript.length} 段 · ${speakers.length} 位说话人 · ${fmtDuration(duration)}`;
  const hasExportable = !!(lastResult && lastResult.transcript && lastResult.transcript.length);
  exportBtn.disabled = !hasExportable;
  exportSrtBtn.disabled = !hasExportable;
  if (scrollTop) transcriptEl.scrollTop = 0;
}

function renderTranscriptWithTail(transcript, tail, duration, scrollBottom) {
  const speakers = [...new Set(transcript.map((t) => t.speaker))];
  const speakerIndex = new Map(speakers.map((s, i) => [s, i]));
  transcriptEl.innerHTML = "";
  for (const turn of transcript) {
    appendTurn({
      speaker: turn.speaker,
      start: turn.start,
      text: turn.text,
      color: speakerColor(speakerIndex.get(turn.speaker) || 0),
    });
  }
  for (const seg of tail) {
    appendTurn({
      speaker: "ASR",
      start: seg.start,
      text: seg.text,
      color: "#4fd6ff",
      live: true,
    });
  }
  transcriptMeta.textContent =
    `实时字幕 · ${transcript.length + tail.length} 段 · ` +
    `${speakers.length} 位说话人 · ${fmtDuration(duration)}`;
  const hasExportable = !!(lastResult && lastResult.transcript && lastResult.transcript.length);
  exportBtn.disabled = !hasExportable;
  exportSrtBtn.disabled = !hasExportable;
  if (scrollBottom) transcriptEl.scrollTop = transcriptEl.scrollHeight;
}

// ---------------------------------------------------------------------------
// Live subtitles
// ---------------------------------------------------------------------------
function colorForSpeaker(speaker) {
  if (!speakerOrder.includes(speaker)) speakerOrder.push(speaker);
  return speakerColor(speakerOrder.indexOf(speaker));
}

function renderSubtitleStage() {
  if (!subtitleQueue.length) {
    subtitleLines.innerHTML = `<div class="subtitle-empty">开始会议后，实时字幕会显示在这里</div>`;
    return;
  }
  const lines = subtitleQueue.slice(-3);
  subtitleLines.innerHTML = "";
  lines.forEach((seg, i) => {
    const el = document.createElement("div");
    el.className = "subtitle-line" + (i === lines.length - 1 ? " current" : "");
    el.style.setProperty("--speaker", colorForSpeaker(seg.speaker));
    const spk = document.createElement("span");
    spk.className = "spk";
    spk.textContent = seg.speaker;
    const txt = document.createElement("span");
    txt.className = "txt";
    txt.textContent = seg.text;
    const tm = document.createElement("span");
    tm.className = "tm";
    tm.textContent = fmtTime(seg.start || 0);
    el.appendChild(spk);
    el.appendChild(txt);
    el.appendChild(tm);
    subtitleLines.appendChild(el);
  });
}

function pushSubtitle(seg) {
  if (!seg || !seg.text) return;
  const speaker = seg.speaker || "ASR";
  const key = `${speaker}|${Math.round((seg.start || 0) * 10)}|${seg.text}`;
  const last = subtitleQueue[subtitleQueue.length - 1];
  if (last && last.key === key) return;
  const normalize = (text) => String(text || "").replace(/[\s，。,.!?！？、;；:：]/g, "");
  if (last && normalize(last.text) === normalize(seg.text)) {
    subtitleQueue[subtitleQueue.length - 1] = {
      speaker, text: seg.text, start: seg.start || 0, key,
    };
    renderSubtitleStage();
    return;
  }
  subtitleQueue.push({ speaker, text: seg.text, start: seg.start || 0, key });
  if (subtitleQueue.length > 8) subtitleQueue.shift();
  renderSubtitleStage();
  if (subtitleEnabled) subtitleStage.hidden = false;
}

function clearSubtitles() {
  subtitleQueue = [];
  speakerOrder = [];
  renderSubtitleStage();
}

function srtTimestamp(seconds) {
  const ms = Math.max(0, Math.round((Number(seconds) || 0) * 1000));
  const h = Math.floor(ms / 3600000);
  const m = Math.floor((ms % 3600000) / 60000);
  const s = Math.floor((ms % 60000) / 1000);
  const mil = ms % 1000;
  const pad = (n, w = 2) => String(n).padStart(w, "0");
  return `${pad(h)}:${pad(m)}:${pad(s)},${pad(mil, 3)}`;
}

function buildSrt(transcript) {
  const blocks = [];
  for (const t of transcript || []) {
    const text = String((t && t.text) || "").trim();
    if (!text) continue;
    const start = Number(t.start) || 0;
    const end = t.end != null && Number(t.end) > start ? Number(t.end) : start + 3;
    const speaker = t.speaker ? `${t.speaker}: ` : "";
    blocks.push(`${blocks.length + 1}\n${srtTimestamp(start)} --> ${srtTimestamp(end)}\n${speaker}${text}\n`);
  }
  return blocks.join("\n");
}

function downloadText(filename, content, mime) {
  const blob = new Blob([content], { type: mime });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  a.style.display = "none";
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 2000);
}

function renderMeta(result) {
  if (!result) { metaEl.innerHTML = ""; return; }
  const timings = result.timings || {};
  const warnings = result.warnings && result.warnings.length
    ? result.warnings.map((w) => `<div class="warn">⚠ ${escapeHtml(w)}</div>`).join("")
    : "";
  const timingParts = [];
  if (timings.moss) timingParts.push(`<b>MOSS：</b>${timings.moss.toFixed(1)}s`);
  if (timings.asr) timingParts.push(`<b>ASR：</b>${timings.asr.toFixed(1)}s`);
  if (timings.diarization) timingParts.push(`<b>说话人：</b>${timings.diarization.toFixed(1)}s`);
  timingParts.push(`<b>纪要：</b>${(timings.summary || 0).toFixed(1)}s`);
  const speakersText = (result.speakers || []).map((s) => escapeHtml(s)).join("、") || "—";
  metaEl.innerHTML = `
    <div><b>音频时长：</b>${fmtDuration(result.duration)}</div>
    <div><b>说话人：</b>${speakersText}</div>
    <div>${timingParts.join(" · ")}</div>
    ${warnings}`;
}

function escapeHtml(text) {
  return String(text || "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  }[ch]));
}

function renderMarkdownHtml(raw) {
  if (!raw || !raw.trim()) return "<p>（空）</p>";
  if (window.marked && window.DOMPurify) {
    return DOMPurify.sanitize(marked.parse(raw));
  }
  return `<pre>${escapeHtml(raw)}</pre>`;
}

function switchTab(name) {
  const isTranscript = name === "transcript";
  const isSummary = name === "summary";
  const isDevice = name === "device";
  const isHistory = name === "history";
  tabTranscript.classList.toggle("active", isTranscript);
  tabSummary.classList.toggle("active", isSummary);
  tabDevice.classList.toggle("active", isDevice);
  tabHistory.classList.toggle("active", isHistory);
  viewTranscript.classList.toggle("active", isTranscript);
  viewSummary.classList.toggle("active", isSummary);
  viewDevice.classList.toggle("active", isDevice);
  viewHistory.classList.toggle("active", isHistory);
  if (isSummary) renderSummaryView();
  if (isDevice) { renderDevice(); fetchDevice(); }
  if (isHistory) loadHistory();
}

function renderSummaryView() {
  if (lastSummary) {
    summaryBody.innerHTML = renderMarkdownHtml(lastSummary);
    if (lastSummaryResult) {
      const timings = lastSummaryResult.timings || {};
      summaryMeta.textContent =
        `时长 ${fmtDuration(lastSummaryResult.duration)} · ` +
        `说话人 ${(lastSummaryResult.speakers || []).length} 人 · ` +
        `纪要 ${(timings.summary || 0).toFixed(1)}s`;
      const warnings = lastSummaryResult.warnings && lastSummaryResult.warnings.length
        ? lastSummaryResult.warnings.map((w) => `<div class="warn">⚠ ${escapeHtml(w)}</div>`).join("")
        : "";
      summaryInfo.innerHTML = warnings;
    }
    copySummaryBtn.disabled = false;
    exportSummaryBtn.disabled = false;
  } else if (currentJobId) {
    summaryBody.innerHTML = `<div class="empty small"><p>纪要生成中…</p></div>`;
    summaryMeta.textContent = progressText.textContent;
    copySummaryBtn.disabled = true;
    exportSummaryBtn.disabled = true;
  } else {
    summaryBody.innerHTML = `<div class="empty small"><p>完成分析后在这里查看会议纪要。</p></div>`;
    summaryMeta.textContent = "分析完成后生成";
    copySummaryBtn.disabled = true;
    exportSummaryBtn.disabled = true;
  }
}

function enableSummary(jobId) {
  if (!jobId) return;
  summaryBtn.disabled = false;
  summaryBtn.onclick = () => switchTab("summary");
}

function renderPartial(job) {
  const partial = job.partial || {};
  if (!lastSummary && viewSummary.classList.contains("active")) {
    summaryMeta.textContent = progressText.textContent;
  }
  if (partial.summary && !lastSummary) {
    lastSummary = partial.summary;
    summaryBadge.hidden = false;
    if (viewSummary.classList.contains("active")) renderSummaryView();
  }
  if (partial.summary || job.status === "done") enableSummary(job.id);
  if (partial.transcript) {
    const tail = (partial.asr_segments || []).filter(
      (seg) => seg.start >= (partial.duration || 0) - 1.0
    );
    const lastTurn = partial.transcript[partial.transcript.length - 1];
    const key =
      `${partial.transcript.length}:${partial.duration || 0}:${tail.length}:` +
      `${tail.length ? tail[tail.length - 1].end : 0}:` +
      `${lastTurn ? lastTurn.speaker + lastTurn.start + lastTurn.text : ""}`;
    if (key !== lastPartialKey) {
      lastPartialKey = key;
      renderTranscriptWithTail(partial.transcript, tail, currentDuration, true);
      transcriptRendered = true;
    }
    if (partial.summary || job.status === "done") enableSummary(job.id);
    if (job.result) renderMeta(job.result);
    return;
  }
  if (partial.asr_segments && partial.asr_segments.length) {
    const key = `${partial.asr_segments.length}:${partial.asr_segments[partial.asr_segments.length - 1].end}`;
    if (key !== lastPartialKey) {
      lastPartialKey = key;
      renderLiveASR(partial.asr_segments);
    }
    return;
  }
  transcriptEl.innerHTML = `<div class="empty"><p>正在识别，请稍候…</p></div>`;
}

function renderDevice() {
  const d = deviceData || {};
  const load = d.load || {};
  const mem = d.mem || {};
  const cmm = d.cmm || {};
  const npu = d.npu || {};
  const zones = Array.isArray(d.zones) ? d.zones : [];
  const maxTemp = zones.length
    ? Math.max(...zones.map((z) => (z && z.c != null ? z.c : -Infinity)))
    : null;
  const gb = (kb) => ((kb || 0) / 1024 / 1024).toFixed(1);
  const cpuPct = d.cpu_percent ?? (d.cpu && d.cpu.percent) ?? null;
  deviceMeta.textContent = `更新于 ${new Date().toLocaleTimeString()}`;
  deviceGrid.innerHTML = `
    <div class="metric-card"><small>CPU Load (1/5/15)</small><b>${(load["1"] ?? 0).toFixed(2)} / ${(load["5"] ?? 0).toFixed(2)} / ${(load["15"] ?? 0).toFixed(2)}</b></div>
    <div class="metric-card"><small>CPU 利用率</small><b>${cpuPct != null ? Number(cpuPct).toFixed(1) + "%" : "—"}</b><span class="sub">${d.cpu_cores || 16} 核 · load ${(load["1"] ?? 0).toFixed(2)}</span></div>
    <div class="metric-card"><small>NPU 利用率</small><b>${npu.util_avg != null ? Number(npu.util_avg).toFixed(1) + "%" : "—"}</b><span class="sub">4 核共享</span></div>
    <div class="metric-card"><small>OS 内存</small><b>${gb(mem.used_kb)} GB</b><span class="sub">共 ${gb(mem.total_kb)} GB</span></div>
    <div class="metric-card"><small>CMM 内存</small><b>${gb(cmm.used_kb)} GB</b><span class="sub">共 ${gb(cmm.total_kb)} GB</span></div>
    <div class="metric-card"><small>SoC 温度</small><b>${maxTemp != null && isFinite(maxTemp) ? Number(maxTemp).toFixed(1) + "°C" : "—"}</b></div>
    <div class="metric-card"><small>DDR 带宽</small><b>${d.ddr && d.ddr.used_bw_gbps != null ? Number(d.ddr.used_bw_gbps).toFixed(1) + " GB/s" : "—"}</b></div>
  `;
}

async function fetchDevice() {
  try {
    const r = await fetch("/api/device", { cache: "no-store" });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    deviceData = await r.json();
    if (viewDevice.classList.contains("active")) renderDevice();
  } catch (e) {
    deviceMeta.textContent = "设备状态不可用";
  }
}

async function loadHistory() {
  try {
    const r = await fetch("/api/history", { cache: "no-store" });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const d = await r.json();
    const items = d.history || [];
    historyMeta.textContent = `${items.length} 条记录`;
    if (!items.length) {
      historyList.innerHTML = `<div class="empty small"><p>暂无历史记录</p></div>`;
      return;
    }
    historyList.innerHTML = "";
    for (const item of items) {
      const el = document.createElement("div");
      el.className = "history-item";
      const info = document.createElement("div");
      info.className = "info";
      const speakers = (item.speakers || []).map((s) => escapeHtml(s)).join("、") || "—";
      const when = item.created_at
        ? new Date(item.created_at * 1000).toLocaleString("zh-CN", { hour12: false })
        : "";
      info.innerHTML =
        `<b>${escapeHtml(item.filename || item.job_id || "会议")}</b>` +
        `<small>${escapeHtml(when)} · ${item.duration ? fmtDuration(item.duration) : ""} · ${speakers}` +
        `${item.summary_head ? " · " + escapeHtml(item.summary_head) : ""}</small>`;
      const actions = document.createElement("div");
      actions.className = "history-actions";
      const btn = document.createElement("button");
      btn.className = "ghost";
      btn.textContent = "加载";
      btn.onclick = () => loadHistoryItem(item.job_id);
      const delBtn = document.createElement("button");
      delBtn.className = "ghost danger-ghost";
      delBtn.textContent = "删除";
      delBtn.onclick = () => deleteHistoryItem(item.job_id, item.filename || item.job_id);
      actions.appendChild(btn);
      actions.appendChild(delBtn);
      el.appendChild(info);
      el.appendChild(actions);
      historyList.appendChild(el);
    }
  } catch (e) {
    historyMeta.textContent = "加载失败";
  }
}

async function loadHistoryItem(id) {
  try {
    const r = await fetch(`/api/history/${encodeURIComponent(id)}`, { cache: "no-store" });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const d = await r.json();
    lastResult = {
      filename: d.filename,
      duration: d.duration || 0,
      speakers: d.speakers || [],
      transcript: d.transcript || [],
      summary: d.summary || "",
      timings: d.timings || {},
      warnings: d.warnings || [],
    };
    lastSummary = d.summary || "";
    lastSummaryResult = lastResult;
    transcriptRendered = true;
    renderTranscript(lastResult.transcript, lastResult.duration, true);
    renderMeta(lastResult);
    summaryBadge.hidden = false;
    enableSummary(id);
    renderSummaryView();
    exportFullBtn.disabled = false;
    exportSrtBtn.disabled = false;
    subtitleStage.hidden = true;
    switchTab("transcript");
    toast("已加载历史记录");
  } catch (e) {
    toast(`加载失败：${e.message}`, true);
  }
}

async function deleteHistoryItem(id, label) {
  if (!confirm(`确定删除历史记录「${label}」吗？`)) return;
  try {
    const r = await fetch(`/api/history/${encodeURIComponent(id)}`, { method: "DELETE" });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    toast("已删除历史记录");
    loadHistory();
  } catch (e) {
    toast(`删除失败：${e.message}`, true);
  }
}

async function health() {
  try {
    const r = await fetch("/api/health", { cache: "no-store" });
    const d = await r.json();
    if (mossChip) {
      mossChip.hidden = d.use_moss === false;
      mossChip.classList.toggle("on", !!d.moss);
    }
    asrChip.classList.toggle("on", !!d.asr);
    llmChip.classList.toggle("on", !!d.llm);
    if (d.asr && d.llm && (!d.use_moss || d.moss)) {
      statusText.textContent = "服务就绪";
      statusText.style.color = "";
    } else if (d.asr && d.llm && d.use_moss && !d.moss) {
      statusText.textContent = "MOSS 离线（回退模式）";
      statusText.style.color = "var(--amber)";
    } else {
      statusText.textContent = "服务未就绪";
      statusText.style.color = "var(--danger)";
    }
  } catch (e) {
    if (mossChip) mossChip.classList.remove("on");
    asrChip.classList.remove("on");
    llmChip.classList.remove("on");
    statusText.textContent = "无法连接后端";
    statusText.style.color = "var(--danger)";
  }
}

async function startSampleJob(sample, speakers) {
  if (pollTimer) clearTimeout(pollTimer);
  lastPartialKey = "";
  transcriptRendered = false;
  renderedAsrCount = 0;
  lastSummary = "";
  lastSummaryResult = null;
  summaryBadge.hidden = true;
  summaryMeta.textContent = "分析完成后生成";
  summaryInfo.innerHTML = "";
  summaryBody.innerHTML = `<div class="empty small"><p>完成分析后在这里查看会议纪要。</p></div>`;
  copySummaryBtn.disabled = true;
  exportSummaryBtn.disabled = true;
  exportFullBtn.disabled = true;
  startBtn.disabled = true;
  summaryBtn.disabled = true;
  summaryBtn.onclick = null;
  exportBtn.disabled = true;
  exportSrtBtn.disabled = true;
  clearSubtitles();
  subtitleStage.hidden = true;
  transcriptEl.innerHTML = `<div class="empty"><p>正在加载示例并启动分析…</p></div>`;
  transcriptMeta.textContent = "启动中…";
  metaEl.innerHTML = "";
  if (speakers) numSpeakers.value = speakers;
  setStage("upload", 2, "准备示例音频");

  const form = new FormData();
  form.append("sample", sample);
  form.append("num_speakers", numSpeakers.value);
  try {
    const r = await fetch("/api/meetings/from-sample", { method: "POST", body: form });
    if (!r.ok) {
      const err = await r.json().catch(() => ({}));
      throw new Error(err.detail || `HTTP ${r.status}`);
    }
    const d = await r.json();
    currentJobId = d.job_id;
    currentDuration = d.duration || 0;
    toast(`已启动示例：${d.filename} · ${fmtDuration(d.duration)}`);
    setStage("asr", 8, "ASR 排队中");
    poll();
  } catch (e) {
    toast(`示例启动失败：${e.message}`, true);
    startBtn.disabled = !selectedFile;
    progressText.textContent = "启动失败";
  }
}

document.querySelectorAll("[data-sample]").forEach((btn) => {
  btn.addEventListener("click", () => {
    const sample = btn.dataset.sample.split("/").pop();
    startSampleJob(sample, btn.dataset.speakers);
  });
});

function uploadMeeting(form) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/meetings");
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) {
        const pct = Math.round((e.loaded / e.total) * 100);
        progressFill.style.width = pct + "%";
        progressText.textContent = `上传中 ${pct}%`;
      }
    };
    xhr.onload = () => {
      let data = {};
      try { data = JSON.parse(xhr.responseText || "{}"); } catch (e) { /* ignore */ }
      if (xhr.status >= 200 && xhr.status < 300) resolve(data);
      else reject(new Error(data.detail || `HTTP ${xhr.status}`));
    };
    xhr.onerror = () => reject(new Error("网络错误"));
    xhr.send(form);
  });
}

fileInput.addEventListener("change", () => {
  selectedFile = fileInput.files && fileInput.files[0];
  if (selectedFile) {
    fileName.textContent = `${selectedFile.name} · ${(selectedFile.size / 1024 / 1024).toFixed(1)} MB`;
    startBtn.disabled = false;
  } else {
    fileName.textContent = "选择音频文件…";
    startBtn.disabled = true;
  }
});

startBtn.addEventListener("click", async () => {
  if (!selectedFile) {
    toast("请先选择音频文件", true);
    return;
  }
  if (pollTimer) clearTimeout(pollTimer);
  lastPartialKey = "";
  transcriptRendered = false;
  renderedAsrCount = 0;
  lastSummary = "";
  lastSummaryResult = null;
  summaryBadge.hidden = true;
  summaryMeta.textContent = "分析完成后生成";
  summaryInfo.innerHTML = "";
  summaryBody.innerHTML = `<div class="empty small"><p>完成分析后在这里查看会议纪要。</p></div>`;
  copySummaryBtn.disabled = true;
  exportSummaryBtn.disabled = true;
  exportFullBtn.disabled = true;
  startBtn.disabled = true;
  summaryBtn.disabled = true;
  summaryBtn.onclick = null;
  exportBtn.disabled = true;
  exportSrtBtn.disabled = true;
  clearSubtitles();
  subtitleStage.hidden = true;
  transcriptEl.innerHTML = `<div class="empty"><p>正在上传并分析，请稍候…</p></div>`;
  transcriptMeta.textContent = "上传中…";
  metaEl.innerHTML = "";
  setStage("upload", 2, "上传音频");

  const form = new FormData();
  form.append("file", selectedFile);
  form.append("num_speakers", numSpeakers.value);

  try {
    const d = await uploadMeeting(form);
    currentJobId = d.job_id;
    currentDuration = d.duration || 0;
    toast(`已提交：${d.filename} · ${fmtDuration(d.duration)}`);
    setStage("asr", 8, "ASR 排队中");
    poll();
  } catch (e) {
    toast(`提交失败：${e.message}`, true);
    startBtn.disabled = false;
    progressText.textContent = "提交失败";
  }
});

async function poll() {
  if (!currentJobId) return;
  try {
    const r = await fetch(`/api/meetings/${currentJobId}`, { cache: "no-store" });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const job = await r.json();
    setStage(job.stage, job.progress, job.message);
    renderPartial(job);
    if (job.status === "done") {
      lastResult = job.result;
      lastResult.filename = job.filename;
      lastSummary = (job.result && job.result.summary) || "";
      lastSummaryResult = job.result;
      summaryBadge.hidden = false;
      renderTranscript(job.result.transcript, job.result.duration, true);
      transcriptRendered = true;
      renderMeta(job.result);
      enableSummary(job.id);
      if (viewSummary.classList.contains("active")) renderSummaryView();
      exportFullBtn.disabled = false;
      exportSrtBtn.disabled = !(job.result.transcript || []).length;
      toast("分析完成");
      startBtn.disabled = false;
      return;
    }
    if (job.status === "error") {
      toast(`分析失败：${job.error || job.message}`, true);
      progressText.textContent = job.message || "失败";
      startBtn.disabled = false;
      return;
    }
    pollTimer = setTimeout(poll, 500);
  } catch (e) {
    toast(`查询失败：${e.message}`, true);
    progressText.textContent = "查询失败";
    startBtn.disabled = false;
  }
}

exportBtn.addEventListener("click", () => {
  if (!lastResult || !lastResult.transcript) return;
  const lines = lastResult.transcript.map((t) => `[${fmtTime(t.start)}] ${t.speaker}: ${t.text}`);
  const blob = new Blob([lines.join("\n")], { type: "text/plain;charset=utf-8" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "ax-meeting-transcript.txt";
  a.click();
  URL.revokeObjectURL(a.href);
});

clearBtn.addEventListener("click", () => {
  if (pollTimer) clearTimeout(pollTimer);
  currentJobId = null;
  currentDuration = 0;
  lastResult = null;
  lastPartialKey = "";
  transcriptRendered = false;
  renderedAsrCount = 0;
  selectedFile = null;
  fileInput.value = "";
  fileName.textContent = "选择音频文件…";
  startBtn.disabled = true;
  summaryBtn.disabled = true;
  summaryBtn.onclick = null;
  lastSummary = "";
  lastSummaryResult = null;
  summaryBadge.hidden = true;
  summaryMeta.textContent = "分析完成后生成";
  summaryInfo.innerHTML = "";
  summaryBody.innerHTML = `<div class="empty small"><p>完成分析后在这里查看会议纪要。</p></div>`;
  copySummaryBtn.disabled = true;
  exportSummaryBtn.disabled = true;
  exportFullBtn.disabled = true;
  progressFill.style.width = "0%";
  progressText.textContent = "就绪";
  resetPipeline();
  emptyTranscript();
  metaEl.innerHTML = "";
  clearSubtitles();
  subtitleStage.hidden = true;
  switchTab("transcript");
});

tabTranscript.addEventListener("click", () => switchTab("transcript"));
tabSummary.addEventListener("click", () => switchTab("summary"));

copySummaryBtn.addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(lastSummary);
    toast("纪要已复制");
  } catch (e) {
    toast("复制失败，请手动选择文本", true);
  }
});

exportSummaryBtn.addEventListener("click", () => {
  const blob = new Blob([lastSummary], { type: "text/markdown;charset=utf-8" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "ax-meeting-summary.md";
  a.click();
  URL.revokeObjectURL(a.href);
});

exportSrtBtn.addEventListener("click", () => {
  if (!lastResult || !(lastResult.transcript || []).length) return;
  downloadText("ax-meeting-subtitles.srt", buildSrt(lastResult.transcript), "text/plain;charset=utf-8");
});

exportFullBtn.addEventListener("click", () => {
  if (!lastResult) return;
  const lines = [];
  lines.push(`# ${lastResult.filename || "会议纪要"}`);
  lines.push("");
  lines.push(`- 时长：${fmtDuration(lastResult.duration)}`);
  lines.push(`- 说话人：${(lastResult.speakers || []).join("、") || "—"}`);
  lines.push("");
  lines.push("## 会议纪要");
  lines.push("");
  lines.push(lastSummary || "（空）");
  lines.push("");
  lines.push("## 转写");
  lines.push("");
  for (const t of lastResult.transcript || []) {
    lines.push(`- [${fmtTime(t.start)}] **${t.speaker}**：${t.text}`);
  }
  downloadText("ax-meeting-full.md", lines.join("\n"), "text/markdown;charset=utf-8");
});

subtitleToggleBtn.addEventListener("click", () => {
  subtitleEnabled = !subtitleEnabled;
  subtitleToggleBtn.setAttribute("aria-pressed", String(subtitleEnabled));
  subtitleToggleBtn.classList.toggle("active", subtitleEnabled);
  subtitleStage.hidden = !subtitleEnabled || (!subtitleQueue.length && !liveActive);
  if (subtitleEnabled && subtitleQueue.length) renderSubtitleStage();
});

tabDevice.addEventListener("click", () => switchTab("device"));
tabHistory.addEventListener("click", () => switchTab("history"));
refreshHistoryBtn.addEventListener("click", loadHistory);


// ---------------------------------------------------------------------------
// Live meeting: browser microphone -> WebSocket -> streaming ASR
// ---------------------------------------------------------------------------
const startLiveBtn = $("startLiveBtn");
const stopLiveBtn = $("stopLiveBtn");
const liveStatusEl = $("liveStatus");
const liveStatusWrap = $("liveStatusWrap");
const liveLevelEl = $("liveLevel");

let liveActive = false;
let liveStarting = false;
let mediaStream = null;
let audioContext = null;
let workletNode = null;
let liveWs = null;
let pcmAccum = new Int16Array(0);
let liveTimer = null;
let liveStartTs = 0;

function mergeInt16(a, b) {
  const out = new Int16Array(a.length + b.length);
  out.set(a, 0);
  out.set(b, a.length);
  return out;
}

function setLiveStatus(text, recording = false) {
  liveStatusEl.textContent = text;
  liveStatusWrap.classList.toggle("recording", recording);
}

function updateLiveLevel(pcm16) {
  let sum = 0;
  for (let i = 0; i < pcm16.length; i++) sum += pcm16[i] * pcm16[i];
  const rms = Math.sqrt(sum / Math.max(1, pcm16.length)) / 32768;
  liveLevelEl.style.width = Math.min(100, rms * 320) + "%";
}

function stopLiveCapture() {
  if (liveTimer) { clearInterval(liveTimer); liveTimer = null; }
  if (mediaStream) {
    mediaStream.getTracks().forEach((t) => t.stop());
    mediaStream = null;
  }
  if (audioContext) {
    audioContext.close().catch(() => {});
    audioContext = null;
  }
  workletNode = null;
  pcmAccum = new Int16Array(0);
  liveLevelEl.style.width = "0%";
}

function cleanupLive() {
  liveActive = false;
  liveStarting = false;
  startLiveBtn.disabled = false;
  stopLiveBtn.disabled = true;
  stopLiveCapture();
  if (liveWs) {
    try { liveWs.close(); } catch (e) { /* ignore */ }
    liveWs = null;
  }
  startBtn.disabled = !selectedFile;
  fileInput.disabled = false;
  clearBtn.disabled = false;
  setLiveStatus("实时会议未开始", false);
}

function handleLiveMessage(event) {
  let data;
  try { data = JSON.parse(event.data); } catch (e) { return; }

  if (data.type === "ready") {
    setLiveStatus("录音中 · 00:00", true);
    return;
  }

  if (data.type === "partial") {
    const seg = data.segment;
    if (renderedAsrCount === 0) transcriptEl.innerHTML = "";
    appendTurn({
      speaker: "ASR",
      start: seg.start,
      text: seg.text,
      color: "#4fd6ff",
      live: true,
    });
    renderedAsrCount++;
    transcriptMeta.textContent = `实时会议 · ${renderedAsrCount} 段 · ${fmtDuration(seg.end)}`;
    transcriptEl.scrollTop = transcriptEl.scrollHeight;
    pushSubtitle({ speaker: "ASR", text: seg.text, start: seg.start });
    return;
  }

  if (data.type === "transcript") {
    currentDuration = data.duration || currentDuration;
    renderTranscript(data.segments, currentDuration, false);
    transcriptEl.scrollTop = transcriptEl.scrollHeight;
    transcriptRendered = true;
    transcriptMeta.textContent =
      `${data.segments.length} 段 · ${data.speakers.length} 位说话人 · ${fmtDuration(currentDuration)}`;
    lastSummaryResult = {
      duration: currentDuration,
      speakers: data.speakers,
      timings: {},
      warnings: [],
    };
    if (data.segments && data.segments.length) {
      const lastSeg = data.segments[data.segments.length - 1];
      pushSubtitle(lastSeg);
    }
    return;
  }

  if (data.type === "summary") {
    lastSummary = data.summary || "";
    summaryBadge.hidden = false;
    enableSummary("live");
    if (viewSummary.classList.contains("active")) renderSummaryView();
    return;
  }

  if (data.type === "done") {
    const result = data.result || {};
    lastResult = result;
    lastResult.filename = lastResult.filename || "实时会议";
    lastSummary = result.summary || "";
    lastSummaryResult = result;
    summaryBadge.hidden = false;
    currentDuration = result.duration || currentDuration;
    renderTranscript(result.transcript || [], currentDuration, true);
    transcriptRendered = true;
    renderMeta(result);
    enableSummary("live");
    if (viewSummary.classList.contains("active")) renderSummaryView();
    if (result.transcript && result.transcript.length) {
      pushSubtitle(result.transcript[result.transcript.length - 1]);
    }
    exportFullBtn.disabled = false;
    exportSrtBtn.disabled = !(result.transcript || []).length;
    cleanupLive();
    setLiveStatus("会议已结束", false);
    toast("实时会议完成，纪要已生成");
    return;
  }

  if (data.type === "status") {
    setLiveStatus(data.message || "处理中…", true);
    return;
  }

  if (data.type === "error") {
    cleanupLive();
    setLiveStatus("实时会议错误", false);
    toast(`实时会议错误：${data.message}`, true);
  }
}

function sendLiveAudio(frame) {
  if (liveWs && liveWs.readyState === WebSocket.OPEN) {
    liveWs.send(frame.buffer);
  }
}

async function startLive() {
  if (liveActive || liveStarting) return;

  const secure = location.protocol === "https:" ||
    ["localhost", "127.0.0.1"].includes(location.hostname);
  if (!secure) {
    toast(`实时会议需要 HTTPS，请用 https://${location.hostname}:8096/ 访问`, true);
    return;
  }
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    toast("当前浏览器不支持麦克风采集", true);
    return;
  }

  liveStarting = true;
  startLiveBtn.disabled = true;
  setLiveStatus("请求麦克风…", false);

  try {
    mediaStream = await navigator.mediaDevices.getUserMedia({
      audio: {
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
        channelCount: 1,
        sampleRate: 16000,
      },
    });

    audioContext = new AudioContext({ sampleRate: 16000 });
    await audioContext.audioWorklet.addModule("/pcm-worklet.js");
    workletNode = new AudioWorkletNode(audioContext, "pcm-capture", { outputChannelCount: [1] });
    const frameSamples = Math.max(1600, Math.round((audioContext.sampleRate || 16000) * 0.5));
    workletNode.port.onmessage = (event) => {
      const pcm16 = new Int16Array(event.data);
      updateLiveLevel(pcm16);
      pcmAccum = mergeInt16(pcmAccum, pcm16);
      while (pcmAccum.length >= frameSamples) {
        const frame = pcmAccum.slice(0, frameSamples);
        pcmAccum = pcmAccum.slice(frameSamples);
        sendLiveAudio(frame);
      }
    };

    const source = audioContext.createMediaStreamSource(mediaStream);
    source.connect(workletNode);
    const silent = audioContext.createGain();
    silent.gain.value = 0;
    workletNode.connect(silent);
    silent.connect(audioContext.destination);

    setLiveStatus("连接服务…", false);
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    liveWs = new WebSocket(`${proto}//${location.host}/ws/meeting`);
    liveWs.binaryType = "arraybuffer";

    liveWs.onopen = () => {
      liveWs.send(JSON.stringify({
        type: "start",
        sample_rate: audioContext ? audioContext.sampleRate : 16000,
        num_speakers: Number(numSpeakers.value),
      }));
      liveActive = true;
      liveStarting = false;
      startLiveBtn.disabled = true;
      stopLiveBtn.disabled = false;
      startBtn.disabled = true;
      fileInput.disabled = true;
      clearBtn.disabled = true;
      summaryBtn.disabled = true;
      summaryBtn.onclick = null;
      exportBtn.disabled = true;
      exportSrtBtn.disabled = true;
      exportFullBtn.disabled = true;
      clearSubtitles();
      subtitleStage.hidden = !subtitleEnabled;
      lastSummary = "";
      lastSummaryResult = null;
      lastPartialKey = "";
      transcriptRendered = false;
      renderedAsrCount = 0;
      currentDuration = 0;
      summaryBadge.hidden = true;
      summaryMeta.textContent = "会议结束后生成";
      summaryInfo.innerHTML = "";
      summaryBody.innerHTML = `<div class="empty small"><p>会议进行中，结束后生成纪要。</p></div>`;
      copySummaryBtn.disabled = true;
      exportSummaryBtn.disabled = true;
      transcriptEl.innerHTML = "";
      transcriptMeta.textContent = "实时会议 · 0 段 · 00:00";
      metaEl.innerHTML = "";
      liveStartTs = Date.now();
      setLiveStatus("录音中 · 00:00", true);
      liveTimer = setInterval(() => {
        const sec = Math.floor((Date.now() - liveStartTs) / 1000);
        setLiveStatus(`录音中 · ${fmtDuration(sec)}`, true);
      }, 1000);
    };

    liveWs.onmessage = handleLiveMessage;
    liveWs.onerror = () => {
      cleanupLive();
      setLiveStatus("连接失败", false);
      toast("实时会议连接失败", true);
    };
    liveWs.onclose = () => {
      if (liveActive) {
        cleanupLive();
        setLiveStatus("连接已断开", false);
      }
    };
  } catch (e) {
    toast(`无法启动实时会议：${e.message}`, true);
    cleanupLive();
  }
}

function stopLive() {
  if (!liveActive) return;
  setLiveStatus("结束中，生成纪要…", false);
  stopLiveBtn.disabled = true;
  if (liveWs && liveWs.readyState === WebSocket.OPEN) {
    liveWs.send(JSON.stringify({ type: "stop" }));
    stopLiveCapture();
  } else {
    cleanupLive();
    setLiveStatus("连接已断开", false);
  }
}

startLiveBtn.addEventListener("click", startLive);
stopLiveBtn.addEventListener("click", stopLive);

emptyTranscript();
health();
setInterval(health, 15000);
fetchDevice();
setInterval(() => {
  if (viewDevice.classList.contains("active")) fetchDevice();
}, 5000);
