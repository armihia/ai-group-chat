import { $, button, esc, icon, labels } from "./ui.js";

export function sourceStatus(data, request) {
  let last = "",
    timer = 0,
    sequence = 0;
  function refresh(force = false, reload = false) {
    if (!data()) return;
    const { room, webDevice, work } = data();
    const cfg = room.settings,
      ref = cfg.reference;
    const visible = !!ref || (cfg.mode === "paired" && cfg.project_shared);
    $("sourceBar").hidden = !visible || webDevice?.permission === "view";
    const incoming = button("getReply");
    incoming.hidden = ref?.task?.source !== "codex" || !cfg.project_history;
    if (!incoming.hidden) {
      const latest = data().messages.reduce((found, m) => (m.codexReturn ? m : found), null);
      incoming.dataset.id = latest && !latest.replyMessage ? String(latest.id) : "";
    }
    $("empty").classList.toggle("from-project", !!ref);
    $("freshView").hidden = $("findGap").hidden = !ref;
    $("empty").querySelector("h1").textContent = ref ? "想一起看哪个问题？" : "想讨论什么？";
    if (ref) {
      $("mode").textContent = ref.task ? "任务讨论" : "项目讨论";
      const invited =
        cfg.rotation === "ordered"
          ? cfg.order
              .filter((m) => !cfg.disabled.includes(m))
              .map((m) => labels[m])
              .join("、")
          : "";
      $("welcome").textContent = (invited ? invited + " 依次发言。" : "") + "讨论记录只保存在 AI群。";
    }
    if (visible) {
      $("takeBack").innerHTML = icon("arrow") + (ref?.task?.source === "codex" ? "带回 Codex" : "带回结论");
    }
    const key = JSON.stringify([
      room.id,
      ref,
      cfg.project_files,
      cfg.project_history,
      cfg.project_shared,
      Object.keys(work || {}),
    ]);
    if (!force && last === key) return;
    last = key;
    clearTimeout(timer);
    const current = ++sequence;
    if ($("sourceBar").hidden) return;
    const title = ref?.task
      ? labels[ref.task.member] + " · " + ref.task.title
      : ref?.name || "共享项目背景";
    const display = (state, warning = false) => {
      const node = button("sourceState");
      node.title = title + " · 查看项目上下文";
      node.classList.toggle("attention-source", warning);
      node.innerHTML = `${icon("folder")}<span class="ell">${esc(title)}</span><small>${esc(state)}</small>${icon("right")}`;
    };
    if (!cfg.project_history && !cfg.project_files) return display("读取已关闭");
    display("正在读取…");
    const update = async () => {
      try {
        const info = await request(`/api/rooms/${room.id}/project-context`, {
          member: "codex",
          summary: true,
          refresh: reload,
        });
        reload = false;
        if (current !== sequence) return;
        const n = (info.code || 0) + (info.documents || 0),
          m = info.messages || 0;
        const stats = [m ? m + " 段对话" : "", n ? n + " 份文件" : ""].filter(Boolean).join(" · ");
        if (info.loading) {
          display(stats ? stats + " · 读取中" : "正在读取…");
          timer = window.setTimeout(update, 1600);
        } else if (ref?.task && cfg.project_history && !m) display("原任务未读到", true);
        else if (stats && info.warnings?.length) display(stats + " · 查看范围", true);
        else display(stats || "未读到背景", !stats);
      } catch {
        if (current === sequence) display("点此检查来源", true);
      }
    };
    update();
  }
  window.addEventListener("project-updated", (event) =>
    refresh(true, event instanceof CustomEvent && event.detail === true),
  );
  return refresh;
}
