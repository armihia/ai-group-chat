import { agents, labels, reason, esc } from "./ui.js";

export function summaryLabel(data) {
  const cfg = data.room.settings;
  const member = cfg.summary_member || "codex";
  const selected = cfg.summary_model || cfg[member]?.model;
  const models = data.providers[member]?.models || [];
  const model =
    models.find((m) => m.id === selected || Object.values(m.variants || {}).includes(selected))?.label ||
    selected ||
    models.find((m) => m.primary)?.label ||
    "CLI 默认";
  return `${labels[member]} · ${model}`;
}

export function summaryOptions(data) {
  const cfg = data.room.settings;
  const current = cfg.summary_member || "codex";
  const row = (name, id, label) => {
    const blocked = reason(name) || (name === "claude" && !cfg.claude?.model && !id ? "暂无可用模型" : "");
    const picked = current === name && (cfg.summary_model || "") === id;
    return `<option value="${esc(name + ":" + id)}" ${picked ? "selected" : ""} ${blocked ? "disabled" : ""}>${esc(labels[name] + " · " + (blocked || label))}</option>`;
  };
  const fixed = agents.flatMap((name) =>
    (data.providers[name]?.models || []).map((m) => row(name, m.id, m.label)),
  );
  if (cfg.summary_model && !data.providers[current]?.models?.some((m) => m.id === cfg.summary_model))
    fixed.push(row(current, cfg.summary_model, cfg.summary_model));
  return `<optgroup label="跟随成员当前模型">${agents.map((name) => row(name, "", "跟随当前模型")).join("")}</optgroup>
    ${fixed.length ? `<optgroup label="指定固定模型">${fixed.join("")}</optgroup>` : ""}`;
}
