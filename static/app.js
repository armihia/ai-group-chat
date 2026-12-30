import { retryActions, retryFeedback } from "./reexplain.js";
import {
  $,
  input,
  select,
  area,
  button,
  dialog,
  esc,
  icon,
  avatar,
  agents,
  labels,
  roster,
  reason,
  reportActions,
  updateQuotaTimes,
  time,
} from "./ui.js";
import { dialogs } from "./dialogs.js";
import { bindReferences } from "./references.js";
import { keepDraft, discardDraft, savedDraft } from "./drafts.js";
import { showIndex } from "./context.js";
import { bindCitations, renderKnowledge } from "./knowledge.js";
import { renderMemory, receiptButton, memoryNotice } from "./memory.js";
import { memberStatus } from "./members.js";
import {
  canExplainMessage,
  explainMessage,
  explanationText,
  messageActions,
  setupMessageMenu,
} from "./message-actions.js";
import { mentions } from "./mentions.js";
import { modelStamp, modelMap, modelPicker } from "./model-picker.js";
import { rich, preparePictures, streamMessage } from "./rich.js";
import { transcript } from "./transcript.js";
import { renderDocuments } from "./document-list.js";
import { workPanel } from "./work.js";
import { countFiles } from "./output-files.js";
import { libraryPanel } from "./library.js";
import { summaryLabel } from "./summary.js";
import { automaticBar } from "./automatic.js";
import { openIssues, updateProgressLink } from "./overview.js";
import { revisionCard } from "./revisions.js";
import { decisionCard, decisions, rulingPopup } from "./decisions.js";
import { currentRoom, setupDesktop } from "./notifications.js";
import { webSession, leaveWeb, webLocked } from "./web-access.js";
import { sourceStatus } from "./source-status.js";
import { showRooms, switchArchive } from "./room-list.js";
import { updateInbox, visitInboxItem } from "./inbox.js";

const states = {
  next: "下次发言可见",
  reask: "已请 Antigravity 重答",
  reask_claude: "已请 Claude 重答",
  reask_codex: "已引导 Codex 重新回答",
  steered: "已送到当前 Codex",
  queued: "已排队，当前步骤后补充",
  sent: "已发送给执行者",
  unsent: "未送达执行者",
  running: "执行中",
  returned: "已回报",
  failed: "执行失败",
  interrupted: "已中断",
};
const rotations = { free: "自由讨论", ordered: "按序发言", manual: "手动点名" };
const docTypes = { brief: "开工文档", report: "工作回报", discussion: "讨论文档" };
let data,
  roomId = localStorage.getItem("lastRoom") || "",
  requestedRoom = roomId,
  target = "",
  quote = null,
  replying = null,
  serial = 0,
  sending = false;
let online = true,
  lastControls = "",
  toastTimer,
  revision = -1;
const webSettingsLink = location.protocol === "http:" && location.hash === "#web-access";
const job = () => data?.jobs[roomId];
let unread = new Set();
const roomPath = () => "/api/rooms/" + roomId;
const settings = () => data.room.settings;
const showSource = sourceStatus(() => data, request);
const project = (id) => data.projects.find((p) => p.id === id);
const mention = mentions(() => data);
const closeMessageMenu = setupMessageMenu();
preparePictures(roomPath, toast);
const targetButtons = $("layout").querySelectorAll(".toolbar [data-do=target]");
function showPanel(show, remember = false) {
  $("layout").classList.toggle("info-closed", !show);
  const toggle = button("toggleInfo");
  toggle.setAttribute("aria-expanded", String(show));
  toggle.setAttribute("aria-label", show ? "收起群资料" : "打开群资料");
  toggle.title = show ? "收起群资料" : "成员、额度、记忆、文档和开工";
  if (remember) localStorage.setItem("roomPanel", show ? "open" : "closed");
}
showPanel(localStorage.getItem("roomPanel") === "open");
$("layout").classList.toggle("list-closed", localStorage.getItem("roomList") === "closed");
// 原生弹出层自动处理点击外部和 Esc。按触发按钮定位，避免被工具栏和滚动区裁切。
document.addEventListener(
  "beforetoggle",
  (event) => {
    const menu = event.target;
    if (
      !(menu instanceof HTMLElement) ||
      !menu.classList.contains("action-menu") ||
      menu.matches(":popover-open")
    )
      return;
    const trigger = document.querySelector(`[popovertarget="${menu.id}"]`);
    if (!trigger) return;
    const rect = trigger.getBoundingClientRect();
    menu.style.left =
      Math.max(10, Math.min(rect.left, innerWidth - Number(menu.dataset.width || 214) - 10)) + "px";
    if (menu.hasAttribute("data-above")) {
      menu.style.bottom = innerHeight - rect.top + 8 + "px";
      menu.style.maxHeight = Math.max(100, rect.top - 18) + "px";
    } else {
      menu.style.top = rect.bottom + 8 + "px";
      menu.style.maxHeight = innerHeight - rect.bottom - 18 + "px";
    }
  },
  true,
);
window.addEventListener("resize", () => {
  for (const menu of document.querySelectorAll(".action-menu:popover-open")) {
    if (menu instanceof HTMLElement) menu.hidePopover();
  }
});
function followLatest(force = false) {
  if (!$("bubbleMenu").hidden) return false;
  const selection = window.getSelection();
  if (selection && !selection.isCollapsed && $("log").contains(selection.anchorNode)) return false;
  return force || historyView.atEnd();
}
const jump = () => historyView.bottom();

function toast(text) {
  if (webLocked()) return;
  const node = $("toast");
  (dialog().open ? dialog() : document.body).append(node);
  node.hidden = false;
  node.textContent = text;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    node.hidden = true;
  }, 3800);
}

function responseValue(status, result) {
  if (status === 401 && location.protocol === "https:") {
    leaveWeb();
    throw new Error("设备已退出");
  }
  if (status === 413 && !result?.detail)
    throw new Error("网页入口拒绝了这份大文件，请检查代理的上传限制，或从本机添加。");
  if (!result) throw new Error("没有收到有效响应，请检查连接后再试");
  if (status < 200 || status >= 300)
    throw new Error(Array.isArray(result.detail) ? "请检查输入内容或长度" : result.detail || "操作失败");
  return result;
}

async function request(url, body, headers = {}, progress = (_percent) => {}) {
  if (body instanceof File) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", url);
      xhr.setRequestHeader("X-Heyi", "local");
      xhr.responseType = "json";
      xhr.upload.onprogress = (e) => {
        if (e.lengthComputable && e.total) progress(Math.floor((e.loaded * 100) / e.total));
      };
      xhr.upload.onload = () => progress(100);
      xhr.onerror = xhr.onabort = () => reject(new Error("上传中断，请重新添加文件"));
      xhr.onload = () => {
        try {
          resolve(responseValue(xhr.status, xhr.response));
        } catch (error) {
          reject(error);
        }
      };
      xhr.send(body);
    });
  }
  const resp = await fetch(
    url,
    body === undefined
      ? { headers }
      : {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-Heyi": "local" },
          body: JSON.stringify(body),
        },
  );
  return responseValue(resp.status, await resp.json().catch(() => null));
}

// 来回切换时复用上一个讨论室的不可变文本，审批和文档状态仍由服务器实时返回。
let previousTimeline;
let reading = 0,
  writing = 0,
  nextRevision = -1;
function refreshAfterEvents() {
  if (writing || (reading && requestedRoom === roomId)) return;
  const wanted = nextRevision;
  nextRevision = -1;
  if (wanted > revision) load().catch((error) => toast(error.message));
}

async function load(id = requestedRoom, force = false, retry = null) {
  // 切换尚未完成时，额度和发言刷新也应读取新选中的讨论室。
  requestedRoom = id;
  const requestId = ++serial;
  if (data && requestedRoom !== roomId) {
    $("layout").classList.add("switching-room");
    button("settingsButton").disabled = true;
    button("roomProgress").disabled = button("roomFind").disabled = true;
    area("draft").readOnly = true;
    button("send").disabled = true;
    button("contextPreview").disabled = true;
  }
  reading = requestId;
  try {
    const url =
      "/api/state?room=" + encodeURIComponent(id) + (!data && !incomingLink() ? "&startup=true" : "");
    const prior =
      id === roomId
        ? data?.messages
        : previousTimeline?.room === id
          ? previousTimeline.messages
          : undefined;
    const through = prior?.at(-1)?.id || 0;
    const readState = () =>
      request(url, undefined, {
        "X-Heyi-Through": String(through),
        "X-Heyi-Documents": "on-open",
      });
    let snapshot = await (retry ? retry("讨论列表", readState) : readState());
    if (requestId !== serial) return;
    if (through && snapshot.room.id === id) {
      const known = new Map(prior.map((m) => [m.id, m]));
      for (const m of snapshot.messages) {
        if (!m.reuseText && !m.reuseContext) continue;
        const previous = known.get(m.id);
        if (
          !previous ||
          previous.kind !== m.kind ||
          previous.created !== m.created ||
          (m.reuseContext && !previous.contextInfo) ||
          (m.reuseText && previous.fallbackHtml)
        ) {
          snapshot = await request(url);
          break;
        }
        if (m.reuseText) {
          m.body = previous.body;
          m.html = previous.html;
          m.deferredHtml = previous.deferredHtml;
        }
        if (m.reuseContext) m.contextInfo = previous.contextInfo;
      }
    }
    if (requestId === serial) {
      if (!data) {
        $("startup").hidden = true;
        $("layout").hidden = false;
      }
      applyState(snapshot, force);
    }
  } catch (error) {
    if (requestId === serial) requestedRoom = roomId;
    throw error;
  } finally {
    if (reading === requestId) {
      reading = 0;
      if ($("layout").classList.contains("switching-room")) {
        $("layout").classList.remove("switching-room");
        button("settingsButton").disabled = false;
        button("roomProgress").disabled = button("roomFind").disabled = false;
        area("draft").readOnly = false;
        updateInput();
      }
      refreshAfterEvents();
    }
  }
}
function applyState(snapshot, force, preferencesOnly = false) {
  const previous = data;
  const change = !data || roomId !== snapshot.room.id;
  requestedRoom = snapshot.room.id;
  if (!change && !preferencesOnly) {
    const latest = snapshot.memory?.find(
      (e) =>
        e.status === "active" &&
        e.author !== "user" &&
        e.author !== "history" &&
        !data.memory?.some((old) => old.id === e.id),
    );
    if (latest) toast("已记住 · " + latest.title);
  }
  const stick = change || (!preferencesOnly && followLatest(force));
  if (change && previous) {
    historyView.save();
    flushDraft();
    previousTimeline = {
      room: roomId,
      messages: previous.messages.map(
        ({ id, kind, body, html, deferredHtml, created, contextInfo, fallbackHtml }) => ({
          id,
          kind,
          body,
          html,
          deferredHtml,
          created,
          contextInfo,
          fallbackHtml,
        }),
      ),
    };
  }
  data = snapshot;
  if (previous?.room.settings.archived && !data.room.settings.archived) switchArchive(false);
  webSession(data.webDevice);
  roster(data.members || Object.keys(data.providers).map((id) => ({ id, label: id })));
  const pending = [data.charter, data.roomCharter]
    .flatMap((c) => c?.versions || [])
    .filter((v) => v.status === "pending").length;
  button("settingsButton").disabled = false;
  button("roomProgress").disabled = button("roomFind").disabled = false;
  area("draft").readOnly = false;
  $("policyCount").hidden = !pending;
  $("policyCount").textContent = String(pending);
  $("settingsButton").title = pending ? `设置 · ${pending} 项约定待处理` : "设置";
  window.dispatchEvent(new Event("rules-refresh"));
  revision = data.revision;
  if (change) {
    if (previous && !data.room.settings.archived) switchArchive(false);
    requestedRoom = roomId = data.room.id;
    currentRoom(roomId);
    localStorage.setItem("lastRoom", roomId);
    closeMessageMenu();
    mention.hide();
    const draft = savedDraft(data);
    target = draft.target;
    replying = draft.reply;
    quote = draft.quote;
    area("draft").value = draft.text;
    mention.updateModels(replying);
    for (const member of agents) {
      const picker = select("mention-model-" + member);
      const model = draft.models[member];
      if (picker && model && [...picker.options].some((o) => o.value === model)) picker.value = model;
    }
    if (draft.missing) toast("原消息已不可用，草稿保留为只记录。");
  }
  $("roomName").textContent = data.room.name;
  const paired = settings().mode === "paired";
  $("mode").textContent = paired ? (settings().native?.codex ? "已关联项目" : "双项目同步") : "独立讨论";
  $("welcome").textContent =
    settings().rotation === "manual" ? "用 @ 指定回答的成员" : paired ? "讨论记录会同步到关联项目" : "";
  document.title = data.room.name + " · AI群";
  showSource(false, change && !!settings().reference?.task && !!data.messages.length);
  if (settings().temporary) $("mode").textContent = "临时讨论";
  updateProgressLink(data);
  const cfg = settings();
  $("schedule").textContent =
    cfg.rotation !== "free"
      ? rotations[cfg.rotation]
      : cfg.free_rules?.until_goal
        ? "按目标讨论"
        : cfg.free_rules?.mode === "review"
          ? "讨论与复核"
          : cfg.free_rules?.mode === "custom"
            ? "自定义分工"
            : "自由讨论";
  $("depthStatus").textContent = cfg.style === "short" ? "短聊" : "深入";
  const recent = data.messages.findLast(canExplainMessage);
  const explainRecent = button("explainRecent");
  explainRecent.hidden = !recent;
  if (recent) {
    explainRecent.dataset.id = String(recent.id);
    explainRecent.title = `请 ${labels[recent.author]} 解释最近一条已完成的发言 #${recent.id}。右键编辑解释提示词`;
  }
  renderRooms();
  updateInbox(data);
  renderMembers();
  if (change) input("memoryFilter").value = "";
  if (!preferencesOnly) renderMemory(data);
  showIndex(data.semantic);
  refreshIndex(roomId, data.semantic);
  renderKnowledge(data);
  if (!preferencesOnly) {
    library.sync();
    renderChat();
    if (!webSettingsLink || location.hash !== "#web-access") rulings.sync(true);
    desk.sync();
  } else if (previous.continueFrom !== data.continueFrom) renderChat();
  else if (previous.room.settings.document_list !== data.room.settings.document_list)
    renderDocuments(data, docButton);
  renderLive();
  warning();
  if (change && !force) historyView.restore();
  else if (stick) jump();
  else historyView.update();
}

let indexTimer;
function refreshIndex(id, state) {
  clearTimeout(indexTimer);
  if (!["loading", "building"].includes(state?.status)) return;
  indexTimer = setTimeout(async () => {
    if (roomId !== id) return;
    try {
      const current = await request("/api/rooms/" + encodeURIComponent(id) + "/semantic");
      if (roomId !== id) return;
      showIndex(current);
      refreshIndex(id, current);
    } catch {
      /* 连接恢复后，下一次加载会更新状态。 */
    }
  }, 3000);
}
async function post(path, body = {}, refresh = true) {
  const id = roomId;
  if (refresh) writing++;
  try {
    const result = await request(path.startsWith("/api/") ? path : roomPath() + path, body);
    if (refresh && id === roomId) {
      const changes = result.changes;
      if (
        !reading &&
        changes?.room?.id === id &&
        result.previousRevision === revision &&
        changes.revision <= revision + 1
      ) {
        applyState({ ...data, ...changes }, false, true);
      } else await load();
    }
    return result;
  } finally {
    if (refresh) {
      writing--;
      refreshAfterEvents();
    }
  }
}
let saved = Promise.resolve();
function save(patch = {}, name = undefined) {
  // 同一端串行提交，跨端只合并本次编辑的选项。
  const id = roomId;
  const task = saved.then(async () => {
    if (roomId !== id) throw new Error("已切换讨论，本次修改未保存");
    await post("/settings", { name, changed: Object.keys(patch), settings: { ...settings(), ...patch } });
  });
  saved = task.catch(() => {});
  return task;
}

function renderRooms() {
  if (data) showRooms(data, unread);
}

function renderMembers() {
  $("members").innerHTML = agents.map((name) => memberStatus(data, name)).join("");
  $("right")
    .querySelector('button[data-do="refresh"]')
    .toggleAttribute(
      "disabled",
      agents.some((a) => data.providers[a]?.loading),
    );
}

function docButton(m) {
  const review = {
    revise: "待修订",
    review: "待复核",
    superseded: "已有更新",
    ready: m.briefVerdict ? "复核通过" : "",
  }[m.briefStatus];
  const status = m.kind === "task" ? states[m.state] : docTypes[m.kind] + (review ? " · " + review : "");
  return `<button class="doc" data-do="${m.kind === "task" ? "task" : "document"}" data-id="${m.id}">
    <span class="docIcon ${m.kind}">${icon(m.kind === "task" ? "folder" : "file")}</span>
    <span class="ell"><b class="ell">${esc(m.title)}</b><small>${status}${m.revision ? " · 第 " + m.revision + " 版" : ""}${m.files?.length ? " · " + countFiles(m.files) + " 个附件" : ""} · ${time(m.updated || m.created, true)}</small></span>
    <span class="toRight">${icon("right")}</span></button>`;
}
function summary(text, open = false) {
  return text
    ? `<details ${open ? "open" : ""}><summary>公开摘要</summary><p>${esc(text)}</p></details>`
    : "";
}
function quickDelivery(m) {
  if (!m.pendingBrief) return "";
  const t = data.quickTarget;
  const id = m.pendingBrief;
  if (!t)
    return m.kind === "brief"
      ? ""
      : `<button class="ghost" data-do="startBrief" data-id="${id}">选择项目发放 #${id}</button>`;
  const queue = t.member === "codex" && t.resumed;
  const needsScope = t.member === "codex" && data.messages.find((doc) => doc.id === id)?.scopeDraft;
  const route = [
    labels[t.member],
    t.model,
    t.project_name,
    needsScope ? "上次开工 #" + t.id : t.resumed ? "接续 #" + t.id : "新建任务",
  ]
    .filter(Boolean)
    .join(" · ");
  return `<div class="quick-delivery">
    <button class="primary" data-do="quickDeliver" data-id="${id}" data-previous="${t.id}" data-queue="${queue ? "yes" : "no"}"
      title="${esc(t.path)}${t.resumed ? " · " + esc(t.title) + " · " + esc(t.session_id) : ""}">${icon("arrow")}${needsScope ? "核对授权并发放" : "一键发放"} #${id}</button>
    ${t.member === "codex" && !needsScope ? `<button class="ghost" data-do="quickScope" data-id="${id}" data-previous="${t.id}">发放权限</button>` : ""}
    <small>${esc(route)}${needsScope ? "<br>涉及付费，确认预算后发放" : queue ? "<br>占用时允许按原客户端设置排队" : ""}</small>
  </div>`;
}
function message(m, notices) {
  if (m.kind === "revision") return revisionCard(m);
  if (m.kind === "proposal")
    return `<div class="notice"><button data-do="proposal" data-id="${m.related}">${esc(m.body)} ${icon("right")}</button></div>`;
  if (m.author === "system" && !m.decision) {
    if (m.codexReturn) {
      const action = m.replyMessage
        ? `<button class="ghost" data-do="locate" data-id="${m.replyMessage}">查看群内答复</button>`
        : data.webDevice?.permission === "view"
          ? ""
          : `<button class="ghost" data-do="returnReply" data-id="${m.id}">${icon("resume")}查看回复并讨论</button>`;
      const title = m.state === "submitted" ? m.body.replace("，处理进度请在原任务查看", "") : m.body;
      return `<div class="notice return-receipt"><span>${esc(title)}</span>${action}</div>`;
    }
    if (m.retryDelivery)
      return `<div class="notice">${esc(m.body)}<button data-do="retryWriter" data-id="${m.related}">${icon("resume")}重新核对交付 #${m.related}</button></div>`;
    const retry =
      data.continueFrom === m.id
        ? `<button data-do="continueChat" data-id="${m.id}">${icon("resume")}${m.step?.retryMember ? "重试 " + esc(labels[m.step.retryMember]) : "继续讨论"}</button>`
        : "";
    const earlier = m.earlierAttempts;
    const attempts = earlier?.length
      ? `<details class="retry-times"><summary>连续 ${earlier.length + 1} 次未完成</summary><small>${[...earlier, m].map((a) => "#" + a.id + " · " + time(a.created)).join("　")}</small></details>`
      : "";
    const body =
      m.step?.retryMember && m.body.endsWith("。Antigravity 没有返回最终答复")
        ? labels[m.step.retryMember] + " 没有返回完整答复。"
        : m.body;
    return `<div class="notice ${m.kind}">${esc(body)}${retry}${attempts}</div>`;
  }
  const isDoc = docTypes[m.kind] || m.kind === "task";
  const bottom =
    m.author === "system" ? "" : messageActions(m.id, "bubble-actions", data.continueFrom === m.id);
  const discuss =
    m.kind === "discussion"
      ? `<button class="discuss-doc" data-do="discussDoc" data-id="${m.id}">${icon("chat")}围绕文档讨论</button>`
      : m.kind === "report"
        ? reportActions(m.id)
        : m.kind === "brief"
          ? m.briefStatus === "revise"
            ? `<button class="discuss-doc" data-do="locate" data-id="${m.briefVerdict}">查看退修意见 #${m.briefVerdict}</button>`
            : m.briefStatus === "review"
              ? `<button class="discuss-doc" data-do="reviewBrief" data-id="${m.id}">请复核人检查</button>`
              : m.briefStatus === "superseded"
                ? ""
                : `<button class="discuss-doc" data-do="startBrief" data-id="${m.id}">${icon("arrow")}交付执行</button>`
          : "";
  const extract = m.canExtractBrief
    ? `<button class="discuss-doc" data-do="extractBrief" data-id="${m.id}">${icon("file")}提取开工文档</button>`
    : "";
  const offer =
    !m.choicePreview &&
    agents.includes(m.author) &&
    (m.kind === "explanation" ||
      m.state === "ask" ||
      (m.kind === "text" &&
        /用户待拍板|留待用户拍板|需要你决定|需要你拍板|需用户裁定|各执一词|僵持不下/.test(m.body))) &&
    !m.choiceId
      ? `<button class="offer-options" data-do="offerOptions" data-id="${m.id}" title="请总结模型把这条发言整理成选项">${icon("compare")}整理成选项</button>`
      : "";
  const bubble =
    m.kind === "feedback"
      ? `<div class="message from-original"><details ${m.body.length <= 900 ? "open" : ""}><summary><span class="feedback-short">${esc(m.body.replace(/[#*_\x60]/g, "").slice(0, 90))}${m.body.length > 90 ? "…" : ""}</span><span class="feedback-close">折叠原任务答复</span></summary><div class="markdown">${m.html}</div></details>${bottom}</div>`
      : isDoc
        ? docButton(m) + (discuss ? `<div class="doc-followup">${discuss}${bottom}</div>` : bottom)
        : m.decision
          ? (m.html ? `<div class="message">${m.html}</div>` : "") + decisionCard(m) + bottom
          : `<div class="message" tabindex="0" aria-haspopup="menu">${m.html}${library.message(m.library)}${extract}${offer}${bottom}</div>`;
  const source = m.state === "reply" && data.messages.find((other) => other.id === m.related);
  return `${avatar(m.author)}
    <div class="content">
      <div class="line"><strong>${labels[m.author]}${m.kind === "review" ? " · 旁听" : m.kind === "explanation" ? (m.title === "阶段总结" ? " · 阶段总结" : m.title === "发言解释" ? " · 发言解释" : m.replyTo?.selected ? " · 选句解释" : m.replyTo ? " · 回报解读" : " · 通俗总结") : ""}</strong>
      <time>${time(m.created)}</time>${explainMessage(m)}
      ${m.delivery?.relay ? "" : modelStamp(m.contextInfo?.model)}
      ${m.step?.document ? `<button class="phase-label" data-do="document" data-id="${m.step.document}" title="查看讨论对象">${esc(m.step.label)}</button>` : m.step ? `<span class="phase-label">${esc(m.step.label)}</span>` : ""}
      ${receiptButton(m)}
      ${source ? `<button data-do="locate" class="question-tag" data-id="${source.id}">回应 ${labels[source.author]} 的质询</button>` : ""}
      ${states[m.state] && m.kind !== "task" ? `<span class="muted">${states[m.state]}</span>` : ""}
      ${m.state === "ask" ? '<span class="question-tag">请你回应</span>' : ""}
      ${m.author === "system" ? "" : messageActions(m.id, "header-actions")}</div>
      ${summary(m.summary)}
      ${m.replyTo ? `<button class="reply-link" data-do="locate" data-id="${m.replyTo.id}" title="${m.replyTo.selected ? esc(m.replyTo.excerpt) : "查看原消息"}">${icon("quote")}<b>${esc(labels[m.replyTo.author])}${m.kind === "explanation" && !m.replyTo.selected ? " #" + m.replyTo.id : ""}</b><span class="ell">${esc(m.replyTo.excerpt)}</span></button>` : ""}
      ${bubble}
      ${m.kind === "explanation" ? retryActions(m.id, m.contextInfo?.reexplains) : ""}
      ${m.choicePreview ? decisionCard({ id: m.id, state: "pending", decision: m.choicePreview }) : ""}
      ${m.kind === "explanation" && m.choiceId ? `<button class="reply-link" data-do="locate" data-id="${m.choiceId}">${icon("compare")}查看选项</button>` : ""}
      ${quickDelivery(m)}
      ${memoryNotice(notices)}
      ${(m.shared || []).map((f) => `<button class="shared-link" data-do="sharedFile" data-id="${f.id}">${icon("file")}${esc(f.name)} · #${f.id}</button>`).join("")}
    </div>`;
}
const historyView = transcript(
  $("log"),
  $("flow"),
  (node, m, notices) => {
    node.innerHTML = message(m, notices);
    bindCitations(node, m);
    rich(node);
    bindReferences(node, m, data);
  },
  (rid, ids) => request(`/api/rooms/${rid}/timeline-html?ids=${ids.join(",")}`),
);
function renderChat() {
  const pending = openIssues(data);
  $("pending").hidden = !pending.length;
  if (pending.length) {
    const last = pending[0];
    const title = last.decision.questions?.[0]?.question || last.title || last.decision.question;
    $("pending").dataset.id = last.id;
    $("pending").innerHTML =
      icon("compare") +
      `<b>${last.decision?.approval ? "权限审批" : last.decision?.workTask ? "开工提问" : last.decision.dispute ? "请你裁定" : "待你决定"}${last.decision.questions?.length > 1 ? " · " + last.decision.questions.length + " 项" : ""}</b><span class="ell">${esc(title)}</span>${pending.length > 1 ? `<small>另有 ${pending.length - 1} 张</small>` : ""}` +
      icon("down");
  }
  renderDocuments(data, docButton);
  const notifications = new Map();
  for (const e of data.memory || []) {
    if (e.author === "history" || e.author === "user" || e.status === "archived") continue;
    const mid = e.sources.at(-1);
    notifications.set(mid, [...(notifications.get(mid) || []), e]);
  }
  historyView.render(roomId, data.messages, notifications, data.continueFrom);
}
let lastLive = "";
function renderLive() {
  desk.updateLive();
  const stick = followLatest(),
    active = job(),
    main = active?.main || {};
  $("empty").hidden = !!data.messages.length || !!active;
  const digest = active?.liveSummary;
  const speakers = [main, active?.peer, digest];
  const liveContent = speakers
    .map((v, i) =>
      !v?.name
        ? ""
        : `
    <article class="${v.name}${digest && i < 2 ? " paused" : ""}">${avatar(v.name)}
      <div class="content">
        <div class="line"><strong>${labels[v.name]}${i === 2 ? " · 阶段总结" : i === 1 ? " · 旁听" : ""}</strong>
        ${v.skills?.length ? `<span class="phase-label">技能 · ${esc(v.skills.map((s) => s.name).join("、"))}</span>` : ""}
        ${!i && active.question ? `<span class="question-tag">回应 ${labels[active.question.from]} 的质询</span>` : ""}
        ${v.temporary ? '<span class="temp-session" title="项目正在执行任务，暂用本群记录。项目空闲后自动切回。">临时会话</span>' : ""}
        <span class="muted"><i class="dots"></i>${digest && i < 2 ? "已暂停" : esc(v.step)}</span>${modelStamp(v.model)}</div>
        ${summary(v.summary, true)}
        ${v.text ? `<div class="message" data-stream="${i}"></div>` : ""}
      </div>
    </article>`,
    )
    .join("");
  if (liveContent !== lastLive) {
    lastLive = liveContent;
    $("live").innerHTML = liveContent;
  }
  for (const node of $("live").querySelectorAll("[data-stream]")) {
    const speaker = speakers[Number(node.getAttribute("data-stream"))];
    streamMessage(node, speaker.html || esc(speaker.text));
  }
  const chat = active?.action === "chat" && !active.arbitrating;
  const watching = chat && !active.solo && settings().watch?.members.length;
  const watchingInfo = active?.watch;
  const reviewers = agents.filter(
    (name) => !reason(name) && name !== main.name && (name !== "claude" || settings().claude?.model),
  );
  const status =
    (active?.waiting && esc(active.waiting)) ||
    (chat
      ? `${active.phase ? esc(active.phase) + " · " : ""}第 ${active.count || 1} 次发言${active.halt ? " · 说完即停" : ""}`
      : active?.action === "explain"
        ? active.topic?.kind === "report"
          ? "正在通俗解释工作回报"
          : active.explainingSelection
            ? "正在解释原话"
            : "正在用白话总结"
        : active?.action === "vote"
          ? "正在表决讨论约定"
          : active?.action === "draft"
            ? "正在拟定讨论约定"
            : active?.action === "archive"
              ? active.revisionSection
                ? "正在修订原稿"
                : "正在整理讨论文档"
              : "正在整理开工文档");
  const listen =
    chat && !active.solo && !active.reviewed && main.name && reviewers.length
      ? `<button class="listen" popovertarget="listenMenu" aria-label="选择旁听成员和模型">${icon("ear")}旁听</button>
       <div id="listenMenu" class="action-menu" popover="auto" data-above data-width="344" aria-label="旁听">
       <small>选择模型，再请一位成员旁听本次发言。会额外调用一次模型。</small>
       ${reviewers.map((name) => `<div class="review-model">${modelPicker(data, name, "review-model-" + name, "", labels[name] + " 本次旁听模型")}<button data-do="review" data-name="${name}">请 ${labels[name]} 旁听</button></div>`).join("")}</div>`
      : "";
  const controls =
    automaticBar(data?.automation) +
    (digest
      ? `<div class="controls live-controls summarizing"><span class="ell" role="status">${digest.cancelling ? "正在恢复讨论…" : "讨论已暂停，" + esc(labels[digest.name]) + " 总结后继续"}</span>
         <button class="danger" data-do="stop">停止讨论</button></div>`
      : active
        ? `<div class="controls live-controls"><span class="ell" title="${status}">${status}</span>
    ${active.goal ? `<button class="goal-progress" data-do="showGoal" title="${labels[active.goal.reviewer]} 复核 · ${active.goal.automatic ? "不限轮次" : "最多 " + active.goal.max + " 轮"} · 查看目标"><span>${labels[active.goal.reviewer]} 复核 · </span>第 ${active.goal.round} 轮</button>` : ""}
    ${active.topic ? `<button class="ell topic-doc" data-do="document" data-id="${active.topic.id}">${icon("file")}${active.topic.kind === "report" ? "#" + active.topic.id + " " : ""}${esc(active.topic.title)}</button>` : ""}
    ${active.pendingExplanation ? `<button data-do="cancelExplanation" title="取消排队的解释">等待 ${esc(labels[active.pendingExplanation])} 解释 ${icon("x")}</button>` : ""}
    ${watching ? `<span class="muted">${watchingInfo?.error ? "旁听已暂停" : watchingInfo?.busy ? labels[watchingInfo.busy] + " 正在旁听" : "自动旁听"} · ${watchingInfo?.checks || 0}/${settings().watch.limit}</span>` : active.requested ? `<span class="muted">${labels[active.reviewer]} 等待公开内容</span>` : listen}
    ${chat && (active.remaining.length || active.phase) && !active.halt ? '<button data-do="pause">说完即停</button>' : ""}
    <button class="danger" data-do="stop">立即停止</button></div>`
        : "");
  if (lastControls !== controls) {
    $("controls").innerHTML = controls;
    lastControls = controls;
  }
  for (const b of targetButtons) b.toggleAttribute("hidden", !!active);
  if (active) target = "";
  area("draft").placeholder = active
    ? active.arbitrating
      ? "正在整理分歧，发送的内容只记录"
      : active.action === "explain"
        ? active.explainingSelection
          ? "发送后只记录，不打断解释"
          : "发送后只记录，不打断总结"
        : ["vote", "draft", "archive"].includes(active.action)
          ? "发送后只记录，不改变本次审议"
          : main.name && main.name !== "codex"
            ? `发送后，${labels[main.name]} 会按你的补充重新回答`
            : "补充想法"
    : "发消息";
  const extra = chat || active?.action === "brief" ? ["leave", "只记录"] : null;
  let special = $("special");
  if (!extra && special) special.remove();
  if (extra && !special) {
    special = document.createElement("button");
    special.id = "special";
    $("composeMenu").append(special);
  }
  if (extra) {
    special.dataset.do = extra[0];
    if (special.textContent !== extra[1]) special.innerHTML = icon("mute") + extra[1];
  }
  updateInput();
  if (stick) jump();
}

function pendingRuling() {
  if (data && !$("pending").hidden)
    return data.messages.find((m) => m.id === Number($("pending").dataset.id) && m.state === "pending");
}
let lastReply, lastQuote;
function updateInput() {
  mention.updateModels(replying);
  const has =
    area("draft").value.trim().length > 0 || desk.files().length > 0 || library.files().length > 0;
  const ask =
    !job() &&
    !replying &&
    !has &&
    (agents.includes(target) ||
      (data?.messages.length && settings().rotation !== "manual" && target !== "save"));
  for (const b of targetButtons) b.classList.toggle("picked", target === b.getAttribute("data-name"));
  $("cancelSave").hidden = target !== "save";
  const active = job();
  const digest = active?.liveSummary;
  const explain = button("explain");
  const command = digest ? "cancelSummary" : "explain";
  if (explain.dataset.do !== command) {
    explain.dataset.do = command;
    explain.innerHTML = digest ? icon("cancelDigest") + "取消总结" : icon("digest") + "总结";
  }
  if (data) {
    const hint = digest
      ? "取消本次总结，继续原讨论"
      : active?.canSummarize
        ? `暂停讨论，由 ${summaryLabel(data)} 总结已公开的内容，完成后自动继续`
        : active
          ? "当前步骤结束后可总结讨论"
          : "用 " + summaryLabel(data) + " 通俗总结刚才的讨论";
    const title = hint + "。右键编辑总结提示词";
    if (explain.title !== title) explain.title = title;
  }
  button("send").disabled =
    sending || requestedRoom !== roomId || library.busy() || (!has && !ask) || !online;
  button("contextPreview").disabled =
    !data || !online || sending || requestedRoom !== roomId || library.busy();
  const unfinished = active && [active.main, active.peer].some((s) => s?.text || s?.summary);
  explain.disabled =
    !online ||
    requestedRoom !== roomId ||
    sending ||
    (digest
      ? digest.cancelling
      : (active && !active.canSummarize) ||
        (!unfinished &&
          !data?.messages.some(
            (m) =>
              agents.includes(m.author) &&
              ["text", "review", "decision", "brief", "report"].includes(m.kind),
          )));
  if ($("special")) button("special").disabled = !has || sending || library.busy() || !online;
  let sendLabel = ask
    ? !target && pendingRuling()
      ? pendingRuling().decision.dispute
        ? "去裁定"
        : pendingRuling().decision.approval
          ? "去审批"
          : "去回答"
      : "继续"
    : job()
      ? job().arbitrating || ["vote", "draft", "explain", "archive"].includes(job().action)
        ? "记录"
        : job().main?.name
          ? "引导"
          : "插话"
      : target === "save"
        ? "记录"
        : "发送";
  if (replying && !job() && target !== "save") sendLabel = "回复";
  if (sending) sendLabel = "发送中";
  const sendButton = button("send");
  if (sendButton.dataset.label !== sendLabel) {
    sendButton.dataset.label = sendLabel;
    sendButton.innerHTML = sendLabel + icon("send");
  }
  if (lastQuote === quote && lastReply === replying) return;
  lastQuote = quote;
  lastReply = replying;
  $("reply").hidden = !quote && !replying;
  if (replying) {
    $("reply").innerHTML =
      `<b>回复 ${esc(labels[replying.author])}${agents.includes(replying.author) ? " · 仅此成员" : ""} #${replying.id}</b><button class="ell" data-do="locate" title="定位原消息 #${replying.id}" data-id="${replying.id}">${esc(replying.selection || replying.title || replying.body)}</button><button data-do="unquote" title="取消回复">${icon("x")}</button>`;
  } else if (quote)
    $("reply").innerHTML =
      `${icon("quote")}<span class="ell">${esc(quote)}</span><button data-do="unquote">${icon("x")}</button>`;
}
function warning() {
  $("warning").hidden = online && !data?.syncError;
  $("warning").textContent = !online
    ? data?.webDevice
      ? "与电脑连接中断，正在重连… 草稿会保留。"
      : "与本地服务的连接已断开，正在重连…"
    : "同步未完成，群内记录已保留。" + data?.syncError;
}
function draftMessage(mode = "normal") {
  let text = area("draft").value.trim();
  if (quote) text = `> ${quote.replaceAll("\n", "\n> ")}\n\n${text}`;
  return {
    text,
    target,
    models: target === "save" || mode === "leave" ? {} : mention.models(),
    files: desk.files(),
    library: library.files(),
    reply_to: replying?.id,
    selection: replying?.selection,
  };
}
async function send(mode = "normal") {
  if (sending || requestedRoom !== roomId || library.busy() || !online) return;
  const message = draftMessage(mode);
  const { text, target: who, files: workFiles, library: attachments } = message;
  const originalReply = replying,
    originalQuote = quote;
  if (!text && !who && !attachments.length && !desk.files().length && !job() && pendingRuling())
    return rulings.open(pendingRuling().id);
  if (!text && !desk.files().length && !attachments.length && (job() || !data.messages.length)) return;
  const sendingRoom = roomId;
  sending = true;
  writing++;
  updateInput();
  const original = area("draft").value;
  try {
    const insertMode =
      job() && mode === "normal" ? (["chat", "brief"].includes(job().action) ? "guide" : "live") : mode;
    const saved = await post(
      "/talk",
      {
        ...message,
        insert: insertMode,
        library: attachments.length ? attachments : undefined,
      },
      false,
    );
    library.clear(sendingRoom, attachments);
    desk.clear(sendingRoom, workFiles);
    discardDraft(sendingRoom, original);
    if (roomId !== sendingRoom) return;
    const sameDraft =
      area("draft").value === original &&
      replying === originalReply &&
      quote === originalQuote &&
      target === who;
    if (sameDraft) {
      area("draft").value = "";
      clearTimeout(draftTimer);
      draftTimer = 0;
      target = "";
      quote = null;
      replying = null;
    } else flushDraft();
    await load(undefined, true);
    if (saved.warning) toast(saved.warning);
    else if (saved.revising) toast("正在修订文档库 #" + saved.file + "，仅在写回成功后更新版本");
    else if (saved.revision)
      toast(saved.unchanged ? "原稿内容未变，已保留当前版本" : "已更新原稿，旧版保留在版本记录中");
    else if (saved.file)
      toast(
        saved.proposal
          ? "已入库，本讨论室约定待表决"
          : saved.existing
            ? "原文已在文档库中"
            : "讨论文档已入库",
      );
    if (saved.organizing)
      toast(
        saved.discuss && settings().rotation !== "manual"
          ? "正在整理，保存后将围绕文档讨论"
          : "正在整理讨论文档，完成后自动入库",
      );
    if (sameDraft && roomId === sendingRoom && !dialog().open) area("draft").focus({ preventScroll: true });
  } finally {
    sending = false;
    writing--;
    refreshAfterEvents();
    updateInput();
  }
}

const desk = workPanel({ data: () => data, post, request, toast, updateInput, hide, showPanel });
const library = libraryPanel({ data: () => data, request, toast, updateInput, hide });
const modals = dialogs({
  data: () => data,
  post,
  save,
  load,
  toast,
  project,
  job,
  request,
  library,
  locate: historyView.locate,
  jump,
});
const decide = decisions({ post, toast, settings, job, summary: () => summaryLabel(data) });
const rulings = rulingPopup({ data: () => data, job });
const locate = historyView.locate;
const prompts = {
  freshView:
    "请先看原来的项目和对话，再从不同角度提出我们可能没想到的方案。说清依据和取舍，先讨论，不动项目。",
  findGap: "请核对原任务的目标、已做的尝试和结果。找出最容易忽略的问题，给一个能验证它的具体办法。",
  idea: "我有个想法，想一起推敲一下。",
  scale: "请帮我看看这道量表题有没有歧义，是否测到了我想测的内容。\n",
  compare: "请从可行性、风险和验证方法比较两个方案。\n方案一：\n方案二：",
};
function hide() {
  for (const id of ["left", "right"]) $(id).classList.remove("shown");
  $("veil").hidden = true;
}
async function action(b) {
  if (b.classList?.contains("room-ref") && !window.getSelection()?.isCollapsed) return;
  const { do: key, id, name } = b.dataset;
  if ((key === "reexplain" || (key === "explainChoice" && b.dataset.feedback)) && !data?.canReexplain)
    throw new Error("后台仍在运行旧版。请在讨论和开工结束后重启本机服务，再刷新页面。");
  if (key === "inbox") {
    hide();
    return modals(b);
  }
  if (key === "inboxItem") {
    hide();
    return visitInboxItem(b, { data: () => data, load, modals, locate, rulings, desk, toast });
  }
  if (key === "toggleReset") return updateQuotaTimes(true);
  if (key === "sourceInfo") return modals({ dataset: { do: "projectContext" } });
  if (key === "attach") return input("filePicker").click();
  if (key === "reuseFile") return library.reuse(Number(id));
  if (key === "removeUpload") return library.remove(Number(id));
  if (
    [
      "desk",
      "library",
      "memory",
      "people",
      "task",
      "previewFile",
      "shareFile",
      "quoteWork",
      "toGuide",
      "removeMaterial",
      "sendGuide",
      "workAutoReview",
      "stopWork",
    ].includes(key)
  )
    return desk.handle(key, Number(id), b);
  if (
    key === "left" &&
    innerWidth > 810 &&
    !(innerWidth <= 1100 && $("layout").classList.contains("working"))
  ) {
    const closed = $("layout").classList.toggle("list-closed");
    localStorage.setItem("roomList", closed ? "closed" : "open");
    return;
  }
  if (["left", "right"].includes(key)) {
    hide();
    $(key).classList.add("shown");
    $("veil").hidden = false;
    return;
  }
  if (key === "hide") {
    if (innerWidth <= 1100) desk.close();
    return hide();
  }
  if (key === "archives") {
    switchArchive();
    renderRooms();
    return;
  }
  if (key === "archiveRoom" || key === "restoreCurrent") {
    const rid = key === "restoreCurrent" ? roomId : b.dataset.roomKey;
    const restore = key === "restoreCurrent" || b.dataset.restore === "true";
    await post("/api/rooms/" + rid + "/archive-room", { enabled: !restore });
    if (restore) {
      switchArchive(false);
      renderRooms();
    }
    toast(restore ? "已恢复到讨论列表" : "已归档，可在左侧「已归档」找回");
    return;
  }
  if (key === "toggleInfo") {
    const working = $("layout").classList.contains("working");
    if (working) desk.close();
    showPanel(!working && $("layout").classList.contains("info-closed"), true);
    return;
  }
  if (key === "room") {
    hide();
    return load(id);
  }
  if (key === "new") {
    hide();
    return modals(b);
  }
  if (key === "jump") return jump();
  if (key === "readingBack") return historyView.previous();
  if (key === "locate" || key === "showRuling") {
    if (dialog().open) dialog().close();
    hide();
    if (
      (key === "showRuling" || b.id === "pending" || b.id === "workQuestion") &&
      data.messages.some(
        (m) =>
          m.id === Number(id) && m.decision && m.state === "pending" && (!job() || m.decision.workTask),
      )
    )
      return rulings.open(id);
    return locate(id);
  }
  if (key === "revisitChoice") {
    const current = roomId;
    const result = await post("/decisions/" + id + "/revisit");
    if (current === roomId) {
      if (!job() && data.messages.some((m) => m.id === result.id && m.state === "pending"))
        rulings.open(result.id);
      else locate(result.id);
    }
    return;
  }
  if (
    [
      "decide",
      "decideOption",
      "answerWork",
      "workOption",
      "explainChoice",
      "approveWork",
      "choiceStep",
    ].includes(key)
  )
    return decide(b);
  if (key === "export") {
    location.href = roomPath() + "/export";
    return;
  }
  if (key === "refresh") return post("/api/refresh");
  if (key === "send") return send();
  if (key === "contextPreview") {
    if (!data || sending || requestedRoom !== roomId || library.busy()) return;
    return modals({ dataset: { do: key }, draft: draftMessage() });
  }
  if (key === "offerOptions") {
    if (job()) throw new Error("请等当前发言结束后再整理选项");
    const current = roomId;
    const result = await post("/messages/" + id + "/options");
    if (current === roomId) {
      if (result.pending) rulings.open(result.pending);
      else jump();
    }
    return;
  }
  if (key === "reviewBrief") {
    if (job()) throw new Error("请等当前讨论结束，复核人可在本轮直接检查");
    await post("/documents/" + id + "/review");
    jump();
    return;
  }
  if (key === "pauseAutomatic") {
    await post("/automation/pause");
    if (dialog().open) dialog().close();
    return toast("已暂停，可从「进展」继续。已派出的开工不受影响。");
  }
  if (key === "stopAutomatic") {
    await post("/automation/stop");
    if (dialog().open) dialog().close();
    toast("全自动已关闭，已派发的任务仍可在开工侧栏管理");
    return;
  }
  if (key === "quickDeliver" || key === "quickScope") {
    if (data.work?.[roomId] || data.automation?.active)
      throw new Error("本群正在开工或全自动运行中，请勿重复发放");
    if (
      key === "quickScope" ||
      (data.quickTarget?.member === "codex" && data.messages.find((m) => m.id === Number(id))?.scopeDraft)
    )
      return modals(b);
    const current = roomId;
    b.textContent = "正在核对并发放…";
    try {
      await post("/documents/" + id + "/quick", {
        previous: Number(b.dataset.previous),
        confirm: true,
        allow_owner_queue: b.dataset.queue === "yes",
      });
      if (current === roomId) {
        toast("已发放开工文档 #" + id);
        jump();
      }
    } finally {
      b.innerHTML = icon("arrow") + "一键发放 #" + id;
    }
    return;
  }
  if (key === "cancelSummary") return post("/control/cancel-summary");
  if (key === "explain") {
    const current = roomId;
    await post("/explain");
    if (current === roomId) {
      jump();
    }
    return;
  }
  if (["discussReport", "startReportDiscussion", "explainReport"].includes(key)) {
    if (job()) throw new Error("请等本轮发言结束后再处理工作回报");
    const current = roomId;
    const manual = key === "startReportDiscussion";
    const report = manual ? $("reportMembers").dataset.id : id;
    if (!data.messages.some((m) => m.id === Number(report) && m.kind === "report"))
      throw new Error("找不到这份工作回报，请重新打开");
    if (key === "discussReport" && settings().rotation === "manual") return modals(b);
    const members = manual
      ? Array.from(dialog().querySelectorAll("#reportMembers input:checked"), (el) =>
          el.getAttribute("value"),
        )
      : [];
    if (manual && !members.length) throw new Error("请至少选择一位发言成员");
    if (key === "explainReport") await post("/reports/" + report + "/explain");
    else
      await post("/documents/" + report + "/discuss", {
        members,
        models: modelMap(members, "report-model-"),
      });
    if (current === roomId) {
      if (dialog().open) dialog().close();
      if (innerWidth <= 1100) desk.close();
      hide();
      jump();
    }
    return;
  }
  if (key === "discussDoc") {
    if (job()) throw new Error("请等本轮结束后再围绕文档讨论");
    const current = roomId;
    if (settings().rotation === "manual") {
      const doc = data.messages.find((m) => m.id === Number(id));
      return library.reuse(doc.library[0].id);
    }
    await post("/documents/" + id + "/discuss");
    if (roomId === current) {
      if (dialog().open) dialog().close();
      jump();
    }
    return;
  }
  if (key === "continueChat") {
    const current = roomId;
    b.disabled = true;
    try {
      await post("/continue/" + id);
      if (current === roomId) jump();
    } finally {
      b.disabled = false;
    }
    return;
  }
  if (key === "leave") return send(key);
  if (key === "mention") return mention.insert();
  if (key === "target" || key === "cancelSave") {
    target = key === "cancelSave" || target === name ? "" : name;
    updateInput();
    area("draft").focus();
    return;
  }
  if (key === "unquote") {
    quote = null;
    replying = null;
    updateInput();
    return;
  }
  if (key === "cancelExplanation") return post("/control/cancel-explanation");
  if (key === "reexplain") {
    const current = roomId;
    const feedback = await retryFeedback(b);
    if (feedback === null || roomId !== current || !b.isConnected) return;
    const result = await post("/messages/" + id + "/reexplain", { feedback });
    if (roomId === current) {
      if (result.queued) toast("本轮结束后重新解释");
      else jump();
    }
    return;
  }
  if (key === "explainSelection") {
    const current = roomId;
    const source = data.messages.find((m) => m.id === Number(id));
    if (!source || !agents.includes(source.author)) throw new Error("请重新选择要解释的发言");
    const selected = explanationText(b, source);
    // 桌面版和网页共用服务。旧后台尚有讨论在进行时，仍可通过原来的选段接口解释普通发言。
    const selection = selected ?? (data.explainById ? null : source.body.trim());
    if (selection && [...selection].length > 24000)
      throw new Error(
        selected ? "选段超过 2.4 万字，请缩短选段" : "本机后台更新后可解释整条长消息，当前可先选中一段解释",
      );
    const range =
      selected && window.getSelection()?.rangeCount ? window.getSelection().getRangeAt(0) : null;
    const result = await post("/messages/" + id + "/explain", { selection });
    if (current === roomId) {
      const currentSelection = window.getSelection();
      if (range && currentSelection?.rangeCount && currentSelection.getRangeAt(0) === range)
        currentSelection.removeAllRanges();
      if (result.queued) toast("已排队，本轮结束后由原作者解释");
      else jump();
    }
    return;
  }
  if (key === "copySelection") {
    await navigator.clipboard.writeText(b.dataset.text);
    toast("已复制选中文字");
    return;
  }
  if (key === "copy" || key === "quote" || key === "reply") {
    const m = data.messages.find((m) => m.id === Number(id));
    if (key === "copy") {
      await navigator.clipboard.writeText(m.body);
      toast("已复制");
      return;
    }
    const passage = b.dataset.selection;
    replying = key === "reply" ? { ...m, selection: passage } : null;
    if (replying) target = "";
    quote = replying ? null : labels[m.author] + " · " + (passage || m.body.slice(0, 600));
    updateInput();
    area("draft").focus();
    return;
  }
  if (prompts[key]) {
    area("draft").value += prompts[key];
    area("draft").dispatchEvent(new Event("input"));
    area("draft").focus();
    return;
  }
  if (key === "review")
    return post("/control/review?reviewer=" + name, { model: select("review-model-" + name)?.value || "" });
  if (["pause", "stop"].includes(key)) return post("/control/" + key);
  if (
    [
      "settings",
      "settingsPage",
      "brief",
      "help",
      "write",
      "document",
      "usage",
      "rules",
      "newDiscussionDoc",
      "archiveMessage",
    ].includes(key)
  )
    hide();
  return modals(b);
}

document.addEventListener("keydown", (e) => {
  if (
    !data ||
    e.isComposing ||
    e.defaultPrevented ||
    dialog().open ||
    (!e.ctrlKey && !e.metaKey) ||
    e.altKey ||
    e.key.toLowerCase() !== "k"
  )
    return;
  e.preventDefault();
  $("roomFind").click();
});
// 右键从原按钮进入同一个设置页。单击仍直接请求模型。
document.querySelector(".reading-actions").addEventListener("contextmenu", (event) => {
  if (!(event.target instanceof Element) || !data || data.webDevice?.permission === "view") return;
  const target = event.target.closest("button");
  if (!target || dialog().open) return;
  event.preventDefault();
  const name = target.id === "explain" ? "summary_prompt" : "explanation_prompt";
  modals({ dataset: { do: "readingPrompts", name } }).catch((error) => toast(error.message));
});
document.addEventListener("click", async (e) => {
  if (!(e.target instanceof Element)) return;
  const b = e.target.closest("[data-do]");
  if (!(b instanceof HTMLElement) || b.hasAttribute("disabled") || b.dataset.pending) return;
  const menu = b.closest(".action-menu:popover-open");
  if (menu instanceof HTMLElement) menu.hidePopover();
  b.dataset.pending = "1";
  b.setAttribute("aria-busy", "true");
  try {
    await action(b);
  } catch (err) {
    toast(err.message);
  } finally {
    delete b.dataset.pending;
    b.removeAttribute("aria-busy");
  }
});
let draftTimer = 0;
function flushDraft() {
  if (!data || webLocked()) return;
  clearTimeout(draftTimer);
  draftTimer = 0;
  keepDraft(roomId, area("draft").value, replying, quote, target, mention.models());
}
window.addEventListener("pagehide", flushDraft);
area("draft").addEventListener("input", () => {
  clearTimeout(draftTimer);
  draftTimer = window.setTimeout(flushDraft, 150);
  updateInput();
});
area("draft").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
    if (matchMedia("(pointer: coarse)").matches && !e.ctrlKey && !e.metaKey) return;
    e.preventDefault();
    if (!e.repeat && !button("send").disabled) send().catch((err) => toast(err.message));
  }
});
input("search").oninput = renderRooms;
input("memoryFilter").oninput = () => renderMemory(data);
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && !dialog().open && !document.querySelector(".action-menu:popover-open")) hide();
});
for (const b of document.querySelectorAll("[data-i]"))
  b.insertAdjacentHTML("afterbegin", icon(b.getAttribute("data-i")));

function incomingLink() {
  return /^#reply\/([a-f0-9]{32})\/([1-9]\d{0,15})$/.exec(location.hash);
}

async function openIncoming(link) {
  if (location.hash !== link[0]) return;
  history.replaceState(null, "", location.pathname);
  if (data.room.id !== link[1]) return toast("找不到对应的讨论");
  const message = data.messages.find((m) => m.id === Number(link[2]) && m.codexReturn);
  if (!message) return toast("这条发送记录不属于本群");
  hide();
  locate(message.id);
  if (data.webDevice?.permission === "view") return toast("请在可操作的设备上查看原任务答复");
  if (message.replyMessage) return locate(message.replyMessage);
  await modals({ dataset: { do: "returnReply", id: link[2] } });
}

export async function init(retry) {
  setInterval(updateQuotaTimes, 15000);
  document.addEventListener("visibilitychange", () => updateQuotaTimes());
  setupDesktop({
    openDecision: (id) => rulings.open(id),
    openReminders: () => modals({ dataset: { do: "settingsPage", page: "notifications" } }),
    load,
    data: () => data,
    toast,
    desk,
    locate,
    mark: (rooms) => {
      unread = new Set(rooms);
      if (data) renderRooms();
    },
  });
  const link = incomingLink();
  await load(link?.[1], false, retry);
  if (link) await openIncoming(link).catch((e) => toast(e.message));
  window.addEventListener("hashchange", () => {
    const next = incomingLink();
    if (!next) return;
    flushDraft();
    load(next[1])
      .then(() => openIncoming(next))
      .catch((e) => toast(e.message));
  });
  if (webSettingsLink && !data.webDevice) {
    history.replaceState(null, "", location.pathname);
    await modals({ dataset: { do: "settingsPage", page: "webAccess" } });
  }
  const events = new EventSource("/api/events");
  window.addEventListener("shutdown", () => events.close(), { once: true });
  async function checkDevice(refresh = false) {
    if (!data?.webDevice || webLocked()) return;
    try {
      const result = await fetch("/api/web/session", { cache: "no-store" });
      if (
        [401, 403, 404].includes(result.status) ||
        (result.ok && (await result.json()).id !== data.webDevice.id)
      ) {
        events.close();
        leaveWeb();
      } else if (refresh && result.ok && !writing && !reading && !document.hidden) {
        await load();
      }
    } catch {}
  }
  if (data.webDevice) {
    events.addEventListener("access-ended", () => {
      events.close();
      leaveWeb();
    });
    window.addEventListener("pageshow", (event) => {
      if (event.persisted) checkDevice(true);
    });
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) checkDevice(true);
    });
  }
  events.onopen = () => {
    if (!online) revision = -1;
    online = true;
    warning();
    updateInput();
  };
  events.onerror = () => {
    checkDevice();
    online = false;
    warning();
    updateInput();
  };
  events.onmessage = (e) => {
    const snapshot = JSON.parse(e.data);
    if (snapshot.revision < revision) return;
    const speaker = job()?.main?.name,
      working = data.work?.[roomId]?.task,
      inJob = !!job();
    data.jobs = snapshot.jobs;
    data.work = snapshot.work;
    if (dialog().open && $("inboxList")) updateInbox(data);
    if (speaker !== job()?.main?.name || working !== data.work?.[roomId]?.task || inJob !== !!job())
      updateProgressLink(data);
    if (snapshot.revision > revision) {
      nextRevision = snapshot.revision;
      refreshAfterEvents();
    } else {
      renderLive();
      rulings.sync();
    }
  };
}
