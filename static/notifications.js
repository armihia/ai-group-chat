import { dialog, esc, input, option, select } from "./ui.js";
const host = Reflect.get(window, "chrome")?.webview;
const categories = [
  ["answer", "回复和文档（仅提示音与红点）"],
  ["finished", "本轮讨论结束"],
  ["work", "工作回报、失败或中断"],
  ["decision", "@我、提问和待裁定事项"],
];
const modes = [
  ["popup", "桌面弹窗"],
  ["sound", "提示音"],
  ["badge", "有未读时显示任务栏红点"],
  ["background", "仅提醒后台讨论"],
  ["preview", "弹窗显示讨论名称和内容摘要"],
];
const desktop = [["archive_on_close", "自动归档临时讨论"]];
const closeModes = [
  ["tray", "收起到托盘"],
  ["taskbar", "最小化到任务栏"],
  ["exit", "退出桌面版"],
];
function closeMode() {
  const saved = localStorage.getItem("desktopCloseMode");
  return closeModes.some(([mode]) => mode === saved) ? saved : "tray";
}
function bridge(message) {
  host?.postMessage(message);
}
export function currentRoom(room) {
  bridge({ type: "room", room });
}
export function setupDesktop({ load, data, toast, desk, locate, mark, openReminders, openDecision }) {
  window.addEventListener("shutdown", () => bridge({ type: "shutdown" }));
  if (!host) return;
  bridge({ type: "closeMode", mode: closeMode() });
  async function navigate(message) {
    if (message.type === "unread") {
      mark(message.rooms);
      return;
    }
    if (dialog().open) {
      if (
        message.type === "open" &&
        message.id &&
        dialog().querySelector(".ruling-dialog [data-decision]")?.getAttribute("data-decision") ===
          String(message.id)
      )
        return;
      toast("关闭当前对话框后将打开提醒");
      dialog().addEventListener("close", () => navigate(message), { once: true });
      return;
    }
    if (message.type === "settings") {
      return openReminders();
    }
    if (message.type !== "open" || !message.room) return;
    if (data().room.id !== message.room) await load(message.room);
    if (message.task) desk.showTask(message.task);
    if (message.id) {
      locate(message.id);
      if (data().messages.some((m) => m.id === message.id && m.decision && m.state === "pending"))
        openDecision(message.id);
    }
  }
  host.addEventListener("message", (event) => navigate(event.data).catch((e) => toast(e.message)));
}
export function alertsPanel({ data, post, open, btn, footer, end, toast }) {
  const values = () =>
    Object.fromEntries(
      [...categories, ...modes, ...desktop].map(([key]) => [key, input("alert-" + key).checked]),
    );
  function show() {
    const current = data().notifications || {};
    const entries = (rows) =>
      rows
        .map(
          ([key, title]) => `<label class="alert-option">${esc(title)}
      <input type="checkbox" id="alert-${key}" ${current[key] ? "checked" : ""}></label>`,
        )
        .join("");
    open(
      "桌面与提醒",
      `
      <h3>桌面版</h3>
      <div class="alert-options">
        ${
          host
            ? `<label class="alert-option">关闭窗口时<select id="desktopCloseMode">
          ${closeModes.map(([mode, label]) => option(mode, label, mode === closeMode())).join("")}
        </select></label>`
            : ""
        }
        ${entries(desktop)}
      </div>
      <p>仅退出桌面版时归档。有未读、待办或正在运行的讨论会保留。</p>
      <h3>提醒事项</h3>
      <p>${host ? "收起后仍有提醒。单击任务栏右侧的托盘图标可恢复窗口，右键可退出 AI群。" : "打开桌面版「AI群.exe」后即可收到弹窗和提示音。"}</p>
      <div class="alert-options">${entries(categories)}</div>
      <h3>提醒方式</h3>
      <div class="alert-options">${entries(modes)}</div>
      ${footer("saveAlerts", "保存", host ? btn("testAlerts", "测试提醒", "ghost") : "")}`,
    );
  }
  return async function handle(key) {
    if (key === "notifications") return show();
    if (key === "testAlerts") {
      const v = values();
      if (!v.popup && !v.sound) throw new Error("先开启弹窗或提示音");
      bridge({ type: "test", ...v });
      return;
    }
    const mode = host && select("desktopCloseMode").value;
    await post("/api/notifications", values());
    if (mode) {
      localStorage.setItem("desktopCloseMode", mode);
      bridge({ type: "closeMode", mode });
    }
    end();
    toast("已保存桌面与提醒设置");
  };
}
