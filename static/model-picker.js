import { $, esc, labels, option, select, efforts } from "./ui.js";

export function familyOf(data, member, family = "") {
  const models = data.providers[member]?.models || [];
  const selected = family || data.room.settings[member]?.model;
  return selected
    ? models.find((m) => m.id === selected || Object.values(m.variants || {}).includes(selected))
    : models.find((m) => m.primary);
}

export function modelOptions(data, member, family = "", fallback = "跟随成员") {
  const models = data.providers[member]?.models || [];
  const current = familyOf(data, member);
  return (
    option("", fallback + (current && fallback === "跟随成员" ? " · " + current.label : ""), !family) +
    (family && !models.some((m) => m.id === family) ? option(family, "不可用 · " + family, true) : "") +
    models.map((m) => option(m.id, m.label || m.id, m.id === family)).join("")
  );
}

export function modelPicker(data, member, id, family = "", title = "", fallback = "跟随成员") {
  const label = title || labels[member] + " 模型";
  return `<select class="model-picker" id="${esc(id)}" aria-label="${esc(label)}" title="${esc(label)}">${modelOptions(data, member, family, fallback)}</select>`;
}

export function bindMemberModel(data, memberId, modelId) {
  const field = select(memberId);
  const picker = select(modelId);
  field.onchange = () => {
    picker.innerHTML = modelOptions(data(), field.value);
  };
}

export function modelMap(members, prefix) {
  const result = {};
  for (const member of members) {
    const node = $(prefix + member);
    if (node instanceof HTMLSelectElement && node.value) result[member] = node.value;
  }
  return result;
}

export function modelStamp(choice) {
  if (choice?.owner) return '<small class="model-stamp">原 Codex 客户端</small>';
  if (!choice?.label) return "";
  const detail = [choice.id, efforts[choice.effort] || choice.effort].filter(Boolean).join(" · ");
  return `<small class="model-stamp ell" title="${esc(detail)}">${esc(choice.label)}</small>`;
}
