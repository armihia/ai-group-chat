import { $, dialog, input, esc, labels, icon } from "./ui.js";

const states = {
  ready: "多语语义已就绪",
  disabled: "仅关键词",
  loading: "多语模型加载中",
  building: "更新索引中",
  offline: "关键词回退",
  empty: "等待资料",
};
const titleFor = (s) => states[s?.status] || "关键词检索";
const level = { uri: "仅编号", abstract: "短节选", overview: "长节选", full: "发言正文", excerpt: "节选" };

export function showIndex(s) {
  for (const item of $("right").querySelectorAll(".context-open small")) item.textContent = titleFor(s);
}

export function materialLink(f, label, extra = "") {
  if (f.draft)
    return `<button class="ghost" data-do="libraryFile" data-id="${f.id}">${esc(label)} · 未发送的附件</button>`;
  const ranges = f.ranges || [[f.start ?? f.offset, f.end]];
  if (
    !f.revision ||
    !ranges.length ||
    ranges.some(([a, b]) => !Number.isSafeInteger(a) || !Number.isSafeInteger(b) || a >= b)
  )
    return `<button class="ghost" data-do="libraryFile" data-id="${f.id}">${esc(label)} · 查看现有资料</button>`;
  return `<div class="material-source">
    <button data-do="contextExcerpt" data-id="${f.id}" data-revision="${f.revision}" data-ranges="${esc(JSON.stringify(ranges))}" aria-expanded="false">
      <b>${esc(label)}</b>${extra}<small>第 ${f.revision} 版 · 展开原文</small>
    </button>
    <div hidden class="material-quote"></div>
  </div>`;
}

export function layerReceipt(info, find) {
  const trace = info.layers;
  if (!trace) return "";
  const pointers = trace.history?.filter((m) => m.tier === "uri").length || 0;
  const button = (i) =>
    `<button data-do="memoryVersion" data-id="${i}">M${i} · ${esc(find(i)?.displayTitle || find(i)?.title || "查看当时版本")}${trace.memoryReasons?.[i] ? ` <small>${esc(trace.memoryReasons[i])}</small>` : ""}</button>`;
  const group = (title, ids) =>
    ids?.length
      ? `<details><summary>${title} · ${ids.length}</summary><div class="layer-links">${ids.map(button).join("")}</div></details>`
      : "";
  const source = (kind, id, name) =>
    `<button data-do="${kind === "memory" ? "memoryVersion" : kind === "file" ? "libraryFile" : "locate"}" data-id="${id}">${esc(name)}</button>`;
  const readLink = (m) => {
    const label =
      {
        work: "工作台 #",
        memory: "M",
        file: "资料 #",
        message: "消息 #",
        project: "项目对话 H",
        project_file: "项目文件 F",
      }[m.kind] || "#";
    const part = m.end ? `字符 ${m.offset}–${m.end - 1}` : m.offset ? "字符 " + m.offset + " 起" : "";
    const name = [
      label + m.id,
      m.keyword ? "关键词定位" : "",
      m.page ? "从第 " + m.page + " 页查起" : "",
      part,
    ]
      .filter(Boolean)
      .join(" · ");
    if (m.kind === "file") return materialLink(m, name);
    if (m.kind === "project" || m.kind === "project_file")
      return `<button data-do="projectContext">${esc(name)}</button>`;
    return m.kind === "work"
      ? `<button data-do="task" data-id="${m.id}">${esc(name)}</button>`
      : source(m.kind, m.id, name);
  };
  return `<section class="layers">
  <div class="row"><b>${esc(trace.role)} · ${esc(trace.retrieval)}</b>${trace.inputChars != null ? `<small>请求正文 ${trace.inputChars.toLocaleString()} 字符</small>` : ""}</div>
  ${trace.budget ? `<small>${esc(trace.budget.role)} · 近期窗口 ${trace.budget.recent.toLocaleString()} 字符 · 固定记忆和最新用户要求另行保留</small>` : ""}
  ${trace.briefChars ? `<small>开工稿 #${trace.currentBrief} · ${trace.briefFull ? "全文" : "节选"}${trace.previousBrief ? `，含与 #${trace.previousBrief} 的差异` : ""} · ${trace.briefChars.toLocaleString()} 字符</small>` : trace.previousBrief ? `<small>已比较开工稿 #${trace.previousBrief} 与 #${trace.currentBrief}</small>` : ""}
  ${[trace.work, ...(trace.otherWork || [])]
    .filter(Boolean)
    .map(
      (w) =>
        `<button data-do="task" data-id="${w.task}">工作台 #${w.task}${w.report ? " · 回报 #" + w.report : ""} · ${w.chars} 字符${w.deduped ? " · 已合并 " + w.deduped + " 份副本" : ""}${w.linkOnly ? " · " + w.linkOnly + " 份仅列链接差异" : ""}</button>`,
    )
    .join("")}
  ${trace.missingWork?.length ? `<small class="error">本群未找到开工或回报 ${trace.missingWork.map((i) => "#" + i).join("、")}</small>` : ""}
  ${trace.excludedFiles?.length ? `<small>本轮不带入资料 ${trace.excludedFiles.map((i) => "#" + i).join("、")}</small>` : ""}
  ${(trace.materialWarnings || []).map((t) => `<small class="error">${esc(t)}</small>`).join("")}
  ${trace.state?.length ? `<details><summary>本轮进展依据</summary><div class="layer-links">${trace.state.map((id) => source("message", id, "#" + id)).join("")}</div></details>` : ""}
  ${trace.planner ? `<small>OpenViking ${esc(trace.planner.version)} · 早期发言预算估计 ${trace.planner.used_tokens.toLocaleString()} / ${trace.planner.max_tokens.toLocaleString()} token${trace.planner.deduped ? " · 合并 " + trace.planner.deduped + " 条重复内容" : ""}</small>` : trace.plannerFallback ? `<small>早期发言使用本地节选 · OpenViking ${esc(trace.plannerFallback)}</small>` : ""}
  ${trace.fixedChars ? `<small>固定记忆 ${trace.fixedChars.toLocaleString()} 字符 · 仅列出发给模型的内容，不代表模型已采纳。</small>` : ""}
  ${group("每轮提供", trace.fixed)}
  ${trace.versionRefs?.length ? `<details open><summary>引用旧编号 · ${trace.versionRefs.length}</summary><div class="layer-links">${trace.versionRefs.map((r) => source("memory", r.id, `M${r.id} · ${r.excerpt ? "提供历史节选" : "只说明版本关系"} · ${r.current ? "现行 M" + r.current : "未生效"}`)).join("")}</div></details>` : ""}
  ${group("按话题展开", trace.expanded)}
  ${group("仅提供记忆目录", trace.index)}
  ${trace.drafts?.length ? `<details><summary>相关讨论稿 · ${trace.drafts.length}</summary><div class="layer-links">${trace.drafts.map((d) => materialLink(d, `#${d.id} · ${d.name} · ${d.via}`)).join("")}</div></details>` : ""}
  ${trace.history?.length ? `<details open><summary>较早发言 · ${trace.history.length - pointers} 条有正文${pointers ? ` · ${pointers} 条仅编号` : ""}</summary><div class="layer-links">${trace.history.map((m) => source("message", m.id, `#${m.id} · ${labels[m.author]} · ${m.via}${m.tier ? " · " + level[m.tier] : ""}${m.old ? " · 历史" : ""}`)).join("")}</div></details>` : ""}
  ${trace.read?.length ? `<details open><summary>原文读取记录</summary><div class="layer-links">${trace.read.map(readLink).join("")}</div></details>` : ""}
  <small>${trace.temporaryFull ? "临时讨论使用完整记录" : "近期发言 " + trace.recent.length + " 条"} · 聊天记录 ${trace.historyChars?.toLocaleString()} 字符</small>
 </section>`;
}

function draftContext(info, d) {
  const t = info.layers;
  const fixed = t.fixed || [],
    expanded = t.expanded || [];
  const byId = (i) => d.memory.find((e) => e.id === i);
  const memoryLines = (ids) =>
    ids
      .map((id) => {
        const e = byId(id);
        return `<button data-do="memoryVersion" data-id="${id}"><span>M${id} · ${esc(e?.displayTitle || e?.title || "查看当时版本")}</span><small>${esc(t.memoryReasons?.[id])}</small></button>`;
      })
      .join("");
  const sum = Object.values(info.parts).reduce((n, v) => n + Number(v), 0);
  const texts = {
    history: "聊天记录",
    brief: "开工稿与修订差异",
    work: "工作台",
    fixedMemory: "固定记忆",
    topicMemory: "按需记忆与进展",
    materials: "文档库",
    project: "项目背景",
  };
  const parts = Object.entries(info.parts).filter(([key, value]) => texts[key] && value > 0);
  const status =
    info.mode === "record"
      ? "已选「只记录」，发送后成员不会回复。"
      : info.mode === "live"
        ? "正在发言，以下按当前讨论估算。"
        : d.room.settings.rotation === "manual" && !info.member
          ? "未 @ 成员时只记录。"
          : "草稿尚未发送。";
  const docs = info.materials || [];
  const versionLabel =
    info.charter && d.roomCharter.current.body
      ? `<button data-do="rules">本群约定 #${info.charter} · 每轮提供</button>`
      : "";
  return `<section class="preview-context">
    <div class="preview-total"><small>${esc(status)}</small><strong>群内参考约 ${sum.toLocaleString()} 字符</strong>
    <div class="preview-parts">${parts.map(([k, n]) => `<span>${texts[k]} ${Number(n).toLocaleString()}</span>`).join("")}</div>
    </div>
    ${info.conflicts.length ? `<div class="preview-conflicts">有修订关系待核对 ${info.conflicts.map((i) => `<button data-do="memoryEdit" data-id="${i}">M${i}${icon("right")}</button>`).join("")}</div>` : ""}
    ${docs.length || info.shared.length ? `<section><h3>这次关联的材料</h3>${docs.map((f) => materialLink(f, `资料 #${f.id} · ${f.name} · ${f.location}`)).join("")}${info.shared.map((f) => `<button data-do="sharedFile" data-id="${f.id}">交付件 #${f.id} · ${esc(f.name)}</button>`).join("")}</section>` : ""}
    ${
      t.project
        ? `<section class="preview-project"><button class="ghost" data-do="projectContext">${icon("folder")}共同参考 · ${esc(t.project.root || "项目背景")} ${icon("right")}</button>
       ${t.project.sources.map((r, i) => `<small>P${i + 1} · ${esc(r.name)} · ${esc(r.via)}</small>`).join("")}
       ${t.project.warnings.map((w) => `<small class="project-warning">${esc(w)}</small>`).join("")}</section>`
        : ""
    }
    ${t.currentBrief ? `<button class="ghost" data-do="document" data-id="${t.currentBrief}">当前开工稿 #${t.currentBrief} ${icon("right")}</button>` : ""}
    ${versionLabel}
    ${expanded.length ? `<details open><summary>按话题展开 · ${expanded.length} 条</summary><div class="preview-memory">${memoryLines(expanded)}</div></details>` : ""}
    ${fixed.length ? `<details><summary>每轮提供 · ${fixed.length} 条</summary><div class="preview-memory">${memoryLines(fixed)}</div></details>` : ""}
    ${layerReceipt({ ...info, layers: { ...t, fixed: [], expanded: [], fixedChars: 0 } }, byId)}
    <small>预览不调用讨论模型和远程知识库。${t.project ? "已计入共享项目节选，" : "未计入个人项目背景，"}未计入技能、工具返回和完整指令。实际取材见发言回执。</small>
    <div class="actions"><button data-do="cancel" class="primary">返回草稿</button></div>
  </section>`;
}

function results(r) {
  const item = (
    key,
    id,
    title,
    body,
    via,
    old = "",
  ) => `<button data-do="${key}" data-id="${id}"><b>${esc(title)}</b>
 <small>${esc(via)}${old ? ` · 历史参考 · ${esc(old)}` : ""}</small>${body ? `<span>${esc(body)}</span>` : ""}</button>`;
  const group = (title, rows) =>
    rows.length ? `<section><h3>${title} · ${rows.length}</h3>${rows.join("")}</section>` : "";
  return (
    `<small>${esc(r.mode)} · 点击结果查看原文</small>` +
    (r.notices || []).map((line) => `<p class="error">${esc(line)}</p>`).join("") +
    (group(
      "资料",
      r.files.map((f) =>
        materialLink(
          f,
          `#${f.id} · ${f.name} · ${f.location}`,
          `<small>${esc(f.via)}${f.old ? " · 历史参考 · " + esc(f.old) : ""}</small><span>${esc(f.text)}</span>`,
        ),
      ),
    ) +
      group(
        "生效记忆",
        r.memory.map((m) =>
          item("memoryEdit", m.id, `M${m.id} · ${m.title}`, "", m.attribution + " · " + m.via),
        ),
      ) +
      group(
        "已替换的记忆",
        r.past.map((m) =>
          item("memoryVersion", m.id, `M${m.id} · ${m.title}`, m.body, "精确匹配", "旧版本"),
        ),
      ) +
      group(
        "历史发言",
        r.messages.map((m) => item("locate", m.id, `#${m.id} · ${labels[m.author]}`, m.text, m.via, m.old)),
      ) || "<p>当前范围没有相关结果。</p>")
  );
}

export function contextPanel({ data, open, post, request, toast, btn }) {
  let timer;
  async function status(container, rid) {
    if (!dialog().open || !container?.isConnected || rid !== data().room.id) return;
    const s = await request("/api/rooms/" + rid + "/semantic");
    if (!container.isConnected || rid !== data().room.id) return;
    showIndex(s);
    container.textContent =
      titleFor(s) + (s.total ? ` · ${s.indexed}/${s.total} 项` : "") + (s.error ? " · " + s.error : "");
    if (s.planner)
      container.textContent += " · OpenViking " + (s.planner.version || s.planner.error || "正在加载");
    if (["building", "loading"].includes(s.status) || (s.planner && !s.planner.version && !s.planner.error))
      timer = setTimeout(() => status(container, rid).catch((e) => toast(e.message)), 2500);
  }
  return async (b) => {
    const key = b.dataset.do;
    const rid = data().room.id;
    if (key === "contextPreview") {
      open(
        "上下文预览",
        `<div id="draftContext" role="status"><p class="caption">正在整理本群资料和记忆…</p></div>`,
        true,
      );
      const box = $("draftContext");
      try {
        const result = await post("/context/preview", b.draft, false);
        if (!box.isConnected || !dialog().open || data().room.id !== rid) return;
        box.innerHTML = draftContext(result, data());
      } catch (error) {
        if (box.isConnected) box.textContent = error.message || "暂时无法预览，草稿已保留";
      }
      return;
    }
    if (key === "contextExcerpt") {
      const area = b.nextElementSibling;
      area.hidden = !area.hidden;
      b.setAttribute("aria-expanded", String(!area.hidden));
      b.lastElementChild.textContent = `第 ${b.dataset.revision} 版 · ${area.hidden ? "展开" : "收起"}原文`;
      if (area.hidden || area.dataset.ready) return;
      area.textContent = "正在定位原文…";
      const ranges = JSON.parse(b.dataset.ranges);
      const id = Number(b.dataset.id);
      try {
        const parts = await Promise.all(
          ranges.map(([start, end]) =>
            request(
              `/api/rooms/${rid}/library/${id}/excerpt?revision=${b.dataset.revision}&start=${start}&end=${end}`,
            ),
          ),
        );
        if (!area.isConnected || rid !== data().room.id) return;
        const first = parts[0];
        const warning =
          first.current !== first.revision
            ? `<p class="issue-deferred">这是当时的第 ${first.revision} 版，现在是第 ${first.current} 版。</p>`
            : "";
        area.innerHTML =
          warning +
          parts
            .map(
              (p) =>
                `<small>原文字符 ${p.start}–${p.end - 1}</small><pre tabindex="0">${esc(p.text)}</pre>`,
            )
            .join("") +
          btn("libraryFile", "打开当前资料 #" + id, "ghost", `data-id="${id}"`);
        area.dataset.ready = "1";
      } catch (error) {
        area.textContent = error.message || "无法读取这一版的原文";
      }
      return;
    }
    if (key === "contextSearch") {
      const text =
        b.id === "findMore"
          ? input("findQuery").value
          : input(b.closest("#libraryPane") ? "librarySearch" : "memoryFilter").value;
      open(
        "检索本群上下文",
        `<div class="context-controls">
        <label><input type="checkbox" id="useHistory">包含历史版本</label>
        ${btn("contextRefresh", icon("refresh") + "检查索引", "toRight")}
        </div><small id="contextStatus"></small>
        <div class="row"><input class="field" id="contextQuery" placeholder="用中文或英文查资料、记忆和发言" value="${esc(text)}" maxlength="900">
        ${btn("contextQuery", "检索", "primary")}</div><div id="contextResults"></div>
        <div class="actions">${btn("cancel", "关闭", "ghost")}</div>`,
        true,
      );
      const container = $("contextStatus");
      const box = input("contextQuery");
      box.onkeydown = (e) => {
        if (e.key === "Enter" && !e.isComposing) {
          e.preventDefault();
          const submit = dialog().querySelector("[data-do=contextQuery]");
          if (submit instanceof HTMLButtonElement) submit.click();
        }
      };
      box.focus();
      clearTimeout(timer);
      await status(container, rid);
      return;
    }
    if (key === "contextRefresh") {
      await post("/semantic/refresh", {}, false);
      clearTimeout(timer);
      return status($("contextStatus"), rid);
    }
    if (key === "contextQuery") {
      const query = input("contextQuery").value.trim(),
        box = $("contextResults");
      if (!query) throw new Error("请填写要检索的内容");
      box.textContent = "正在检索…";
      try {
        const answer = await post(
          "/context/search",
          { query, history: input("useHistory").checked },
          false,
        );
        if (box.isConnected && rid === data().room.id) box.innerHTML = results(answer);
      } catch (e) {
        box.textContent = e.message;
      }
    }
  };
}
