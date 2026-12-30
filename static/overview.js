import { $, input, esc, labels, icon, time } from "./ui.js";
import { turnLabel } from "./members.js";
import { quotaSummary } from "./free-rules.js";

const briefs = { review: "待复核", ready: "可派发", revise: "待修订", superseded: "已替换" };
const kinds = {
  discussion: "讨论文档",
  brief: "开工稿",
  task: "开工",
  report: "回报",
  resolution: "决定",
  decision: "选择题",
  explanation: "解释",
  review: "旁听",
  reply: "回复",
};
const doc = (m) => ["discussion", "brief", "report"].includes(m.kind);
const actionFor = (m) =>
  doc(m)
    ? "document"
    : m.kind === "task"
      ? "task"
      : m.decision && m.state === "pending"
        ? "showRuling"
        : "locate";
const localButton = (action, id, body, cls = "") =>
  `<button class="${cls}" data-do="${action}" data-id="${id}">${body}${icon("right")}</button>`;
const short = (s, n) => (s.length > n ? s.slice(0, n) + "…" : s);
const titleFor = (m) => m.decision?.questions?.[0]?.question || m.title || m.decision?.question || m.body;
const setting = (name, label) =>
  `<button data-do="settingsPage" data-page="${name}">${label}${icon("right")}</button>`;

export function openIssues(d) {
  const list = d.messages.filter((m) => m.decision && m.state === "pending");
  const rank = (m) => (m.decision.approval ? 0 : m.decision.workTask ? 1 : m.decision.dispute ? 2 : 3);
  return list.sort((a, b) => rank(a) - rank(b) || b.id - a.id);
}

function nextStep(d) {
  const rid = d.room.id,
    flow = d.automation,
    work = d.work?.[rid],
    job = d.jobs[rid];
  const waiting = openIssues(d);
  if (waiting.length) {
    const item = waiting[0];
    const n = waiting.reduce((n, m) => n + (m.decision.questions?.length || 1), 0);
    return {
      status: item.decision.approval
        ? "待审批"
        : item.decision.workTask
          ? "开工提问"
          : item.decision.dispute
            ? "待裁定"
            : "待决定",
      detail: `${n} 项等你处理`,
      items: waiting,
    };
  }
  if (work)
    return {
      status: "开工中",
      detail: `开工 #${work.task} 正在执行`,
      action: "task",
      id: work.task,
      label: "查看开工",
    };
  if (job)
    return {
      status: "讨论中",
      detail: job.main?.name ? `${labels[job.main.name]} 正在发言` : "成员正在准备下一步",
    };
  if (flow?.active)
    return {
      status: "全自动",
      detail: flow.reason || "全自动正在进行",
      action: "showAutomatic",
      label: "查看进度",
    };
  if (flow?.resumable || (flow && ["quota", "permission"].includes(flow.phase)))
    return {
      status: "全自动已暂停",
      detail: flow.reason || (flow.phase === "quota" ? "已达到额度停止条件" : "开工权限需要确认"),
      action: flow.resumable ? "showResume" : "usagePanel",
      label: flow.resumable ? "接着上次继续" : "查看用量",
    };
  if (d.turns?.[0]?.planWarning)
    return { status: "分工待调整", detail: d.turns[0].planWarning, action: "schedule", label: "调整分工" };
  const last = d.messages.findLast((m) => ["brief", "report", "task"].includes(m.kind));
  if (last?.kind === "brief" && last.briefStatus && last.briefStatus !== "superseded")
    return {
      status: briefs[last.briefStatus],
      detail: `开工稿 #${last.id} · ${last.title}`,
      action: "document",
      id: last.id,
      label: "查看开工稿",
    };
  if (last?.kind === "task" && ["failed", "interrupted", "cancelled"].includes(last.state))
    return {
      status: "开工未完成",
      detail: `开工 #${last.id} · ${short(last.body, 100)}`,
      action: "task",
      id: last.id,
      label: "查看开工",
    };
  if (last?.kind === "report" && d.messages.at(-1) === last)
    return {
      status: "已回报",
      detail: `工作回报 #${last.id} · ${last.title}`,
      action: "document",
      id: last.id,
      label: "查看回报",
    };
  if (d.roadmap?.conflicts.length)
    return {
      status: "记忆待核对",
      detail: `有 ${d.roadmap.conflicts.length} 条记忆提到修订旧要求`,
      action: "memoryEdit",
      id: d.roadmap.conflicts[0],
      label: "核对原文",
    };
  return {
    status: "进展",
    detail: d.messages.length ? "本轮暂无待办" : "尚未开始讨论",
  };
}

export function updateProgressLink(d) {
  const btn = $("roomProgress");
  const { status, detail } = nextStep(d);
  btn.textContent = status === "进展" || status === "讨论中" ? "进展" : `进展 · ${status}`;
  btn.setAttribute("aria-label", btn.textContent);
  btn.classList.toggle(
    "waiting",
    [
      "待审批",
      "开工提问",
      "待裁定",
      "待决定",
      "全自动已暂停",
      "待修订",
      "开工未完成",
      "分工待调整",
    ].includes(status),
  );
  btn.title = short(detail, 130);
}

export function progressView(d) {
  const view = d.roadmap,
    cfg = d.room.settings,
    flow = d.automation,
    rules = cfg.free_rules,
    next = nextStep(d);
  const recent = (view?.checkpoints || []).filter((e) => !(next.action === "document" && e.id === next.id));
  const autoGoal = flow?.active || flow?.resumable || ["quota", "permission"].includes(flow?.phase);
  const current = cfg.rotation === "free" && rules.until_goal && !autoGoal;
  const stageIds = current ? rules.goal_ids : [];
  const active = d.memory.filter((e) => e.status === "active");
  const goals = active.filter(
    (e) => (e.kind === "goal" && !autoGoal) || (e.kind === "stage" && stageIds.includes(e.id)),
  );
  const lost = stageIds.filter((i) => !goals.some((g) => g.id === i));
  const goal = autoGoal ? flow.goal : current ? rules.goal_text : "";
  const stops = autoGoal || current ? quotaSummary(rules.quota_stops) : "";
  const held = d.messages
    .filter(
      (m) =>
        m.decision &&
        !m.choiceId &&
        !m.decision.workTask &&
        (m.state === "deferred" || m.decision.responses?.some((p) => p.defer)),
    )
    .reverse();
  const items =
    next.items
      ?.map((m) =>
        localButton(
          "showRuling",
          m.id,
          `<span>${m.decision.approval ? "审批" : m.decision.workTask ? "开工" : "决定"} #${m.id} </span><b>${esc(short(titleFor(m), 110))}</b>`,
          "overview-line",
        ),
      )
      .join("") || "";
  return `<div class="overview">
    <div class="overview-now"><div><small>${next.status === "进展" ? "当前" : next.status}</small><strong>${esc(next.detail)}</strong></div>
     ${next.action ? localButton(next.action, next.id || 0, next.label, "ghost") : ""}</div>
    ${items ? `<div class="overview-list">${items}</div>` : ""}
    <section><div class="overview-head"><h3>讨论目标</h3>${setting("schedule", "发言与分工")}</div>
    ${goal ? `<p class="goal-text">${esc(goal)}</p>` : ""}
    ${goals.map((e) => localButton("memoryEdit", e.id, `<span>${e.kind === "goal" ? "长期" : "阶段"} M${e.id}</span><b title="${esc(e.body)}">${esc(e.title)}${e.body !== e.title ? `<small>${esc(short(e.body, 140))}</small>` : ""}</b>`, "overview-line")).join("")}
    ${!goal && !goals.length && !lost.length ? `<button class="plain-start" data-do="memoryNew" data-kind="goal">${icon("plus")}记录长期目标</button>` : ""}
    ${lost.length ? `<p class="issue-deferred">阶段目标 ${lost.map((i) => "M" + i).join("、")} 已失效，请在「发言与分工」重新选择。</p>` : ""}
    ${stops ? `<small>${esc(stops)}时停止</small>` : ""}
    </section>
    ${
      recent.length
        ? `<section><div class="overview-head"><h3>最近进展</h3><button data-do="roomFind">${icon("search")}查找记录</button></div>
      ${recent.map((c) => localButton(doc(c) ? "document" : "locate", c.id, `<span>${c.label} #${c.id}<small>${time(c.created, true)}</small></span><b>${esc(short(c.text, 95))}</b>`, "overview-line")).join("")}</section>`
        : ""
    }
    ${
      held.length
        ? `<details><summary>暂缓的决定 · ${held.length} 张</summary>${held
            .map((m) =>
              localButton(
                "locate",
                m.id,
                `<span>#${m.id}</span><b>${esc(
                  short(
                    (m.decision.questions || [m.decision])
                      .filter((_, i) => m.state === "deferred" || m.decision.responses?.[i]?.defer)
                      .map((q) => q.question)
                      .join(" · "),
                    110,
                  ),
                )}</b>`,
                "overview-line",
              ),
            )
            .join("")}</details>`
        : ""
    }
    <section><div class="overview-head"><h3>发言安排</h3>${setting("models", "成员与模型")}</div>
    ${d.turns?.length ? d.turns.map((t) => `<div class="overview-turn"><b>${esc(t.title)}</b><span>${labels[t.member]} · ${esc(turnLabel(t))}${cfg.disabled.includes(t.member) ? " · 已关闭" : ""}</span></div>`).join("") : `<small>${cfg.rotation === "manual" ? "由你点名发言" : "尚无可用的发言成员"}</small>`}
    </section>
    <section><div class="overview-head"><h3>本群记忆</h3><button data-do="memoryBook">讨论手册${icon("right")}</button></div>
    <small>每轮 ${view?.fixed || 0} 条 · 按需 ${view?.lookup || 0} 条</small>
    ${[...(view?.conflicts || []), ...(view?.pending || [])]
      .map((i) => d.memory.find((e) => e.id === i))
      .filter(Boolean)
      .map((e) =>
        localButton(
          "memoryEdit",
          e.id,
          `<span>${e.status === "pending" ? "待确认" : "待核对"} M${e.id}</span><b>${esc(e.displayTitle || e.title)}</b>`,
          "overview-line",
        ),
      )
      .join("")}
    </section>
    <div class="overview-more"><button data-do="memoryHandoff" class="skill-link">${icon("file")}交接摘要</button><button data-do="export">${icon("download")}导出聊天记录</button><button data-do="usagePanel">查看用量</button>${setting("mode", "项目关联")}</div>
  </div>`;
}

function searchSources(d) {
  const rows = d.messages.map((m) => ({
    id: m.id,
    kind: m.kind,
    want: actionFor(m),
    author: labels[m.author],
    label: kinds[m.kind] || labels[m.author],
    code: "#" + m.id,
    text: [
      m.title && !m.body.includes(m.title) ? m.title : "",
      m.body,
      m.decision?.question,
      ...(m.decision?.questions || []).map((q) => q.question),
    ]
      .filter(Boolean)
      .join(" "),
    at: m.created,
    old: ["superseded", "revise"].includes(m.briefStatus),
    status: briefs[m.briefStatus] || "",
  }));
  for (const m of d.messages) {
    if (m.kind !== "report") continue;
    for (const f of m.files || []) {
      rows.push({
        id: f.id,
        kind: "attachment",
        want: "sharedFile",
        author: labels[m.author],
        label: "附件",
        code: "#" + f.id,
        text:
          f.name +
          " · " +
          (f.copyOf ? "同附件 #" + f.copyOf + " · " : "") +
          (m.related ? "开工 #" + m.related + " · " : "") +
          (m.title || "工作回报"),
        at: m.created,
        old: !!f.copyOf,
        status: "回报 #" + m.id,
      });
    }
  }
  for (const e of d.memory) {
    rows.push({
      id: e.id,
      kind: "memory",
      want: "memoryEdit",
      label: "记忆",
      code: "M" + e.id,
      author: labels[e.author] || "",
      text: e.title + " " + e.body,
      at: e.created,
      old: e.status === "archived",
      status: e.status === "pending" ? "待确认" : e.status === "archived" ? "已归档" : "",
    });
  }
  for (const f of d.library)
    rows.push({
      id: f.id,
      kind: "file",
      want: "libraryFile",
      label: f.category === "material" ? "我的材料" : "资料",
      code: "资料 #" + f.id,
      author: "",
      text: f.name,
      at: f.created,
      old: !!f.historical,
      status: f.historical ? "旧版" : "",
    });
  return rows.sort((a, b) => b.at - a.at);
}

export function roomFind(d, open, initial = "") {
  open(
    "查找本群记录",
    `<div class="room-search">
    <input type="search" class="field" id="findQuery" placeholder="搜关键词、文件名、#消息号、M记忆号或 @成员" aria-label="查找本群记录" aria-controls="findResults" autocomplete="off">
    <div id="findTabs" role="group" aria-label="搜索范围">${Object.entries({
      any: "全部",
      doc: "文档和资料",
      task: "开工",
      choice: "决定",
      memory: "记忆",
    })
      .map(
        ([name, title]) =>
          `<button data-filter="${name}" aria-pressed="${name === "any"}">${title}</button>`,
      )
      .join("")}</div>
    <div id="findResults"></div>
    <div class="search-more"><small>↑ ↓ 选择，Enter 打开</small><button data-do="contextSearch" id="findMore">检索资料正文和历史版本${icon("right")}</button></div>
    </div>`,
    true,
  );
  const source = searchSources(d),
    box = input("findQuery"),
    out = $("findResults");
  let filter = "any",
    cursor = 0,
    timer = 0,
    shown = 30;
  function move(to) {
    const options = out.querySelectorAll(".overview-line");
    if (!options.length) return;
    options[cursor]?.classList.remove("highlight");
    cursor = (to + options.length) % options.length;
    options[cursor].classList.add("highlight");
    options[cursor].scrollIntoView({ block: "nearest" });
  }
  function render() {
    clearTimeout(timer);
    const text = box.value.trim().toLowerCase();
    $("findMore").dataset.query = box.value;
    const number = text.match(/^(m|#|＃|(?:资料|附件|开工|回报|工作台|消息)\s*[#＃]?)\s*(\d+)$/i);
    const kind = number ? number[1].replace(/[#＃\s]+/g, "") : "";
    const person = text.match(/^[@＠](\S+)\s*/);
    const alias = person && (["gemini", "agy"].includes(person[1]) ? "antigravity" : person[1]);
    const terms = number
      ? []
      : text
          .slice(person?.[0].length || 0)
          .split(/\s+/)
          .filter(Boolean);
    const rows = source.filter((r) => {
      if (filter === "doc" && !doc(r) && !["file", "attachment"].includes(r.kind)) return false;
      if (filter === "choice" && !["decision", "resolution"].includes(r.kind)) return false;
      if (filter === "task" && !["brief", "task", "report", "attachment"].includes(r.kind)) return false;
      if (filter === "memory" && r.kind !== "memory") return false;
      if (number) {
        if (r.id !== Number(number[2])) return false;
        const requested = {
          m: "memory",
          资料: "file",
          附件: "attachment",
          开工: "task",
          工作台: "task",
          回报: "report",
        }[kind];
        return requested
          ? r.kind === requested
          : kind === "消息"
            ? !["file", "memory", "attachment"].includes(r.kind)
            : r.kind !== "memory";
      }
      if (r.kind === "attachment" && (r.old || (!text && filter === "any"))) return false;
      if (person && !r.author.toLowerCase().includes(alias)) return false;
      if (!terms.length) return true;
      const value = r.text.toLowerCase();
      return terms.every((t) => value.includes(t));
    });
    if (number?.[1] === "m" && ["any", "memory"].includes(filter)) {
      const id = Number(number[2]),
        link = d.memoryLinks?.[id];
      if (link && link.head !== id) {
        rows.push({
          id,
          kind: "memory",
          want: "memoryVersion",
          label: "记忆",
          code: "M" + id,
          author: "",
          text: link.title,
          at: 0,
          old: true,
          status: link.status === "pending" ? "曾是建议" : "历史版本",
        });
        const current = source.find((r) => r.kind === "memory" && r.id === link.current);
        if (current) rows.push({ ...current, status: "现在生效" });
      }
    }
    if (number && !number[1].startsWith("资料"))
      rows.sort(
        (a, b) =>
          Number(["file", "attachment"].includes(a.kind)) - Number(["file", "attachment"].includes(b.kind)),
      );
    else if (terms.length) {
      const target = terms.join(" ");
      const score = (r) => {
        if (!["file", "attachment"].includes(r.kind)) return 0;
        const name = r.kind === "attachment" ? r.text.split(" · ")[0] : r.text;
        return name.toLowerCase() === target ? 2 : name.toLowerCase().includes(target) ? 1 : 0;
      };
      rows.sort((a, b) => score(b) - score(a));
    }
    const list = rows
      .slice(0, shown)
      .map((r, i) => {
        const start = terms.length ? Math.max(0, r.text.toLowerCase().indexOf(terms[0]) - 28) : 0;
        const snippet =
          (start ? "…" : "") + short(r.text.slice(start, start + 220).replace(/\s+/g, " "), 126);
        let content = esc(snippet);
        if (terms.length) {
          const n = snippet.toLowerCase().indexOf(terms[0]);
          if (n >= 0)
            content =
              esc(snippet.slice(0, n)) +
              "<mark>" +
              esc(snippet.slice(n, n + terms[0].length)) +
              "</mark>" +
              esc(snippet.slice(n + terms[0].length));
        }
        return localButton(
          r.want,
          r.id,
          `<span>${esc(r.label)} ${r.code}<small>${r.status || time(r.at, true)}</small></span><b>${content}</b>`,
          "overview-line" + (i === 0 ? " highlight" : "") + (r.old ? " old-result" : ""),
        );
      })
      .join("");
    out.innerHTML = list
      ? list +
        (rows.length > shown
          ? `<button class="more-found">显示更多，剩余 ${rows.length - shown} 条</button>`
          : "")
      : `<p class="caption">${text ? "没有找到记录，试试检索资料正文。" : "这里还没有记录"}</p>`;
    const more = out.querySelector(".more-found");
    if (more instanceof HTMLButtonElement)
      more.onclick = () => {
        const n = shown;
        shown += 30;
        render();
        move(n);
      };
    out.scrollTop = 0;
    cursor = 0;
  }
  $("findTabs").onclick = (e) => {
    if (!(e.target instanceof HTMLElement) || !e.target.dataset.filter) return;
    filter = e.target.dataset.filter;
    $("findTabs")
      .querySelectorAll("button")
      .forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.filter === filter)));
    shown = 30;
    render();
    box.focus();
  };
  box.oninput = () => {
    clearTimeout(timer);
    shown = 30;
    timer = window.setTimeout(() => {
      if (box.isConnected) render();
    }, 65);
  };
  box.onkeydown = (e) => {
    if (e.isComposing || !["ArrowDown", "ArrowUp", "Enter"].includes(e.key)) return;
    e.preventDefault();
    if ($("findMore").dataset.query !== box.value) render();
    if (e.key === "Enter") {
      const chosen = out.querySelector(".highlight");
      if (chosen instanceof HTMLButtonElement) chosen.click();
    } else move(cursor + (e.key === "ArrowDown" ? 1 : -1));
  };
  box.value = initial;
  render();
  box.focus();
}
