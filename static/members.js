import {
  agents,
  avatar,
  labels,
  reason,
  enabled,
  esc,
  option,
  efforts,
  percentage,
  quotaReset,
} from "./ui.js";
import { memberRole } from "./free-rules.js";

function quotaRows(info, channel) {
  const limits = info.limits || [];
  const group = limits.find((r) => r.group.toLowerCase() === "codex")?.group;
  const rows = group ? limits.filter((r) => r.group === group) : limits;
  const windows = ["5h", "weekly"].map((w) => rows.find((r) => r.window === w)).filter(Boolean);
  if (!rows.length) {
    const note = info.loading
      ? "正在读取额度…"
      : info.denied || (info.loggedIn ? channel + " 暂未返回额度" : "额度暂不可用");
    return `<button class="usage-open">${esc(note)}</button>`;
  }
  return (windows.length ? windows : rows)
    .map((r) => {
      const label = { "5h": "5 小时", weekly: "每周" }[r.window] || r.window;
      return `<span class="quota" title="本机时间 · 点击查看额度详情">
      <button class="usage-open">${esc(label)}剩余 <b>${esc(percentage(r.left))}</b></button>
      ${quotaReset(r.reset)}
      <progress aria-label="${esc(label)}剩余额度" max="100" value="${r.left}"></progress></span>`;
    })
    .join("");
}

function memberInfo(data, name) {
  const info = data.providers[name] || {},
    choice = data.room.settings[name] || { model: "", effort: "" },
    models = info.models || [];
  const selected = models.find(
    (m) => m.id === choice.model || Object.values(m.variants || {}).includes(choice.model),
  );
  const current = selected || models.find((m) => m.primary);
  const known = choice.model && !selected;
  const mode = choice.effort || selected?.default || "";
  const on = enabled(name);
  const state = !on
    ? "已关闭"
    : reason(name) ||
      (info.loading
        ? "读取中"
        : info.updating
          ? "更新额度…"
          : info.stale
            ? "额度待更新"
            : info.loggedIn
              ? "已登录"
              : models.length
                ? "已连接"
                : "待检查");

  return { info, choice, models, selected, current, known, mode, on, state };
}

export function turnLabel(turn) {
  return [turn.label, efforts[turn.effort] || turn.effort, turn.unavailable ? "型号待核对" : ""]
    .filter(Boolean)
    .join(" · ");
}

export function memberStatus(data, name) {
  const { info, choice, models, current, mode, on, state } = memberInfo(data, name);
  const channel =
    name === "claude"
      ? data.room.settings.claude_channel === "cc"
        ? "Claude Code"
        : "Antigravity"
      : labels[name];
  const description = [
    current?.label || choice.model || "CLI 默认",
    efforts[mode] || mode,
    name === "claude" ? (data.room.settings.claude_channel === "cc" ? "CC" : "Antigravity") : "",
  ]
    .filter(Boolean)
    .join(" · ");
  const assigned = (data.turns || []).filter((t) => t.member === name);
  const desc = [...new Set(assigned.map(turnLabel))];
  const caption = desc.length
    ? desc[0] +
      (name === "claude" ? (data.room.settings.claude_channel === "cc" ? " · CC" : " · Antigravity") : "")
    : description;
  const detail =
    desc.length > 1
      ? `<div class="role-models">${assigned.map((t) => `<div><small>${esc(t.title)}</small> ${esc(turnLabel(t))}</div>`).join("")}</div>`
      : "";
  return `<section class="person ${name} ${on ? "" : "muted-member"}">
    <div class="row">${data.webDevice?.permission === "view" ? avatar(name) + "<strong>" + labels[name] + "</strong>" : `<button class="member-link" data-do="settingsPage" data-page="models" data-name="${name}" title="设置 ${labels[name]} 的模型">${avatar(name)}<strong>${labels[name]}</strong></button>`}
      <small class="${!on ? "" : reason(name) || info.stale ? "unavailable" : models.length ? "ok" : ""}">${esc(state)}</small>
    </div>
    ${detail || `<div class="member-info">${memberRole(data.room.settings, name)}<span class="ell" title="${esc(caption)}">${esc(caption)}</span></div>`}
    <div class="usage" data-do="usage" data-name="${name}" title="查看所有额度及重置时间">${quotaRows(info, channel)}</div>
  </section>`;
}

export function modelEditors(data) {
  return agents
    .map((name) => {
      const { info, choice, models, selected, current, known, mode, on, state } = memberInfo(data, name);
      const options = current?.efforts || [];
      const modelList =
        (name === "claude"
          ? models.length || known
            ? ""
            : option("", info.loading ? "读取中…" : "无可用模型", true)
          : option("", "CLI 默认", !choice.model)) +
        (known ? option(choice.model, choice.model, true) : "") +
        models.map((m) => option(m.id, m.label, selected === m)).join("");
      const effortList =
        (!current?.variants || !options.length ? option("", "默认", !mode) : "") +
        options.map((v) => option(v, efforts[v] || v, v === mode)).join("") +
        (choice.effort && !options.includes(choice.effort)
          ? option(choice.effort, efforts[choice.effort] || choice.effort, true)
          : "");
      const toggle = (on ? "关闭" : "开启") + labels[name];
      return `<section class="member-editor ${name} ${on ? "" : "muted-member"}">
      <div class="row">${avatar(name)}<strong>${labels[name]}</strong>${memberRole(data.room.settings, name, true)}
        <small class="${!on ? "" : reason(name) || info.stale ? "unavailable" : models.length ? "ok" : ""}">${esc(state)}</small>
        <button class="member-switch" data-do="toggleMember" data-name="${name}" role="switch"
          aria-checked="${on}" aria-label="${toggle}" title="${toggle} · 仅当前讨论室"></button></div>
      ${
        name === "claude"
          ? `<div class="claude-channel"><label for="claudeChannel">调用渠道</label>
        <select id="claudeChannel" aria-label="Claude 调用渠道" ${data.jobs[data.room.id] || data.work?.[data.room.id]?.executor === "claude" ? 'disabled title="本轮结束后可切换"' : ""}>
         ${option("agy", "Antigravity", data.room.settings.claude_channel !== "cc")}
         ${option("cc", "Claude Code (CC)", data.room.settings.claude_channel === "cc")}
        </select><button data-do="checkChannels" title="查看 Antigravity 和本机 Claude Code 的可用情况">检查渠道</button></div>`
          : ""
      }
      <div class="model-fields"><label>模型
        <select aria-label="${labels[name]} 模型" title="模型" data-agent="${name}" data-field="model">${modelList}</select></label>
        <label>思考强度<select aria-label="${labels[name]} 思考强度" title="思考强度" data-agent="${name}" data-field="effort" ${!options.length ? "disabled" : ""}>${effortList}</select></label>
      </div>
</section>`;
    })
    .join("");
}
export function modelChoice(data, fieldNode) {
  const { agent, field } = fieldNode.dataset,
    models = data.providers[agent].models;
  const card = fieldNode.closest(".member-editor");
  const picker = card.querySelector('[data-field="model"]');
  if (!(picker instanceof HTMLSelectElement)) return;
  const choice = models.find((m) => m.id === picker.value);
  let effort = field === "model" ? choice?.default || choice?.efforts[0] || "" : fieldNode.value;
  let model = choice?.variants?.[effort] || choice?.id || "";
  if (!choice && field === "effort") model = data.room.settings[agent].model;
  return { [agent]: { model, effort } };
}
