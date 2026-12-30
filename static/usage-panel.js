import { $, esc, labels, select, time, option, efforts } from "./ui.js";

const actions = {
  chat: "讨论",
  execute: "开工",
  watch: "旁听",
  review: "旁听",
  brief: "开工稿",
  archive: "整理",
  explain: "总结与解释",
  ruling: "裁定与解释",
  vote: "表决",
  draft: "起草",
};
const number = (n) => (Number.isFinite(n) ? n.toLocaleString("zh-CN") : "—");
const components = {
  history: "聊天历史",
  brief: "开工稿与修订差异",
  work: "工作台",
  project: "关联项目",
  fixedMemory: "固定记忆",
  topicMemory: "按需记忆与进展",
  memory: "记忆合计（旧记录）",
  materials: "文档库",
  knowledge: "知识库",
};
const measuredPair = (t) =>
  Number.isFinite(t?.input) &&
  Number.isFinite(t?.cached) &&
  !t.cacheIncomplete &&
  t.cached >= 0 &&
  t.input >= t.cached;
const modelName = (call) => call.displayModel || call.model || "未记录型号";
const callName = (row) =>
  row.task
    ? "开工 #" + row.task
    : (actions[row.action] || row.action) + (row.message ? " #" + row.message : "");
function quotaText(row) {
  return Object.entries(row.quota || {})
    .map(([key, pair]) => `${key === "5h" ? "5 小时" : "每周"} ${number(pair[0])}% → ${number(pair[1])}%`)
    .join(" · ");
}

function usageRow(row, focus) {
  const t = row.tokens || {};
  const name = callName(row);
  const context = [];
  if (row.chars != null) context.push(`提示正文 ${number(row.chars)} 字符`);
  for (const [key, label] of Object.entries(components))
    if (row[key]) context.push(`${label} ${number(row[key])}`);
  if (row.outputChars != null) context.push(`回答 ${number(row.outputChars)} 字符`);
  return `<details class="usage-row" ${focus && row.message === focus ? "open" : ""}>
    <summary>
      <span class="usage-call"><b>${esc(name)} · ${esc(labels[row.member] || row.member)}</b>
      <small>${esc(time(row.started, true))} · ${esc([row.role, modelName(row), efforts[row.effort] || row.effort].filter(Boolean).join(" · "))}${row.finished === false ? " · 中断" : ""}</small></span>
      <span>${number(t.input)}</span><span>${number(t.cached)}</span><span>${number(t.output)}</span>
      <small>${row.chars != null ? number(row.chars) + " 字符" : ""}${quotaText(row) ? "　" + esc(quotaText(row)) : ""}</small>
    </summary>
    <div class="usage-more">
      ${context.length ? `<p>${context.join(" · ")}</p>` : ""}
      ${measuredPair(t) ? `<p>未缓存输入 ${number(t.input - t.cached)}${t.input ? " · 缓存占比 " + Math.round((1000 * t.cached) / t.input) / 10 + "%" : ""}${t.reasoning != null ? " · 输出中含推理 " + number(t.reasoning) : ""}</p>` : ""}
      ${t.requests ? `<p>${t.requests} 次模型请求 · 首次输入 ${number(t.firstInput)} → 末次 ${number(t.lastInput)} token</p>` : ""}
      ${row.duration ? `<p>耗时 ${number(Math.round(row.duration))} 秒</p>` : ""}
      ${row.source === "local" ? "<small>来自本机 Codex 该次开工记录</small>" : row.legacy ? "<small>来自原有上下文回执</small>" : ""}
      ${row.message ? `<button class="ghost" data-do="locate" data-id="${row.message}">定位消息 #${row.message}</button>` : ""}
      ${row.task ? `<button class="ghost" data-do="task" data-id="${row.task}">查看开工 #${row.task}</button>` : ""}
      ${row.canHandoff ? `<div class="handoff"><small>原会话末次输入已达 ${number(t.lastInput)} token。下次发放时可以用摘要交接，另开任务并重新核对权限。</small><button type="button" data-preview-handoff="${row.task}" aria-expanded="false">预览交接摘要</button><div hidden class="raw"></div></div>` : ""}
    </div>
  </details>`;
}

export async function usagePanel(data, request, open, member = "", focus = 0) {
  const room = data.room;
  open(
    "用量统计",
    `<section id="usagePanel"><div class="usage-tools">
    <select id="usagePeriod" aria-label="统计范围"><option value="0">今天</option><option value="7">近 7 天</option><option value="-1">最近 500 条</option></select>
    <select id="usageMember" aria-label="按成员筛选"><option value="">全部成员</option>${["codex", "agy", "claude"].map((k) => `<option value="${k}">${esc(labels[k])}</option>`).join("")}</select>
    <select id="usageModel" aria-label="按模型筛选"><option value="">全部模型</option></select>
    <select id="usageAction" aria-label="按用途筛选"><option value="">全部用途</option><option value="chat">讨论</option><option value="execute">开工</option><option value="other">其他调用</option></select>
    </div><div id="usageBody" role="status">正在读取${esc(room.name)}的用量…</div></section>`,
    true,
  );
  const box = $("usageBody"),
    period = select("usagePeriod"),
    who = select("usageMember"),
    model = select("usageModel"),
    kind = select("usageAction");
  if (member) who.value = member;
  if (focus) period.value = "-1";
  const { calls } = await request(`/api/rooms/${room.id}/usage`);
  if (!box.isConnected) return;
  const namesById = new Map();
  for (const r of calls) {
    if (r.model && (!namesById.has(r.model.toLowerCase()) || r.model !== r.model.toLowerCase()))
      namesById.set(r.model.toLowerCase(), r.model);
  }
  for (const r of calls) {
    const models = data.providers?.[r.member]?.models || [];
    const known = models.find((m) => m.id === r.model || Object.values(m.variants || {}).includes(r.model));
    r.displayModel = known?.label || namesById.get(r.model?.toLowerCase());
    r.canHandoff =
      r.task &&
      r.member === "codex" &&
      r.tokens?.lastInput >= 100000 &&
      data.messages.some((m) => m.id === r.task && m.kind === "task" && m.state === "returned");
  }
  box.onclick = async (event) => {
    if (!(event.target instanceof Element)) return;
    const button = event.target.closest("[data-preview-handoff]");
    if (!(button instanceof HTMLButtonElement)) return;
    const preview = button.nextElementSibling;
    if (!(preview instanceof HTMLElement)) return;
    if (preview.hidden && !preview.dataset.ready) {
      button.disabled = true;
      button.textContent = "正在读取…";
      try {
        const result = await request(
          `/api/rooms/${room.id}/tasks/${button.dataset.previewHandoff}/handoff`,
        );
        preview.textContent = result.body;
        preview.dataset.ready = "1";
      } catch (e) {
        preview.textContent = e.message;
      } finally {
        button.disabled = false;
      }
    }
    preview.hidden = !preview.hidden;
    button.textContent = preview.hidden ? "预览交接摘要" : "收起摘要";
    button.setAttribute("aria-expanded", String(!preview.hidden));
  };
  function populate() {
    const current = model.value;
    const names = [
      ...new Set(calls.filter((c) => !who.value || who.value === c.member).map(modelName)),
    ].sort();
    model.innerHTML =
      option("", "全部模型", !names.includes(current)) +
      names.map((name) => option(name, name, current === name)).join("");
  }
  populate();
  if (!focus && !calls.some((c) => c.started * 1000 >= new Date().setHours(0, 0, 0, 0)))
    period.value = "-1";
  function render() {
    const days = Number(period.value);
    const since =
      days < 0 ? 0 : days === 0 ? new Date().setHours(0, 0, 0, 0) : Date.now() - days * 86400000;
    const rows = calls.filter(
      (c) =>
        c.started * 1000 >= since &&
        (!who.value || who.value === c.member) &&
        (!model.value || modelName(c) === model.value) &&
        (!kind.value || kind.value === (["chat", "execute"].includes(c.action) ? c.action : "other")),
    );
    if (!rows.length) {
      box.textContent = "此范围内暂无调用记录";
      return;
    }
    const sum = (k) => {
      const nums = rows.map((r) => r.tokens?.[k]).filter(Number.isFinite);
      return nums.length ? number(nums.reduce((a, b) => a + b, 0)) : "—";
    };
    const measured = rows.filter((r) => Number.isFinite(r.tokens?.input)).length;
    const pairs = rows.filter((r) => measuredPair(r.tokens));
    const counted = pairs.reduce((n, r) => n + r.tokens.input, 0);
    const hits = pairs.reduce((n, r) => n + r.tokens.cached, 0);
    const amount = (r) => r.tokens.input - r.tokens.cached;
    const largest = pairs.reduce((best, r) => (!best || amount(r) > amount(best) ? r : best), null);
    const chars = rows.map((r) => r.chars).filter(Number.isFinite);
    const total = chars.reduce((a, b) => a + b, 0);
    const parts = Object.entries(components)
      .map(([k, label]) => ({
        key: k,
        label,
        total: rows.reduce((s, r) => s + (Number.isFinite(r.chars) && Number.isFinite(r[k]) ? r[k] : 0), 0),
      }))
      .filter((p) => p.total > 0);
    parts.push({
      label: "其余及未分项",
      key: "other",
      total: Math.max(0, total - parts.reduce((a, p) => a + p.total, 0)),
    });
    box.innerHTML = `<div class="usage-totals">
    ${[
      ["记录", number(rows.length)],
      ["输入 token", sum("input")],
      ["其中缓存", pairs.length ? number(hits) : "—"],
      ["输出 token", sum("output")],
    ]
      .map(([label, n]) => `<div><small>${label}</small><b>${n}</b></div>`)
      .join("")}
    </div>
    ${
      pairs.length
        ? `<div class="cache-usage"><b>未缓存输入 ${number(counted - hits)} token${counted ? " · 缓存占比 " + ((100 * hits) / counted).toFixed(1) + "%" : ""}</b><small>仅统计同时有输入和缓存读数的 ${pairs.length} 条，共 ${rows.length} 条记录</small>
    ${pairs.length > 1 && largest && amount(largest) > 0 ? `<button id="largestUsage">未缓存输入最多 · ${esc(callName(largest))} · ${number(amount(largest))} token ›</button>` : ""}
    </div>`
        : ""
    }
    ${
      total
        ? `<section class="usage-meter"><b>提示正文 · ${number(total)} 字符</b>
        <div class="usage-stack">${parts.map((p) => `<i data-part="${p.key}" style="flex:${p.total}"></i>`).join("")}</div>
        <div class="usage-key">${parts.map((p) => `<span data-part="${p.key}">${p.label} ${number(p.total)}</span>`).join("")}</div></section>`
        : ""
    }
    <small>${measured} 条记录了输入 token，${chars.length} 条记录了提示正文。「—」表示未返回。账户额度变化可能含其他任务的消耗。</small>
    <div class="usage-heading"><b>${esc(room.name)}</b><span>输入</span><span>缓存</span><span>输出</span></div>
    <div id="usageRows"></div>`;
    const list = $("usageRows");
    let end = 0;
    function more() {
      const start = end;
      end = Math.min(rows.length, end + 40);
      list.insertAdjacentHTML(
        "beforeend",
        rows
          .slice(start, end)
          .map((r) => usageRow(r, focus))
          .join(""),
      );
      if (end < rows.length) {
        const button = document.createElement("button");
        button.textContent = "显示更多";
        button.onclick = () => {
          button.remove();
          more();
        };
        list.append(button);
      }
    }
    more();
    function reveal(target) {
      if (target < 0) return;
      while (end <= target) {
        list.querySelector(":scope > button")?.remove();
        more();
      }
      const node = list.querySelectorAll(".usage-row")[target];
      if (node instanceof HTMLDetailsElement) node.open = true;
      node?.scrollIntoView({ block: "center" });
    }
    if (focus) reveal(rows.findIndex((r) => r.message === focus));
    $("largestUsage")?.addEventListener("click", () => reveal(rows.indexOf(largest)));
  }
  for (const picker of [period, who, model, kind])
    picker.onchange = () => {
      focus = 0;
      if (picker === who) populate();
      render();
    };
  render();
}
