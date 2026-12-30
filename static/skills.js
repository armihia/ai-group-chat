import { $, agents, area, dialog, esc, icon, input, labels, option, select } from "./ui.js";
const modes = { off: "关闭", named: "点名", auto: "自动", always: "必用" };
export function skillPanel({ data, open, post, btn, end, toast }) {
  let catalog = [],
    room = "",
    current,
    filter = "",
    search = "";
  function policy(item) {
    if (item.policy) return item.policy;
    const chat = {},
      work = {};
    for (const member of agents) {
      const provider = member === "claude" ? data().room.settings.claude_channel : member;
      chat[member] = ["common", "mine", provider].includes(item.owner) ? "named" : "off";
      work[member] = "off";
    }
    return { key: item.key, chat, work };
  }
  function list() {
    const items = catalog
      .map((s, i) => ({ ...s, i }))
      .filter(
        (s) =>
          (!filter || s.owner === filter || (filter === "set" && s.policy)) &&
          (s.name + " " + s.source + " " + s.description).toLowerCase().includes(search.toLowerCase()),
      );
    $("skillRows").innerHTML =
      items
        .map((s) => {
          const active = agents.filter((m) => policy(s).chat[m] !== "off");
          const summary =
            active.length === agents.length
              ? "全体可用"
              : active.map((m) => labels[m]).join("、") || "讨论关闭";
          return `<button data-do="skillOpen" data-id="${s.i}" class="skill-row"><span><b>${esc(s.name)}</b><small>${esc(s.source)}</small></span>
      <span class="skill-desc">${esc(s.description)}</span><span class="skill-end">${esc(summary)}${icon("right")}</span></button>`;
        })
        .join("") || "<p>没有匹配的技能</p>";
  }
  function show() {
    open(
      "技能管理",
      `<div class="row skill-tools"><input type="search" class="field" id="skillSearch" placeholder="搜索技能" value="${esc(search)}">
      <select id="skillFilter">${Object.entries({
        "": "所有来源",
        codex: "Codex",
        agy: "Antigravity",
        cc: "Claude Code",
        common: "个人与项目",
        mine: "我的技能",
        set: "已设置",
      })
        .map(([k, v]) => option(k, v, k === filter))
        .join("")}</select>
      ${btn("skillImport", icon("plus") + "导入技能", "ghost")}</div>
      <p>选择技能，分别设置讨论和开工时谁可以使用。</p>
      <div id="skillRows"></div>
      <div class="actions">${btn("skills", "重新扫描", "ghost")}${btn("cancel", "完成", "primary")}</div>`,
      true,
    );
    input("skillSearch").oninput = () => {
      search = input("skillSearch").value;
      list();
    };
    select("skillFilter").onchange = () => {
      filter = select("skillFilter").value;
      list();
    };
    list();
  }
  async function load(key = "") {
    room = data().room.id;
    open("技能管理", '<p id="skillWait">正在读取本机技能目录…</p>');
    const wait = $("skillWait");
    const items = await post("/skills", {}, false);
    if (!wait.isConnected || !dialog().open || room !== data().room.id) return;
    catalog = items;
    if (key) return detail(catalog.find((s) => s.key === key));
    show();
  }
  async function detail(item) {
    current = item;
    if (item.missing)
      return open(
        "技能已失效",
        esc(item.description) + btn("skillReset", "移除这条设置", "ghost") + btn("skillList", "返回"),
      );
    const p = policy(item);
    const choice = (member, scope) =>
      `<select id="${scope}-${member}" aria-label="${labels[member]}${scope === "chat" ? "讨论" : "开工"}技能">${Object.entries(
        modes,
      )
        .filter(([v]) => scope === "chat" || v !== "named")
        .map(([v, label]) => option(v, label, p[scope][member] === v))
        .join("")}</select>`;
    const source = $("skillRows") || $("skillWait");
    const preview = await post("/skills/preview", { key: item.key }, false);
    if (!source?.isConnected || room !== data().room.id || current !== item || !dialog().open) return;
    open(
      item.name,
      `<p>${esc(item.source)} · ${esc(item.description)}</p>
      <div class="assignment-grid"><b>讨论成员</b><b>讨论</b><b>开工</b>
      ${agents.map((n) => `<strong>${labels[n]}</strong>${choice(n, "chat")}${choice(n, "work")}`).join("")}</div>
      <div class="row">${btn("skillShare", "全体共用", "ghost")}${btn("skillOff", "全部关闭", "ghost")}</div>
      <p>点名时在输入框写 /${esc(item.name)} 。「自动」按名称和说明匹配，「必用」每次都提供。「全体共用」将所有成员的讨论设为自动。</p>
      <details class="chunk"><summary>查看 SKILL.md</summary><pre class="skill-preview">${esc(preview.body)}</pre></details>
      <p>只共享技能说明，不共享工具、脚本或登录权限。关闭仅影响 AI群 分派。</p>
      <div class="actions">${btn("skillList", "返回")}${btn("skillUse", "保存并插入", "ghost")}${btn("skillSave", "保存设置", "primary")}</div>`,
      true,
    );
  }
  function add() {
    open(
      "导入个人技能",
      `<label>选择本机 SKILL.md<input type="file" id="skillFile" accept=".md,.txt"/></label>
      <label>调用名称<input class="field" id="skillName" maxlength="100" placeholder="例如 theory-review"></label>
      <label>技能正文<textarea id="skillBody" class="field" rows="10" maxlength="120000" placeholder="也可以直接粘贴 Markdown"></textarea></label>
      <p>仅保存在本群。不要粘贴密钥、令牌或不应分享的资料。</p>
      <div class="actions">${btn("skillList", "返回")}${btn("skillCreate", "导入并设置", "primary")}</div>`,
      true,
    );
    input("skillFile").onchange = async () => {
      const file = input("skillFile").files?.[0];
      if (!file) return;
      const body = await file.text();
      if (!area("skillBody")) return;
      area("skillBody").value = body;
      input("skillName").value =
        body.match(/^name:\s*["']?([\w.-]+)/m)?.[1] || file.name.replace(/\.[^.]+$/, "");
    };
  }
  return async (b) => {
    const { do: key, id } = b.dataset;
    if (key === "skills") {
      filter = search = "";
      return load();
    }
    if (room !== data().room.id) throw new Error("已切换讨论，请重新打开技能设置");
    if (key === "skillList") return show();
    if (key === "skillReset") {
      await post("/skills/settings", { key: current.key, chat: {}, work: {} }, false);
      return load();
    }
    if (key === "skillOpen") return detail(catalog[Number(id)]);
    if (key === "skillImport") return add();
    if (key === "skillCreate") {
      const body = area("skillBody").value.trim(),
        name = input("skillName").value.trim();
      if (!body || body.length > 120000 || !/^[-\p{L}\p{N}_.]{1,100}$/u.test(name))
        throw new Error("请填写有效名称和 1 至 120000 字的技能说明");
      const r = await post("/skills/import", { name, body }, false);
      return load(r.key);
    }
    if (key === "skillShare" || key === "skillOff") {
      for (const n of agents) {
        select("chat-" + n).value = key === "skillShare" ? "auto" : "off";
        if (key === "skillOff") select("work-" + n).value = "off";
      }
      return;
    }
    if (key === "skillSave" || key === "skillUse") {
      const p = { key: current.key, chat: {}, work: {} };
      for (const n of agents)
        for (const scope of ["chat", "work"]) p[scope][n] = select(scope + "-" + n).value;
      if (key === "skillUse" && !agents.some((n) => p.chat[n] !== "off"))
        throw new Error("请为至少一位成员启用讨论技能");
      await post("/skills/settings", p, false);
      current.policy = p;
      if (key === "skillUse") {
        end();
        const draft = area("draft");
        draft.value = (draft.value ? draft.value + " " : "") + "/" + current.name + " ";
        draft.dispatchEvent(new Event("input"));
        draft.focus();
        return;
      }
      show();
      toast("已保存本群技能设置");
    }
  };
}
