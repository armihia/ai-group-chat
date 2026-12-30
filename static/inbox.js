import { $, dialog, esc, icon } from "./ui.js";

const rendered = new WeakMap();
const kinds = {
  approval: ["待审批", "bell"],
  question: ["开工提问", "help"],
  decision: ["待决定", "compare"],
  mention: ["有人提到你", "chat"],
  interrupted: ["发言中断", "resume"],
  stopped: ["开工未完成", "folder"],
  paused: ["全自动暂停", "resume"],
  review: ["待复核", "list"],
  revise: ["待修订", "edit"],
  ready: ["待派发", "file"],
  report: ["收到回报", "file"],
  working: ["开工中", "folder"],
  talking: ["讨论中", "chat"],
};

function running(data) {
  const rows = [];
  for (const r of data.rooms) {
    const work = data.work?.[r.id];
    if (work)
      rows.push({ room: r.id, kind: "working", id: work.task, text: work.main?.step || "查看开工进度" });
    const chat = data.jobs?.[r.id];
    if (chat)
      rows.push({ room: r.id, kind: "talking", text: chat.main?.step || chat.phase || "查看当前讨论" });
  }
  return rows;
}

export function updateInbox(data) {
  const rows = data.inbox || [];
  const badge = $("inboxCount");
  badge.hidden = rows.length === 0;
  badge.textContent = String(rows.length);
  $("listButton").classList.toggle("has-todo", !!rows.length);
  const panel = $("inboxList");
  if (!panel || !dialog().open || panel.dataset.busy) return;
  const order = Object.keys(kinds);
  const line = (item) => {
    const [title, symbol] = kinds[item.kind];
    const room = data.rooms.find((r) => r.id === item.room);
    return `<button class="inbox-row" data-do="inboxItem" data-room="${esc(item.room)}" data-kind="${item.kind}" data-id="${item.id || 0}">
      <span class="inbox-mark">${icon(symbol)}</span>
      <span class="inbox-text"><span class="inbox-title"><b>${esc(room?.name)}</b><span>${title}${item.count > 1 ? ` · ${item.count} 题` : ""}</span></span>
      <small>${item.id ? "#" + item.id + " · " : ""}${esc(item.text)}</small></span>${icon("right")}</button>`;
  };
  const active = running(data);
  const html = `<section>${
    rows.length
      ? [...rows]
          .sort((a, b) => order.indexOf(a.kind) - order.indexOf(b.kind))
          .map(line)
          .join("")
      : '<div class="inbox-clear">目前没有等你处理的事项</div>'
  }</section>
    ${active.length ? `<section><h3>正在进行</h3>${active.map(line).join("")}</section>` : ""}`;
  if (rendered.get(panel) !== html) {
    panel.innerHTML = html;
    rendered.set(panel, html);
  }
}

export async function visitInboxItem(b, { data, load, modals, locate, rulings, desk, toast }) {
  const { room, kind, id } = b.dataset,
    mid = Number(id);
  const panel = $("inboxList");
  if (!panel || panel.dataset.busy) return;
  panel.dataset.busy = "yes";
  try {
    if (data().room.id !== room) await load(room);
    if (!panel.isConnected || !dialog().open || data().room.id !== room) return;
    const d = data();
    const item = [...(d.inbox || []), ...running(d)].find(
      (r) => r.room === room && r.kind === kind && (r.id || 0) === mid,
    );
    if (!item) {
      toast("这项待办已有变化，已更新列表");
      return;
    }
    if (kind === "paused") return await modals(b);
    if (["report", "ready", "review", "revise"].includes(kind)) {
      return await modals({ dataset: { do: "document", id } });
    }
    dialog().close();
    if (["working", "stopped"].includes(kind)) return desk.showTask(mid);
    if (kind === "talking") return modals({ dataset: { do: "roomProgress" } });
    locate(mid);
    if (["decision", "question", "approval"].includes(kind) && d.webDevice?.permission !== "view")
      rulings.open(mid);
  } finally {
    delete panel.dataset.busy;
    updateInbox(data());
  }
}
