import { $, dialog, esc, input, icon, option, select } from "./ui.js";

const modes = { fold: "自动折叠", hide: "自动从列表移除", all: "全部显示" };
const day = 86400;
const defaults = { mode: "fold", keep: 2, days: 0, pinned: [] };

function classify(data, options, now) {
  const room = data.room.id;
  const files = new Map(data.library.filter((f) => f.message).map((f) => [f.message, f]));
  const documents = data.messages
    .filter((m) => ["discussion", "brief", "report"].includes(m.kind))
    .sort((a, b) => (b.updated || b.created) - (a.updated || a.created) || b.id - a.id);
  const tasks = new Map();
  const latest = new Map();
  const revised = new Set();
  const active = new Set([data.pendingBrief, data.jobs[room]?.topic?.id]);
  if (data.automation?.active) {
    active.add(data.automation.brief);
    active.add(data.automation.report);
  }
  for (const m of data.messages) {
    if (m.kind === "task") {
      tasks.set(m.id, m);
      latest.set(m.related, m);
      if (m.state === "running") active.add(m.related);
    }
    if (m.kind === "brief" && m.related) revised.add(m.related);
    if (m.kind === "decision" && m.state === "pending") active.add(m.decision?.document);
    if (m.id === data.continueFrom) active.add(m.step?.document);
  }
  for (const memory of data.memory) {
    if (memory.status === "active") {
      for (const mid of memory.sources || []) active.add(mid);
      if (memory.file) active.add(data.library.find((f) => f.id === memory.file)?.message);
    }
  }
  const expired = new Map();
  let kept = 0;
  for (const m of documents) {
    if (m.kind !== "report") continue;
    const task = tasks.get(m.related);
    if (!task || task.state !== "returned") continue;
    if (kept++ < options.keep || active.has(m.id)) {
      active.add(m.id);
      active.add(task.related);
    } else {
      const reason = "较早的交付 #" + task.id;
      expired.set(m.id, reason);
      if (latest.get(task.related)?.id === task.id) expired.set(task.related, reason);
    }
  }
  let next = Infinity;
  for (const m of documents) {
    const file = files.get(m.id);
    const task = latest.get(m.id);
    if (
      active.has(m.id) ||
      file?.use === "current" ||
      file?.category === "material" ||
      (task && task.state !== "returned") ||
      (m.kind === "brief" && !task && !revised.has(m.id))
    ) {
      expired.delete(m.id);
      continue;
    }
    if (file?.historical) expired.set(m.id, file.historical);
    else if (m.kind === "brief" && revised.has(m.id)) expired.set(m.id, "已有修订稿");
    else if (options.days && !expired.has(m.id)) {
      const due = (m.updated || m.created) + options.days * day;
      if (due <= now) expired.set(m.id, `超过 ${options.days} 天未更新`);
      else next = Math.min(next, due);
    }
  }
  return { documents, expired, next };
}

let timer = 0;
export function renderDocuments(data, docButton) {
  clearTimeout(timer);
  const panel = $("documents");
  const options = data.room.settings.document_list || defaults;
  const now = Date.now() / 1000;
  const { documents, expired, next } = classify(data, options, now);
  const pinned = new Set(options.pinned);
  const current = [],
    past = [];
  for (const m of documents) {
    if (options.mode !== "all" && expired.has(m.id) && !pinned.has(m.id)) {
      past.push(`<div class="expired-doc">${docButton(m)}<small>${esc(expired.get(m.id))}</small></div>`);
    } else current.push(docButton(m));
  }
  const expanded = panel.dataset.room === data.room.id && panel.querySelector("details[open]");
  panel.dataset.room = data.room.id;
  const folded =
    past.length && options.mode === "fold"
      ? `<details class="past-docs" ${expanded ? "open" : ""}><summary>已折叠的文档 · ${past.length}</summary>${past.join("")}</details>`
      : "";
  panel.innerHTML =
    current.join("") + folded ||
    (past.length
      ? `<button class="ghost" data-do="documentList">查看移出的 ${past.length} 份文档</button>`
      : `<div class="noDocs">${icon("file")}<span>还没有文档</span><button data-do="brief">整理开工文档 ${icon("arrow")}</button></div>`);
  if (Number.isFinite(next) && options.mode !== "all") {
    timer = window.setTimeout(
      () => renderDocuments(data, docButton),
      Math.min(2147483647, (next - now) * 1000 + 100),
    );
  }
}

export function documentListEditor({ data, open, save, end, footer, toast }) {
  let pinned;
  function read() {
    return {
      mode: select("paperMode").value,
      keep: input("paperKeep").valueAsNumber,
      days: input("paperDays").valueAsNumber,
      pinned: [...pinned],
    };
  }
  function preview() {
    const options = read();
    const { documents, expired } = classify(data(), options, Date.now() / 1000);
    const rows = documents.filter((m) => expired.has(m.id) || pinned.has(m.id));
    const count = rows.filter((m) => !pinned.has(m.id)).length;
    $("paperSummary").textContent =
      options.mode === "all"
        ? "全部显示"
        : `将${options.mode === "fold" ? "折叠" : "移出"} ${count} 份文档`;
    $("paperReview").hidden = !rows.length;
    $("paperCandidates").innerHTML = rows
      .map(
        (m) =>
          `<label><input type="checkbox" value="${m.id}" ${pinned.has(m.id) ? "checked" : ""}>
       <span>#${m.id} ${esc(m.title)}<small>${esc(expired.get(m.id) || "已保留")}</small></span></label>`,
      )
      .join("");
  }
  function show() {
    const current = data().room.settings.document_list || defaults;
    pinned = new Set(current.pinned);
    open(
      "整理过期文档",
      `<label>过期后<select id="paperMode">${Object.entries(modes)
        .map(([k, v]) => option(k, v, current.mode === k))
        .join("")}</select></label>
      <div class="two-fields">
      <label>保留最近几次交付<input id="paperKeep" class="field" type="number" min="0" max="9999" step="1" required value="${current.keep}"></label>
      <label>未更新天数<input id="paperDays" class="field" type="number" min="0" max="36500" step="1" required value="${current.days}"></label>
      </div>
      <small>较早交付的开工稿和回报一起整理，同时收起已被替代的旧稿。天数填 0 不按时间过期。待派发、运行中、正在讨论和明确标为现行的资料会保留。</small>
      <b id="paperSummary" aria-live="polite"></b>
      <details class="past-docs" id="paperReview"><summary>查看清单，勾选始终保留的文档</summary>
      <div id="paperCandidates"></div></details>
      <p>只整理本群右侧列表。原消息、文档库、版本记录和附件都保留，切换到「全部显示」即可恢复。</p>
      ${footer("saveDocumentList", "保存")}`,
    );
    select("paperMode").onchange = preview;
    input("paperDays").oninput = input("paperKeep").oninput = preview;
    $("paperCandidates").onchange = (event) => {
      const node = event.target;
      if (!(node instanceof HTMLInputElement)) return;
      if (node.checked) pinned.add(Number(node.value));
      else pinned.delete(Number(node.value));
      preview();
    };
    preview();
  }
  async function commit() {
    for (const id of ["paperKeep", "paperDays"]) if (!input(id).reportValidity()) return;
    const previous = data().room.id;
    await save({ document_list: read() });
    if (dialog().open && previous === data().room.id) end();
    toast("已更新本群文档列表");
  }
  return { show, commit };
}
