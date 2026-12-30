import { $, dialog, esc, icon, labels } from "./ui.js";
import { rich } from "./rich.js";
import { safeText } from "./drafts.js";
import { retryActions, retryFeedback } from "./reexplain.js";

function explainButton(number) {
  return `<button type="button" class="explain-choice" data-do="explainChoice" data-number="${number}" aria-expanded="false" title="请总结模型解释问题和选项">解释</button>`;
}

async function explainChoice(button, card, post, summary) {
  const issue = button.closest(".decision-question, .work-choice");
  const toggle = issue.querySelector(".explain-choice");
  const panel = issue.querySelector(".choice-explanation");
  if (panel.dataset.loading) return;
  if (button === toggle && panel.dataset.ready) {
    panel.hidden = !panel.hidden;
    toggle.textContent = panel.hidden ? "查看解释" : "收起解释";
    toggle.setAttribute("aria-expanded", String(!panel.hidden));
    return;
  }
  const feedback = await retryFeedback(button);
  if (feedback === null || !button.isConnected || panel.dataset.loading) return;
  const prior = panel.querySelector(":scope > .markdown");
  const model = summary();
  panel.dataset.loading = "1";
  panel.hidden = false;
  toggle.setAttribute("aria-expanded", "true");
  toggle.textContent = "解释中…";
  toggle.disabled = true;
  panel.querySelector(".retry-error")?.remove();
  if (!prior) panel.textContent = model + " 正在解释…";
  try {
    const path = `/decisions/${card.dataset.decision}/questions/${toggle.dataset.number}/explain`;
    const body = prior ? { previous: [...prior.textContent].slice(0, 8000).join(""), feedback } : {};
    const result = await post(path, body, false);
    panel.innerHTML = `<small>${esc(model)}</small><div class="markdown">${result.html}</div>${retryActions()}`;
    rich(panel);
    if (prior) {
      const details = document.createElement("details");
      details.innerHTML = "<summary>上一版解释</summary>";
      details.append(prior);
      panel.append(details);
    }
    panel.dataset.ready = "1";
    toggle.textContent = "收起解释";
  } catch (error) {
    const message = error.message || "解释失败，请重试";
    if (prior) {
      const hint = document.createElement("div");
      hint.className = "retry-error";
      hint.textContent = message;
      panel.append(hint);
      toggle.textContent = "收起解释";
    } else {
      panel.textContent = message;
      toggle.textContent = "重试解释";
    }
  } finally {
    delete panel.dataset.loading;
    toggle.disabled = false;
  }
}

function approvalCard(m) {
  const info = m.approvalInfo;
  const task = m.decision.workTask;
  const status =
    { approved: "已允许", denied: "已拒绝", expired: "已失效", pending: "待审批" }[m.state] || "已结束";
  return `<section class="decision-card work-approval" data-decision="${m.id}" data-task="${task}">
    <div class="row"><strong>${icon("folder")} 开工 #${task} · ${status}</strong>
    <button class="toRight" data-do="task" data-id="${task}">查看开工</button></div>
    <h3>${esc(m.decision.question)}</h3>
    ${
      info && m.state === "pending"
        ? `
      ${info.reason ? `<p>${esc(info.reason)}</p>` : ""}
      ${info.cwd ? `<small>工作目录 · ${esc(info.cwd)}</small>` : ""}
      <pre>${esc(info.detail)}</pre>
      ${info.autoReview === true ? "<small>自动审批已开启，这一项仍需你确认。</small>" : ""}
      <small>${info.turn ? "本轮剩余操作均可使用上述权限，轮次结束后失效。" : "只批准本次请求，不会创建长期规则。"}请核对命令和权限。详情不会写入群聊记录。</small>
      <div class="actions">
        <button data-do="approveWork" data-name="deny">拒绝</button>
        ${info.autoReview === false ? '<button class="ghost" data-do="approveWork" data-name="auto" title="仅允许当前展示的请求。后续权限申请交给 Codex 自动审核，仅限本次开工。">允许这次，后续自动审批</button>' : ""}
        <button class="primary" data-do="approveWork" data-name="allow">${info.turn ? "仅本轮允许" : "仅允许这一次"}</button>
      </div>`
        : ""
    }
  </section>`;
}

function workCard(m) {
  const d = m.decision;
  const pending = m.state === "pending";
  const title = pending ? "等你回答" : m.state === "expired" ? "已结束" : "已回复";
  return `<section class="decision-card work-question" data-decision="${m.id}" data-task="${d.workTask}">
    <div class="row"><strong>${icon("folder")}开工 #${d.workTask} · ${title}</strong>
      <button class="toRight" data-do="task" data-id="${d.workTask}">查看开工</button></div>
    ${pending ? progressBar(d.questions) : ""}
    ${d.questions
      .map(
        (q, i) => `<div class="work-choice" tabindex="-1">
      ${q.header ? `<small>${esc(q.header)}</small>` : ""}
      <div class="issue-heading"><h3>${d.questions.length > 1 ? i + 1 + ". " : ""}${esc(q.question)}</h3>${explainButton(i + 1)}</div>
      <div class="choice-explanation" role="status" hidden></div>
      <div class="alternatives">${q.options
        .map(
          (
            o,
            j,
          ) => `<button type="button" class="alternative" data-do="workOption" data-value="${j + 1}" aria-pressed="false" ${pending ? "" : "disabled"}>
      <span>${String.fromCharCode(65 + j)}</span><span><b>${esc(o.label)}</b>${o.description ? `<small>${esc(o.description)}</small>` : ""}</span></button>`,
        )
        .join("")}</div>
      ${pending && q.other ? `<textarea rows="2" maxlength="4000" aria-label="第 ${i + 1} 题的回答" placeholder="${q.options.length ? "也可以自己填写" : "输入你的回答"}"></textarea>` : ""}
      </div>`,
      )
      .join("")}
    ${
      pending
        ? `<small>回答会发回原任务并保存在本群。请勿填写密码或密钥。${d.queued ? "由原 Codex 客户端按队列接收。" : ""}</small>
      <div class="actions"><button class="primary" data-do="answerWork" data-id="${m.id}">${d.queued ? "排队回复原任务" : "回复开工任务"}</button></div>`
        : ""
    }
  </section>`;
}

function decisionQuestion(q, pending, index, answer) {
  const multi = index > 0;
  return `<div class="decision-question" tabindex="-1">
    <div class="issue-heading">
      <h3>${multi ? index + ". " : ""}${esc(q.question)}</h3>
      ${explainButton(index || 1)}
      ${multi && pending ? '<button type="button" class="hold-issue" data-do="decideOption" data-value="0" aria-pressed="false">暂缓</button>' : ""}
    </div>
    ${q.context ? `<small class="issue-context">${esc(q.context)}</small>` : ""}
    <div class="choice-explanation" role="status" hidden></div>
    <div class="alternatives">
    ${q.options
      .map(
        (
          item,
          i,
        ) => `<button type="button" class="alternative" data-do="decideOption" data-value="${i + 1}" aria-pressed="${answer?.option === i + 1}" ${pending ? "" : "disabled"}>
      <span>${String.fromCharCode(65 + i)}</span>
      <span><b>${esc(item.label)}</b>${q.recommended === i + 1 ? "<em>建议</em>" : ""}
      ${item.benefit ? `<small>${esc(item.benefit)}</small>` : ""}${item.cost ? `<small class="cost">取舍 · ${esc(item.cost)}</small>` : ""}</span>
    </button>`,
      )
      .join("")}</div>
    ${q.recommended ? `<p class="why"><b>建议理由</b> ${esc(q.reason)}</p>` : ""}
    ${pending ? `<textarea rows="${multi ? 1 : 2}" maxlength="4000" placeholder="补充条件或写下你的决定" aria-label="${multi ? "第 " + index + " 项的决定" : "我的决定"}"></textarea>` : answer?.defer ? '<small class="issue-deferred">本项暂缓</small>' : answer?.text ? `<p class="own-answer">${esc(answer.text)}</p>` : ""}
  </div>`;
}

function progressBar(questions) {
  if (!questions?.length || questions.length < 2) return "";
  return `<div class="choice-progress">
    <b role="status">已答 0/${questions.length}</b>
    <div class="choice-steps">${questions.map((q, i) => `<button type="button" data-do="choiceStep" data-index="${i}" title="${esc(q.question)}" aria-label="第 ${i + 1} 项，未答">${i + 1}</button>`).join("")}</div>
    <button type="button" data-do="choiceStep" class="next-choice">下一未答项</button>
  </div>`;
}

function updateProgress(card) {
  const bar = card.querySelector(".choice-progress");
  if (!bar) return;
  const groups = card.querySelectorAll(".decision-question, .work-choice");
  let count = 0,
    deferred = 0,
    next = -1;
  groups.forEach((g, i) => {
    const chosen = g.querySelector("[aria-pressed=true]")?.dataset.value;
    const later = chosen === "0";
    const ok = !later && !!(chosen || g.querySelector("textarea")?.value.trim());
    if (later) deferred++;
    else if (ok) count++;
    else if (next < 0) next = i;
    const btn = bar.querySelector(`[data-index="${i}"]`);
    btn.dataset.state = later ? "defer" : ok ? "done" : "";
    btn.setAttribute("aria-label", `第 ${i + 1} 项，${later ? "暂缓" : ok ? "已答" : "未答"}`);
  });
  const label = `已答 ${count}/${groups.length}${deferred ? ` · 暂缓 ${deferred}` : ""}`;
  const status = bar.querySelector("b");
  if (status.textContent !== label) status.textContent = label;
  const jump = bar.querySelector(".next-choice");
  jump.dataset.next = next;
  jump.textContent = next < 0 ? "去确认" : "下一未答项";
}

// 仅对普通讨论保留当前窗口中的选择草稿。开工提问和权限审批不写入浏览器存储。
function saveDraft(card) {
  updateProgress(card);
  const key = card.dataset.draftKey;
  if (!key) return;
  const parts = Array.from(card.querySelectorAll(".decision-question"), (q) => ({
    selected: q.querySelector("[aria-pressed=true]")?.dataset.value,
    text: q.querySelector("textarea")?.value || "",
  }));
  try {
    if (!parts.some((p) => p.selected || p.text)) return sessionStorage.removeItem(key);
    for (const part of parts) part.text = safeText(part.text);
    sessionStorage.setItem(key, JSON.stringify(parts));
  } catch {
    /* 窗口存储不可用时保留页面内的填写内容。 */
  }
}

function restoreDraft(card, room) {
  if (card.dataset.draftKey || card.dataset.task || !card.querySelector("[data-do=decide]")) return;
  const key = `decision:${room}:${card.dataset.decision}`;
  card.dataset.draftKey = key;
  try {
    const stored = JSON.parse(sessionStorage.getItem(key) || "null");
    const groups = card.querySelectorAll(".decision-question");
    if (!Array.isArray(stored) || stored.length !== groups.length) return;
    groups.forEach((g, i) => {
      const p = stored[i];
      if (typeof p?.text === "string") g.querySelector("textarea").value = p.text.slice(0, 4000);
      for (const btn of g.querySelectorAll("[data-do=decideOption]")) {
        btn.setAttribute("aria-pressed", String(btn.dataset.value === p?.selected));
      }
    });
    updateProgress(card);
  } catch {
    /* 忽略损坏或已过期的草稿。 */
  }
}

export function decisionCard(m) {
  const d = m.decision;
  if (d.approval) return approvalCard(m);
  if (d.workTask) return workCard(m);
  const pending = m.state === "pending";
  const held =
    m.state === "deferred" ? d.questions?.length || 1 : d.responses?.filter((r) => r.defer).length || 0;
  const status = pending
    ? d.dispute
      ? "请你裁定"
      : "请你决定"
    : m.state === "deferred"
      ? "已搁置"
      : held
        ? "已部分决定"
        : "已决定";
  return `<section class="decision-card${d.questions ? " multi-card" : ""}" data-decision="${m.id}">
    <div class="row"><strong>${icon("compare")} ${status}${d.questions ? " · " + d.questions.length + " 项" : ""}</strong>
    ${(d.dispute || d.explanation || d.fromMessage) && m.related ? `<button class="toRight" data-do="locate" data-id="${m.related}">${d.explanation ? "查看总结" : "查看原发言"}</button>` : ""}</div>
    ${pending ? progressBar(d.questions) : ""}
    ${d.questions ? d.questions.map((q, i) => decisionQuestion(q, pending, i + 1, d.responses?.[i])).join("") : decisionQuestion(d, pending, 0, d.responses?.[0])}
    ${
      !pending && (d.resolutionId || held)
        ? `<div class="decision-followup">
      ${d.resolutionId ? `<button data-do="locate" data-id="${d.resolutionId}">当时的答复 #${d.resolutionId}</button>` : ""}
      ${held ? (m.choiceId ? `<button data-do="locate" data-id="${m.choiceId}">查看后续 #${m.choiceId}</button>` : `<button data-do="revisitChoice" data-id="${m.id}">继续处理暂缓的 ${held} 项</button>`) : ""}
    </div>`
        : ""
    }
    ${
      pending
        ? `${d.questions ? "<small>本次仅决定讨论方向，执行权限另行确认。</small>" : ""}
    <div class="actions">
      <button data-do="decide" data-id="${m.id}" data-name="defer">${d.questions ? "全部暂缓" : "暂不决定"}</button>
      <button class="ghost" data-do="decide" data-id="${m.id}" data-name="record">只记录</button>
      <button class="primary" data-do="decide" data-id="${m.id}" data-name="continue">确认并继续讨论</button>
    </div>`
        : ""
    }
  </section>`;
}

export function decisions({ post, toast, job, settings, summary }) {
  document.addEventListener("input", (event) => {
    if (!(event.target instanceof HTMLTextAreaElement)) return;
    const group = event.target.closest(".work-choice");
    group?.querySelector('[aria-pressed="true"]')?.setAttribute("aria-pressed", "false");
    event.target
      .closest(".decision-question")
      ?.querySelector(".hold-issue")
      ?.setAttribute("aria-pressed", "false");
    const card = event.target.closest(".decision-card");
    if (card) saveDraft(card);
  });
  return async function action(button) {
    const { do: key, id, name } = button.dataset;
    const card = button.closest(".decision-card");
    if (key === "choiceStep") {
      const index = Number(button.dataset.index ?? button.dataset.next);
      const target =
        index === -1
          ? card.querySelector(".actions")
          : card.querySelectorAll(".decision-question, .work-choice")[index];
      if (!target) return;
      target.focus({ preventScroll: true });
      target.scrollIntoView({ block: index === -1 ? "center" : "start", behavior: "instant" });
      return;
    }
    if (key === "approveWork") {
      if (card.dataset.busy) return;
      card.dataset.busy = "1";
      try {
        await post(`/tasks/${card.dataset.task}/approvals/${card.dataset.decision}`, {
          allow: name === "allow" || name === "auto",
          ...(name === "auto" ? { auto_review: true } : {}),
        });
        toast(
          name === "auto"
            ? "已允许本次申请，后续由 Codex 自动审批"
            : name === "allow"
              ? "已允许本次申请"
              : "已拒绝本次申请",
        );
      } finally {
        delete card.dataset.busy;
      }
      return;
    }
    if (key === "explainChoice") return explainChoice(button, card, post, summary);
    if (key === "workOption") {
      const group = button.closest(".work-choice");
      const checked = button.getAttribute("aria-pressed") === "true";
      group.querySelector('[aria-pressed="true"]')?.setAttribute("aria-pressed", "false");
      button.setAttribute("aria-pressed", String(!checked));
      const text = group.querySelector("textarea");
      if (text) text.value = "";
      updateProgress(card);
      return;
    }
    if (key === "answerWork") {
      if (card.dataset.busy) return;
      const answers = Array.from(card.querySelectorAll(".work-choice"), (group) => ({
        option: Number(group.querySelector('[aria-pressed="true"]')?.dataset.value || 0),
        text: group.querySelector("textarea")?.value.trim() || "",
      }));
      if (answers.some((a) => !a.option && !a.text)) throw new Error("请逐项选择或填写回答");
      card.dataset.busy = "1";
      try {
        await post("/tasks/" + card.dataset.task + "/questions/" + id, { answers });
        toast("已提交给原开工任务");
      } finally {
        delete card.dataset.busy;
      }
      return;
    }
    if (key === "decideOption") {
      const issue = button.closest(".decision-question");
      const previous = button.getAttribute("aria-pressed") === "true";
      for (const option of issue.querySelectorAll("[aria-pressed]"))
        option.setAttribute("aria-pressed", "false");
      button.setAttribute("aria-pressed", String(!previous));
      saveDraft(card);
      return;
    }
    const multi = card.classList.contains("multi-card");
    const answers = Array.from(card.querySelectorAll(".decision-question"), (issue, i) => {
      const selected = issue.querySelector("[aria-pressed=true]")?.dataset.value;
      if (selected === "0") return { defer: true };
      const option = Number(selected || 0);
      const text = issue.querySelector("textarea").value.trim();
      if (name !== "defer" && !option && !text) {
        issue.scrollIntoView({ block: "center" });
        throw new Error(multi ? `请回答或暂缓第 ${i + 1} 项` : "请选择一个方案，或写下自己的决定");
      }
      return { option, text };
    });
    if (name === "continue" && job()) throw new Error("当前仍有人发言，可以先记录决定");
    if (card.dataset.busy) return;
    card.dataset.busy = "1";
    try {
      const payload = name === "defer" ? {} : multi ? { answers } : answers[0];
      const result = await post("/decisions/" + id, { action: name, ...payload });
      try {
        if (card.dataset.draftKey) sessionStorage.removeItem(card.dataset.draftKey);
      } catch {}
      if (result.warning) toast(result.warning);
      else if (result.deferred) toast("已暂缓，稍后可从原卡片继续");
      else if (name === "continue" && settings().rotation === "manual") toast("已记录决定，手动点名后继续");
      else toast(name === "defer" ? "已搁置" : name === "record" ? "已记录决定" : "已带入下一轮讨论");
    } finally {
      delete card.dataset.busy;
    }
  };
}

// 弹窗与聊天记录共用一张卡，关闭弹窗也保留尚未提交的选项和文字。
export function rulingPopup({ data, job }) {
  const box = dialog();
  const shown = new Set();
  let current = 0;
  function show(message) {
    if (
      box.open ||
      !message?.decision ||
      (job() && !message.decision.workTask) ||
      message.state !== "pending"
    )
      return;
    const card = $("log").querySelector(`.decision-card[data-decision="${message.id}"]`);
    if (!card) return;
    current = message.id;
    shown.add(current);
    const marker = document.createComment("待裁定");
    card.replaceWith(marker);
    if (box.contains($("toast"))) document.body.append($("toast"));
    box.classList.add("large");
    const d = message.decision;
    const author =
      message.author === "system"
        ? "讨论室"
        : labels[message.author] + (d.dispute ? " · 争议总结" : d.explanation ? " · 总结" : "");
    const title = d.approval
      ? "Codex 等待你审批"
      : d.workTask
        ? "项目需要你确认"
        : d.dispute
          ? "讨论已暂停，等你裁定"
          : d.explanation
            ? "总结中有事项等你决定"
            : "请你做决定";
    box.innerHTML = `<section class="dialog ruling-dialog">
      <div class="heading"><h2>${title}</h2>
        <button data-do="cancel" aria-label="稍后处理" class="icon">${icon("x")}</button></div>
      ${d.approval ? "" : `<div class="ruling-lead"><small>${esc(author)}</small><p>${esc(message.decision.lead)}</p></div>`}
    </section>`;
    box.querySelector(".ruling-dialog").append(card);
    function restore() {
      // 从待办或进展切到题卡，上一页的 close 事件可能在本页打开之后才送达。
      if (box.open && box.contains(card)) return;
      box.removeEventListener("close", restore);
      if (current === message.id) current = 0;
      if (marker.isConnected) marker.replaceWith(card);
      else card.remove();
    }
    box.addEventListener("close", restore);
    box.showModal();
    box.scrollTop = 0;
  }
  function sync(refresh = false) {
    if (!data() || data().webDevice?.permission === "view") return;
    if (refresh) {
      for (const card of $("log").querySelectorAll(".decision-card:not([data-task])")) {
        if (card instanceof HTMLElement) restoreDraft(card, data().room.id);
      }
    }
    const pending = data().messages.filter((m) => m.decision && m.state === "pending");
    if (current) {
      if (!pending.some((m) => m.id === current) && box.open) box.close();
      return;
    }
    const next =
      pending.find((m) => m.decision.workTask && !shown.has(m.id)) || pending.find((m) => !shown.has(m.id));
    if (next) show(next);
  }
  box.addEventListener("close", () => queueMicrotask(() => sync()));
  return { sync, open: (id) => show(data().messages.find((m) => m.id === Number(id))) };
}
