import { $, agents, area, button, dialog, esc, icon, labels, option, reason, select, time } from "./ui.js";
import { modelMap, modelPicker } from "./model-picker.js";

function participants(data) {
  const cfg = data.room.settings;
  if (cfg.rotation === "manual") {
    return `<div class="share-memory" id="replyMembers">
    ${agents
      .map((member) => {
        const blocked = reason(member) || (member === "claude" && !cfg.claude.model ? "暂无可用模型" : "");
        return `<div class="actor-choice"><label><input type="checkbox" value="${member}" ${blocked ? "disabled" : ""}>${labels[member]}${blocked ? " · " + esc(blocked) : ""}</label>${modelPicker(data, member, "reply-model-" + member)}</div>`;
      })
      .join("")}
    </div>`;
  }
  const ordered =
    cfg.rotation === "ordered" || cfg.free_rules.mode !== "regular" || cfg.free_rules.until_goal;
  const speakers = (data.turns || []).filter((t) => !cfg.disabled.includes(t.member));
  const order = ordered ? speakers.map((t) => labels[t.member]).join(" → ") : "自由讨论";
  const condition =
    cfg.rotation === "free" && cfg.free_rules.until_goal ? "按本群短期目标复核" : "沿用本群发言安排";
  return `<small class="reply-plan">${esc(order || "没有可用成员")} · ${condition}</small>`;
}

export function returnReply({ data, open, post, end, toast, locate, jump }) {
  let current, rid;
  const active = () => data().room.id === rid;
  async function preview(note, turn = "", focus = "") {
    rid = data().room.id;
    current = null;
    open(
      "Codex 原任务答复",
      '<div class="reply-loading" role="status" id="replyLoading">正在核对原任务的回复…</div>',
      true,
    );
    const pending = $("replyLoading");
    const here = () => pending.isConnected && dialog().open && active();
    let result;
    try {
      result = await post("/takeaway/replies", { note, turn }, false);
    } catch (error) {
      if (here())
        open(
          "暂时无法查看回复",
          `<p role="alert">${esc(error.message)}</p><div class="actions"><button data-do="cancel">关闭</button><button class="ghost" data-do="returnReply" data-id="${note}">重试</button></div>`,
        );
      return;
    }
    if (!here()) return;
    current = result;
    const linked = data().room.settings.reference?.task?.source === "codex";
    const alternatives =
      note && linked ? '<button data-do="returnReply" class="pick-other-reply">选择其他回复</button>' : "";
    const title = `<div class="reply-heading"><div><b class="ell" title="${esc(result.title)}">${esc(result.title)}</b><small>${note ? "对应发送 #" + note : "原任务近期答复"}${result.time ? " · " + time(result.time, true) : ""}</small></div>${alternatives}</div>`;
    const choices = result.choices?.length
      ? `<select class="field" id="replyTurn" aria-label="选择原任务的答复">${result.choices.map((t) => option(t.turn, (t.imported ? "已接回 · " : "") + (t.time ? time(t.time, true) + " · " : "") + t.label, t.turn === result.turn)).join("")}</select>`
      : "";
    const target = `<h3 class="reply-room">${icon("chat")} 回到「${esc(data().room.name)}」</h3>`;
    let content;
    if (result.status !== "ready") {
      content = `<p role="status" id="replyStatus">${esc(result.message)}</p>
        <div class="actions"><button data-do="cancel">关闭</button><button class="primary" data-do="returnReply" data-id="${note}">${icon("refresh")}刷新答复</button></div>`;
    } else if (result.imported) {
      content = `<p>这条答复已带回本群，见 #${result.imported}。</p><div class="actions"><button data-do="cancel">关闭</button><button class="primary" data-do="returnLocate" data-id="${result.imported}">查看群内答复</button></div>`;
    } else {
      content = `<div class="markdown" id="originalAnswer" tabindex="0">${result.html}</div>
        ${target}
        <textarea class="field" rows="2" maxlength="2000" id="replyFocus" aria-label="讨论重点" placeholder="重点讨论什么？（选填）">${esc(focus)}</textarea>
        ${participants(data())}
        <div class="actions"><button data-do="cancel">取消</button><button class="primary" data-do="returnDiscuss" id="replyDiscuss">${icon("resume")}继续讨论</button></div>`;
    }
    open("Codex 原任务答复", `<section class="reply-preview">${title}${choices}${content}</section>`, true);
    if ($("replyTurn"))
      select("replyTurn").onchange = () =>
        preview(0, select("replyTurn").value, area("replyFocus")?.value).catch((e) => toast(e.message));
  }
  return async (b) => {
    const { do: key, id } = b.dataset;
    if (key === "returnReply") return preview(Number(id) || 0, "", area("replyFocus")?.value);
    if (key === "returnLocate") {
      end();
      locate(Number(id));
      return;
    }
    if (!current || !active() || !$("replyFocus")) throw new Error("原任务已变化，请重新打开");
    if (data().jobs[rid]) throw new Error("本轮发言结束后可继续讨论");
    const members = Array.from(dialog().querySelectorAll("#replyMembers input:checked"), (i) =>
      i.getAttribute("value"),
    );
    if ($("replyMembers") && !members.length) throw new Error("请至少选择一位发言成员");
    const { note, turn, task, project } = current;
    const field = area("replyFocus");
    const btn = button("replyDiscuss");
    const actions = Array.from(
      dialog().querySelectorAll(
        ".reply-preview button,.reply-preview select,.reply-preview input,.reply-preview textarea",
      ),
    ).filter((el) => !el.hasAttribute("disabled"));
    actions.forEach((el) => el.setAttribute("disabled", ""));
    const label = btn.innerHTML;
    btn.textContent = "正在接回…";
    try {
      const answer = await post("/takeaway/discuss", {
        note,
        turn,
        task,
        project,
        focus: field.value.trim(),
        members,
        models: modelMap(members, "reply-model-"),
      });
      if (!field.isConnected || !active() || !dialog().open) return;
      end();
      if (answer.existing) locate(answer.id);
      else jump();
    } finally {
      if (btn.isConnected) {
        btn.innerHTML = label;
        actions.forEach((el) => el.removeAttribute("disabled"));
      }
    }
  };
}
