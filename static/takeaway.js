import { $, area, button, dialog, esc, icon, option, select, time } from "./ui.js";

export function takeawayPanel({ data, open, post, toast }) {
  let plan, room;
  const active = () => room === data().room.id;
  const selected = () => plan?.choices.find((t) => t.id === select("returnTask")?.value);
  async function copy() {
    const field = area("returnText");
    try {
      await navigator.clipboard.writeText(field.value);
    } catch {
      field.focus();
      field.select();
      if (!document.execCommand("copy")) throw new Error("已选中内容，请按 Ctrl + C 复制");
    }
  }
  function update() {
    const task = selected();
    const hasText = !!area("returnText").value.trim();
    button("returnCopy").disabled = !hasText;
    button("returnOpen").hidden = !plan.canOpen || !task;
    button("returnOpen").textContent = hasText && !task?.sent ? "复制并打开" : "打开原任务";
    button("returnSend").hidden = !plan.choices.length;
    button("returnSend").disabled = !task || task.sent || !hasText || !plan.after;
    $("returnNotice").textContent = !$("returnResult").hidden
      ? ""
      : task?.sent
        ? task.confirmed
          ? "本轮讨论已入队，请在原任务查看。"
          : "未确认是否收到。请先核对原任务，AI群不会自动重发。"
        : plan.warning ||
          (!plan.after ? "还没有可带回的讨论内容。" : "将附上本群链接，Codex 可能立即开始处理并消耗额度。");
  }
  return async (b) => {
    const key = b.dataset.do;
    if (key === "takeaway") {
      room = data().room.id;
      open("把讨论带回去", '<div id="takeaway" role="status">正在整理本群的决定和各方观点…</div>', true);
      const panel = $("takeaway");
      const result = await post(
        "/takeaway",
        { message: Number(b.dataset.id) || 0, selection: b.dataset.selection || "" },
        false,
      );
      if (!panel.isConnected || !dialog().open || !active()) return;
      plan = result;
      panel.innerHTML = `<div class="return-task">
        ${
          plan.choices.length
            ? plan.task
              ? `<div class="fixed-target">${icon("codex")}<div><b>${esc(plan.choices[0].title)}</b><small>Codex · ${esc(plan.name)} · ${esc(plan.task.slice(0, 8))}</small></div></div>
              <input type="hidden" id="returnTask" value="${esc(plan.task)}">`
              : `<label>${icon("codex")}Codex 原任务 · ${esc(plan.name)}<select id="returnTask" aria-label="带回哪个任务">
        ${plan.task ? "" : option("", "选择已有任务", true)}
        ${plan.choices.map((t) => option(t.id, t.title + " · " + t.id.slice(0, 8) + (t.updated ? " · " + time(t.updated, true) : ""), t.id === plan.task)).join("")}
        </select></label>`
            : ""
        }
        <label>带回的内容<textarea class="field" id="returnText" rows="12" maxlength="16000" placeholder="还没有讨论内容">${esc(plan.text)}</textarea></label>
        <small id="returnNotice"></small>
        <div id="returnResult" role="status" hidden></div>
      </div>`;
      const actions = document.createElement("div");
      actions.className = "actions return-actions";
      actions.innerHTML = `<button id="returnCopy" data-do="returnCopy">${icon("copy")}复制</button>
        <button class="ghost" id="returnOpen" data-do="returnOpen">复制并打开</button>
        <button class="primary" id="returnSend" data-do="returnSend">发送到原任务</button>`;
      panel.after(actions);
      if (select("returnTask"))
        select("returnTask").onchange = () => {
          $("returnResult").hidden = true;
          update();
        };
      area("returnText").oninput = update;
      update();
      return;
    }
    if (!plan || !active() || !$("takeaway")) throw new Error("请从当前讨论重新打开");
    if (key === "returnCopy") {
      await copy();
      return toast("已复制，可以粘贴到原任务");
    }
    const task = selected();
    if (!task) throw new Error("请选择要带回的任务");
    const target = { project: plan.project, task: task.id };
    if (key === "returnOpen") {
      const copied = !task.sent && !!area("returnText").value.trim();
      if (copied) await copy();
      if (!active()) return;
      await post("/takeaway/open", target, false);
      toast(copied ? "已复制。回到 Codex 后粘贴即可。" : "已请求打开 Codex 原任务");
      return;
    }
    if (key === "returnSend") {
      const input = area("returnText"),
        result = $("returnResult");
      const selector = select("returnTask");
      const text = input.value.trim();
      if (!text || task.sent || !plan.after) return;
      result.hidden = true;
      result.classList.remove("error");
      input.readOnly = selector.disabled = b.disabled = true;
      b.textContent = "正在提交…";
      try {
        const sent = await post(
          "/takeaway/send",
          { ...target, after: plan.after, text, confirm: true, link_back: true },
          false,
        );
        task.sent = true;
        task.confirmed = sent.queued;
        if (!result.isConnected) return;
        result.hidden = false;
        result.textContent = sent.message;
        if (sent.id) {
          const view = document.createElement("button");
          view.dataset.do = "returnReply";
          view.dataset.id = String(sent.id);
          view.className = "ghost";
          view.textContent = "查看回复并讨论";
          result.append(view);
        }
        if (!sent.queued) result.classList.add("error");
      } catch (e) {
        result.hidden = false;
        result.classList.add("error");
        result.textContent = e.message || "请检查原任务是否已收到。";
      } finally {
        if (b.isConnected) {
          input.readOnly = selector.disabled = false;
          b.textContent = "发送到原任务";
          update();
        }
      }
    }
  };
}
