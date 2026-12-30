import {
  $,
  agents,
  area,
  avatar,
  efforts,
  enabled,
  esc,
  icon,
  input,
  labels,
  option,
  percentage,
  reason,
  select,
} from "./ui.js";
import { familyOf, modelPicker } from "./model-picker.js";

const roles = { lead: "主提人", advisor: "建议人", reviewer: "复核人" };
const periods = { "5h": "5 小时", weekly: "每周" };

export function quotaSummary(stops = {}) {
  return Object.entries(stops)
    .flatMap(([name, windows]) =>
      Object.entries(windows).map(
        ([period, value]) => `${labels[name]} ${periods[period]}剩余低于 ${value}%`,
      ),
    )
    .join("，或 ");
}
const depth = { follow: "跟随群聊", detailed: "充分展开", balanced: "适度展开", short: "只说要点" };

export function memberRole(cfg, member, editable = false) {
  const rules = cfg.free_rules;
  if (cfg.rotation !== "free" || !rules) return "";
  const regular = cfg.free_order.length ? cfg.free_order : agents;
  const reviewer =
    rules.mode === "review"
      ? rules.reviewer.member
      : rules.goal_reviewer ||
        (rules.mode === "custom" ? rules.steps.at(-1)?.member : regular.filter(enabled).at(-1));
  if (rules.mode === "regular" && (!rules.until_goal || member !== reviewer)) return "";
  const steps =
    rules.mode === "custom"
      ? rules.steps
      : rules.mode === "review"
        ? Object.entries(roles).map(([k, title]) => ({ ...rules[k], title }))
        : [];
  const names = steps.filter((s) => s.member === member).map((s) => s.title);
  if (rules.until_goal && reviewer === member && !names.some((n) => n.includes("复核")))
    names.push("目标复核");
  const text = names.join(" · ") || "未安排";
  if (editable && names.length)
    return `<button class="role-tag ell" data-do="settingsPage" data-page="schedule" data-name="${member}" title="编辑分工">${esc(text)}</button>`;
  return `<span class="role-tag ell" title="${esc(text)}">${esc(text)}</span>`;
}

export function quotaControls(data, rules, quotaOpen, automatic = false) {
  if (!rules.quota_stops) return "";
  const fields = data().members.map(({ id, label, remaining }) => {
    const values = Object.entries(periods).map(([period, title]) => {
      const current = remaining?.[period];
      const hint = current == null ? "暂无读数" : "余 " + percentage(current);
      return `<label class="quota-stop-cell">
          <span><input class="field" type="number" min="0" max="100" step="any" inputmode="decimal"
            data-quota-member="${id}" data-period="${period}" aria-label="${esc(label)} ${title}剩余低于"
            value="${rules.quota_stops[id]?.[period] ?? ""}" placeholder="不限">%</span>
          <small>${esc(hint)}</small></label>`;
    });
    return `<b>${esc(label)}</b>${values.join("")}`;
  });
  return `<details class="quota-stops" id="quotaStops" ${quotaOpen ? "open" : ""}>
      <summary>按剩余额度暂停<small id="quotaStopSummary">${esc(quotaSummary(rules.quota_stops) || "未设置")}</small></summary>
      <div class="quota-stop-grid">
        <b>成员</b><b>5 小时低于</b><b>每周低于</b>${fields.join("")}
      </div>
      <small>${automatic ? "讨论成员或执行者低于任一阈值时暂停。已设阈值但缺少读数时等刷新，留空则用尽才停。" : "本轮成员任一项低于阈值时暂停。留空或读数缺失时跳过该项。"}</small>
    </details>`;
}

export function freeRuleEditor(data, redraw) {
  const rules = structuredClone(data().room.settings.free_rules);
  let quotaOpen = !!quotaSummary(rules.quota_stops);
  const review = () => rules.mode === "review";
  const custom = () => rules.mode === "custom";
  const assigned = () => review() || custom();
  const stages = () => data().memory.filter((m) => m.kind === "stage" && m.status === "active");
  const entries = () =>
    custom() ? rules.steps.map((s, i) => [i, s]) : Object.entries(roles).map(([key]) => [key, rules[key]]);

  function changeMode(mode) {
    if (mode !== rules.mode) rules.goal_model = "";
    if (mode === "custom" && !rules.steps.length) {
      rules.steps = Object.entries(roles).map(([key, title]) => ({ ...rules[key], title, guidance: "" }));
    }
    rules.mode = mode;
  }
  function focusMember(name) {
    if (!assigned()) return;
    const item = entries().find(([, role]) => role.member === name);
    if (item) select("member-" + item[0]).focus();
  }
  function editStep(key, index) {
    const steps = rules.steps;
    const last = steps.at(-1)?.member;
    if (key === "addStep") {
      if (steps.length >= 12) return;
      index = steps.length;
      const member = agents.find((a) => !steps.some((s) => s.member === a)) || steps[0].member;
      steps.push({ member, model: "", title: "新角色", guidance: "", depth: "follow", effort: "" });
    } else if (key === "deleteStep") {
      if (steps.length === 1) return;
      steps.splice(index, 1);
      index = Math.min(index, steps.length - 1);
    } else {
      const to = index + (key === "stepUp" ? -1 : 1);
      if (!steps[to]) return;
      [steps[index], steps[to]] = [steps[to], steps[index]];
      index = to;
    }
    if (last !== steps.at(-1)?.member && !rules.goal_reviewer) rules.goal_model = "";
    redraw();
    const field = input("title-" + index);
    field.scrollIntoView({ block: "center" });
    if (key === "addStep") field.select();
  }

  function strengths(role) {
    const model = familyOf(data(), role.member, role.model);
    const supported = model?.efforts || [];
    const inherited = data().room.settings[role.member]?.effort;
    const fallback =
      role.model && inherited && !supported.includes(inherited) && model?.default
        ? "模型默认 · " + (efforts[model.default] || model.default)
        : "跟随成员";
    const values = [...new Set(["", ...supported, role.effort])];
    return values
      .map((v) =>
        option(
          v,
          v ? (efforts[v] || v) + (supported.includes(v) ? "" : "（若支持）") : fallback,
          role.effort === v,
        ),
      )
      .join("");
  }
  function roleSection([key, role]) {
    const title = custom() ? `第 ${key + 1} 步` : roles[key];
    return `<div class="role-card">
      ${
        custom()
          ? `<div class="step-heading">
        <b>${key + 1}</b>
        <input class="field" id="title-${key}" maxlength="40" value="${esc(role.title)}" aria-label="${title}角色名称" placeholder="角色名称">
        <button data-do="stepUp" data-id="${key}" title="上移" ${key === 0 ? "disabled" : ""}>↑</button>
        <button data-do="stepDown" data-id="${key}" title="下移" ${key === rules.steps.length - 1 ? "disabled" : ""}>↓</button>
        <button data-do="deleteStep" data-id="${key}" title="移除这一步" ${rules.steps.length === 1 ? "disabled" : ""}>${icon("x")}</button>
      </div>`
          : ""
      }
      <div class="role-fields">
        <label><span>${custom() ? "成员" : title}${reason(role.member) ? `<small class="role-warning">${esc(reason(role.member))}</small>` : ""}</span>
          <span class="role-member">${avatar(role.member)}<select id="member-${key}" aria-label="${title}成员">
          ${agents.map((a) => option(a, labels[a], a === role.member)).join("")}
        </select></span></label>
        <label>模型${modelPicker(data(), role.member, "model-" + key, role.model, title + "模型")}</label>
        <label>回答详略<select id="depth-${key}" aria-label="${title}回答详略">${Object.entries(depth)
          .map(([v, t]) => option(v, t, role.depth === v))
          .join("")}</select></label>
        <label>思考强度<select id="effort-${key}" aria-label="${title}思考强度">${strengths(role)}</select></label>
      </div>
      <textarea id="guide-${key}" class="field" rows="2" maxlength="2000" aria-label="${title}要求" placeholder="写下对${title}的要求">${esc(role.guidance)}</textarea>
    </div>`;
  }
  function heading() {
    return `<div class="row free-mode"><h3>自由讨论规则</h3>
      <div class="choice" id="freeMode">
        <button data-do="freeMode" data-name="regular" class="${assigned() ? "" : "picked"}">常规轮流</button>
        <button data-do="freeMode" data-name="review" class="${review() ? "picked" : ""}">两人讨论后复核</button>
        <button data-do="freeMode" data-name="custom" class="${custom() ? "picked" : ""}">自定义分工</button>
      </div></div>`;
  }
  function body() {
    const description = rules.until_goal
      ? review()
        ? `<b>${labels[rules.lead.member]}</b> 提方案，<b>${labels[rules.advisor.member]}</b> 评议，<b>${labels[rules.reviewer.member]}</b> 每轮督促修改。双方同意同一版后才可判定达成。`
        : "按分工依次发言。复核人对照短期目标验收，未达标时提出下一轮修改要求。"
      : review()
        ? `<b>${labels[rules.lead.member]}</b> 提方案，<b>${labels[rules.advisor.member]}</b> 给建议。双方同意后请 <b>${labels[rules.reviewer.member]}</b> 复核。同一成员可用不同模型分担角色。`
        : "按顺序发言，同一成员可承担多个角色。默认一轮后暂停。";
    const flow = assigned()
      ? `<div class="flow-example">${description}</div>
      <div class="role-grid">${entries().map(roleSection).join("")}</div>
      ${custom() ? `<button class="ghost" data-do="addStep" ${rules.steps.length >= 12 ? "disabled" : ""}>${icon("plus")}添加步骤</button>` : ""}
      <label class="archive-option"><input type="checkbox" id="memberStyles" ${rules.member_styles ? "checked" : ""}>使用个人风格（共享风格始终生效）</label>`
      : "";
    return `${flow}<label>本群补充规则<textarea class="field" rows="2" id="freeGuidance" maxlength="4000" placeholder="例如，每次修改都说明依据和遗留问题。">${esc(rules.guidance)}</textarea></label>`;
  }
  function limitControls(limit, regular) {
    const goal = rules.until_goal;
    const last = custom() ? rules.steps.at(-1).member : regular.filter(enabled).at(-1);
    const reviewBy = review() ? rules.reviewer.member : rules.goal_reviewer || last;
    const linked = stages();
    const removed = rules.goal_ids.filter((id) => !linked.some((m) => m.id === id));
    const choices = linked
      .map(
        (m) =>
          `<label class="stage-choice"><input type="checkbox" data-stage="${m.id}" ${rules.goal_ids.includes(m.id) ? "checked" : ""}/><span>${esc(m.title)}<small>${esc(m.body)}</small></span></label>`,
      )
      .join("");
    const number = (id, value, label) =>
      `<label>${label}<input type="number" class="field" id="${id}" min="1" step="1" value="${value}" inputmode="numeric" required></label>`;
    return `<section class="end-settings">
      <div class="two-fields"><label>结束条件<select id="endPolicy">
        ${option("count", "按发言次数", !goal)}${option("goal", "持续到短期目标达成", goal)}
      </select></label>${goal ? number("maxReviews", rules.max_reviews, "最多自动复核轮数") : number("limit", limit, "每轮常规发言上限")}</div>
      ${
        goal
          ? `<div class="goal-input">
        ${choices ? `<div class="stage-choices"><b>选用记忆中的阶段目标</b>${choices}</div>` : ""}
        ${removed.length ? '<small class="role-warning">原阶段目标已更新或归档，请重新选择。</small>' : ""}
        <label>短期目标与达标条件<textarea class="field" id="goalText" rows="3" maxlength="4000" placeholder="例如，比较两套方案，列出各自的成本与风险，再给出推荐。">${esc(rules.goal_text)}</textarea></label>
        ${
          review()
            ? `<b>目标复核人 · ${labels[reviewBy]}</b>`
            : `<div class="two-fields"><label>目标复核人<select id="goalReviewer">${option("", (custom() ? "沿用分工末步" : "沿用顺序末位") + (last ? " · " + labels[last] : ""), !rules.goal_reviewer)}${agents.map((a) => option(a, labels[a], rules.goal_reviewer === a)).join("")}</select></label>
                ${reviewBy ? `<label>复核模型${modelPicker(data(), reviewBy, "goalModel", rules.goal_model, "目标复核模型", last === reviewBy ? "沿用末步" : "跟随成员")}</label>` : ""}</div>`
        }
        ${reviewBy && reason(reviewBy) ? `<small class="role-warning">${esc(labels[reviewBy])} ${esc(reason(reviewBy))}，暂时无法开始。</small>` : ""}
        ${custom() && last !== reviewBy ? `<small>现有分工走完后，另请 ${labels[reviewBy]} 做目标复核。</small>` : ""}
        ${quotaControls(data, rules, quotaOpen)}
        <small>每轮复核。成员额度用尽、要求重复、连续两轮无进展或等你决定时暂停。继续后重新计数。</small>
      </div>`
          : custom()
            ? `<label class="archive-option"><input id="repeatSteps" type="checkbox" ${rules.repeat_steps ? "checked" : ""}>按分工循环至发言上限</label>`
            : ""
      }
      ${
        review() && !goal
          ? `<div class="two-fields cycle-limits"><label>复核打回后<select id="onReturn">
        ${option("revise", "回到主提人修订", rules.on_return === "revise")}
        ${option("pause", "暂停，等我点继续", rules.on_return === "pause")}</select></label>
        <label>本轮累计退修<select id="returnLimit">
          ${[1, 2, 3, 4, 0].map((n) => option(n, n ? n + " 次后暂停提醒" : "不额外暂停", (rules.return_limit ?? 2) === n)).join("")}
        </select></label></div>`
          : ""
      }</section>`;
  }
  function validate() {
    if (review()) {
      const identities = new Set(
        entries().map(
          ([, role]) =>
            role.member + ":" + (familyOf(data(), role.member, role.model)?.id || role.model || ""),
        ),
      );
      if (identities.size !== 3) throw new Error("同一成员承担多个角色时，请为每个角色选择不同的模型");
    }
    if (assigned()) {
      for (const [key, role] of entries()) {
        if (role.model && !familyOf(data(), role.member, role.model)) {
          select("model-" + key).focus();
          throw new Error("该角色的模型暂不可用，请重新选择或跟随成员");
        }
      }
    }
    if (!rules.until_goal) return;
    for (const field of $("settingsBody").querySelectorAll("input[data-quota-member]")) {
      if (!(field instanceof HTMLInputElement)) continue;
      if (!field.validity.valid || (field.value && field.valueAsNumber <= 0)) {
        $("quotaStops").setAttribute("open", "");
        field.focus();
        throw new Error("剩余额度请填写大于 0 且不超过 100 的百分比，留空表示不限");
      }
    }
    rules.goal_ids = rules.goal_ids.filter((id) => stages().some((m) => m.id === id));
    if (!rules.goal_ids.length && !rules.goal_text.trim()) {
      area("goalText")?.focus();
      throw new Error("请选择阶段目标，或直接填写短期目标与达标条件");
    }
    if (!Number.isSafeInteger(rules.max_reviews) || rules.max_reviews < 1) {
      input("maxReviews")?.focus();
      throw new Error("自动复核轮数请填写正整数");
    }
  }
  function bind() {
    area("freeGuidance").oninput = () => (rules.guidance = area("freeGuidance").value);
    select("endPolicy").onchange = () => {
      rules.until_goal = select("endPolicy").value === "goal";
      if (rules.until_goal && !rules.goal_ids.length && !rules.goal_text.trim())
        rules.goal_ids = stages().map((m) => m.id);
      if (!rules.until_goal && (!Number.isSafeInteger(rules.max_reviews) || rules.max_reviews < 1))
        rules.max_reviews = 10;
      redraw();
    };
    if (rules.until_goal) {
      const panel = $("quotaStops");
      if (panel instanceof HTMLDetailsElement) {
        panel.ontoggle = () => (quotaOpen = panel.open);
        for (const field of panel.querySelectorAll("input[data-quota-member]")) {
          if (!(field instanceof HTMLInputElement)) continue;
          const { quotaMember: member, period } = field.dataset;
          field.oninput = () => {
            const stops = rules.quota_stops;
            const values = (stops[member] ??= {});
            if (field.validity.valid && field.valueAsNumber > 0) values[period] = field.valueAsNumber;
            else delete values[period];
            if (!Object.keys(values).length) delete stops[member];
            $("quotaStopSummary").textContent = quotaSummary(stops) || "未设置";
          };
        }
      }
      input("maxReviews").oninput = () => (rules.max_reviews = Number(input("maxReviews").value));
      area("goalText").oninput = () => (rules.goal_text = area("goalText").value);
      if (!review())
        select("goalReviewer").onchange = () => {
          rules.goal_reviewer = select("goalReviewer").value || null;
          rules.goal_model = "";
          redraw();
        };
      if ($("goalModel"))
        select("goalModel").onchange = () => (rules.goal_model = select("goalModel").value);
      for (const c of document.querySelectorAll("input[data-stage]")) {
        if (c instanceof HTMLInputElement)
          c.onchange = () =>
            (rules.goal_ids = Array.from(document.querySelectorAll("input[data-stage]:checked"), (el) =>
              Number(el.getAttribute("data-stage")),
            ));
      }
    } else if (custom())
      input("repeatSteps").onchange = () => (rules.repeat_steps = input("repeatSteps").checked);
    if (!assigned()) return;
    input("memberStyles").onchange = () => (rules.member_styles = input("memberStyles").checked);
    if (review() && !rules.until_goal) {
      select("onReturn").onchange = () => (rules.on_return = select("onReturn").value);
      select("returnLimit").onchange = () => (rules.return_limit = Number(select("returnLimit").value));
    }
    for (const [key, role] of entries()) {
      if (custom()) input("title-" + key).oninput = () => (role.title = input("title-" + key).value);
      const field = area("guide-" + key);
      field.oninput = () => (role.guidance = field.value);
      select("depth-" + key).onchange = () => (role.depth = select("depth-" + key).value);
      select("effort-" + key).onchange = () => (role.effort = select("effort-" + key).value);
      select("model-" + key).onchange = () => {
        role.model = select("model-" + key).value;
        const supported = familyOf(data(), role.member, role.model)?.efforts || [];
        if (!supported.includes(role.effort)) role.effort = "";
        select("effort-" + key).innerHTML = strengths(role);
      };
      select("member-" + key).onchange = () => {
        const next = select("member-" + key).value;
        const other = Object.keys(roles).find((k) => k !== key && rules[k].member === next);
        if (review() && other && (data().providers[next]?.models?.length || 0) < 2) {
          rules[other].member = role.member;
          rules[other].model = "";
        }
        if (custom() && key === rules.steps.length - 1 && !rules.goal_reviewer) rules.goal_model = "";
        role.member = next;
        role.model = "";
        if (!(familyOf(data(), next)?.efforts || []).includes(role.effort)) role.effort = "";
        const panel = $("settingsBody");
        const y = panel.scrollTop;
        redraw();
        $("settingsBody").scrollTop = y;
        select("member-" + key).focus({ preventScroll: true });
      };
    }
  }
  return {
    rules,
    review,
    assigned,
    changeMode,
    editStep,
    focusMember,
    heading,
    body,
    limitControls,
    bind,
    validate,
  };
}
