import { $, area, input, select, esc, labels, time, option, icon, download } from "./ui.js";
import { knowledgeSources } from "./knowledge.js";
import { layerReceipt, materialLink } from "./context.js";
import { projectReceipt } from "./project-context.js";

export const categories = {
  goal: "长期目标",
  stage: "阶段目标",
  rule: "用户要求",
  decision: "决策",
  reference: "背景资料",
};
const author = (name) =>
  name === "history" ? "历史整理" : name === "auto" ? "原话识别" : labels[name] || "我";
export function memoryNotice(entries) {
  return entries
    .map(
      (e) => `<div class="memory-notice ${e.status === "pending" ? "tentative" : ""}">
    <button class="ell" data-do="memoryEdit" data-id="${e.id}" title="${esc(e.body)}">${icon("light")}${e.status === "pending" ? "记忆待确认" : "已记住"} · ${esc(e.title)}</button>
    <button data-do="memoryUndo" data-id="${e.id}">${e.status === "pending" ? "忽略" : "撤销"}</button></div>`,
    )
    .join("");
}
const sourceLinks = (ids, inline = false) =>
  ids
    .map(
      (id) =>
        `<button data-do="${inline ? "memorySource" : "locate"}" data-id="${id}" ${inline ? 'aria-expanded="false" title="在这里查看原话"' : ""}>#${id}</button>`,
    )
    .join("");
const oldLabel = (link) =>
  ({ active: "曾经生效", pending: "当时是待确认建议", archived: "已归档" })[link.status] || "历史版本";
const prompts = {
  goal: "想实现什么？\n怎样判断已经实现？\n必须长期遵循的原则有哪些？",
  stage: "这轮做到哪一步？\n需要拿出什么证据？\n什么情况先停下来？",
  rule: "哪些事必须做或不能做？\n适用范围和例外是什么？",
  decision: "选择了什么方案？\n依据是什么？\n出现什么情况需要重新讨论？",
  reference: "原文在哪里？\n最重要的事实或假设是什么？\n在什么问题上需要参考？",
};
const statusText = (e) =>
  e.status === "active"
    ? e.pinned
      ? "每轮提供"
      : "按需展开"
    : e.status === "pending"
      ? "待确认"
      : "已归档";
const row = (entry) => `<button class="memory-row" data-do="memoryEdit" data-id="${entry.id}">
  <small class="memory-basis">M${entry.id} · ${esc(entry.attribution)} · ${statusText(entry)} ${entry.checkAgainst?.length ? (entry.status === "active" ? "<em>待核对</em>" : "<em>涉及旧记忆</em>") : ""}</small>
  <b>${esc(entry.displayTitle || entry.title)}</b>${entry.body !== entry.title ? `<span>${esc(entry.body)}</span>` : ""}
  <small>${esc(author(entry.author))}${entry.sources.length ? " · 消息 " + entry.sources.map((i) => "#" + i).join("、") : ""}${entry.file ? " · 资料 #" + entry.file + (entry.reading === "full" ? " 全文" : " 检索") : ""}</small></button>`;

function toolReceipt(tools = []) {
  if (!tools.length) return "";
  const calls = tools.filter((t) => t.kind === "web" || t.kind === "page");
  const web = calls.length
    ? `<div class="chunk"><b>联网查询 · ${calls.length} 次</b><p>记录来自客户端的工具事件。请结合发言中的来源核对结果。${calls.some((t) => t.failed) ? "有请求未完成。" : ""}</p></div>`
    : "";
  const checks = tools
    .filter((t) => t.kind === "python")
    .map(
      (t) =>
        `<details class="chunk" open><summary>Python 算例 · ${t.ok ? "已运行" : "未完成"}</summary>
      ${t.limits ? `<small>本次上限 · ${Number(t.limits.seconds)} 秒 · ${Number(t.limits.memory_mb)} MB</small>` : ""}
      ${t.code ? `<pre class="raw">${esc(t.code)}</pre>` : ""}
      <b>${t.ok ? "实际输出" : "未完成的原因"}</b><pre class="raw">${esc(t.output)}</pre>
    </details>`,
    )
    .join("");
  return `<h3>本次工具记录</h3>${web}${checks}`;
}

export function receiptButton(m) {
  const info = m.contextInfo;
  if (!info) return "";
  const pieces = [];
  const queries = info.tools?.filter((t) => t.kind === "web" || t.kind === "page").length;
  if (queries) pieces.push("联网查询 " + queries);
  const check = info.tools?.find((t) => t.kind === "python");
  if (check) pieces.push(check.ok ? "算例已运行" : "算例未完成");
  if (info.layers?.project)
    pieces.push(
      info.layers.project.sources.length
        ? "项目 " + info.layers.project.sources.length
        : info.layers.project.loading
          ? "项目加载中"
          : "未附项目资料",
    );
  if (info.memories?.length) pieces.push("记忆 " + info.memories.length);
  else if (info.charter) pieces.push("约定");
  if (info.skills?.length) pieces.push("技能 " + info.skills.length);
  if (info.materials?.length) pieces.push("材料 " + info.materials.length);
  if (info.knowledge)
    pieces.push(info.knowledge.error ? "知识库待核对" : "知识库 " + info.knowledge.hits.length);
  if (!pieces.length && info.layers) pieces.push("上下文");
  if (!pieces.length && info.usageId) pieces.push("用量");
  return pieces.length
    ? `<button class="receipt-badge" data-do="memoryReceipt" data-id="${m.id}" title="查看本次工具记录、记忆、约定和技能">${pieces.join(" · ")}</button>`
    : "";
}

export function renderMemory(data) {
  const q = input("memoryFilter").value.trim().toLowerCase();
  const all = data.memory || [],
    bar = $("memoryScopes");
  if (bar.dataset.room !== data.room.id) {
    bar.dataset.scope = "all";
    bar.dataset.room = data.room.id;
  }
  const view = data.roadmap;
  const scopes = [
    ["all", "全部", all.length],
    ["fixed", "每轮", view?.fixed],
    ["lookup", "按需", view?.lookup],
    ["pending", "待确认", view?.pending.length],
    ["conflict", "待核对", view?.conflicts.length],
  ].filter(([key, , n]) => key === "all" || n);
  if (!scopes.some(([key]) => key === bar.dataset.scope)) bar.dataset.scope = "all";
  const scope = bar.dataset.scope;
  const oldKey = /^m\d+$/.test(q) ? Number(q.slice(1)) : 0;
  const lookup = data.memoryLinks?.[oldKey];
  const old = scope === "all" && lookup && lookup.head !== oldKey ? lookup : null;
  bar.innerHTML =
    scopes.length === 1
      ? ""
      : scopes
          .map(
            ([value, name, n]) =>
              `<button data-do="memoryScope" data-scope="${value}" aria-pressed="${scope === value}">${name}${value === "all" ? "" : " " + n}</button>`,
          )
          .join("");
  const items = all.filter((m) => {
    if (scope === "pending" && m.status !== "pending") return false;
    if (scope === "conflict" && !(m.status === "active" && m.checkAgainst?.length)) return false;
    if (
      (scope === "fixed" || scope === "lookup") &&
      (m.status !== "active" || m.pinned !== (scope === "fixed"))
    )
      return false;
    if (/^m\d+$/.test(q)) return m.id === oldKey || m.id === lookup?.current;
    if (/^#\d+$/.test(q)) return m.sources.includes(Number(q.slice(1)));
    return !q || (m.title + "\n" + m.body).toLowerCase().includes(q);
  });
  const charter = data.roomCharter?.current;
  const pending = items.filter((m) => m.status === "pending");
  const archived = items.filter((m) => m.status === "archived");
  const section = (title, rows) =>
    rows.length
      ? `<section class="memory-group"><h3>${title} <small>${rows.length}</small></h3>${rows.map(row).join("")}</section>`
      : "";
  $("memoryTab").classList.toggle(
    "waiting",
    all.some((m) => m.status === "pending" || m.checkAgainst?.length),
  );
  $("memoryList").innerHTML = `
    ${old ? `<button class="memory-row" data-do="memoryVersion" data-id="${oldKey}"><small>M${oldKey} · ${oldLabel(old)}${old.current ? " · 现行 M" + old.current : " · 目前未生效"}</small><b>${esc(old.title)}</b></button>` : ""}
    ${charter?.body && !q && ["all", "fixed"].includes(scope) ? `<button data-do="rules" class="charter-pin"><small>生效约定 · 每轮全文提供</small><b>${esc(charter.body.split("\n")[0].replace(/^#+\s*/, ""))}</b></button>` : ""}
    ${pending.length ? `<div class="memory-pending">${section("待确认", pending)}</div>` : ""}
    ${Object.entries(categories)
      .map(([kind, label]) =>
        section(
          label,
          items.filter((m) => m.kind === kind && m.status === "active"),
        ),
      )
      .join("")}
    ${!items.length && !old ? `<p class="caption">${q ? "没有匹配的记忆" : "右键消息或选中的文字，选择「加入记忆」。"}</p>` : ""}
    ${!q && scope === "all" && data.progress?.length ? `<details class="memory-group"><summary>最近进展 · 轮末节选</summary>${data.progress.map((m) => `<button class="memory-row" data-do="locate" data-id="${m.id}"><small>${labels[m.author]} · #${m.id}</small><span>${esc(m.body)}</span></button>`).join("")}</details>` : ""}
    ${archived.length ? `<details class="memory-group" ${q ? "open" : ""}><summary>已归档 · ${archived.length}</summary>${archived.map(row).join("")}</details>` : ""}
    <button class="skill-link" data-do="memoryNew">${icon("plus")}新增记忆</button>`;
}

export function memoryPanel({ data, post, request, open, btn, footer, end, toast }) {
  const base = () => "/api/rooms/" + data().room.id;
  const find = (id) => data().memory.find((m) => m.id === Number(id));
  let editing, room, book;
  function edit(m, version = m) {
    if (!m || !version) throw new Error("记忆已有更新，请从记忆列表重新打开");
    const active = data().memory.filter((r) => r.status === "active");
    editing = m;
    room = data().room.id;
    const pending = m.status === "pending",
      archived = m.status === "archived";
    const material = data().library.filter((f) => f.mime === "text/plain");
    open(
      pending ? "确认记忆建议" : archived ? "恢复记忆" : m.id ? "编辑记忆" : "加入本群记忆",
      `
    <div class="memory-form">
      ${m.id ? `<div class="row"><small>M${m.id} · ${esc(author(m.author))} · ${time(m.created, true)} · ${statusText(m)}</small>${m.previous ? btn("memoryHistory", "历史版本", "toRight", `data-id="${m.id}"`) : ""}</div>` : ""}
      ${version.sources?.length || m.lastUse ? `<div class="memory-sources">${version.sources?.length ? "原话 " + sourceLinks(version.sources, true) : ""} ${m.lastUse ? btn("memoryReceipt", `已提供 ${m.usedIn} 次 · 最近 #${m.lastUse}`, "toRight", `data-id="${m.lastUse}"`) : ""}</div>` : ""}
      <div class="memory-title"><label>分类<select id="memKind">${Object.entries(categories)
        .map(([k, v]) => option(k, v, k === version.kind))
        .join("")}</select></label>
      <label>标题<input id="memTitle" class="field" maxlength="100" value="${esc(version.title)}" placeholder="例如，模型调用边界"></label></div>
      <label>记忆正文<textarea class="field" rows="5" id="memBody" maxlength="24000" placeholder="${esc(prompts[version.kind])}">${esc(version.body)}</textarea></label>
      ${m.checkWith?.length ? `<div class="memory-sources">以下记忆可能修订了本条 ${m.checkWith.map((i) => btn("memoryEdit", "核对 M" + i, "", `data-id="${i}"`)).join("")}</div>` : ""}
      ${m.retired_by ? `<div class="memory-sources">已由 ${btn("memoryVersion", "M" + m.retired_by, "", `data-id="${m.retired_by}"`)} 替代</div>` : ""}
      ${
        m.checkAgainst?.length
          ? `<div class="compare-memory"><b>核对提到的旧记忆</b><small>可以只保留仍然适用的部分。点保存后一起生效，原文留在历史版本里。</small>${m.checkAgainst
              .map((id) => {
                const old = find(id);
                return `<section><div class="memory-sources"><b>M${id} · ${esc(old.displayTitle || old.title)}</b>${sourceLinks(old.sources, true)}</div>
          <p class="raw">${esc(old.body)}</p>
          <select data-memory-prior="${id}" aria-label="如何处理 M${id}"><option value="">稍后核对</option><option value="keep">两条并存，已核对</option><option value="amend">只保留一部分</option><option value="retire">归档旧条目 M${id}</option></select>
          <div id="memKeep${id}" class="memory-keep" hidden><label>保留的标题<input id="keepTitle${id}" class="field" maxlength="100" value="${esc(old.title)}"></label>
          <label>仍然有效的要求<textarea id="keepBody${id}" class="field" rows="4" maxlength="24000">${esc(old.body)}</textarea></label>${old.file ? `<small>仍关联资料 #${old.file} · ${old.reading === "full" ? "每轮附全文" : "按需查阅"}</small>` : ""}</div></section>`;
              })
              .join("")}</div>`
          : ""
      }
      <div class="two-fields">
      <label>依据类型<select id="memAuthority">${Object.entries({
        auto: "按原始发言判断",
        user: "用户要求",
        team: "本群共识",
        opinion: "成员观点",
        background: "背景资料",
      })
        .map(([key, v]) => option(key, v, key === (version.authority || "auto")))
        .join("")}</select></label>
      <label>提供给成员<select id="memDelivery">${Object.entries({
        auto: "自动分层",
        always: "每轮提供",
        relevant: "按需展开",
      })
        .map(([key, v]) => option(key, v, key === (version.delivery || "auto")))
        .join("")}</select></label>
      </div>
      ${m.supersedes?.length ? `<div class="memory-sources">来源版本 ${m.supersedes.map((i) => btn("memoryVersion", "M" + i, "", `data-id="${i}"`)).join("")}</div>` : ""}
      ${pending && m.related?.length && !m.checkAgainst?.length ? `<div class="chunk"><b>可能与已有要求相关，确认前请对照</b>${m.related.map((i) => (find(i) ? `<p>M${i} · ${esc(find(i).title)}<br>${esc(find(i).body)}</p>` : "")).join("")}</div>` : ""}
      <label>关联文档库资料<select id="memFile">${option("", "不关联", !version.file)}${material.map((f) => option(f.id, "#" + f.id + " · " + f.name, f.id === version.file)).join("")}</select></label>
      <label id="memReadChoice" ${version.file ? "" : "hidden"}>参考方式<select id="memRead">${option("lookup", "按话题检索节选", version.reading !== "full")}${option("full", "每轮附上全文", version.reading === "full")}</select></label>
      ${pending && active.length ? `<label>确认后<select id="memReplace">${option("", "另存一条，保留现有记忆", true)}${active.map((r) => option(r.id, "更新 · " + r.title, false)).join("")}</select></label><p id="previousMemory"></p>` : ""}
    </div>
    ${footer("memorySave", pending ? "确认生效" : archived ? "恢复并生效" : "保存", m.id && !archived ? btn("memoryArchive", pending ? "忽略建议" : "归档", "danger", `data-id="${m.id}"`) : "")}`,
      true,
    );
    select("memFile").onchange = () => ($("memReadChoice").hidden = !select("memFile").value);
    select("memKind").onchange = () => (area("memBody").placeholder = prompts[select("memKind").value]);
    document.querySelectorAll("select[data-memory-prior]").forEach((el) => {
      if (el instanceof HTMLSelectElement)
        el.onchange = () => ($("memKeep" + el.dataset.memoryPrior).hidden = el.value !== "amend");
    });
    if ($("memReplace"))
      select("memReplace").onchange = () => {
        $("previousMemory").textContent = find(select("memReplace").value)?.body || "";
        document.querySelectorAll("select[data-memory-prior]").forEach((el) => {
          if (el instanceof HTMLSelectElement) {
            el.disabled = el.dataset.memoryPrior === select("memReplace").value;
            if (el.disabled) {
              el.value = "";
              $("memKeep" + el.dataset.memoryPrior).hidden = true;
            }
          }
        });
      };
    editing = {
      ...m,
      sources: version.sources || [],
      coexists: (version.coexists || []).filter((i) => active.some((r) => r.id === i && r.id !== m.id)),
    };
  }
  async function history(id, restoring = false) {
    const path = base(),
      versions = await request(path + "/memory/" + id);
    if (base() !== path) return;
    const link = data().memoryLinks?.[id];
    const heading = link
      ? `<div class="memory-version-tip"><div>M${id} · ${oldLabel(link)}，仅供核对</div>${link.current ? btn("memoryEdit", "查看现行 M" + link.current + " · " + esc(find(link.current)?.title || ""), "ghost", `data-id="${link.current}"`) : "<small>没有对应的生效版本</small>"}</div>`
      : "";
    open(
      "记忆原文与历史",
      heading +
        versions
          .map(
            (
              v,
              i,
            ) => `<div class="chunk"><div class="row"><b>${esc(v.title)}</b><small>M${v.id} · ${data().memoryLinks?.[v.id] ? oldLabel(data().memoryLinks[v.id]) : "现行"} · ${esc(author(v.author))} · ${time(v.created, true)}</small></div>
      <p class="raw">${esc(v.body)}</p><div class="memory-sources">${sourceLinks(v.sources)}</div>
      ${v.file ? btn("libraryFile", "查看资料 #" + v.file, "ghost", `data-id="${v.file}"`) : ""}
      ${i && restoring ? btn("memoryRestore", "使用这版内容", "ghost", `data-id="${id}" data-version="${v.id}"`) : ""}</div>`,
          )
          .join("") +
        btn("cancel", "关闭", "ghost"),
      true,
    );
  }
  return async (b) => {
    const key = b.dataset.do,
      id = Number(b.dataset.id);
    if (key === "memorySource") {
      const cell = b.closest(".memory-sources");
      const previous = cell.querySelector(".original-quote");
      const hide = b.getAttribute("aria-expanded") === "true";
      previous?.remove();
      cell.querySelectorAll("[aria-expanded]").forEach((el) => el.setAttribute("aria-expanded", "false"));
      if (hide) return;
      const m = data().messages.find((m) => m.id === id);
      if (!m || room !== data().room.id) throw new Error("这条来源已不可用");
      const snippet = document.createElement("div");
      snippet.className = "original-quote";
      snippet.innerHTML = `<div class="row"><b>${esc(labels[m.author])} · #${id}</b>${btn("locate", "转到聊天记录", "toRight", `data-id="${id}"`)}</div><p class="raw">${esc(m.body)}</p>`;
      cell.append(snippet);
      b.setAttribute("aria-expanded", "true");
      return;
    }
    if (key === "memoryScope") {
      $("memoryScopes").dataset.scope = b.dataset.scope;
      renderMemory(data());
      return;
    }
    if (key === "memoryBook" || key === "memoryHandoff") {
      const rid = data().room.id;
      const short = key === "memoryHandoff";
      const title = short ? "交接摘要" : "讨论手册";
      const result = await request(base() + "/handbook" + (short ? "?short=true" : ""));
      if (rid !== data().room.id) return;
      book = { ...result, rid, title };
      open(
        title,
        `<div class="row book-actions">${btn(short ? "memoryBook" : "memoryHandoff", short ? "查看完整手册" : "查看交接摘要", "skill-link")}${btn("memoryBookCopy", "复制 Markdown", "ghost")}${btn("memoryBookDownload", icon("download") + "下载", "primary")}</div><div class="markdown handbook">${result.html}</div>`,
        true,
      );
      return;
    }
    if (key === "memoryBookCopy" || key === "memoryBookDownload") {
      if (book?.rid !== data().room.id) throw new Error("已切换讨论，请重新打开手册");
      if (key === "memoryBookDownload") return download(book.name.replace(/\.md$/i, ""), book.body);
      await navigator.clipboard.writeText(book.body);
      return toast("已复制" + book.title);
    }
    if (key === "memoryNew") return edit({ kind: b.dataset.kind || "rule" });
    if (key === "memoryProject")
      return edit({
        ...b.source,
        kind: "reference",
        authority: "background",
        delivery: "relevant",
        sources: [],
      });
    if (key === "memoryPin") {
      const msg = data().messages.find((m) => m.id === id);
      const body = b.dataset.selection || msg.body;
      return edit({
        title: b.dataset.selection ? body.slice(0, 32) : msg.title || body.slice(0, 32),
        body,
        kind: msg.author === "user" ? "rule" : "decision",
        sources: [id],
      });
    }
    if (key === "memoryFile") {
      const file = data().library.find((f) => f.id === id);
      return edit({
        kind: "reference",
        title: file.name.slice(0, 100),
        file: id,
        body: "涉及本资料时核对原文，并注明适用范围。",
      });
    }
    if (key === "memoryEdit") return edit(find(id));
    if (key === "memoryHistory" || key === "memoryVersion") return history(id, key === "memoryHistory");
    if (key === "memoryRestore") {
      const path = base(),
        versions = await request(path + "/memory/" + id);
      if (path === base())
        edit(
          find(id),
          versions.find((v) => v.id === Number(b.dataset.version)),
        );
      return;
    }
    if (key === "memoryReceipt") {
      const info = data().messages.find((m) => m.id === id).contextInfo;
      const charter = data().roomCharter.versions.find((c) => c.id === info.charter);
      open(
        info.tools?.length ? "工具记录与上下文" : "本次提供的上下文",
        `
        ${toolReceipt(info.tools)}
        ${info.usageId || info.layers?.inputChars ? btn("usagePanel", "查看本次用量", "ghost", `data-id="${id}"`) : ""}
        ${info.handoff ? btn("task", `交接自开工 #${info.handoff}`, "ghost", `data-id="${info.handoff}"`) : ""}
        ${charter ? `<details class="chunk"><summary>本群约定 #${charter.id} · 全文</summary><p class="raw">${esc(charter.body)}</p></details>` : ""}
        ${knowledgeSources(info.knowledge)}
        ${projectReceipt(id, info.layers?.project)}
        ${layerReceipt(info, find)}
        ${info.materials?.length ? `<h3>本次提供的材料</h3><div class="list">${info.materials.map((f) => materialLink(f, "资料 #" + f.id + " · " + f.name + " · " + f.location + (f.via ? " · " + f.via : ""))).join("")}</div>` : ""}
        ${info.skills?.map((s) => `<div class="chunk"><b>${esc(s.name)}</b><p>${esc(s.source)} · ${esc(s.mode)} · ${s.native ? "Codex 原生调用" : "已提供 SKILL.md"}</p></div>`).join("") || ""}
        ${info.layers ? "" : `<div class="list">${(info.memories || []).map((i) => btn("memoryVersion", "M" + i + " · " + esc(find(i)?.title || "查看当时版本"), "ghost", `data-id="${i}"`)).join("")}</div>`}${btn("cancel", "关闭", "ghost")}`,
        true,
      );
      return;
    }
    if (key === "memoryUndo") {
      await post("/memory/" + id + "/archive");
      return toast("已归档，可在记忆列表恢复");
    }
    if (room !== data().room.id) throw new Error("已切换讨论，请重新打开记忆");
    if (key === "memoryArchive") {
      await post("/memory/" + id + "/archive");
      end();
      return toast("已移出每轮记忆，可从归档恢复");
    }
    if (key === "memorySave") {
      const body = area("memBody").value.trim();
      if (!body || body.length > 24000) throw new Error("记忆正文需要 1 至 24000 字，长文可以关联文档库");
      const marked = (state) =>
        [...document.querySelectorAll("select[data-memory-prior]")]
          .filter((el) => el instanceof HTMLSelectElement && !el.disabled && el.value === state)
          .map((el) => Number(el.getAttribute("data-memory-prior")));
      const replace = Number(select("memReplace")?.value || 0);
      const retire = marked("retire");
      const retain = {};
      for (const id of marked("amend")) {
        const title = input("keepTitle" + id).value.trim(),
          text = area("keepBody" + id).value.trim();
        if (!title || !text || text === find(id)?.body) {
          area("keepBody" + id).focus();
          throw new Error(`请写明 M${id} 要保留的部分，或选择两条并存`);
        }
        retain[id] = { title, body: text };
      }
      await post("/memory", {
        base: editing.id || 0,
        replace,
        retire,
        retain,
        coexists: [...editing.coexists.filter((i) => i !== replace), ...marked("keep")],
        kind: select("memKind").value,
        authority: select("memAuthority").value,
        delivery: select("memDelivery").value,
        title: input("memTitle").value.trim() || body.slice(0, 32),
        body,
        sources: editing.sources,
        file: Number(select("memFile").value) || null,
        reading: select("memFile").value ? select("memRead").value : "lookup",
      });
      end();
      toast(retire.length ? `已保存，已归档 ${retire.length} 条旧记忆` : "已保存，下次发言起生效");
    }
  };
}
