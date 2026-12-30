import {
  $,
  area,
  input,
  dialog,
  agents,
  reason,
  labels,
  avatar,
  esc,
  icon,
  option,
  select,
  time,
  download,
} from "./ui.js";

const examples = {
  shared:
    "有自信地表达独立判断，不因多数人赞同或用户质疑就盲从。给出最关键的依据，有新证据时坦率修正，不确定处说明如何验证。",
  agy: "作为建筑师，大胆发散，天马行空地提出备选方案。可以质疑一切前提，先说值得探索的新可能，再指出什么证据会推翻它。无需负责执行。",
  codex:
    "从工程可行性出发，指出关键依赖、代价、风险和最小可验证方案。发现不切实际之处要直说，也要说明怎样才能实现。讨论阶段不要动手执行。",
  claude:
    "作为独立评审，检查概念、证据和推论是否对得上。优先指出被忽略的反例，有依据时也可以明确支持原方案。",
};
const states = {
  pending: "待表决",
  active: "生效中",
  previous: "曾生效",
  dismissed: "已撤回",
  stale: "已过期",
  rejected: "未通过",
  revised: "已修订",
};

import { modelPicker, modelMap, bindMemberModel } from "./model-picker.js";

export function discussion({ data, job, post, save, load, toast, btn, footer, open, end }) {
  let scope = "room";
  const charter = () => (scope === "room" ? data().roomCharter : data().charter);
  const scopeName = () => (scope === "room" ? "本讨论室约定" : "全局约定");
  const lookup = (id) =>
    [...data().roomCharter.versions, ...data().charter.versions].find((v) => v.id === Number(id));
  const voters = () => ["user", ...agents];
  const busyVote = () => Object.values(data().jobs).find((j) => j.action === "vote");
  const nameList = () => agents.map((m) => labels[m]).join("、");
  function watchPanel() {
    const current = data().room.settings.watch;
    open(
      "自动旁听",
      `
      <p>勾选允许旁听的成员。发言期间按下面的间隔轮流查看新增的公开内容，有重要疑点才发言。</p>
      <div class="observer-list">${agents.map((m) => `<div class="actor-choice"><label><input type="checkbox" value="${m}" ${current.members.includes(m) ? "checked" : ""}>${avatar(m)}${esc(labels[m])}<small class="toRight">${esc(reason(m))}</small></label>${modelPicker(data(), m, "watch-model-" + m, current.models?.[m], labels[m] + " 旁听模型")}</div>`).join("")}</div>
      <div class="two-fields">
      <label>每隔多少秒查看一次<input class="field" id="seconds" type="number" min="2" max="300" value="${current.interval}"></label>
      <label>每轮最多查看几次<input class="field" id="checkLimit" type="number" min="1" max="20" value="${current.limit}"></label></div>
      <p>每次只调用一位，保持沉默也会使用额度。每次主讲最多插入一条旁听意见，不打断主讲。取消全部勾选即可关闭。</p>
      ${footer("saveWatch", "保存", btn("watchOff", "全部关闭"))}`,
    );
  }
  function stylePanel() {
    open(
      "风格指导",
      `<p>你可以直接修改。所有讨论室共用，从下一次发言开始生效。个人指导只发给对应成员，不改变讨论约定、投票或执行权限。</p>
    <div class="style-list">${["shared", ...agents]
      .map(
        (m) => `<div><div class="row">
      <label for="guide-${m}">${m === "shared" ? "全体成员" : esc(labels[m])}</label>
      ${examples[m] ? btn("sampleStyle", "填入示例", "toRight", `data-name="${m}"`) : ""}</div>
      <textarea id="guide-${m}" class="field" rows="2" maxlength="4000" placeholder="${m === "shared" ? "例如，独立判断，有依据再改口" : "写下你希望这位成员从什么角度发言"}">${esc(data().styles[m] || "")}</textarea></div>`,
      )
      .join("")}</div>
    ${footer("saveStyles", "保存风格")}`,
      true,
    );
  }
  function policy() {
    const current = charter().current;
    const list = charter().versions;
    const pending = list.filter((v) => v.status === "pending");
    const tabs = [
      ["room", "本讨论室", data().roomCharter],
      ["global", "全局", data().charter],
    ]
      .map(([key, label, c]) => {
        const n = c.versions.filter((v) => v.status === "pending").length;
        return btn(
          "charterScope",
          label + (n ? " · " + n + " 待表决" : ""),
          scope === key ? "picked" : "",
          "data-name=" + key,
        );
      })
      .join("");
    function item(v) {
      return btn(
        "proposal",
        `<span>#${v.id} · ${labels[v.author]} · ${states[v.status]}
          <small class="ell">${esc(v.body.slice(0, 50))}</small></span>${icon("right")}`,
        "ghost",
        `data-id="${v.id}"`,
      );
    }
    open(
      "讨论约定",
      `<div class="choice" id="charterScopes">${tabs}</div>
      <p>${scope === "room" ? "仅本讨论室生效。可保存项目原则和讨论共识，点名、回复时也会遵守。" : "适用于所有讨论室。请保留通用要求，将项目内容放在本讨论室约定里。"}每次改动都需要你和 ${nameList()} 对同一份原文明确表示同意。</p>
      ${pending.length ? `<h3>等待处理</h3><div class="list proposal-list">${pending.map(item).join("")}</div>` : ""}
      <div class="row"><h3>现行约定 ${current.id ? "#" + current.id : ""}</h3>${current.body ? btn("downloadRules", icon("download") + "导出", "toRight") : ""}</div>
      <div class="chunk raw">${esc(current.body || "本群尚未通过单独的约定，现有全局约定继续生效。")}</div>
      <div class="actions">${btn("draftRules", "请成员拟定", "ghost", job() ? "disabled" : "")}${btn("editRules", "我来提议", "primary")}</div>
      ${list.length ? `<details><summary>全部提案与表决记录</summary><div class="list proposal-list">${list.map(item).join("")}</div></details>` : ""}`,
      true,
    );
  }
  function editRules(from) {
    const current = charter().current;
    open(
      "提议修改" + scopeName(),
      `<label>修改后的完整约定
       <textarea class="field" id="newRules" rows="11" maxlength="8000" data-base="${current.id}" data-replace="${from?.status === "pending" ? from.id : 0}">${esc(from?.body || current.body)}</textarea></label>
       <p>提交后先核对原文，再决定是否征询大家。修订会创建新提案，原来的票不沿用。</p>
       ${footer("propose", "提交提案")}`,
      true,
    );
  }
  function showDraft() {
    open(
      "请成员拟定" + scopeName(),
      `<div class="two-fields"><label>由谁起草<select id="drafter">${agents
        .filter((m) => !reason(m))
        .map((m) => option(m, labels[m], false))
        .join("")}</select></label>
    <label>模型${modelPicker(data(), agents.find((m) => !reason(m)) || "codex", "draftModel", "", "起草模型")}</label></div>
    <label>希望怎样调整<textarea id="direction" maxlength="4000" class="field" placeholder="可以留空，让它根据当前讨论提出修改建议。"></textarea></label>
    <p>只生成待表决提案。${scope === "room" ? "允许纳入本群的项目原则，其他讨论室不会收到。" : "不要加入具体项目内容。"}</p>
    ${footer("requestDraft", "请它起草")}`,
    );
    bindMemberModel(data, "drafter", "draftModel");
  }
  function showProposal(id) {
    const v = lookup(id);
    if (!v) return policy();
    scope = v.room ? "room" : "global";
    const busy = busyVote();
    const missing = agents.filter((m) => !v.votes[m]).length;
    const actions =
      v.status === "pending"
        ? `${btn("dismissRules", "撤回", "danger", busy?.proposal === v.id ? "disabled" : "")}${btn("editRules", "修订", "ghost", `data-id="${v.id}" ${busy?.proposal === v.id ? "disabled" : ""}`)}
      ${btn("approveRules", busy?.proposal === v.id ? "正在表决" : v.votes.user ? `重试未计票成员（${missing}）` : `我同意，征询 ${missing} 位成员`, "primary", job() || busy ? "disabled" : "")}`
        : btn("editRules", "以此为基础重新提议", "ghost", `data-id="${v.id}"`);
    open(
      scopeName() + " · 提案 #" + v.id,
      `<div class="row"><span id="ruleView" data-id="${v.id}">${labels[v.author]} · ${time(v.created, true)}</span><strong class="toRight">${states[v.status]}</strong></div>
      <div class="chunk raw policy-body">${esc(v.body)}</div>
      ${v.status === "pending" ? `<details><summary>对照现行约定</summary><p class="raw">${esc(charter().current.body)}</p></details>` : ""}
      <div class="vote-list">${voters()
        .map((m) => {
          const vote = v.votes[m];
          return `<div class="ballot">${avatar(m)}<b>${labels[m]}</b>
          <span class="${vote?.agree ? "yes" : vote ? "no" : ""}">${vote ? (vote.agree ? "同意" : "反对") : busy?.proposal === v.id && busy.main.name === m ? "审议中" : esc(reason(m) || "未计票")}</span>
          ${vote && m !== "user" ? `<p>${esc(vote.reason)}</p>` : ""}</div>`;
        })
        .join("")}</div>
      ${v.status === "pending" ? "<p>每位 AI 单独调用一次。弃权、报错、缺席均不算同意，有反对票时原约定继续生效。</p>" : ""}
      <div class="actions">${btn("charterScope", "全部约定", "", "data-name=" + scope)}${actions}</div>`,
      true,
    );
  }
  function refresh() {
    const current = $("ruleView");
    if (dialog().open && current) showProposal(current.dataset.id);
  }
  async function handle(b) {
    const { do: key, id, name } = b.dataset;
    switch (key) {
      case "watch":
        return watchPanel();
      case "watchOff":
        for (const field of dialog().querySelectorAll("input[type=checkbox]"))
          if (field instanceof HTMLInputElement) field.checked = false;
        return;
      case "saveWatch": {
        const members = Array.from(dialog().querySelectorAll("input:checked"), (el) =>
          el.getAttribute("value"),
        );
        for (const id of ["seconds", "checkLimit"])
          if (!input(id).value || !input(id).reportValidity()) throw new Error("请输入范围内的整数");
        await save({
          watch: {
            members,
            models: modelMap(agents, "watch-model-"),
            interval: Number(input("seconds").value),
            limit: Number(input("checkLimit").value),
          },
        });
        end();
        toast(members.length ? "已更新旁听设置" : "自动旁听已关闭");
        return;
      }
      case "styles":
        return stylePanel();
      case "sampleStyle": {
        const field = area("guide-" + name);
        if (!field.value.includes(examples[name]))
          field.value = (field.value.trim() + "\n" + examples[name]).trim();
        field.focus();
        return;
      }
      case "saveStyles": {
        const values = Object.fromEntries(["shared", ...agents].map((k) => [k, area("guide-" + k).value]));
        await post("/api/styles", { values });
        end();
        toast("风格已保存，下次发言开始使用");
        return;
      }
      case "rules":
        scope = "room";
        return policy();
      case "charterScope":
        scope = name;
        return policy();
      case "downloadRules":
        return download(scopeName(), charter().current.body);
      case "editRules":
        return editRules(id ? lookup(id) : null);
      case "draftRules":
        return showDraft();
      case "requestDraft":
        await post("/charter/draft", {
          scope,
          member: select("drafter").value,
          model: select("draftModel").value,
          instruction: area("direction").value,
        });
        end();
        return;
      case "propose": {
        const field = area("newRules");
        const result = await post("/charter", {
          scope,
          base: Number(field.dataset.base),
          replace: Number(field.dataset.replace),
          body: field.value,
        });
        if (!lookup(result.id)) await load();
        return showProposal(result.id);
      }
      case "proposal":
        return showProposal(id);
      case "dismissRules":
      case "approveRules": {
        const pid = $("ruleView").dataset.id;
        await post("/charter/" + pid + (key === "approveRules" ? "/approve" : "/dismiss"));
        return showProposal(pid);
      }
    }
  }
  return { handle, refresh, showProposal };
}
