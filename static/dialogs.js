import {
  $,
  input,
  area,
  select,
  dialog,
  esc,
  icon,
  avatar,
  agents,
  reason,
  reportActions,
  percentage,
  quotaReset,
  efforts,
  labels,
  time,
  option,
  download,
} from "./ui.js";
import { documentPage, rich } from "./rich.js";
import { discussion } from "./discussion.js";
import { projectSetup } from "./projects.js";
import { deliveryPanel } from "./delivery.js";
import { usagePanel } from "./usage-panel.js";
import { sessionLine } from "./task-picker.js";
import { alertsPanel } from "./notifications.js";
import { freeRuleEditor, quotaSummary } from "./free-rules.js";
import { revisionPanel } from "./revisions.js";
import { memoryPanel } from "./memory.js";
import { reportFiles, diffView } from "./output-files.js";
import { progressView, roomFind } from "./overview.js";
import { resumeView } from "./automatic.js";
import { contextPanel } from "./context.js";
import { skillPanel } from "./skills.js";
import { knowledgePanel } from "./knowledge.js";
import { settingsCenter } from "./settings.js";
import { webPanel } from "./web-access.js";
import { takeawayPanel } from "./takeaway.js";
import { returnReply } from "./return-reply.js";
import { updateInbox } from "./inbox.js";
import { documentListEditor } from "./document-list.js";
import { modelPicker, bindMemberModel } from "./model-picker.js";
import { projectEntry, projectPanel } from "./project-context.js";

export function dialogs({ data, post, save, load, toast, project, job, request, library, locate, jump }) {
  const box = dialog();
  let order = [],
    orderModels = [],
    regularModels = {},
    regular = [],
    editor,
    customFree = false,
    limit = 4,
    doc,
    picking,
    route,
    mode,
    selected,
    origin;
  const cfg = () => data().room.settings;
  const btn = (key, label, css = "", extra = "") =>
    `<button data-do="${key}" class="${css}" ${extra}>${label}</button>`;
  const footer = (key, label, other = "") =>
    `<div class="actions">${other}${btn("cancel", "取消")}${btn(key, label, "primary")}</div>`;
  const end = () => box.close();
  function renderPanel(panel) {
    rich(panel);
    for (const holder of panel.querySelectorAll(".markdown > [data-load-doc]")) {
      const section = holder.parentElement;
      const rid = data().room.id;
      const item = data().messages.find((m) => m.id === Number(section.dataset.mid));
      if (!item || Number(holder.dataset.loadDoc) !== (item.revision || 1)) {
        holder.textContent = "文档已更新，请重新打开。";
        continue;
      }
      const read = async () => {
        holder.textContent = "正在排版文档…";
        const here = () => holder.isConnected && box.open && data().room.id === rid;
        try {
          const base = `/api/rooms/${rid}`;
          const html =
            item.kind === "discussion"
              ? (await request(`${base}/documents/${item.id}/versions/${item.revision || 1}`)).html
              : (await request(`${base}/timeline-html?ids=${item.id}`))[item.id];
          if (!here()) return;
          if (typeof html !== "string") throw new Error("暂时无法排版");
          item.html = html;
          section.innerHTML = html;
          rich(section);
        } catch {
          if (!here()) return;
          const retry = document.createElement("button");
          retry.className = "ghost";
          retry.textContent = "当前显示原文，点此重新排版";
          retry.onclick = read;
          const raw = document.createElement("span");
          raw.className = "raw";
          raw.textContent = item.body;
          holder.replaceChildren(retry, raw);
        }
      };
      const details = holder.closest("details");
      if (details && !details.open) {
        details.addEventListener(
          "toggle",
          () => {
            if (details.open) read();
          },
          { once: true },
        );
      } else read();
    }
  }
  function open(title, inner, large = false) {
    if (box.contains($("toast"))) document.body.append($("toast"));
    if (center.present(title, inner)) {
      renderPanel($("settingsBody"));
      return;
    }
    box.classList.toggle("large", large);
    box.innerHTML = `<div class="dialog"><div class="heading"><h2>${esc(title)}</h2>${btn("cancel", icon("x"), "icon", 'aria-label="关闭"')}</div>${inner}</div>`;
    if (!box.open) box.showModal();
    box.scrollTop = 0;
    renderPanel(box);
  }
  const versions = revisionPanel({ data, request, post, open, btn, end, toast });
  function projectSelect(key, label, id) {
    return `<label>${label}<select id="${key}">${option("", "请选择项目", !id)}
      ${data()
        .projects.map((p) => option(p.id, p.name + " · " + p.path, p.id === id))
        .join("")}</select></label>`;
  }
  function showProjects() {
    open(
      "项目库",
      `<div class="list">${
        data()
          .projects.map((p) => `<div class="chunk"><b>${esc(p.name)}</b><p>${esc(p.path)}</p></div>`)
          .join("") || "<p>添加本地项目后，可同步讨论或交付任务。</p>"
      }</div>
      <p>仅保存路径，选择同步或交付后才写入文件。</p>
      <div class="actions">${btn("addProject", icon("plus") + "添加项目", "primary")}</div>`,
    );
  }
  function addProject() {
    open(
      "添加本地项目",
      `<label>项目目录<div class="row"><input id="path" class="field" placeholder="粘贴完整路径">${btn("browse", "浏览…", "ghost")}</div></label>
      <label>项目名称<input id="pname" class="field" maxlength="60" placeholder="默认使用文件夹名称"></label>
      <p>所有成员都能使用此目录，请选择可信项目。</p>${footer("saveProject", "添加项目")}`,
    );
  }
  function showMode() {
    const paired = mode === "paired";
    if (mode === "reference" && cfg().reference) {
      const ref = cfg().reference;
      return open(
        "项目关联",
        `<section class="reference-summary">
          <div class="chunk"><b>${esc(ref.task?.title || ref.name)}</b>
          <p>${ref.task ? esc(labels[ref.task.member] + " · " + ref.task.id.slice(0, 8)) + " · " : ""}${esc(ref.name)}</p>
          <small>${esc(project(ref.project)?.path || "")}</small></div>
          ${projectEntry(cfg())}
          <p>记录只保存在 AI群。所有成员共享所选背景，不会自动改动原任务。</p>
          ${btn("takeaway", icon("arrow") + "带回讨论内容", "ghost")}
          ${data().webDevice ? "" : `<div class="actions">${btn("detach", "停止参考", "ghost")}${btn("pickReplace", "更换来源", "ghost")}${btn("linkRoom", "改为长期同步")}</div>`}
        </section>`,
        true,
      );
    }
    if (data().webDevice && !paired) {
      return open("项目关联", "<p>当前为独立讨论。在电脑上关联项目后，即可在这里使用。</p>");
    }
    if (paired && (cfg().native?.codex || data().webDevice)) {
      const summary = agents
        .map((member) => {
          const key = member === "claude" && !cfg().claude_project ? "agy" : member;
          const local = project(cfg()[key + "_project"]);
          const native = member === "claude" && cfg().claude_channel === "cc" ? null : cfg().native[key];
          return `<div class="chunk"><div class="row">${avatar(member)}<b>${labels[member]}</b>
          <span class="ell">${esc(native?.name || local?.name)}</span></div>
          <p>${esc(local?.path)}</p>${native ? `<small>项目 ID · ${esc(native.id)}</small>` : ""}</div>`;
        })
        .join("");
      open(
        "项目关联",
        `${projectEntry(cfg())}<div>${summary}</div><p>${data().webDevice ? "请在电脑端更改项目关联。" : "改为独立讨论后停止同步，项目和已有副本会保留。"}</p>
        <div class="actions">${btn("detach", "切换为独立讨论", "ghost")}${btn("linkRoom", "更换关联", "primary")}</div>`,
        true,
      );
      return;
    }
    open(
      "项目关联",
      `
      <div class="choice">${btn("independent", "独立讨论", paired ? "" : "picked")}${btn("paired", "双项目同步", paired ? "picked" : "")}</div>
      ${projectEntry(cfg())}
      ${!paired ? btn("pickReplace", icon("folder") + "从已有项目或任务读取背景", "primary") : ""}
      ${btn("linkRoom", icon("link") + "关联 Codex 和 Antigravity 项目", "ghost")}
      ${
        paired
          ? `<p>Claude 通过 ${cfg().claude_channel === "cc" ? "Claude Code" : "Antigravity"} 调用。保存后，包括历史消息和文档在内的公开群聊会持续同步到两个目录。</p>
        ${projectSelect("codexProject", "Codex 的项目", selected.codex)}
        ${projectSelect("agyProject", "Antigravity 和 Claude 的项目", selected.agy)}
        ${btn("addProject", icon("plus") + "添加项目", "ghost")}
        <div class="chunk">每个项目的同步副本<p>讨论记录 · ${data().room.id}.md</p><p>副本自动更新。请在群内修订文档。</p></div>`
          : `<p>讨论保存在群内。交付时再选项目，只发送选定的文档、背景和补充要求。</p>
        ${cfg().mode === "paired" ? "<p>切换后停止同步，已写入两个项目的副本会保留。</p>" : ""}`
      }
      ${footer("saveMode", paired ? "保存并同步" : "使用独立讨论")}`,
    );
    if (paired)
      for (const key of ["codex", "agy"])
        select(key + "Project").onchange = () => {
          selected[key] = select(key + "Project").value;
        };
  }
  function showSchedule() {
    const names = { free: "自由讨论", ordered: "按序发言", manual: "手动点名" };
    const free = route === "free";
    const review = free && editor.review();
    const sequence = free ? regular : order;
    const controls = sequence
      .map(
        (name, i) => `<div class="speaker-row">
      <span>${i + 1}</span>${avatar(name)}<b>${labels[name]}</b>
      ${modelPicker(data(), name, "speaker-model-" + i, free ? regularModels[name] : orderModels[i], "第 " + (i + 1) + " 位发言模型")}
      <small>${esc(reason(name))}</small>
      ${btn("up", "↑", "", `data-id="${i}" title="上移" ${i === 0 ? "disabled" : ""}`)}
      ${btn("down", "↓", "", `data-id="${i}" title="下移" ${i === sequence.length - 1 ? "disabled" : ""}`)}
      ${btn("remove", icon("x"), "icon", `data-id="${i}" title="从顺序移除"`)}
    </div>`,
      )
      .join("");
    open(
      "发言与分工",
      `<div class="choice">${Object.keys(names)
        .map((s) => btn("rotation", names[s], route === s ? "picked" : "", `data-name="${s}"`))
        .join("")}</div>
      ${free ? editor.heading() : ""}
      ${free ? editor.limitControls(limit, regular) : ""}
      ${
        free && editor.assigned()
          ? ""
          : route !== "manual"
            ? `<p>${free && editor.rules.until_goal ? "复核人最后发言。只检查本轮参与成员的额度。" : (free ? "移出顺序后仍可被点名。要完全停用，请在「成员与模型」关闭该成员。" : "按顺序说完即停，同一成员可多次发言。") + "跳过已关闭或额度用尽的成员。"}</p>
          <div class="row"><h3>${free ? "常规顺序" : "回复顺序"}</h3>
          ${btn("resetOrder", free ? "恢复轮流" : "清空顺序", "toRight")}</div>
          <div class="speaker-list">${controls || "请添加发言人"}</div>
          <div class="row">${agents
            .filter((n) => !free || !regular.includes(n))
            .map((n) => btn("append", icon("plus") + labels[n], "ghost", `data-name="${n}"`))
            .join("")}</div>
          `
            : `<p>用 @ 点名，成员依次回答。其他消息只记录。</p>`
      }
      ${free ? editor.body() : ""}
      ${review && !editor.rules.until_goal ? "<small>建议修改和复核退回都计入退修。缺少实验或资料时可提前结束。「继续讨论」会重新计数。</small>" : ""}
      ${job()?.goal && free && editor.rules.until_goal && editor.rules.quota_stops ? "<p>额度条件保存后从下次调用前生效。其余安排从下一轮生效。</p>" : job() ? "<p>调整从下一轮生效。</p>" : ""}${footer("saveSchedule", "保存安排")}`,
      free,
    );
    if (free) editor.bind();
    if (route === "ordered" || (free && !editor.assigned()))
      sequence.forEach((name, i) => {
        const field = select("speaker-model-" + i);
        field.onchange = () => {
          if (free) regularModels[name] = field.value;
          else orderModels[i] = field.value;
        };
      });
    if (free && !editor.rules.until_goal)
      input("limit").oninput = () => {
        limit = Number(input("limit").value);
      };
  }
  function quotaDetails(info) {
    const limits = (info.limits || [])
      .map(
        (q) => `<div class="chunk">
      <div class="row"><b>${esc(q.group)} · ${esc({ weekly: "每周", "5h": "5 小时" }[q.window] || q.window)}</b><b>${esc(percentage(q.left))}</b></div>
      ${quotaReset(q.reset)}<progress max="100" value="${q.left}"></progress>
      </div>`,
      )
      .join("");
    const unknown = info.loggedIn ? "Claude Code 已登录，尚未返回剩余额度。" : "暂时没有额度数据";
    return `<div>${limits || (info.denied ? "" : `<p>${unknown}</p>`)}
      ${info.denied ? `<p class="error">${esc(info.denied)}</p>` : ""}
      ${info.error ? `<p class="error">${esc(info.error)}</p>` : ""}
      ${limits && info.updated ? `<p>上次读取 ${time(info.updated, true)} · 本机时间</p>` : ""}</div>`;
  }
  function usage(name) {
    const info = data().providers[name] || {};
    open(
      labels[name] + " 剩余额度",
      `${quotaDetails(info)}
      <div class="actions">${btn("usagePanel", "查看用量", "ghost", `data-name="${name}"`)}${btn("checkInfo", "刷新额度", "primary")}</div>`,
    );
  }
  async function checkChannels() {
    const rid = data().room.id;
    open("Claude 调用渠道", '<p id="checkingChannels">正在检查本机 Claude Code 登录和模型…</p>');
    const checking = $("checkingChannels");
    const both = await post("/api/claude-code/status");
    if (!box.open || !checking.isConnected || rid !== data().room.id) return;
    const locked = job() || data().work?.[rid]?.executor === "claude";
    const cards = ["agy", "cc"].map((channel) => {
      const info = both[channel] || {};
      const active = cfg().claude_channel === channel;
      const label = channel === "cc" ? "Claude Code" : "Antigravity";
      const unavailable =
        info.denied || info.blocked || !info.models?.length || info.limits?.some((q) => q.left === 0);
      const switcher = active
        ? "<small>当前渠道</small>"
        : btn(
            "switchChannel",
            "切换到 " + label,
            "ghost",
            `data-name="${channel}" ${locked || unavailable ? "disabled" : ""}`,
          );
      const plan = info.subscription ? " · 客户端报告 " + esc(info.subscription) : "";
      return `<section class="channel-card"><div class="row"><h3>${label}${plan}</h3>${switcher}</div>${quotaDetails(info)}</section>`;
    });
    open(
      "Claude 调用渠道",
      `${cards.join("")}
      ${locked ? "<p>本轮讨论或 Claude 开工结束后可切换。</p>" : ""}
      <div class="actions">${btn("checkChannels", "重新检查 CC", "ghost")}${btn("cancel", "关闭", "primary")}</div>`,
    );
  }
  function sourceRow() {
    return `<div class="source">
      <label for="source">${data().webDevice ? "公开网址" : "本地文件路径或网址"}</label>
      <div class="row"><input class="field" id="source" autocomplete="off" spellcheck="false"
        placeholder="${data().webDevice ? "https://…" : "粘贴文件路径或 https://…"}" maxlength="8192">
        ${btn("importDoc", "导入正文", "ghost")}</div>
      <small id="sourceHint">支持 Markdown、TXT、Word（.docx）、PDF 和公开网页</small>
    </div>`;
  }
  function bindSource() {
    const source = input("source");
    const read = box.querySelector('button[data-do="importDoc"]');
    if (!(read instanceof HTMLButtonElement)) return;
    source.onkeydown = (e) => {
      if (e.key === "Enter" && !e.isComposing) {
        e.preventDefault();
        read.click();
      }
    };
  }
  async function importDoc(b) {
    const field = input("source"),
      source = field.value.trim(),
      body = area("body");
    if (!source) {
      field.focus();
      throw new Error("请粘贴文件路径或网址");
    }
    const label = b.textContent;
    const save = box.querySelector('button[data-do="saveDoc"]');
    if (save instanceof HTMLButtonElement) save.disabled = true;
    field.disabled = b.disabled = true;
    b.textContent = "读取中…";
    try {
      const result = await post("/api/import", { source }, false);
      if (!box.open || field !== input("source")) return;
      if (!body) {
        doc = undefined;
        editDoc(result);
      } else {
        const before = body.value.trimEnd();
        const combined = before ? before + "\n\n" + result.body : result.body;
        if (combined.length > body.maxLength) throw new Error("追加后将超过 12 万字，原文已保留");
        if (!before && input("dtitle").value === input("dtitle").defaultValue && !doc) {
          input("dtitle").value = result.title;
        }
        body.value = combined;
        field.value = "";
        body.focus();
        const offset = combined.length - result.body.length;
        body.setSelectionRange(offset, offset);
        body.dispatchEvent(new Event("input"));
      }
      $("sourceHint").textContent = "已导入草稿，发到群里后才会共享。";
    } catch (err) {
      if (box.open && field === input("source")) throw err;
    } finally {
      if (save instanceof HTMLButtonElement) save.disabled = false;
      field.disabled = b.disabled = false;
      b.textContent = label;
    }
  }
  function brief() {
    const disabled = job() || !data().messages.length ? "disabled" : "";
    open(
      "开工文档",
      `${sourceRow()}<div class="list">
      ${agents.map((s) => `<div class="actor-choice">${btn("generate", avatar(s) + `请 ${labels[s]} 整理本次讨论` + (reason(s) ? " · " + esc(reason(s)) : ""), "ghost", `data-name="${s}" ${reason(s) ? "disabled" : disabled}`)}${modelPicker(data(), s, "brief-model-" + s)}</div>`).join("")}
      ${btn("write", icon("edit") + "自己编写或粘贴文档", "ghost")}</div>
      <p>${job() ? "等本轮结束后可请成员整理。" : ""}文档会先发到群里，修改后可交付。</p>`,
    );
    bindSource();
    input("source").focus();
  }
  function editDoc(imported = null) {
    const report = doc?.kind === "report";
    open(
      report ? "根据工作回报开新任务" : "编写开工文档",
      `${sourceRow()}
      <label>文档名称<input class="field" id="dtitle" maxlength="100" value="${esc(report ? data().room.name + " · 后续开工文档" : doc?.title || data().room.name + " · 开工文档")}"></label>
      <label>正文<textarea id="body" class="field" rows="13" maxlength="120000" placeholder="写下目标、工作范围和验收方式，支持 Markdown。">${esc(report ? "## 本次任务\n\n\n## 上次工作回报\n\n" + doc.body : doc?.body || "")}</textarea></label>
      ${footer("saveDoc", doc ? "保存为新文档" : "发到群里")}`,
      true,
    );
    bindSource();
    if (imported) {
      input("dtitle").value = imported.title;
      area("body").value = imported.body;
    }
    area("body").oninput = () => {
      box.querySelector('[data-do="importDoc"]').textContent = area("body").value.trim()
        ? "追加正文"
        : "导入正文";
    };
    area("body").dispatchEvent(new Event("input"));
    area("body").focus();
    if (imported) area("body").setSelectionRange(0, 0);
    if (report) area("body").setSelectionRange(9, 9);
  }
  const ruleOption =
    () => `<label class="archive-option"><input type="checkbox" id="archiveRules"/>同时提议加入本群约定</label>
    <small>文档存入本群文档库。约定经全员同意后生效。</small>`;
  async function archiveEditor(source) {
    const room = data().room.id;
    const markdown = source
      ? (await request("/api/rooms/" + room + "/archive/" + source.id + "/preview")).markdown
      : null;
    if (room !== data().room.id) return;
    const body = markdown || source?.body || "";
    const title = source?.title || body.match(/^#{1,6}\s+(.+)$/m)?.[1] || "";
    open(
      source ? "存为讨论文档" : "新增讨论文档",
      `
      ${source ? `<small>来自 ${esc(labels[source.author])} · 第 ${source.id} 条消息</small>` : btn("organizeDoc", icon("group") + "请一位成员整理刚才的讨论", "ghost")}
      ${markdown ? '<label class="archive-option"><input type="checkbox" id="archiveAll">保留整条发言（默认只存 Markdown 正文）</label>' : ""}
      <label>标题<input class="field" id="archiveTitle" maxlength="100" placeholder="留空时从正文提取" value="${esc(title.slice(0, 100))}"></label>
      <label>正文<textarea class="field" id="archiveBody" rows="11" maxlength="120000" placeholder="写下共识、依据和待验证的问题，支持 Markdown。">${esc(body)}</textarea></label>
      ${ruleOption()}
      <div class="actions">${btn("cancel", "取消")}${btn("saveArchive", "保存并入库", "primary", `data-id="${source?.id || ""}"`)}</div>`,
      true,
    );
    if (markdown) {
      const all = input("archiveAll");
      const field = area("archiveBody");
      all.onchange = () => {
        field.value = all.checked ? source.body : markdown;
      };
      field.oninput = () => {
        all.disabled = field.value !== (all.checked ? source.body : markdown);
      };
    }
  }
  function organizeDoc() {
    open(
      "整理讨论文档",
      `
      <div class="two-fields"><label>整理人<select id="organizer">${agents
        .filter((n) => !reason(n))
        .map((n) => option(n, labels[n], false))
        .join("")}</select></label>
      <label>模型${modelPicker(data(), agents.find((n) => !reason(n)) || "codex", "organizerModel", "", "整理模型")}</label></div>
      <label>整理要求<textarea id="organizeRequest" class="field" rows="4" maxlength="4000" placeholder="例如，保留定稿原文，单独列出待验证的假设。"></textarea></label>
      <label class="archive-option"><input type="checkbox" id="discussArchive" ${cfg().rotation === "manual" ? "disabled" : ""}/>入库后围绕文档继续讨论</label>
      ${ruleOption()}${footer("requestArchive", "请它整理")}`,
    );
    bindMemberModel(data, "organizer", "organizerModel");
  }
  function showDoc() {
    if (doc.kind === "discussion") {
      const file = doc.library?.[0];
      const source = doc.related && data().messages.find((m) => m.id === doc.related);
      const reference = file && "（本群文档库 #" + file.id + "）";
      const rules = data().roomCharter;
      const proposal =
        reference &&
        rules.versions.find((v) => ["active", "pending"].includes(v.status) && v.body.includes(reference));
      open(
        doc.title,
        `
        <div class="row"><small>讨论文档 · ${esc(labels[doc.author])} · ${time(doc.created, true)}</small>
        ${source ? btn("locate", "查看原消息 #" + source.id, "toRight", `data-id="${source.id}"`) : ""}</div>
        <div class="row version-tools"><small>文档库 #${file?.id} · 第 ${doc.revision || 1} 版</small>
        ${btn("reviseDoc", icon("edit") + "修订原稿", "ghost toRight", `data-id="${doc.id}"`)}
        ${btn("versions", "版本记录", "ghost", `data-id="${doc.id}"`)}</div>
        ${file ? btn("libraryFile", icon("folder") + esc(file.name), "ghost archive-file", `data-id="${file.id}"`) : ""}
        ${documentPage(doc)}
        <div class="actions">${btn("docDownload", icon("download") + "下载")}
        ${btn("archiveMessage", "修订副本", "ghost", `data-id="${doc.id}"`)}
        ${proposal ? btn("proposal", proposal.status === "active" ? "查看本群约定" : "查看待表决提案", "ghost", `data-id="${proposal.id}"`) : btn("archivePropose", "提议加入本群约定", "ghost")}
        ${btn("discussionToBrief", "转为开工草稿", "ghost")}
        ${btn("discussDoc", "围绕文档讨论", "primary", `data-id="${doc.id}"`)}</div>`,
        true,
      );
      return;
    }
    const report = doc.kind === "report";
    const task = report && data().messages.find((m) => m.id === doc.related);
    const related = task?.related || doc.related;
    const source = related && data().messages.find((m) => m.id === related);
    const delivery = task?.delivery;
    const running = data().work?.[data().room.id];
    open(
      doc.title,
      `
      <div class="row"><small>${labels[doc.author]} · ${time(doc.created, true)}</small>
      ${source ? btn(["report", "brief", "discussion"].includes(source.kind) ? "document" : "locate", task ? "查看原开工文档" : "查看来源 #" + related, "", `data-id="${related}"`) : ""}</div>
      ${delivery ? `<div class="chunk"><b>${esc(labels[delivery.member])} · ${esc(delivery.project_name)}</b><p>${delivery.relay ? "沿用原 Codex 客户端配置" : esc(delivery.model || "CLI 默认")}${!delivery.relay && delivery.effort ? " · " + esc(efforts[delivery.effort] || delivery.effort) : ""}</p>${delivery.native_id ? `<small>项目 ID · ${esc(delivery.native_id)}</small>` : ""}</div>` : ""}
      ${sessionLine(delivery?.session)}
      ${doc.briefStatus === "revise" ? `<p class="role-warning">开工稿已退回，请先修订。${btn("locate", "退修意见 #" + doc.briefVerdict, "ghost", `data-id="${doc.briefVerdict}"`)}</p>` : doc.briefStatus === "review" ? "<p>复核通过后可一键派发。</p>" : ""}
      ${report ? reportActions(doc.id) : ""}
      ${documentPage(doc)}
      ${doc.files?.length ? `<div class="report-files">${reportFiles(data().room.id, doc.files)}</div>` : ""}
      ${report ? `<p>${esc(project(doc.project)?.path)} · 交付目录 ${data().room.id}-${doc.related}</p>` : ""}
      <div class="actions">${btn("docDownload", icon("download") + "下载")}
      ${btn("editDoc", report ? "据此开新任务" : "修订副本", "ghost")}
      ${task ? btn("task", "查看开工记录", "ghost", `data-id="${task.id}"`) : ""}
      ${btn("deliver", report ? "转交执行" : "交付执行", "primary", running ? "disabled" : "")}</div>
      ${running ? "<p>本群任务结束后可再次交付。</p>" : ""}`,
      true,
    );
  }
  function templatePanel(scope = "shared", reset = false) {
    const current = data().templates;
    const initial = reset
      ? scope === "shared"
        ? data().defaultTemplate
        : current.shared
      : current[scope] || current.shared;
    open(
      "执行设置",
      `
      <label>指令模板<select id="templateScope">${option("shared", "所有执行成员", scope === "shared")}
      ${agents.map((name) => option(name, labels[name] + (current[name] ? " · 单独设置" : " · 跟随全体"), name === scope)).join("")}</select></label>
      <label>每次开工时附加的要求<textarea class="field" rows="6" maxlength="8000" id="templateText">${esc(initial.text)}</textarea></label>
      <p>可以使用 {成员}、{项目}、{文档}、{交付目录}，开工时自动替换。</p>
      <label>要求提交的文件（每行一个文件名）<textarea id="templateFiles" class="field" rows="3" placeholder="留空表示不额外指定文件">${esc(initial.files.join("\n"))}</textarea></label>
      <p>保存后从下次开工生效。侧栏会列出缺交项。默认日志或报告缺失时，讨论室会标明来源并整理副本。</p>
      ${footer("saveTemplate", "保存设置", btn("restoreTemplate", scope === "shared" ? "恢复默认" : "改为跟随全体"))}`,
      true,
    );
    select("templateScope").onchange = () => templatePanel(select("templateScope").value);
  }
  function help() {
    const items = [
      [
        "接着上次讨论",
        "「进展」里有目标、决定、回报和分工。全自动暂停时，选「接着上次继续」核对下一步和额度。",
        "按 Ctrl + K 搜关键词、#消息编号、M记忆编号或 @成员。发言中断后可重试，已有发言和草稿会保留。",
        "roomProgress",
        "查看本群进展",
      ],
      [
        "请大家看看 Codex 任务",
        "在「新建 → 最近任务」选择任务，或粘贴链接、完整编号。要参考整个项目，选「已有项目」。点顶部来源核对资料。",
        "用「带回 Codex」发送结论，也可右键带回选段。发送可能立即消耗额度。从「查看回复并讨论」或原任务链接返回，选好回复再继续。",
      ],
      [
        "临时讨论和空白讨论",
        "两种都能直接聊。空白讨论保留在列表，临时讨论单独分组。从最近任务开始时默认选临时讨论。可在「讨论偏好」修改，长期同步的群始终保留。",
        "退出桌面版时，空闲且没有未读或待办的临时讨论会归档。在「已归档」发言即可恢复。自动归档可在「桌面与提醒」关闭。",
      ],
      [
        "点名、回复和插话",
        "输入 @ 选成员、模型或全体成员。「回复」只请原作者回答，「引用」交给群里讨论。点发言人旁的「解释」听原作者讲解整条，选中文字可点「解释选句」或右键操作。",
        "按 Enter 发送，Shift + Enter 换行。发言中发送补充可引导 Codex，Antigravity 和 Claude 会结合公开片段重答。「＋ → 只记录」不打断发言。",
      ],
      [
        "安排分工和额度",
        "在「发言与分工」选顺序、模型、思考强度和结束条件。同一成员可以多次发言。持续讨论时由复核人判断短期目标，低于额度阈值会暂停。",
        "点重置时间切换日期和倒计时。Claude 渠道在「成员与模型」切换，旁听频率在「自动旁听」调整。",
        "schedule",
        "设置发言与分工",
      ],
      [
        "处理分歧和暂缓的问题",
        "在「讨论偏好」打开「争议时向我提问」。需要裁定时讨论暂停，点「解释」查看选项的利弊。暂缓的问题可从「进展」或原卡片找回。",
        "「只记录」保存决定。选「确认并继续讨论」会按决定接着聊。全自动与争议提问互斥，开工审批单独处理。",
        "preferences",
        "打开讨论偏好",
      ],
      [
        "保存要求和修订记忆",
        "右键发言或选句加入记忆。自动保存会在原话下提示，改写建议需你确认。在「记忆」核对冲突、归档旧要求或恢复版本。",
        "点回答旁的「记忆」或「材料」查看当时的版本。讨论手册可导出。风格、约定和技能在设置里管理，输入 /技能名 可指定技能。",
        "memoryBook",
        "打开讨论手册",
      ],
      [
        "上传材料和查知识库",
        "每条消息最多加 8 份附件。粘贴或拖入文件，再选「发送」或「只记录」，材料会存入「文档库 → 我的材料」，全群可读。请勿上传密钥。",
        "写「只看资料 #4 第 1、3 页」指定范围。点「＋ → 预览参考资料」核对材料。在「记忆与检索」启用 Notebase 后可用 [K1] 查来源。说「不查知识库」可跳过本次查询。",
        "retrieval",
        "打开记忆与检索",
      ],
      [
        "关联项目和派发任务",
        "在「项目关联」选背景，需同步群聊时选「长期同步」。打开开工文档，点「交付执行」选成员、模型、项目和任务。可新建任务，也能接续原任务。",
        "在「群资料 → 开工」查看日志和交付件，拖动文件或选段到群里。把讨论片段拖入引导框发送给执行者。项目被占用时，讨论临时使用本群记录，结束后自动切回。",
        "mode",
        "打开项目关联",
      ],
    ];
    const body = items
      .map(([title, ...parts], i) => {
        const link = parts.length >= 3 ? parts.splice(-2) : [];
        const shortcut = link.length
          ? btn(
              ["roomProgress", "memoryBook"].includes(link[0]) ? link[0] : "settingsPage",
              link[1] + icon("right"),
              "skill-link",
              `data-page="${link[0]}"`,
            )
          : "";
        return `<details ${!i ? "open" : ""}><summary>${title}</summary>${parts.map((line) => `<p>${line}</p>`).join("")}${shortcut}</details>`;
      })
      .join("");
    open(
      "怎样一起讨论",
      `<div class="help-topics">${body}</div>
      <div class="actions">${data().webDevice ? btn("webLogout", "退出这台设备", "danger") : btn("quit", "关闭本地服务", "danger")}${btn("export", "导出讨论记录", "ghost")}${btn("cancel", "知道了", "primary")}</div>`,
      true,
    );
  }
  const deliveries = deliveryPanel({ data, post, get: request, open, btn, footer, end, project });
  let savedPlan;
  const papers = documentListEditor({ data, open, save, end, footer, toast });
  const memories = memoryPanel({ data, post, request, open, btn, footer, end, toast });
  const projectSources = projectPanel({ data, open, post, save, toast, memories });
  const context = contextPanel({ data, post, request, open, btn, toast });
  const web = webPanel({ data, open, request, toast });
  const takeBack = takeawayPanel({ data, open, post, toast });
  const resumeDiscussion = returnReply({ data, open, post, toast, end, locate, jump });
  const skills = skillPanel({ data, post, open, btn, end, toast });
  const knowledge = knowledgePanel({ data, post, open, end, btn, toast });
  const alertSettings = alertsPanel({ data, post, open, btn, footer, end, toast });
  const panel = discussion({ data, job, post, save, load, toast, btn, footer, open, end });
  const setup = projectSetup({ data, post, load, toast, open, end, btn, footer });
  window.addEventListener("rules-refresh", panel.refresh);
  const center = settingsCenter({
    data,
    save,
    post,
    toast,
    job,
    show: (key, member) => handle({ dataset: { do: key, name: member } }),
  });
  return handle;
  async function handle(b) {
    const { do: key, name, id } = b.dataset;
    if (["returnReply", "returnDiscuss", "returnLocate"].includes(key)) return resumeDiscussion(b);
    if (key === "takeaway" || key.startsWith("return")) return takeBack(b);
    if (key.startsWith("pick") && key !== "pickSession") return setup(b);
    if (key.startsWith("web")) return web(b);
    if (key === "inbox") {
      open("全部讨论的待办", '<div id="inboxList"></div>', true);
      return updateInbox(data());
    }
    if (key === "roomProgress") return open("本群进展", progressView(data()), true);
    if (key === "readingPrompts") return center.editPrompts(name);
    if (key === "checkLimits") return center.editCheckLimits();
    if (key === "roomFind") return roomFind(data(), open, b.dataset.query);
    if (key === "openMemoryRef")
      return memories({
        dataset: {
          do: data().memory.some((m) => m.id === Number(id)) ? "memoryEdit" : "memoryVersion",
          id,
        },
      });
    if (key === "settings" || key === "settingsPage") {
      if (data().webDevice?.permission === "view") return web({ dataset: { do: "webAccess" } });
      return center.navigate(b.dataset.page, name);
    }
    if (
      key === "showResume" ||
      (key === "inboxItem" && b.dataset.kind === "paused") ||
      (key === "preferenceSwitch" && b.id === "autoMode" && data().automation?.resumable)
    ) {
      const rid = data().room.id;
      const plan = await request(`/api/rooms/${rid}/automation/resume`);
      if (rid !== data().room.id || !b.isConnected || (b.closest("dialog") && !dialog().open)) return;
      savedPlan = plan;
      return open("接着上次继续", resumeView(data(), plan), true);
    }
    if (["adjustAutomatic", "resumeAutomatic", "newAutomatic", "endPausedPlan"].includes(key)) {
      const panel = b.closest(".resume-plan");
      if (
        !savedPlan ||
        panel?.dataset.room !== data().room.id ||
        Number(panel.dataset.after) !== savedPlan.after
      )
        throw new Error("已切换讨论，请重新核对");
      if (key === "endPausedPlan") {
        await post(`/automation/stop?after=${savedPlan.after}`);
        if (panel.isConnected && dialog().open) end();
        return toast("已结束本次计划，讨论和开工记录都已保留");
      }
      if (key !== "resumeAutomatic") {
        origin = "delivery";
        return deliveries.open(
          { id: 0, title: "全自动交付", body: "" },
          null,
          true,
          key === "adjustAutomatic" ? savedPlan : null,
        );
      }
      const note = panel.querySelector(".resume-error");
      const buttons = [...panel.querySelectorAll("button")];
      buttons.forEach((b) => (b.disabled = true));
      const label = b.innerHTML;
      b.textContent = "正在核对额度和交付位置…";
      try {
        await post("/automation/resume", { after: savedPlan.after, confirm: true });
        if (panel.isConnected && dialog().open) end();
        toast("已从上次进度恢复全自动");
      } catch (error) {
        note.hidden = false;
        note.textContent = error.message;
        note.scrollIntoView({ block: "nearest" });
      } finally {
        buttons.forEach((b) => (b.disabled = false));
        b.innerHTML = label;
      }
      return;
    }
    if (key === "preferenceSwitch" && b.id === "autoMode") {
      if (data().automation?.active) {
        await post("/automation/stop");
        toast("已关闭全自动，已派发的任务继续执行");
        return;
      }
      origin = "delivery";
      return deliveries.open({ id: 0, title: "全自动交付", body: "" }, null, true);
    }
    if (["style", "preferenceSwitch", "toggleMember"].includes(key)) return center.control(b);
    if ((!box.open || !$("settingsBody")) && ["rules", "schedule", "watch", "notifications"].includes(key))
      return center.navigate(key);
    if (key.startsWith("memory")) return memories(b);
    if (
      ["projectContext", "projectSearch", "projectRefresh", "projectExcerpt", "projectShare"].includes(key)
    )
      return projectSources(b);
    if (key.startsWith("context")) return context(b);
    if (key.startsWith("skill")) return skills(b);
    if (key.startsWith("knowledge")) return knowledge(b);
    switch (key) {
      case "notifications":
      case "testAlerts":
      case "saveAlerts":
        return alertSettings(key);
      case "templates":
        return templatePanel();
      case "restoreTemplate": {
        const scope = select("templateScope").value;
        if (scope === "shared") return templatePanel(scope, true);
        await post("/api/templates", { scope, template: null });
        end();
        toast("已改为跟随全体");
        return;
      }
      case "saveTemplate": {
        const text = area("templateText").value.trim();
        if (!text) throw new Error("请填写执行要求");
        const files = area("templateFiles")
          .value.split("\n")
          .map((s) => s.trim())
          .filter(Boolean);
        await post("/api/templates", { scope: select("templateScope").value, template: { text, files } });
        end();
        toast("已保存，下次开工生效");
        return;
      }
      case "referenceUse":
        await post("/library/" + id + "/usage", { mode: select("referenceUse").value });
        end();
        return toast("已更新这份资料的适用范围");
      case "priorityFile":
        await post("/library/" + id + "/priority", { enabled: name === "add" });
        end();
        return toast(
          name === "add" ? "已加入「我的材料」，后续优先参考" : "已移出「我的材料」，文件仍在文档库",
        );
      case "libraryFile": {
        const f = library.find(Number(id));
        if (!f) return;
        const prefix = library.url(f.id);
        let content;
        if (f.mime.startsWith("image/")) {
          content = `<img class="library-picture" src="${prefix}" alt="${esc(f.name)}"/>`;
        } else {
          const file = await request(prefix + "/preview");
          if (prefix !== library.url(f.id)) return;
          content = file.html
            ? `<div class="markdown">${file.html}</div>`
            : `<pre class="library-text">${esc(file.text)}</pre>`;
        }
        const reuse = data().library?.some((item) => item.id === f.id)
          ? btn("reuseFile", "引用到输入框", "primary", `data-id="${f.id}"`)
          : "";
        const priority = reuse
          ? btn(
              "priorityFile",
              f.category === "material" ? "移出我的材料" : "加入我的材料",
              "ghost",
              `data-id="${f.id}" data-name="${f.category === "material" ? "remove" : "add"}"`,
            )
          : "";
        const note = data().messages.find(
          (m) => m.kind === "discussion" && m.library?.some((item) => item.id === f.id),
        );
        const history = note
          ? `<div class="row version-tools"><small>讨论文档 #${note.id} · 第 ${note.revision || 1} 版</small>${btn("document", "打开原稿", "ghost toRight", `data-id="${note.id}"`)}${btn("versions", "版本记录", "ghost", `data-id="${note.id}"`)}</div>`
          : "";
        open(
          f.name,
          `${history}<div class="row">${priority}${f.historical ? `<small>历史参考 · ${esc(f.historical)}</small>` : f.category === "material" ? "<small>提出方案时优先参考</small>" : ""}</div>
          ${
            reuse && f.mime === "text/plain"
              ? `<div class="row reference-use"><select id="referenceUse" aria-label="资料时效">
            ${option("auto", "自动判断版本", f.use === "auto")}${option("current", "参与日常检索", f.use === "current")}${option("history", "仅供历史对照", f.use === "history")}
          </select>${btn("referenceUse", "保存范围", "ghost", `data-id="${f.id}"`)}</div>`
              : ""
          }
          ${content}<div class="actions"><a href="${prefix}?download=true" download>下载原文件</a>${reuse}</div>`,
          true,
        );
        return;
      }
      case "compareOutputs": {
        const rid = data().room.id;
        const pair = await request(
          `/api/rooms/${rid}/attachments/${id}/compare?other=${Number(b.dataset.first)}`,
        );
        if (rid !== data().room.id || !b.isConnected) return;
        return open("同名附件对比", diffView(pair), true);
      }
      case "sharedFile": {
        const rid = data().room.id;
        const prefix = "/api/rooms/" + data().room.id + "/attachments/" + id;
        const file = await request(prefix + "/preview");
        if (rid !== data().room.id || !b.isConnected) return;
        const report = data().messages.find(
          (m) => m.kind === "report" && m.files?.some((f) => f.id === Number(id)),
        );
        open(
          file.name + " · 附件 #" + id,
          `${report ? btn("document", "查看来源回报 #" + report.id, "skill-link", `data-id="${report.id}"`) : ""}<div class="markdown">${file.html || esc(file.error)}</div><div class="actions"><a href="${prefix}" download>下载原文件</a>${file.text ? btn("shareFile", "放入输入框", "primary", `data-id="${id}" data-preview-name="${esc(file.name)}"`) : ""}</div>`,
          true,
        );
        return;
      }
      case "new":
      case "linkRoom":
      case "newIndependent":
      case "newLinked":
      case "refreshCatalog":
      case "makeRoom":
      case "makeTemporary":
      case "previewSetup":
      case "editSetup":
      case "connectSetup":
      case "chooseFolder":
        return setup(b);
      case "detach":
        await save({ mode: "independent" });
        return end();
      case "cancel":
        if (!center.confirmClose()) return;
        return end();
      case "help":
        return help();
      case "quit":
        await post("/api/shutdown?desktop_exit=true", {}, false);
        window.dispatchEvent(new Event("shutdown"));
        end();
        document.body.textContent = "本地服务已关闭。双击「启动讨论室.cmd」可以重新打开。";
        return;
      case "usagePanel":
        return usagePanel(data(), request, open, name, Number(id) || 0);
      case "usage":
        return usage(name);
      case "checkChannels":
        return checkChannels();
      case "switchChannel":
        await post("/claude-channel", { channel: name });
        end();
        return toast("Claude 已切换到 " + (name === "cc" ? "Claude Code" : "Antigravity"));
      case "checkInfo":
        end();
        return post("/api/refresh");
      case "rename":
        open(
          "重命名讨论",
          `<input class="field" id="newTitle" maxlength="60" value="${esc(data().room.name)}">${footer("saveTitle", "保存")}`,
        );
        input("newTitle").select();
        return;
      case "saveTitle":
        await save({}, input("newTitle").value);
        return end();
      case "projects":
        origin = "projects";
        return showProjects();
      case "addProject":
        return addProject();
      case "browse": {
        picking = true;
        b.disabled = true;
        b.textContent = "选择中…";
        try {
          const r = await post("/api/browse", {}, false);
          if (r.path && input("path")) input("path").value = r.path;
        } finally {
          picking = false;
          b.disabled = false;
          b.textContent = "浏览…";
        }
        return;
      }
      case "saveProject": {
        if (picking) return;
        const p = await post("/api/projects", { name: input("pname").value, path: input("path").value });
        if (origin === "delivery") {
          return deliveries.added(p.id);
        }
        if (origin === "mode") {
          selected[selected.codex ? "agy" : "codex"] = p.id;
          return showMode();
        }
        return showProjects();
      }
      case "mode":
        origin = "mode";
        mode = cfg().mode;
        selected = { codex: cfg().codex_project, agy: cfg().agy_project };
        return showMode();
      case "independent":
      case "paired":
        mode = key;
        return showMode();
      case "saveMode":
        if (mode === "paired" && (!selected.codex || !selected.agy))
          throw new Error("请为两位成员选择项目");
        await save({ mode, codex_project: selected.codex, agy_project: selected.agy });
        return end();
      case "showAutomatic": {
        const run = data().automation;
        if (!run) return;
        const quota = quotaSummary(cfg().free_rules.quota_stops);
        return open(
          "全自动进度",
          `<p class="raw">${esc(run.goal)}</p>
          <div class="chunk"><b>${esc(run.destination)}</b>
          <p>已复核 ${run.reviews} 轮 · 已收到 ${run.cycles} 份回报</p>
          <p>${esc(run.reason || "持续运行中")}</p></div>
          <p>额度耗尽${quota ? "，或" + esc(quota) : ""}时停止。</p>
          <div class="actions">${btn("pauseAutomatic", "暂停全自动", "ghost")}${btn("stopAutomatic", "关闭全自动", "danger")}${btn("cancel", "返回", "primary")}</div>`,
        );
      }
      case "showGoal": {
        const goal = job()?.goal;
        if (!goal) return;
        const stops = quotaSummary(goal.quotaStops);
        return open(
          goal.automatic ? "全自动长期目标" : "本轮短期目标",
          `<p class="raw">${esc(goal.target)}</p>
        <p>${labels[goal.reviewer]} 负责目标复核 · 已连续 ${goal.stalls} 轮无进展</p>
        ${stops ? `<p>${esc(stops)} 时暂停</p>` : ""}
        <div class="actions">${btn("schedule", "调整发言安排", "ghost")}${btn("cancel", "关闭", "primary")}</div>`,
        );
      }
      case "schedule":
        editor = freeRuleEditor(data, showSchedule);
        order = [...cfg().order];
        orderModels = order.map((_, i) => cfg().order_models?.[i] || "");
        regularModels = { ...cfg().free_models };
        customFree = !!cfg().free_order?.length;
        regular = customFree ? [...cfg().free_order] : [...agents];
        limit = cfg().limit;
        route = cfg().rotation;
        showSchedule();
        if (route === "free" && name) editor.focusMember(name);
        return;
      case "freeMode":
        editor.changeMode(name);
        return showSchedule();
      case "addStep":
      case "stepUp":
      case "stepDown":
      case "deleteStep":
        return editor.editStep(key, Number(id));
      case "rotation":
        route = name;
        return showSchedule();
      case "resetOrder":
        if (route === "free") {
          regular = [...agents];
          regularModels = {};
          customFree = false;
        } else {
          order = [];
          orderModels = [];
        }
        return showSchedule();
      case "remove":
      case "up":
      case "down":
      case "append": {
        const sequence = route === "free" ? regular : order;
        const i = Number(id);
        if (route === "free" && !editor.rules.goal_reviewer) editor.rules.goal_model = "";
        if (key === "append") {
          if (sequence.length >= 12) throw new Error("每轮最多安排 12 次发言");
          sequence.push(name);
          if (route === "ordered") orderModels.push("");
        } else if (key === "remove") {
          if (route === "ordered") orderModels.splice(i, 1);
          else delete regularModels[sequence[i]];
          sequence.splice(i, 1);
        } else {
          const j = i + (key === "up" ? -1 : 1);
          [sequence[i], sequence[j]] = [sequence[j], sequence[i]];
          if (route === "ordered") [orderModels[i], orderModels[j]] = [orderModels[j], orderModels[i]];
        }
        if (route === "free") customFree = true;
        return showSchedule();
      }
      case "saveSchedule":
        if (route === "free") {
          editor.validate();
          if (!editor.rules.until_goal && (!Number.isSafeInteger(limit) || limit < 1)) {
            input("limit").focus();
            throw new Error("每轮常规发言上限请填写正整数");
          }
        }
        if (!Number.isSafeInteger(limit) || limit < 1) limit = cfg().limit;
        if (
          (route === "ordered" && !order.length) ||
          (route === "free" && !editor.assigned() && !regular.length)
        )
          throw new Error("至少安排一次发言，或改用手动点名");
        for (const [i, s] of editor.rules.steps.entries()) {
          if (!s.title.trim()) {
            route = "free";
            editor.changeMode("custom");
            showSchedule();
            input("title-" + i).focus();
            throw new Error(`请填写第 ${i + 1} 步的角色名称`);
          }
        }
        await save({
          rotation: route,
          order: order.length ? order : cfg().order,
          order_models: order.length ? orderModels : cfg().order_models,
          free_models: regularModels,
          free_order: customFree && regular.length ? regular : [],
          free_rules: route === "free" ? editor.rules : cfg().free_rules,
          limit,
        });
        return end();
      case "brief":
        return brief();
      case "reviseDoc":
      case "versions":
      case "viewRevision":
      case "saveRevision":
      case "restoreRevision":
      case "confirmRestore":
      case "downloadRevision":
        return versions(b);
      case "documentList":
        return papers.show();
      case "saveDocumentList":
        return papers.commit();
      case "newDiscussionDoc":
        return archiveEditor(null);
      case "archiveMessage":
        return archiveEditor(data().messages.find((m) => m.id === Number(id)));
      case "organizeDoc":
        return organizeDoc();
      case "requestArchive":
        if (!select("organizer").value) throw new Error("请先开启一位可用成员");
        await post("/organize", {
          member: select("organizer").value,
          model: select("organizerModel").value,
          instruction: area("organizeRequest").value,
          propose: input("archiveRules").checked,
          discuss: input("discussArchive").checked,
        });
        return end();
      case "saveArchive":
      case "archivePropose": {
        const existing = key === "archivePropose";
        const result = await post(
          "/archive",
          existing
            ? { source: doc.id, propose: true }
            : {
                source: Number(id) || null,
                title: input("archiveTitle").value,
                body:
                  id && area("archiveBody").value === area("archiveBody").defaultValue
                    ? ""
                    : area("archiveBody").value,
                propose: input("archiveRules").checked,
              },
        );
        if (
          !data().messages.some((m) => m.id === result.id) ||
          (result.proposal && !data().roomCharter.versions.some((v) => v.id === result.proposal))
        )
          await load();
        doc = data().messages.find((m) => m.id === result.id);
        if (result.proposal) return panel.showProposal(result.proposal);
        return showDoc();
      }
      case "discussionToBrief":
        doc = { title: doc.title + " · 开工草稿", body: doc.body };
        return editDoc();
      case "importDoc":
        return importDoc(b);
      case "generate":
        await post("/summarize/" + name, { model: select("brief-model-" + name).value });
        return end();
      case "write":
        doc = undefined;
        return editDoc();
      case "editDoc":
        return editDoc();
      case "saveDoc": {
        const r = await post("/documents", {
          title: input("dtitle").value,
          body: area("body").value,
          related: doc?.id || null,
        });
        if (!data().messages.find((m) => m.id === r.id)) await load();
        doc = data().messages.find((m) => m.id === r.id);
        return showDoc();
      }
      case "discussReport":
        return open(
          "点名讨论工作回报 #" + id,
          `<div id="reportMembers" class="share-memory" data-id="${Number(id)}">
            ${agents
              .map((member) => {
                const blocked =
                  reason(member) || (member === "claude" && !cfg().claude.model ? "暂无可用模型" : "");
                return `<div class="actor-choice"><label><input type="checkbox" value="${member}" ${blocked ? "disabled" : ""}>${labels[member]}${blocked ? " · " + esc(blocked) : ""}</label>${modelPicker(data(), member, "report-model-" + member)}</div>`;
              })
              .join("")}
          </div>${footer("startReportDiscussion", "开始讨论")}`,
        );
      case "document":
        doc = data().messages.find((m) => m.id === Number(id));
        return showDoc();
      case "extractBrief": {
        const result = await post("/messages/" + id + "/brief");
        if (!data().messages.some((m) => m.id === result.id)) await load();
        doc = data().messages.find((m) => m.id === result.id);
        return showDoc();
      }
      case "quickScope":
      case "quickDeliver":
        return deliveries.quick(
          data().messages.find((m) => m.id === Number(id)),
          Number(b.dataset.previous),
        );
      case "startBrief":
        if (data().work?.[data().room.id]) throw new Error("本群有任务在执行，结束后可再交付");
        doc = data().messages.find((m) => m.id === Number(id) && m.kind === "brief");
        if (!doc) throw new Error("请重新打开本群开工文档");
        origin = "delivery";
        return deliveries.open(doc);
      case "docDownload":
        return download(
          doc.title,
          doc.kind === "discussion" || doc.body.startsWith("# " + doc.title + "\n")
            ? doc.body
            : "# " + doc.title + "\n\n" + doc.body + "\n",
        );
      case "retryWriter": {
        const task = data().messages.find((m) => m.id === Number(id));
        if (task?.state !== "failed" || !task.delivery?.retry_session)
          throw new Error("无法核对这次交付，请重新选择文档和任务");
        doc = data().messages.find((m) => m.id === task.related);
        if (!doc) throw new Error("原开工文档已不可用");
        origin = "delivery";
        return deliveries.open(doc, task);
      }
      case "deliver":
        origin = "delivery";
        return deliveries.open(doc);
      case "executor":
      case "taskMode":
      case "lastDelivery":
      case "pickSession":
      case "reloadSessions":
      case "reloadTargets":
      case "backDelivery":
      case "confirmQuick":
      case "confirm":
      case "executeWithOwner":
      case "startAutomatic":
      case "execute":
        return deliveries.handle(b);
      default:
        return panel.handle(b);
    }
  }
}
