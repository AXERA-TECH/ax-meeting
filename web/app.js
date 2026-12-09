const $ = (id) => document.getElementById(id);

const fileInput = $("fileInput");
const fileName = $("fileName");
const numSpeakers = $("numSpeakers");
const startBtn = $("startBtn");
const clearBtn = $("clearBtn");
const exportBtn = $("exportBtn");
const copyBtn = $("copyBtn");
const transcriptEl = $("transcript");
const transcriptMeta = $("transcriptMeta");
const summaryEl = $("summary");
const summaryMeta = $("summaryMeta");
const metaEl = $("meta");
const progressFill = $("progressFill");
const progressText = $("progressText");
const statusText = $("statusText");
const asrChip = $("asrChip");
const llmChip = $("llmChip");
const toastEl = $("toast");

const SPEAKER_COLORS = ["#4fd6ff", "#29f5c2", "#ffd479", "#ff8fb1", "#b9a6ff", "#8cfd8c", "#ffb36b", "#7dd3fc"];
let selectedFile = null;
let pollTimer = null;
let currentJobId = null;
let lastResult = null;

function toast(message, isError = false) {
  toastEl.textContent = message;
  toastEl.className = "toast show" + (isError ? " error" : "");
  clearTimeout(toast._timer);
  toast._timer = setTimeout(() => { toastEl.className = "toast"; }, 3200);
}


function escapeHtml(text) {
  return String(text || "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  }[ch]));
}

function inlineMarkdown(text) {
  return text
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/`(.+?)`/g, "<code>$1</code>");
}

function renderMarkdown(text) {
  const lines = String(text || "").split("\n");
  let html = "";
  let inList = false;
  for (const line of lines) {
    const trimmed = line.trim();
    if (/^###\s+/.test(trimmed)) {
      if (inList) { html += "</ul>"; inList = false; }
      html += `<h3>${inlineMarkdown(escapeHtml(trimmed.replace(/^###\s+/, "")))}</h3>`;
    } else if (/^##\s+/.test(trimmed)) {
      if (inList) { html += "</ul>"; inList = false; }
      html += `<h2>${inlineMarkdown(escapeHtml(trimmed.replace(/^##\s+/, "")))}</h2>`;
    } else if (/^#\s+/.test(trimmed)) {
      if (inList) { html += "</ul>"; inList = false; }
      html += `<h1>${inlineMarkdown(escapeHtml(trimmed.replace(/^#\s+/, "")))}</h1>`;
    } else if (/^-\s+/.test(trimmed)) {
      if (!inList) { html += "<ul>"; inList = true; }
      html += `<li>${inlineMarkdown(escapeHtml(trimmed.replace(/^-\s+/, "")))}</li>`;
    } else if (trimmed === "") {
      if (inList) { html += "</ul>"; inList = false; }
      html += "<br>";
    } else {
      if (inList) { html += "</ul>"; inList = false; }
      html += `<p>${inlineMarkdown(escapeHtml(trimmed))}</p>`;
    }
  }
  if (inList) html += "</ul>";
  return html;
}

function fmtDuration(seconds) {
  seconds = Math.max(0, Math.round(seconds || 0));
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = seconds % 60;
  if (h > 0) return `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

function fmtTime(seconds) {
  return fmtDuration(seconds);
}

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
  const doneThrough = (name) => {
    const order = ["upload", "asr", "diarization", "align", "summary", "done"];
    const idx = order.indexOf(stage);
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
      <p>上传一段会议音频，生成带说话人标签的转写和会议纪要。</p>
      <p class="hint">支持 WAV / FLAC / OGG / MP3，单文件最大 200MB。</p>
    </div>`;
  transcriptMeta.textContent = "等待上传";
  exportBtn.disabled = true;
}

function emptySummary() {
  summaryEl.innerHTML = `
    <div class="empty small">
      <p>纪要会包含：</p>
      <ul>
        <li>会议摘要</li>
        <li>行动项</li>
        <li>待确认问题</li>
      </ul>
    </div>`;
  summaryMeta.textContent = "分析完成后生成";
  copyBtn.disabled = true;
  metaEl.textContent = "";
}

function renderTranscript(transcript, duration) {
  if (!transcript || transcript.length === 0) {
    transcriptEl.innerHTML = `<div class="empty"><p>没有识别到语音内容。</p></div>`;
    transcriptMeta.textContent = "0 段";
    exportBtn.disabled = true;
    return;
  }
  const speakers = [...new Set(transcript.map(t => t.speaker))];
  const speakerIndex = new Map(speakers.map((s, i) => [s, i]));
  const frag = document.createDocumentFragment();
  for (const turn of transcript) {
    const el = document.createElement("div");
    el.className = "turn";
    el.style.setProperty("--speaker", speakerColor(speakerIndex.get(turn.speaker) || 0));
    const speaker = document.createElement("span");
    speaker.className = "speaker";
    speaker.textContent = turn.speaker;
    const time = document.createElement("span");
    time.className = "time";
    time.textContent = `[${fmtTime(turn.start)}]`;
    const text = document.createElement("div");
    text.className = "text";
    text.textContent = turn.text;
    el.appendChild(speaker);
    el.appendChild(time);
    el.appendChild(text);
    frag.appendChild(el);
  }
  transcriptEl.innerHTML = "";
  transcriptEl.appendChild(frag);
  transcriptEl.scrollTop = 0;
  transcriptMeta.textContent = `${transcript.length} 段 · ${speakers.length} 位说话人 · ${fmtDuration(duration)}`;
  exportBtn.disabled = false;
}

function renderResult(result) {
  lastResult = result;
  renderTranscript(result.transcript, result.duration);
  summaryEl.innerHTML = result.summary ? renderMarkdown(result.summary) : "<p>（空）</p>";
  const timings = result.timings || {};
  const total = timings.total || ((timings.asr || 0) + (timings.diarization || 0) + (timings.summary || 0));
  summaryMeta.textContent = `生成完成 · 约 ${total.toFixed(1)}s`;
  const warnings = result.warnings && result.warnings.length
    ? result.warnings.map(w => `<div class="warn">⚠ ${w}</div>`).join("")
    : "";
  metaEl.innerHTML = `
    <div><b>音频时长：</b>${fmtDuration(result.duration)}</div>
    <div><b>说话人：</b>${(result.speakers || []).join("、") || "—"}</div>
    <div><b>ASR：</b>${(timings.asr || 0).toFixed(1)}s · <b>说话人：</b>${(timings.diarization || 0).toFixed(1)}s · <b>纪要：</b>${(timings.summary || 0).toFixed(1)}s</div>
    ${warnings}`;
  copyBtn.disabled = false;
}

async function health() {
  try {
    const r = await fetch("/api/health", { cache: "no-store" });
    const d = await r.json();
    asrChip.classList.toggle("on", !!d.asr);
    llmChip.classList.toggle("on", !!d.llm);
    if (d.asr && d.llm) {
      statusText.textContent = "服务就绪";
      statusText.style.color = "";
    } else {
      statusText.textContent = "服务未就绪";
      statusText.style.color = "var(--danger)";
    }
  } catch (e) {
    asrChip.classList.remove("on");
    llmChip.classList.remove("on");
    statusText.textContent = "无法连接后端";
    statusText.style.color = "var(--danger)";
  }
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


async function useSample(url) {
  try {
    const r = await fetch(url);
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const blob = await r.blob();
    const name = url.split("/").pop();
    selectedFile = new File([blob], name, { type: "audio/wav" });
    fileName.textContent = `${name} · ${(selectedFile.size / 1024 / 1024).toFixed(1)} MB`;
    startBtn.disabled = false;
    toast(`已加载示例：${name}`);
  } catch (e) {
    toast(`示例加载失败：${e.message}`, true);
  }
}

document.querySelectorAll("[data-sample]").forEach((btn) => {
  btn.addEventListener("click", () => useSample(btn.dataset.sample));
});

startBtn.addEventListener("click", async () => {
  if (!selectedFile) {
    toast("请先选择音频文件", true);
    return;
  }
  if (pollTimer) clearTimeout(pollTimer);
  startBtn.disabled = true;
  exportBtn.disabled = true;
  copyBtn.disabled = true;
  transcriptEl.innerHTML = `<div class="empty"><p>正在上传并分析，请稍候…</p></div>`;
  summaryEl.textContent = "";
  summaryMeta.textContent = "分析中…";
  metaEl.textContent = "";
  setStage("upload", 2, "上传音频");

  const form = new FormData();
  form.append("file", selectedFile);
  form.append("num_speakers", numSpeakers.value);

  try {
    const r = await fetch("/api/meetings", { method: "POST", body: form });
    if (!r.ok) {
      const err = await r.json().catch(() => ({}));
      throw new Error(err.detail || `HTTP ${r.status}`);
    }
    const d = await r.json();
    currentJobId = d.job_id;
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
    if (job.status === "done") {
      renderResult(job.result);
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
    pollTimer = setTimeout(poll, 1000);
  } catch (e) {
    toast(`查询失败：${e.message}`, true);
    progressText.textContent = "查询失败";
    startBtn.disabled = false;
  }
}

exportBtn.addEventListener("click", () => {
  if (!lastResult || !lastResult.transcript) return;
  const lines = lastResult.transcript.map(t => `[${fmtTime(t.start)}] ${t.speaker}: ${t.text}`);
  const blob = new Blob([lines.join("\n")], { type: "text/plain;charset=utf-8" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "ax-meeting-transcript.txt";
  a.click();
  URL.revokeObjectURL(a.href);
});

copyBtn.addEventListener("click", async () => {
  const text = summaryEl.textContent || "";
  try {
    await navigator.clipboard.writeText(text);
    toast("纪要已复制");
  } catch (e) {
    toast("复制失败，请手动选择文本", true);
  }
});

clearBtn.addEventListener("click", () => {
  if (pollTimer) clearTimeout(pollTimer);
  currentJobId = null;
  lastResult = null;
  selectedFile = null;
  fileInput.value = "";
  fileName.textContent = "选择音频文件…";
  startBtn.disabled = true;
  progressFill.style.width = "0%";
  progressText.textContent = "就绪";
  resetPipeline();
  emptyTranscript();
  emptySummary();
});

emptyTranscript();
emptySummary();
health();
setInterval(health, 15000);
