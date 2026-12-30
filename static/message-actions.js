import { $, agents, labels, icon, esc } from "./ui.js";

const actions = [
  ["reply", "回复", "reply"],
  ["quote", "引用", "quote"],
  ["archiveMessage", "存为讨论文档", "folder"],
  ["memoryPin", "加入记忆", "light"],
  ["toGuide", "放入项目引导框", "arrow"],
  ["copy", "复制", "copy"],
];

export function canExplainMessage(m) {
  return (
    agents.includes(m.author) &&
    ["text", "review", "feedback", "explanation"].includes(m.kind) &&
    !!m.body?.trim()
  );
}

export function explainMessage(m) {
  if (!canExplainMessage(m)) return "";
  return `<button type="button" class="explain-message" data-do="explainSelection" data-id="${m.id}"
    title="请 ${esc(labels[m.author])} 用白话解释这条发言。选中文字后只解释选段。">解释</button>`;
}

export function messageActions(id, placement, canContinue = false) {
  const menu = placement === "menu";
  const items = actions
    .filter(([key]) => menu || key !== "memoryPin")
    .filter(([key]) => !menu || key !== "toGuide" || $("layout").classList.contains("hasWork"))
    .map(([key, label, symbol]) => {
      const text = menu ? icon(symbol) + label : key === "reply" ? label : icon(symbol);
      return `<button type="button" title="${label}" aria-label="${label}" data-do="${key}" data-id="${id}" ${menu ? 'role="menuitem" tabindex="-1"' : ""}>${text}</button>`;
    })
    .join("");
  const resume = canContinue
    ? `<button class="continue-chat" data-do="continueChat" data-id="${id}" title="重新计数并继续本轮讨论，保留未发送的草稿">${icon("resume")}继续讨论</button>`
    : "";
  return menu
    ? items
    : `<span class="ops ${placement}" role="group" aria-label="消息操作">${resume}${items}</span>`;
}

function selectedPassage(container, selection) {
  if (
    !selection?.rangeCount ||
    selection.isCollapsed ||
    !container.matches(".message, .decision-card, details p") ||
    !container.contains(selection.anchorNode) ||
    !container.contains(selection.focusNode)
  )
    return "";
  const range = selection.getRangeAt(0).cloneRange();
  // KaTeX 的显示层和辅助阅读层会重复，用公式原文替代它们。
  const formula = (node) => (node instanceof Element ? node : node.parentElement)?.closest(".math");
  const start = formula(range.startContainer),
    end = formula(range.endContainer);
  if (start) range.setStartBefore(start);
  if (end) range.setEndAfter(end);
  const fragment = range.cloneContents();
  if (!fragment.querySelector(".math,.ops,.message-files,button")) return selection.toString().trim();
  fragment
    .querySelectorAll(".ops,.message-files,button:not(.room-ref):not(.knowledge-cite)")
    .forEach((n) => n.remove());
  fragment
    .querySelectorAll(".math")
    .forEach((n) =>
      n.replaceWith(
        n.classList.contains("math-fallback") ? n.textContent : n.getAttribute("title") || n.textContent,
      ),
    );
  fragment.querySelectorAll("br").forEach((n) => n.replaceWith("\n"));
  fragment.querySelectorAll("p,li,tr").forEach((n) => n.after("\n"));
  return fragment.textContent.trim();
}

// 跨气泡选中时不把两位作者的话合成一个选段。
function selectedBubble() {
  const selection = window.getSelection();
  if (!selection?.rangeCount || selection.isCollapsed) return null;
  const node = selection.anchorNode;
  const bubble = (node instanceof Element ? node : node?.parentElement)?.closest(
    ".message, .decision-card, details p",
  );
  return bubble?.contains(selection.focusNode) && $("log").contains(bubble) ? bubble : null;
}

export function explanationText(trigger, message) {
  if (trigger.dataset.selection) return trigger.dataset.selection;
  const bubble = selectedBubble();
  if (bubble?.closest("article")?.dataset.mid === String(message.id)) {
    const passage = selectedPassage(bubble, window.getSelection());
    if (passage) return passage;
  }
  if (trigger.id === "explainChosen" || trigger.dataset.selected) throw new Error("请重新选中要解释的文字");
  return null;
}

export function setupMessageMenu() {
  const chosen = $("explainChosen");
  let selectedButton;
  document.addEventListener("selectionchange", () => {
    const row = selectedBubble()?.closest("article[data-mid]");
    const next = row?.querySelector(".explain-message");
    if (selectedButton === next) return;
    if (selectedButton) {
      selectedButton.textContent = "解释";
      delete selectedButton.dataset.selected;
    }
    selectedButton = next;
    chosen.hidden = !next;
    if (next instanceof HTMLElement && row instanceof HTMLElement) {
      next.dataset.selected = "true";
      next.textContent = "解释选句";
      chosen.dataset.id = row.dataset.mid;
      chosen.title = "请原作者用白话解释选中的内容";
    } else delete chosen.dataset.id;
  });
  document.addEventListener("mousedown", (event) => {
    // 保留高亮，否则浏览器会先清空选段再触发点击。
    if (
      event.button === 0 &&
      event.target instanceof Element &&
      event.target.closest(".explain-message, #explainChosen")
    )
      event.preventDefault();
  });
  const menu = $("bubbleMenu");
  let origin;
  function close() {
    if (menu.hidden) return;
    menu.hidden = true;
    menu.replaceChildren();
  }
  $("log").addEventListener("contextmenu", (event) => {
    if (
      !(event.target instanceof Element) ||
      event.target.closest("input,textarea,select,[contenteditable=true]")
    )
      return;
    const bubble = event.target.closest(
      ".message,.doc,.decision-card,.reply-link,.shared-link,.ops,details p",
    );
    const row = bubble?.closest("article[data-mid]");
    if (!row) return;
    event.preventDefault();
    origin = row;
    const mid = row.getAttribute("data-mid");
    menu.innerHTML = messageActions(Number(mid), "menu");
    const selection = window.getSelection();
    const passage = selectedPassage(bubble, selection);
    if (
      !$("sourceBar").hidden &&
      !row.classList.contains("system") &&
      !row.querySelector(".decision-card,.docIcon.folder")
    ) {
      const back = document.createElement("button");
      back.setAttribute("role", "menuitem");
      back.tabIndex = -1;
      back.dataset.do = "takeaway";
      back.dataset.id = mid;
      if (passage) back.dataset.selection = passage;
      back.innerHTML = icon("arrow") + (passage ? "带回选句" : "带回这条");
      menu.append(back);
    }
    const author = agents.find((name) => row.classList.contains(name));
    if (author && (passage || row.querySelector(".explain-message"))) {
      const explain = document.createElement("button");
      explain.setAttribute("role", "menuitem");
      explain.tabIndex = -1;
      explain.dataset.do = "explainSelection";
      explain.dataset.id = mid;
      if (passage) explain.dataset.selection = passage;
      explain.title = "请 " + labels[author] + (passage ? " 用白话解释选中的内容" : " 用白话解释这条发言");
      explain.innerHTML = icon("light") + (passage ? "解释" : "解释这条");
      menu.prepend(explain);
    }
    if (passage) {
      for (const action of menu.querySelectorAll(
        '[data-do="reply"],[data-do="quote"],[data-do="memoryPin"]',
      )) {
        action.setAttribute("data-selection", passage);
      }
    }
    if (
      selection?.toString().trim() &&
      row.contains(selection.anchorNode) &&
      row.contains(selection.focusNode)
    ) {
      const selected = document.createElement("button");
      selected.setAttribute("role", "menuitem");
      selected.tabIndex = -1;
      selected.dataset.do = "copySelection";
      selected.dataset.text = passage || selection.toString();
      selected.innerHTML = icon("copy") + "复制选中文字";
      menu.append(selected);
    }
    menu.hidden = false;
    const rect = bubble.getBoundingClientRect();
    const x = event.clientX || rect.left + 10;
    const y = event.clientY || rect.bottom;
    menu.style.left = Math.max(6, Math.min(x, innerWidth - menu.offsetWidth - 6)) + "px";
    menu.style.top = Math.max(6, Math.min(y, innerHeight - menu.offsetHeight - 6)) + "px";
    menu.querySelector("button").focus({ preventScroll: true });
  });
  menu.addEventListener("keydown", (event) => {
    const keys = ["ArrowDown", "ArrowUp", "Home", "End", "Escape", "Tab"];
    if (!keys.includes(event.key)) return;
    event.preventDefault();
    event.stopPropagation();
    if (event.key === "Escape" || event.key === "Tab") {
      close();
      origin?.querySelector(".bubble-actions button")?.focus({ preventScroll: true });
      return;
    }
    const items = Array.from(menu.querySelectorAll("button"));
    const index = items.findIndex((item) => item === document.activeElement);
    const next =
      event.key === "Home"
        ? 0
        : event.key === "End"
          ? items.length - 1
          : index + (event.key === "ArrowDown" ? 1 : -1);
    items[(next + items.length) % items.length].focus();
  });
  document.addEventListener(
    "pointerdown",
    (e) => {
      if (!menu.hidden && e.target instanceof Node && !menu.contains(e.target)) close();
    },
    true,
  );
  document.addEventListener("click", close);
  window.addEventListener("resize", close);
  window.addEventListener("blur", close);
  // 新消息、补排公式和位置校正也会触发 scroll，只在用户主动滚动时关闭。
  $("flow").addEventListener("wheel", close, { passive: true });
  $("flow").addEventListener("touchstart", close, { passive: true });
  return close;
}
