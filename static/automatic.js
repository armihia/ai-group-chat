import { $, area, esc, input, option, select, time, labels, efforts, icon } from "./ui.js";
import { familyOf } from "./model-picker.js";
import { documentPage } from "./rich.js";
import { quotaControls, quotaSummary } from "./free-rules.js";

export function automaticSetup(snapshot) {
  const goals = snapshot.memory.filter((m) => m.status === "active" && m.kind === "goal");
  return {
    goal: snapshot.automation?.goal || goals.map((m) => m.title + " · " + m.body).join("\n"),
    quota_stops: structuredClone(snapshot.room.settings.free_rules.quota_stops || {}),
    document: snapshot.pendingBrief || 0,
  };
}

export function automaticFields(data, plan) {
  const goals = data().memory.filter((m) => m.status === "active" && ["goal", "stage"].includes(m.kind));
  const pending = data().messages.find(
    (m) => m.id === data().pendingBrief && (plan.resume_after == null || plan.document === m.id),
  );
  return `<div class="auto-fields">
    <label>长期目标与验收条件<textarea id="autoGoal" class="field" rows="4" maxlength="24000" placeholder="描述最终结果和验收标准">${esc(plan.goal)}</textarea></label>
    ${goals.length ? `<select id="useGoal" aria-label="从记忆加入目标">${option("", "从记忆加入目标", true)}${goals.map((m) => option(m.id, (m.kind === "goal" ? "长期目标" : "阶段目标") + " · " + m.title, false)).join("")}</select>` : ""}
    ${pending ? `<label class="archive-option"><input id="autoFirst" type="checkbox" value="${pending.id}" ${plan.document === pending.id ? "checked" : ""}>先发放 #${pending.id}《${esc(pending.title)}》</label>` : ""}
    ${quotaControls(data, plan, true, true)}
    <p>按本群分工持续复核，自动交付到所选项目，收到回报后继续讨论。开启后会关闭「向我提问」。</p>
  </div>`;
}

export function bindAutomatic(data, plan) {
  const goal = area("autoGoal");
  goal.oninput = () => (plan.goal = goal.value);
  const selectGoal = select("useGoal");
  if (selectGoal)
    selectGoal.onchange = () => {
      const item = data().memory.find((m) => m.id === Number(selectGoal.value));
      if (item)
        goal.value = plan.goal = [goal.value.trim(), item.title + " · " + item.body]
          .filter(Boolean)
          .join("\n");
      selectGoal.value = "";
    };
  const first = input("autoFirst");
  if (first) first.onchange = () => (plan.document = first.checked ? Number(first.value) : 0);
  for (const field of $("quotaStops").querySelectorAll("input[data-quota-member]")) {
    if (!(field instanceof HTMLInputElement)) continue;
    field.oninput = () => {
      const { quotaMember: name, period } = field.dataset;
      const row = (plan.quota_stops[name] ??= {});
      if (field.validity.valid && field.valueAsNumber > 0) row[period] = field.valueAsNumber;
      else delete row[period];
      if (!Object.keys(row).length) delete plan.quota_stops[name];
      $("quotaStopSummary").textContent = quotaSummary(plan.quota_stops) || "未设置";
    };
  }
}

export function automaticSummary(data, plan) {
  if (!plan.goal.trim() || plan.goal.length > 24000) {
    area("autoGoal").focus();
    throw new Error("请填写完整的长期目标和验收条件，最多 24000 字");
  }
  for (const field of $("quotaStops").querySelectorAll("input[data-quota-member]")) {
    if (
      field instanceof HTMLInputElement &&
      (!field.validity.valid || (field.value && field.valueAsNumber <= 0))
    ) {
      $("quotaStops").setAttribute("open", "");
      field.focus();
      throw new Error("请填写大于 0 且不超过 100 的百分比，或留空");
    }
  }
  const first = data().messages.find((m) => m.id === plan.document);
  if (plan.document && (!first || data().pendingBrief !== plan.document))
    throw new Error("待派发卡片已经变化，请重新开启");
  return `<section class="chunk"><b>长期目标</b><p class="raw">${esc(plan.goal)}</p>
    <b>停止条件</b><p>长期目标达成、成员额度耗尽${quotaSummary(plan.quota_stops) ? "，或" + esc(quotaSummary(plan.quota_stops)) : ""}。</p>
    <p>${first ? "先发放 #" + first.id + "《" + esc(first.title) + "》" : plan.resume_after != null ? "沿用上次的复核与回报进度" : "从当前讨论开始"}。之后自动派发新开工文档并复核回报，直至停止。关闭窗口不影响本机服务，服务重新启动后恢复进度。</p>
    ${first ? `<details><summary>核对首份开工文档</summary>${documentPage(first)}</details>` : ""}
  </section>`;
}

export function automaticBar(flow) {
  if (!flow?.active) return "";
  const phase = flow.retry_at
    ? "等待重试 · " + time(flow.retry_at)
    : flow.phase === "deliver"
      ? "准备派发 #" + flow.brief
      : flow.phase === "working"
        ? "等待开工 #" + flow.task + " 回报"
        : "持续讨论";
  return `<div class="controls auto-progress"><button data-do="showAutomatic" class="ell" title="${esc(flow.goal)}">全自动 · ${phase} · 已回报 ${flow.cycles} 次</button>
    <span class="ell" title="${esc(flow.reason || flow.destination)}">${esc(flow.reason || flow.destination)}</span>
    <button data-do="pauseAutomatic" title="暂停后可继续，已派出的开工不受影响">暂停全自动</button>
    <button class="danger toRight" data-do="stopAutomatic">关闭全自动</button>
  </div>`;
}

function nextLabel(next) {
  switch (next.kind) {
    case "deliver":
      return `先发放已核对的开工稿 #${next.brief}`;
    case "report":
      return `先复核已收到的回报 #${next.report}，不重派开工 #${next.task}`;
    case "working":
      return `开工 #${next.task} 仍在运行，等回报后继续`;
    case "recover":
      return `继续核对开工 #${next.task} 的原客户端回报，不重复发放`;
    case "interrupted":
      return `开工 #${next.task} 缺少回报，先核对已有工作`;
    case "revise":
      return `开工稿 #${next.brief} 已变化，先回到讨论复核`;
    default:
      return [
        next.report ? "围绕回报 #" + next.report : "接着讨论",
        next.speaker ? labels[next.speaker] + " · " + next.role : "",
      ]
        .filter(Boolean)
        .join("，下一位是 ");
  }
}

export function resumeView(d, plan) {
  const a = plan.settings,
    mode = a.access?.mode;
  const chosen = familyOf(d, a.member, a.model || a.choice?.model);
  const effort = a.choice?.effort;
  const model = chosen?.label || a.model || a.choice?.model || "跟随成员";
  const where = a.native?.path || d.projects.find((p) => p.id === a.project)?.path || "";
  const stops = d.room.settings.free_rules.quota_stops || {};
  const selected = a.memories || [];
  const doc = plan.next.kind === "deliver" ? d.messages.find((m) => m.id === plan.next.brief) : null;
  const blocked = plan.planProblem || plan.targetProblem;
  const thresholds = Object.entries(stops).flatMap(([member, windows]) =>
    Object.entries(windows).map(([period, limit]) => {
      const left = d.members.find((m) => m.id === member)?.remaining?.[period];
      return `<div><span>${esc(labels[member])} · ${period === "weekly" ? "每周" : "5 小时"}</span><b>${left == null ? "恢复前检查余额" : `最近读数 ${left}%`}，低于 ${limit}% 暂停</b></div>`;
    }),
  );
  return `<section class="resume-plan" data-room="${esc(d.room.id)}" data-after="${plan.after}">
    <div class="resume-next"><small>恢复后的第一步</small><b>${esc(nextLabel(plan.next))}</b><small>已复核 ${plan.reviews} 轮 · 收到 ${plan.cycles} 份回报</small></div>
    <div class="resume-rows">
      <div><span>上次暂停原因</span><b>${esc(plan.reason || "手动暂停")}</b></div>
      ${thresholds.join("")}
      <div><span>交付位置</span><b>${esc(plan.destination)}<small>${esc(where)}${a.session ? " · " + esc(a.session.id) : ""}</small></b></div>
      <div><span>执行模型</span><b>${esc(model)}${effort ? " · " + esc(efforts[effort] || effort) : ""}</b></div>
      ${mode ? `<div><span>执行权限</span><b>${{ inherit: "沿用原任务", offline: "仅离线", ask: "按需审批", network: "允许联网" }[mode]}${a.access.auto_review ? " · 自动审批" : ""}${a.allow_owner_queue ? " · 允许原客户端排队" : ""}<small>${a.access.scope ? "上次的付费范围 · " + esc(a.access.scope) : "未单独授权付费"}</small></b></div>` : ""}
      ${a.handoff || plan.auto_handoff ? `<div><span>摘要交接</span><b>${a.handoff ? "接手开工 #" + a.handoff : "末次输入达到 10 万 token 后启用"}</b></div>` : ""}
    </div>
    ${doc ? `<details class="chunk"><summary>待发稿 #${doc.id} · ${esc(doc.title)}</summary>${documentPage(doc)}</details>` : ""}
    <details class="chunk"><summary>长期目标与验收条件</summary><p class="raw">${esc(plan.goal)}</p></details>
    ${
      selected.length || a.charter_id
        ? `<details class="chunk"><summary>共享背景 · ${selected.length} 条记忆${a.charter_id ? " · 本群约定 #" + a.charter_id : ""}</summary>
        ${selected
          .map((id) => {
            const m = d.memory.find((e) => e.id === id && e.status === "active");
            return `<p>M${id} · ${m ? esc(m.displayTitle || m.title) : "已变更，需重新核对"}</p>`;
          })
          .join("")}</details>`
        : ""
    }
    ${plan.next.orderChanged ? "<small>分工已有变化，按当前安排从第一位重新接话。</small>" : ""}
    <small>确认后先刷新额度，再按当前分工继续讨论、自动交付和复核回报。${d.room.settings.ask_on_dispute ? "将关闭「争议时向我提问」。" : ""}</small>
    <div class="resume-error" role="status" ${blocked ? "" : "hidden"}>${esc(blocked)}</div>
    <details class="resume-options">
      <summary>重新设置或结束计划</summary>
      <p>结束后保留讨论记录与开工回报，已派出的任务照常进行。下次开启时重新设置。</p>
      <div class="actions">
        <button data-do="newAutomatic" class="ghost">重新设置</button>
        <button class="danger" data-do="endPausedPlan">结束本次计划</button>
      </div>
    </details>
    <div class="actions">
      <button class="ghost" data-do="usagePanel">查看用量</button>
      ${plan.next.kind !== "working" ? `<button data-do="adjustAutomatic" class="${!plan.planProblem && blocked ? "primary" : "ghost"}">调整后继续</button>` : ""}
      ${plan.planProblem ? `<button data-do="settingsPage" data-page="schedule" class="primary">调整分工</button>` : !blocked && plan.next.kind !== "working" ? `<button class="primary" data-do="resumeAutomatic">${icon("resume")}核对额度并恢复</button>` : ""}
    </div>
  </section>`;
}
