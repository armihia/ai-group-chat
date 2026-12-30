import { $, area, dialog, esc, icon, input } from "./ui.js";

export const modes = { off: "关闭", priority: "优先检索", assisted: "优先检索＋模型补查" };

export function knowledgeSources(result) {
  if (!result) return "";
  return `<section class="knowledge-results">
    <h3>服务器知识库 ${result.mode ? `<small>${esc(result.mode)}</small>` : ""}</h3>
    ${result.error ? `<p class="error">${esc(result.error)}</p>` : ""}
    ${
      result.hits
        .map(
          (
            hit,
            i,
          ) => `<button data-do="knowledgeCard" data-table="${esc(hit.table)}" data-id="${esc(hit.id)}">
      <b>K${i + 1} · ${esc(hit.title)}</b>
      <small>${esc(hit.table)}:${esc(hit.id)} · ${esc(hit.method)}</small>
      ${hit.text ? `<span>${esc(hit.text.slice(0, 240))}</span>` : ""}</button>`,
        )
        .join("") || (!result.error ? "<p>没有检索到相关知识卡。</p>" : "")
    }
    </section>`;
}

export function bindCitations(node, message) {
  const hits = message.contextInfo?.knowledge?.hits;
  if (!hits?.length) return;
  for (const block of node.querySelectorAll(".message p,.message li,.message td,.message th")) {
    for (const child of Array.from(block.childNodes)) {
      if (child.nodeType !== Node.TEXT_NODE || !/\[K\d+\]/.test(child.textContent)) continue;
      const fragment = document.createDocumentFragment();
      for (const text of child.textContent.split(/(\[K\d+\])/)) {
        const hit = hits[Number(text.match(/^\[K(\d+)\]$/)?.[1]) - 1];
        if (!hit) {
          fragment.append(text);
          continue;
        }
        const b = document.createElement("button");
        b.className = "knowledge-cite";
        b.dataset.do = "knowledgeCard";
        b.dataset.table = hit.table;
        b.dataset.id = hit.id;
        b.title = hit.title;
        b.textContent = text;
        fragment.append(b);
      }
      child.replaceWith(fragment);
    }
  }
}

export function renderKnowledge(data) {
  const mode = data.room.settings.knowledge_mode || "off";
  $("knowledgeButton").innerHTML =
    icon("search") + `<b>检索服务器知识库</b><span>${modes[mode]}</span>` + icon("right");
  $("knowledgeButton").classList.toggle("connected-kb", mode !== "off");
}

export function knowledgePanel({ data, post, open, end, btn, toast }) {
  let room,
    query = "",
    result = null;
  const mode = () => data().room.settings.knowledge_mode || "off";
  window.addEventListener("rules-refresh", () => {
    if (mode() === "off" || room !== data().room.id) {
      result = null;
      query = "";
    }
  });
  function panel() {
    const off = mode() === "off";
    open(
      "服务器知识库",
      `
     <p>本群知识库 · ${esc(modes[mode()])}</p>
     ${
       off
         ? btn("settingsPage", "前往记忆与检索设置", "ghost", 'data-page="retrieval"')
         : `<div class="row"><input class="field" id="knowledgeQuery" placeholder="输入主题词查找知识卡" maxlength="100" value="${esc(query)}">
       ${btn("knowledgeSearch", "检索", "primary")}</div>
       <div id="knowledgeMatches">${knowledgeSources(result)}</div>`
     }
     <div class="actions">${btn("cancel", "关闭", "ghost")}</div>`,
      true,
    );
    if (!off)
      input("knowledgeQuery").onkeydown = (e) => {
        if (e.key === "Enter" && !e.isComposing) {
          e.preventDefault();
          const submit = dialog().querySelector("button[data-do=knowledgeSearch]");
          if (submit instanceof HTMLButtonElement) submit.click();
        }
      };
  }
  return async (button) => {
    const { do: key, id, table } = button.dataset;
    if (room !== data().room.id) {
      room = data().room.id;
      query = "";
      result = null;
    }
    if (key === "knowledge") return panel();
    if (mode() === "off") return panel();
    if (key === "knowledgeSearch") {
      query = input("knowledgeQuery").value.trim();
      if (!query) throw new Error("请输入简短主题词");
      const box = $("knowledgeMatches");
      box.textContent = "正在查询知识库…";
      result = null;
      try {
        const found = await post("/knowledge/search", { query }, false);
        if (box.isConnected && room === data().room.id && dialog().open) {
          result = found;
          box.innerHTML = knowledgeSources(found);
        }
      } catch (error) {
        box.textContent = error.message;
      }
      return;
    }
    if (key === "knowledgeCard") {
      const original = room;
      const fromSearch = !!button.closest("#knowledgeMatches");
      const inside = !!button.closest("dialog");
      const card = await post("/knowledge/card", { table, id }, false);
      if (original !== data().room.id || (inside && (!button.isConnected || !dialog().open))) return;
      open(
        card.title,
        `<small>Notebase · ${esc(table)}:${esc(id)} · 当前原文</small>
       <div class="knowledge-text">${esc(card.text)}</div>
       <div class="actions">${fromSearch ? btn("knowledge", "返回检索", "ghost") : ""}${btn("cancel", "关闭")}${btn("knowledgeQuote", "引用到输入框", "primary", `data-table="${esc(table)}" data-id="${esc(id)}"`)}</div>`,
        true,
      );
      return;
    }
    if (key === "knowledgeQuote") {
      const draft = area("draft"),
        mark = `【知识卡 ${table}:${id}】`;
      if (!draft.value.includes(mark)) draft.value += (draft.value ? " " : "") + mark + " ";
      draft.dispatchEvent(new Event("input"));
      end();
      draft.focus();
    }
  };
}
