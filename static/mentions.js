import { $, area, agents, avatar, labels, esc, reason, icon } from "./ui.js";
import { familyOf, modelPicker, modelMap } from "./model-picker.js";

export function mentions(data) {
  const field = area("draft"),
    popup = $("mentionList");
  const label = (name) => (name === "everyone" ? "全体成员" : labels[name]);
  let from = -1,
    end = 0,
    cursor = 0,
    names = [];
  function hide() {
    if (from < 0 && popup.hidden) return;
    popup.hidden = true;
    field.setAttribute("aria-expanded", "false");
    field.removeAttribute("aria-activedescendant");
    from = -1;
  }
  function modelName(name) {
    const choice = data()?.room.settings[name]?.model;
    const models = data()?.providers[name]?.models || [];
    return (
      models.find((m) => m.id === choice || Object.values(m.variants || {}).includes(choice))?.label ||
      choice ||
      "CLI 默认"
    );
  }
  function paint() {
    popup.innerHTML = names
      .map(
        (
          name,
          i,
        ) => `<button type="button" role="option" tabindex="-1" id="mention-${i}" aria-selected="${i === cursor}" data-select="${i}">
      ${name === "everyone" ? `<span class="avatar user">${icon("group")}</span>` : avatar(name)}<span>${esc(label(name))}</span><small class="ell">${name === "everyone" ? "可用成员各答一次" : esc(reason(name) || modelName(name))}</small>
      </button>`,
      )
      .join("");
    popup.hidden = false;
    field.setAttribute("aria-expanded", "true");
    field.setAttribute("aria-activedescendant", "mention-" + cursor);
    popup.children[cursor]?.scrollIntoView({ block: "nearest" });
  }
  function find() {
    if (document.activeElement !== field || field.selectionStart !== field.selectionEnd) return hide();
    end = field.selectionStart;
    const prefix = field.value.slice(Math.max(0, end - 180), end);
    const found = prefix.match(/(?<![a-z0-9_.+-])[@＠]([\w\u4e00-\u9fff-]*)$/i);
    if (!found) return hide();
    const query = found[1].toLowerCase();
    names = agents.filter((a) =>
      [a, labels[a], a === "agy" ? "gemini" : "", data().room.settings[a]?.model ? modelName(a) : ""].some(
        (s) => s.toLowerCase().includes(query),
      ),
    );
    if (["全体成员", "所有人", "全员", "all"].some((s) => s.startsWith(query))) names.push("everyone");
    if (!names.length) return hide();
    from = end - found[0].length;
    cursor = 0;
    paint();
  }
  function choose(i) {
    if (from < 0 || !names[i]) return;
    const value = "@" + label(names[i]) + " ";
    field.setRangeText(value, from, end, "end");
    hide();
    field.focus();
    field.dispatchEvent(new Event("input"));
  }
  function insert() {
    field.focus();
    const prefix = field.value.slice(0, field.selectionStart);
    field.setRangeText(
      /[a-z0-9_.+-]$/i.test(prefix) ? " @" : "@",
      field.selectionStart,
      field.selectionEnd,
      "end",
    );
    field.dispatchEvent(new Event("input"));
  }
  field.addEventListener("input", find);
  field.addEventListener("click", find);
  field.addEventListener("blur", hide);
  field.addEventListener("keyup", (e) => {
    if (["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) find();
  });
  popup.addEventListener("pointerdown", (event) => {
    if (!(event.target instanceof Element)) return;
    const b = event.target.closest("button");
    if (!b) return;
    event.preventDefault();
    choose(Number(b.dataset.select));
  });
  popup.addEventListener("click", (event) => {
    if (event.target instanceof Element) choose(Number(event.target.closest("button")?.dataset.select));
  });
  field.addEventListener(
    "keydown",
    (event) => {
      if (popup.hidden || event.isComposing || event.shiftKey) return;
      const key = event.key;
      if (!["ArrowUp", "ArrowDown", "Enter", "Tab", "Escape"].includes(key)) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      if (key === "Escape") return hide();
      if (key === "Enter" || key === "Tab") return choose(cursor);
      cursor = (cursor + (key === "ArrowDown" ? 1 : -1) + names.length) % names.length;
      paint();
    },
    true,
  );
  // 点名模型只属于当前消息，排除引用和代码，避免误用上一条的选择。
  let signature = "",
    group = "",
    last = "";
  function updateModels(reply) {
    const current = data();
    const panel = $("mentionModels");
    if (!current || !panel) return;
    const scope = current.room.id + ":" + (reply?.id || "");
    const next = field.value;
    if (group === scope && last === next) return;
    last = next;
    const text = next.replace(
      /^\s*(?:```|~~~)[\s\S]*?(?:^\s*(?:```|~~~)|$(?![\s\S]))|^\s*>.*$|`[^`\n]*`/gm,
      "",
    );
    const directed = agents.includes(reply?.author)
      ? [reply.author]
      : /[@＠](全体成员|所有人|全员|all\b)/i.test(text)
        ? agents
        : agents.filter((a) =>
            new RegExp(
              "(?<![a-z0-9_.+-])[@＠](?:" +
                (a === "agy" ? "antigravity|gemini|agy" : a) +
                ")(?![a-z0-9_-])",
              "i",
            ).test(text),
          );
    const key = scope + "|" + directed.join(".");
    if (signature === key) return;
    const previous = group === scope ? modelMap(directed, "mention-model-") : {};
    signature = key;
    group = scope;
    panel.hidden = !directed.length;
    panel.innerHTML = directed
      .map((member) => {
        const original = reply?.author === member ? reply.contextInfo?.model?.id : "";
        const choice =
          previous[member] || (original && familyOf(current, member, original) ? original : "");
        return `<label>${labels[member]}${modelPicker(current, member, "mention-model-" + member, choice, labels[member] + " 本次回复模型")}</label>`;
      })
      .join("");
  }
  return { insert, hide, updateModels, models: () => modelMap(agents, "mention-model-") };
}
