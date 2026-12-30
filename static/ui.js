const paths = {
  passage:
    "M4 4.5h16a1.5 1.5 0 0 1 1.5 1.5v10a1.5 1.5 0 0 1-1.5 1.5h-8l-5.5 3v-3H4A1.5 1.5 0 0 1 2.5 16V6A1.5 1.5 0 0 1 4 4.5ZM8 10.5h2v-2H8v2c0 1.5-.4 2.2-1.2 3m7.2-3h2v-2h-2v2c0 1.5-.4 2.2-1.2 3",
  digest:
    "M3.5 6h8M3.5 12h11M3.5 18h16M18 2.5c.6 3 1.5 3.9 4.5 4.5-3 .6-3.9 1.5-4.5 4.5-.6-3-1.5-3.9-4.5-4.5 3-.6 3.9-1.5 4.5-4.5Z",
  cancelDigest: "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM9 9l6 6m0-6-6 6",
  sidebar: "M5 4h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2ZM9 4v16",
  chart: "M5 19v-6m7 6V5m7 14V9",
  compose:
    "M11 4H6a3 3 0 0 0-3 3v11a3 3 0 0 0 3 3h11a3 3 0 0 0 3-3v-5M16 4l4 4M9 15l1-4 8-8a2.8 2.8 0 0 1 4 4l-8 8-5 1Z",
  archive: "M4 8h16v10a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2ZM3 4h18v4H3zM9 12h6",
  restore: "M3 12a9 9 0 1 0 3-6.7L3 8m0-5v5h5m4-1v5l3 2",
  temporary:
    "M4.5 7.1A8.7 8.7 0 0 1 20.7 12a8.7 8.7 0 0 1-13 7.5l-4.3 1.1 1.1-4.3M3.4 12v-.3M12 7.5v5l3 1.5",
  inspector: "M5 4h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2ZM15 4v16",
  device:
    "M7.5 2h9A1.5 1.5 0 0 1 18 3.5v17a1.5 1.5 0 0 1-1.5 1.5h-9A1.5 1.5 0 0 1 6 20.5v-17A1.5 1.5 0 0 1 7.5 2Zm3 17h3M10 5h4",
  settings:
    "M10 2h4l.6 2.3 1.8 1 2.3-.7 2 3.5-1.7 1.6v2.5l1.7 1.7-2 3.5-2.3-.6-1.8 1-.6 2.7h-4l-.6-2.7-1.8-1-2.3.6-2-3.5L5 12.2V9.7L3.3 8.1l2-3.5 2.3.7 1.8-1Z M15.5 11.3a3.5 3.5 0 1 1-7 0 3.5 3.5 0 1 1 7 0",
  sliders:
    "M3 7h3m5 0h10M3 17h10m5 0h3M11 7a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0M18 17a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0",
  ear: "M6 9a6 6 0 1 1 12 0c0 5-5 5-5 9a3.5 3.5 0 0 1-7 0M9 9a3 3 0 1 1 6 0c0 3-3 3-3 6",
  layers: "m12 3 10 5-10 5L2 8zM2 12l10 5 10-5M2 16l10 5 10-5",
  spark: "m10 3 2.4 6.6L19 12l-6.6 2.4L10 21l-2.4-6.6L1 12l6.6-2.4zM19 2v5m-2.5-2.5h5",
  back: "m10 5-7 7 7 7M3 12h18",
  resume: "M7 5v14l11-7Z",
  clip: "m20.5 11.5-8.4 8.4a6 6 0 0 1-8.5-8.5l9-9a4 4 0 0 1 5.7 5.7l-9 9a2 2 0 0 1-2.8-2.8l8.4-8.4",
  bell: "M4 17h16c-2-2-2-4-2-7a6 6 0 1 0-12 0c0 3 0 5-2 7Zm6 3a2.5 2.5 0 0 0 4 0M12 2v2",
  plus: "M12 5v14M5 12h14",
  x: "M6 6l12 12M6 18L18 6",
  search: "M18 11a7 7 0 1 1-14 0 7 7 0 0 1 14 0Zm-2 5 5 5",
  folder: "M3 7V5a1 1 0 0 1 1-1h6l2 3h8a1 1 0 0 1 1 1v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2ZM3 10h18",
  help: "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0ZM9 9a3 3 0 1 1 4 2.8c-.8.4-1 1-1 2.2m0 3h.01",
  menu: "M3 6h18M3 12h18M3 18h18",
  edit: "m15 5 4 4M5 15 17 3a2.8 2.8 0 0 1 4 4L9 19l-6 2Zm7 5h9",
  group: "M14 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0ZM2 20v-1c0-6 15-6 15 0v1m0-16q6 4 0 8m2 3q4 1 3 5",
  download: "M12 3v12m-5-5 5 5 5-5M4 16v3a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-3",
  chat: "M6 4h12a3 3 0 0 1 3 3v8a3 3 0 0 1-3 3h-8l-6 3v-4q-1-1-1-3V7a3 3 0 0 1 3-3ZM8 9h8M8 13h5",
  light: "M9 17a7 7 0 1 1 6 0v1H9Zm1 3h4m-3 2h2",
  list: "M5 5h14v16H5zM9 3h6v4H9zM9 12h6m-6 4h4",
  compare: "M12 4v16m-8 0h16M2 7l10-2 10 2M5 7l-3 6q3 3 6 0Zm14 0-3 6q3 3 6 0Z",
  down: "M12 4v16m-7-7 7 7 7-7",
  more: "M6 9l6 6 6-6",
  right: "m9 6 6 6-6 6",
  file: "M6 3h8l5 5v13H5V3Zm8 0v6h5M9 13h6m-6 4h4",
  mute: "M4 5h16v12H9l-5 4ZM8 11h8",
  refresh: "M20 9a8.5 8.5 0 0 0-15-3L3 9m0-5v5h5m-4 6a8.5 8.5 0 0 0 15 3l2-3m0 5v-5h-5",
  send: "M12 20V4m-7 7 7-7 7 7",
  link: "m10 13 4-4m-5 0 4-4a4 4 0 0 1 6 6l-4 4m0 0-4 4a4 4 0 0 1-6-6l4-4",
  switch: "M4 7h16l-4-4m4 14H4l4 4",
  quote: "M4 6h6v6l-4 6H4l3-6H4Zm10 0h6v6l-4 6h-2l3-6h-3Z",
  reply: "M10 5 3 12l7 7v-4c5 0 8 0 11 4-1-8-5-10-11-10Z",
  copy: "M10 8h9a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2h-9a2 2 0 0 1-2-2v-9a2 2 0 0 1 2-2ZM5 16a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2",
  arrow: "M5 12h14m-6-6 6 6-6 6",
  codex: "M5 7v-1a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2v-1m-2-8 4 3-4 3m7 0h5",
  claude: "M12 2v20M2 12h20M5 5l14 14M5 19 19 5M8 3l8 18M3 8l18 8M3 16l18-8M8 21l8-18",
};

export const icon = (name) =>
  '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8" aria-hidden="true"><path d="' +
  paths[name] +
  '"/></svg>';
export const $ = (id) => document.getElementById(id);
export const input = (id) => /** @type {HTMLInputElement} */ ($(id));
export const select = (id) => /** @type {HTMLSelectElement} */ ($(id));
export const area = (id) => /** @type {HTMLTextAreaElement} */ ($(id));
export const button = (id) => /** @type {HTMLButtonElement} */ ($(id));
export const dialog = () => /** @type {HTMLDialogElement} */ ($("modal"));
export const esc = (text) =>
  String(text ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
  );
export const efforts = {
  minimal: "最少",
  none: "关闭",
  low: "低",
  medium: "中",
  high: "高",
  xhigh: "很高",
  max: "最大",
  ultra: "极高",
  persistent: "持续",
};
export const agents = [];
export function reportActions(id) {
  return `<div class="report-actions">
    <button type="button" data-do="discussReport" data-id="${id}" title="围绕工作回报 #${id} 开始讨论">${icon("chat")}围绕回报讨论</button>
    <button type="button" data-do="explainReport" data-id="${id}" title="用本群的总结模型解释工作回报 #${id}">${icon("light")}通俗解释</button>
  </div>`;
}
export const labels = { user: "我", system: "讨论室" };
const membership = new Map();
export const reason = (name) => membership.get(name)?.reason || "";
export const enabled = (name) => membership.get(name)?.enabled !== false;
export const percentage = (value) => (value > 0 && value < 0.1 ? "<0.1%" : value + "%");
let remaining = localStorage.getItem("quotaTime") === "remaining";
export const remainingTime = () => remaining;
function resetLabel(end) {
  const ms = end - Date.now();
  if (ms <= 0) return "重置时间待更新";
  if (!remaining) return time(new Date(end), true) + " 重置";
  const minutes = Math.floor(ms / 60000);
  const hours = Math.floor(minutes / 60);
  if (hours >= 24) return `${Math.floor(hours / 24)}天${hours % 24}小时后重置`;
  if (hours) return `${hours}小时${minutes % 60}分后重置`;
  return minutes ? `${minutes}分钟后重置` : "不到1分钟后重置";
}
const resetHint = () => (remaining ? "点击查看本机重置日期和时间" : "点击查看距重置还有多久");
export function quotaReset(ts) {
  const end = typeof ts === "number" ? (ts < 1e12 ? ts * 1000 : ts) : Date.parse(ts);
  if (!ts || !Number.isFinite(new Date(end).getTime()))
    return '<span class="quota-reset">未提供重置时间</span>';
  if (end <= Date.now()) return '<span class="quota-reset">重置时间待更新</span>';
  return `<button class="quota-reset" data-do="toggleReset" data-reset="${end}" title="${resetHint()}">${resetLabel(end)}</button>`;
}
export function updateQuotaTimes(toggle = false) {
  if (toggle) {
    remaining = !remaining;
    localStorage.setItem("quotaTime", remaining ? "remaining" : "date");
  }
  for (const button of document.querySelectorAll("button[data-reset]")) {
    if (!(button instanceof HTMLButtonElement)) continue;
    const end = Number(button.dataset.reset);
    if (end <= Date.now()) {
      button.outerHTML = quotaReset(end);
      continue;
    }
    const text = resetLabel(end);
    if (button.textContent !== text) button.textContent = text;
    button.title = resetHint();
  }
}
export function roster(members) {
  agents.splice(0, agents.length, ...members.map((m) => m.id));
  membership.clear();
  for (const m of members) {
    labels[m.id] = m.label;
    membership.set(m.id, m);
  }
}
export const avatar = (name) =>
  '<span class="avatar ' +
  name +
  '">' +
  (name === "codex" || name === "claude"
    ? icon(name)
    : name === "user"
      ? "我"
      : '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="var(--mist-ink)" d="M12 1 23 21l-11-6-11 6Z"/><path fill="var(--mist-mark)" d="m12 1 1 9-12 11Z"/><path fill="var(--sage)" d="m12 15 11 6-10-11Z"/></svg>') +
  "</span>";
export function time(ts, full = false) {
  const date = new Date(typeof ts === "number" ? ts * 1000 : ts);
  const otherDay = date.toDateString() !== new Date().toDateString();
  return (
    (full || otherDay ? date.getMonth() + 1 + "/" + date.getDate() + " " : "") +
    (full || !otherDay ? date.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" }) : "")
  );
}
export function option(value, label, selected) {
  return (
    '<option value="' + esc(value) + '" ' + (selected ? "selected" : "") + ">" + esc(label) + "</option>"
  );
}
export function download(title, body) {
  const a = document.createElement("a");
  a.download = title.replace(/[\\/:*?"<>|]/g, "_") + ".md";
  a.href = URL.createObjectURL(new Blob([body], { type: "text/markdown;charset=utf-8" }));
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
