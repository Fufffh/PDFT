"use strict";
const $ = (id) => document.getElementById(id);
let chosen = null, taskId = null, pollTimer = null, busy = false, pollGeneration = 0, reconnects = 0;
const showError = (message) => { $("error").textContent = message; $("error").hidden = !message; };
async function api(url, options = {}) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), options.method === "POST" ? 120000 : 10000);
  try {
    const response = await fetch(url, {...options, signal: controller.signal});
    const body = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(typeof body.detail === "string" ? body.detail : "请求失败，请重试");
      error.status = response.status; throw error;
    }
    return body;
  } finally { clearTimeout(timeout); }
}
function setBusy(value) {
  busy = value; document.body.classList.toggle("busy", value);
  $("translate").disabled = value;
  $("save-settings").disabled = value;
  $("file-input").disabled = value;
  $("remove-file").disabled = value;
  $("translate").firstChild.textContent = value ? "正在翻译 " : "开始翻译 ";
}
function selectFile(file) {
  if (busy) return;
  if (!file || !file.name.toLowerCase().endsWith(".pdf")) return showError("请选择 PDF 文件");
  if (file.size > 150 * 1024 * 1024) return showError("文件超过 150 MB，请拆分后上传");
  chosen = file; showError("");
  $("file-title").textContent = file.name;
  $("file-subtitle").textContent = "已就绪，点击右侧开始翻译";
  $("file-size").textContent = `${(file.size / 1024 / 1024).toFixed(1)} MB`;
  $("file-actions").hidden = false;
  $("dropzone").classList.add("selected");
}
$("file-input").addEventListener("change", (e) => selectFile(e.target.files[0]));
$("dropzone").addEventListener("keydown", (e) => { if ((e.key === "Enter" || e.key === " ") && !busy) { e.preventDefault(); $("file-input").click(); } });
$("remove-file").addEventListener("click", () => { $("file-input").value = ""; $("file-input").click(); });
for (const event of ["dragenter", "dragover"]) $("dropzone").addEventListener(event, (e) => { e.preventDefault(); if (!busy) $("dropzone").classList.add("dragover"); });
for (const event of ["dragleave", "drop"]) $("dropzone").addEventListener(event, (e) => { e.preventDefault(); $("dropzone").classList.remove("dragover"); });
$("dropzone").addEventListener("drop", (e) => selectFile(e.dataTransfer.files[0]));
$("show-key").addEventListener("click", () => {
  const visible = $("api-key").type === "password";
  $("api-key").type = visible ? "text" : "password";
  $("show-key").textContent = visible ? "隐藏" : "显示";
  $("show-key").setAttribute("aria-pressed", String(visible));
  $("show-key").setAttribute("aria-label", visible ? "隐藏 API Key" : "显示 API Key");
});
function configured(yes) {
  $("key-status").textContent = yes ? "已配置" : "未配置";
  $("key-status").classList.toggle("ready", yes);
  $("api-key").placeholder = yes ? "已配置，留空保留现有密钥" : "填写 API Key";
}
async function saveSettings() {
  const result = await api("/api/settings", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({
    base_url: $("base-url").value, model: $("model").value,
    api_key: $("api-key").value, remember: $("remember").checked,
  })});
  $("api-key").value = ""; configured(result.has_key);
  $("settings-message").textContent = "设置已保存";
}
$("settings-form").addEventListener("submit", async (event) => {
  event.preventDefault(); showError(""); $("save-settings").disabled = true;
  try { await saveSettings(); } catch (error) { showError(error.message); }
  finally { $("save-settings").disabled = false; }
});
function renderTask(task) {
  $("task-panel").hidden = false;
  $("task-heading").textContent = task.stage;
  $("task-file").textContent = `${task.name} · ${task.pages} 页`;
  $("percent").textContent = `${task.progress}%`;
  $("progress-fill").style.width = `${task.progress}%`;
  $("progress").setAttribute("aria-valuenow", task.progress);
  $("download").hidden = task.status !== "done";
  $("cancel").hidden = task.status !== "running";
  if (task.status === "done") {
    $("task-state").textContent = "已完成";
    $("task-note").textContent = task.warning || "中文单语 PDF 已就绪。";
    $("task-state").textContent = task.warning ? "已完成 · 有识别提示" : "已完成";
    $("download").href = `/api/tasks/${task.id}/download`;
    $("download").download = task.name.replace(/\.pdf$/i, "-中文.pdf");
  } else if (task.status === "failed") {
    $("task-state").textContent = "需要重试";
    $("task-note").textContent = task.error;
  } else if (task.status === "cancelled") {
    $("task-state").textContent = "已取消";
    $("task-note").textContent = "可重新选择文件，再开始翻译。";
  } else {
    $("task-state").textContent = "翻译进行中";
    $("task-note").textContent = "在本机后台处理，可关闭此网页，稍后重新打开下载。";
  }
  $("task-note").classList.toggle("quality-warning", !!task.warning);
  if (task.status !== "running") { clearTimeout(pollTimer); pollGeneration++; setBusy(false); }
}
async function poll(generation = pollGeneration) {
  try {
    const task = await api(`/api/tasks/${taskId}`);
    if (generation !== pollGeneration) return;
    if (reconnects) showError("");
    reconnects = 0; renderTask(task);
    if (task.status === "running") pollTimer = setTimeout(() => poll(generation), 1000);
  } catch (error) {
    if (generation !== pollGeneration) return;
    if (error.status === 404) {
      showError("任务未找到。服务可能在保存任务前退出，请重新上传。"); setBusy(false); return;
    }
    reconnects++;
    showError("暂时无法连接本机服务，正在自动重连。若已关闭程序，请重新启动。");
    pollTimer = setTimeout(() => poll(generation), Math.min(10000, 1000 * 2 ** Math.min(reconnects, 4)));
  }
}
$("translate").addEventListener("click", async () => {
  if (!chosen) { showError("请先选择一份英文 PDF"); $("file-input").focus(); return; }
  showError(""); setBusy(true);
  try {
    await saveSettings();
    $("settings-details").open = false;
    const data = new FormData(); data.append("file", chosen);
    const task = await api("/api/tasks", {method: "POST", body: data});
    taskId = task.id; pollGeneration++; reconnects = 0;
    renderTask(task); poll();
  } catch (error) { showError(error.message); setBusy(false); $("settings-details").open = true; }
});
$("cancel").addEventListener("click", async () => {
  $("cancel").disabled = true;
  clearTimeout(pollTimer); pollGeneration++;
  try { renderTask(await api(`/api/tasks/${taskId}/cancel`, {method: "POST"})); }
  catch (error) { showError(error.message); poll(); }
  finally { $("cancel").disabled = false; }
});
async function init() {
  try {
    const settings = await api("/api/settings");
    $("base-url").value = settings.base_url; $("model").value = settings.model;
    $("remember").checked = settings.remember; configured(settings.has_key);
    $("settings-details").open = !settings.has_key;
    const latest = await api("/api/tasks/latest");
    if (latest.task) {
      taskId = latest.task.id; setBusy(latest.task.status === "running");
      renderTask(latest.task);
      if (latest.task.status === "running") poll();
    }
  } catch (error) { showError(error.message); }
}
init();
