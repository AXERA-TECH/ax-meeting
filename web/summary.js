const params = new URLSearchParams(location.search);
const jobId = params.get("job_id");
const metaEl = document.getElementById("meta");
const summaryEl = document.getElementById("summary");
const copyBtn = document.getElementById("copyBtn");
const exportBtn = document.getElementById("exportBtn");
const toastEl = document.getElementById("toast");

let rawSummary = "";

function toast(message, isError = false) {
  toastEl.textContent = message;
  toastEl.className = "toast show" + (isError ? " error" : "");
  clearTimeout(toast._timer);
  toast._timer = setTimeout(() => { toastEl.className = "toast"; }, 3000);
}

function fmtDuration(seconds) {
  seconds = Math.max(0, Math.round(seconds || 0));
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = seconds % 60;
  if (h > 0) return `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

function escapeHtml(text) {
  return String(text || "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  }[ch]));
}

function renderSummary(raw) {
  rawSummary = raw || "";
  if (!rawSummary.trim()) {
    summaryEl.innerHTML = "<p>（空）</p>";
    summaryEl.classList.remove("summary-empty");
    return;
  }
  let html;
  if (window.marked && window.DOMPurify) {
    html = DOMPurify.sanitize(marked.parse(rawSummary));
  } else {
    html = `<pre>${escapeHtml(rawSummary)}</pre>`;
  }
  summaryEl.innerHTML = html;
  summaryEl.classList.remove("summary-empty");
  copyBtn.disabled = false;
  exportBtn.disabled = false;
}

function renderMeta(result) {
  if (!result) { metaEl.textContent = ""; return; }
  const timings = result.timings || {};
  const parts = [
    `时长 ${fmtDuration(result.duration)}`,
    `说话人 ${(result.speakers || []).length} 人`,
  ];
  if (timings.moss) parts.push(`MOSS ${timings.moss.toFixed(1)}s`);
  if (timings.asr) parts.push(`ASR ${timings.asr.toFixed(1)}s`);
  parts.push(`纪要 ${(timings.summary || 0).toFixed(1)}s`);
  metaEl.textContent = parts.join(" · ");
}

async function poll() {
  if (!jobId) {
    summaryEl.innerHTML = "<p>缺少 job_id 参数。</p>";
    summaryEl.classList.remove("summary-empty");
    return;
  }
  try {
    const r = await fetch(`/api/meetings/${encodeURIComponent(jobId)}`, { cache: "no-store" });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const job = await r.json();
    if (job.status === "done") {
      const result = job.result || {};
      renderSummary(result.summary);
      renderMeta(result);
      if (result.warnings && result.warnings.length) {
        toast(result.warnings[0], true);
      }
      return;
    }
    if (job.status === "error") {
      summaryEl.innerHTML = `<p class="warn">纪要生成失败：${escapeHtml(job.error || job.message || "")}</p>`;
      summaryEl.classList.remove("summary-empty");
      return;
    }
    metaEl.textContent = `${job.message || job.stage || "处理中"} · ${job.progress || 0}%`;
    summaryEl.innerHTML = `<div class="summary-empty">纪要生成中…</div>`;
    setTimeout(poll, 1000);
  } catch (e) {
    summaryEl.innerHTML = `<p class="warn">加载失败：${escapeHtml(e.message)}</p>`;
    summaryEl.classList.remove("summary-empty");
  }
}

copyBtn.addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(rawSummary);
    toast("纪要已复制");
  } catch (e) {
    toast("复制失败，请手动选择文本", true);
  }
});

exportBtn.addEventListener("click", () => {
  const blob = new Blob([rawSummary], { type: "text/markdown;charset=utf-8" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "ax-meeting-summary.md";
  a.click();
  URL.revokeObjectURL(a.href);
});

poll();
