import { $, agents, labels, esc, input, select, dialog, option, icon } from "./ui.js";

const kinds = { doc: "项目文档", code: "源码", user: "历史用户发言", answer: "历史成员答复" };
const settingLabels = {
  project_files: "项目文档和源码",
  project_history: "旧会话",
  project_shared: "所有成员互相参考项目背景",
};

export function projectEntry(cfg) {
  if (!["paired", "reference"].includes(cfg.mode) || cfg.project_files === undefined) return "";
  return `<button data-do="projectContext" class="project-entry">
    ${icon("layers")}<b>项目上下文</b>
    <small>${[cfg.project_files ? "项目文件" : "", cfg.project_history ? (cfg.project_shared ? "共享历史" : "个人历史") : ""].filter(Boolean).join(" · ") || "已关闭"}</small>${icon("right")}
  </button>`;
}

function totals(result) {
  const stats =
    result.documents === undefined
      ? ""
      : `${result.documents} 份文档 · ${result.code} 份源码 · ${result.sessions} 个旧会话 · ${result.messages} 段历史发言`;
  const notices = [result.loading ? "正在读取其余来源…" : "", ...new Set(result.warnings || [])].filter(
    Boolean,
  );
  const who = (result.historyRefs || [])
    .map((r) => labels[r.member] + " " + r.messages + " 段")
    .join(" · ");
  return `<small>${esc(stats)}${who ? `<br>可回查 · ${esc(who)}` : ""}${notices.length ? `<span class="project-warning">${esc(notices.join(" · "))}</span>` : ""}</small>`;
}

export function projectReceipt(mid, result) {
  if (!result) return "";
  return `<details open class="project-receipt"><summary>项目上下文 · ${esc(result.root || "")} · 本次提供 ${result.sources.length} 段</summary>
    ${totals(result)}
    <div class="project-links">${result.sources
      .map(
        (hit, i) => `<button data-do="projectExcerpt" data-id="${mid}" data-index="${i}">
      <span class="ell">P${i + 1} · ${esc(hit.name)}</span><small>${esc(hit.via + " · " + hit.location)}${hit.fileRef ? " · 可查正文 F" + esc(hit.fileRef) : ""}</small>
    </button>`,
      )
      .join("")}</div>
  </details>`;
}

function card(hit, i) {
  return `<details class="source-card" data-source="${esc(hit.key)}"><summary>
    <strong>${esc(hit.name)}</strong>
    <small>${esc(hit.via + " · " + hit.location)}</small>
    </summary><div class="project-text">${esc(hit.text)}</div>
    <button class="ghost" data-do="projectShare" data-index="${i}">整理为本群记忆</button>
  </details>`;
}

export function projectPanel({ data, open, post, save, toast, memories }) {
  let member = "codex",
    sources = [],
    rid = "",
    requestId = 0,
    timer;
  const cfg = () => data().room.settings;
  dialog().addEventListener("close", () => {
    clearTimeout(timer);
    sources = [];
    requestId++;
  });
  dialog().addEventListener("mousedown", (event) => {
    if (event.target instanceof Element && event.target.closest("[data-do=projectShare]"))
      event.preventDefault();
  });

  function show() {
    rid = data().room.id;
    sources = [];
    open(
      "项目上下文",
      `<div class="project-policy">
      ${Object.entries(settingLabels)
        .filter(([key]) => key !== "project_shared" || cfg().mode === "paired")
        .map(
          ([key, title]) =>
            `<label>${title}<input type="checkbox" id="${key}" ${cfg()[key] ? "checked" : ""}></label>`,
        )
        .join("")}
    </div>
    <small id="projectScopeInfo"></small>
    <div class="project-search">
      <select id="projectActor" aria-label="查看成员的项目背景">${agents.map((a) => option(a, labels[a], a === member)).join("")}</select>
      <input id="projectQuery" type="search" class="field" maxlength="900" aria-label="搜索项目上下文" placeholder="输入关键词或文件名，留空查看背景">
      <button class="primary" data-do="projectSearch">检索</button>
      <button class="icon" data-do="projectRefresh" aria-label="刷新项目索引" title="重新读取项目文件和历史">${icon("refresh")}</button>
    </div><div class="project-counts"><div id="projectStats" role="status"></div>
      <select id="projectFilter" aria-label="筛选项目来源"><option value="">全部来源</option>${Object.entries(
        kinds,
      )
        .map(([k, title]) => option(k, title, false))
        .join("")}</select></div>
      <div id="projectResults"></div>`,
      true,
    );
    for (const key of Object.keys(settingLabels)) {
      const field = input(key);
      if (!field) continue;
      field.onchange = async () => {
        field.disabled = true;
        try {
          await save({ [key]: field.checked });
          window.dispatchEvent(new Event("project-updated"));
          if (field.isConnected) await lookup(false);
        } catch (e) {
          field.checked = cfg()[key];
          toast(e.message);
        } finally {
          field.disabled = false;
        }
      };
    }
    select("projectFilter").onchange = filterResults;
    select("projectActor").onchange = () => {
      member = select("projectActor").value;
      lookup(false).catch((e) => toast(e.message));
    };
    input("projectQuery").onkeydown = (e) => {
      if (e.key === "Enter" && !e.isComposing) {
        e.preventDefault();
        lookup(false).catch((err) => toast(err.message));
      }
    };
    return lookup(false);
  }

  function filterResults() {
    const kind = select("projectFilter").value;
    const list = $("projectResults");
    for (const group of list.querySelectorAll("section"))
      group.hidden = !!kind && group.dataset.kind !== kind;
    const empty = $("noProjectHits");
    if (empty) empty.hidden = !!list.querySelector("section:not([hidden])");
  }

  async function lookup(refresh = false, poll = false) {
    const list = $("projectResults"),
      stats = $("projectStats");
    if (!list || rid !== data().room.id) return;
    const shared = cfg().project_shared,
      ref = cfg().reference;
    select("projectActor").hidden = shared;
    $("projectScopeInfo").textContent = shared
      ? (ref?.task ? `只参考「${ref.task.title}」的对话。` : "") +
        "每位成员都能查阅所选背景。只取你的提问与最终答复，原文不会自动存入群记忆。"
      : "各成员只参考自己项目的摘录。你可以在上方开启共享。";
    const id = ++requestId;
    clearTimeout(timer);
    const query = input("projectQuery").value.trim();
    if (!poll) {
      sources = [];
      stats.textContent = refresh ? "正在更新项目来源…" : "正在检索…";
      list.replaceChildren();
    }
    const result = await post("/project-context", { member, query, refresh }, false);
    if (refresh) window.dispatchEvent(new Event("project-updated"));
    if (id !== requestId || !list.isConnected || rid !== data().room.id || !dialog().open) return;
    const counts = result.documents + result.code + result.messages;
    const vectorText = cfg().semantic_enabled && counts ? `多语向量 ${result.vectors}/${counts}` : "";
    stats.innerHTML =
      totals(result) +
      `<small>${esc([vectorText, result.skipped ? `已跳过 ${result.skipped} 条AI群等重复会话` : ""].filter(Boolean).join(" · "))}</small>`;
    const byKind = (key) => result.sources.filter((s) => s.kind === key);
    const keep = new Set(
      [...list.querySelectorAll("details[open]")].map((el) => el.getAttribute("data-source")),
    );
    sources = [];
    list.innerHTML =
      Object.entries(kinds)
        .map(([key, title]) => {
          const hits = byKind(key);
          if (!hits.length) return "";
          return `<section data-kind="${key}"><h3>${title} · ${hits.length}</h3>${hits.map((hit) => card(hit, sources.push(hit) - 1)).join("")}</section>`;
        })
        .join("") +
      `<p id="noProjectHits">${result.loading ? "索引就绪后自动显示。" : "当前范围没有匹配的项目来源。"}</p>`;
    filterResults();
    if (poll)
      for (const item of list.querySelectorAll("details"))
        if (keep.has(item.getAttribute("data-source"))) item.open = true;
    if (result.loading || (result.vectorizing && result.vectors < counts && !query))
      timer = setTimeout(
        () => {
          if (list.isConnected && id === requestId && input("projectQuery").value.trim() === query)
            lookup(false, true).catch((e) => toast(e.message));
        },
        result.loading ? 1500 : 4000,
      );
  }

  return async (b) => {
    const { do: key, id, index } = b.dataset;
    if (key === "projectContext") {
      member = "codex";
      return show();
    }
    if (key === "projectSearch" || key === "projectRefresh") return lookup(key === "projectRefresh");
    if (key === "projectExcerpt") {
      const current = data();
      const hit = current.messages.find((m) => m.id === Number(id))?.contextInfo?.layers?.project?.sources[
        Number(index)
      ];
      if (!hit) return;
      const result = await post(
        "/project-context/excerpt",
        { message: Number(id), index: Number(index) },
        false,
      );
      if (!b.isConnected || !dialog().open || current.room.id !== data().room.id) return;
      rid = current.room.id;
      sources = [{ ...hit, ...result }];
      open(
        "本轮项目摘录",
        `<h3>${esc(hit.name)}</h3><small>${esc(hit.location)}</small>
        <div class="project-text">${esc(result.text)}</div><div class="actions">
        <button class="ghost" data-do="memoryReceipt" data-id="${id}">返回来源</button>
        <button class="primary" data-do="projectShare" data-index="0">整理为本群记忆</button></div>`,
        true,
      );
      return;
    }
    if (key === "projectShare") {
      const hit = sources[Number(index)];
      if (!hit || rid !== data().room.id) throw new Error("项目来源已经变化，请重新检索");
      const selection = window.getSelection();
      const source = b.closest(".source-card, .dialog")?.querySelector(".project-text");
      const part =
        selection && source?.contains(selection.anchorNode) && source?.contains(selection.focusNode)
          ? selection.toString().trim()
          : "";
      const text = part && hit.text.includes(part) ? part : hit.text;
      return memories({
        dataset: { do: "memoryProject" },
        source: { title: hit.name.slice(0, 100), body: `${text}\n\n来源：${hit.name} · ${hit.location}` },
      });
    }
  };
}
