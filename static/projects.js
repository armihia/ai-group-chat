import { $, area, avatar, dialog, esc, icon, input, labels, option, select } from "./ui.js";
import { projectPicker } from "./project-picker.js";

const participants = ["codex", "agy", "claude"];
const provider = (name) => (name === "codex" ? "codex" : "agy");
const key = (path) =>
  path.trim().replace(/^"|"$/g, "").replaceAll("\\", "/").replace(/\/+$/, "").toLowerCase();
const titleFor = (name, row) => labels[name] + " · " + (row.name || "未命名项目");

export function projectSetup({ data, post, load, toast, open, end, btn, footer }) {
  const picker = projectPicker({ data, post, load, toast, open, end });
  let name = "",
    room = "",
    mode = "independent",
    common = "",
    derivedFrom = "",
    picks = {},
    paths = {},
    catalog,
    confirmed;
  let sequence = 0;
  let includeFiles = true,
    includeHistory = true,
    share = true;
  const isCC = (member) => !!room && member === "claude" && data().room.settings.claude_channel === "cc";
  const rows = (member) => (isCC(member) ? [] : catalog?.[provider(member)] || []);
  function start(current = false) {
    sequence++;
    const state = data(),
      cfg = state.room.settings;
    name = current ? state.room.name : "";
    room = current ? state.room.id : "";
    includeFiles = !current || cfg.project_files !== false;
    includeHistory = !current || cfg.project_history !== false;
    share = !current || cfg.mode !== "paired" || !!cfg.project_shared;
    mode = current ? "linked" : "independent";
    common = "";
    derivedFrom = "";
    paths = {};
    picks = { codex: "auto", agy: "auto", claude: "inherit" };
    catalog = null;
    if (current && cfg.reference) {
      common = state.projects.find((p) => p.id === cfg.reference.project)?.path || "";
      for (const member of ["codex", "agy"]) {
        paths[member] = common;
        picks[member] = cfg.reference[member] || "auto";
      }
    }
    if (current && cfg.mode === "paired") {
      for (const m of participants) {
        const local = state.projects.find((p) => p.id === cfg[m + "_project"]);
        if (!local) continue;
        paths[m] = local.path;
        if (m === "codex") common = local.path;
        picks[m] = isCC(m) ? "custom" : cfg.native?.[m]?.id || "custom";
      }
    }
    return current ? show() : picker({ dataset: { do: "new" } });
  }
  const selected = (m) => rows(m).find((r) => r.id === picks[m] && key(r.path) === key(paths[m] || ""));
  function chosen(m) {
    return selected(m)?.path || (picks[m] === "custom" ? paths[m] : common) || "";
  }
  function member(m) {
    const items = rows(m);
    const current = selected(m);
    const options = [
      m === "claude" ? option("inherit", "与 Antigravity 共用项目", picks[m] === "inherit") : "",
      option("auto", "根据上方文件夹自动匹配", picks[m] === "auto"),
      option("custom", "另选文件夹，缺少时新建", picks[m] === "custom"),
      ...items.map((r, i) => {
        const duplicate = items.some((other) => other.id !== r.id && key(other.path) === key(r.path));
        return option(
          String(i),
          r.name +
            (duplicate ? " [" + r.id.slice(0, 8) + "]" : "") +
            "  ·  " +
            r.path +
            (r.available ? "" : "（目录不存在）"),
          current === r,
        );
      }),
    ];
    return `<div class="binding">
      <div class="row">${avatar(m)}<strong>${labels[m]}</strong><small id="flag-${m}" class="toRight"></small></div>
      <select id="native-${m}" aria-label="${labels[m]} 的项目">${options.join("")}</select>
      <div class="row" id="own-${m}" ${picks[m] === "custom" ? "" : "hidden"}>
        <input class="field" id="folder-${m}" aria-label="${labels[m]} 的文件夹" list="projectFolders" placeholder="已有或新建的文件夹路径" value="${esc(paths[m] || "")}">
        ${btn("chooseFolder", "浏览", "ghost", `data-name="${m}"`)}
      </div>
      <small class="binding-path" id="match-${m}"></small>
    </div>`;
  }
  function update() {
    for (const m of participants) {
      const flag = $("flag-" + m),
        hint = $("match-" + m),
        manual = selected(m);
      const inherit = picks[m] === "inherit";
      const path = chosen(inherit ? "agy" : m);
      const matches = path ? rows(m).filter((p) => key(p.path) === key(path)) : [];
      const match = manual || (matches.length === 1 ? matches[0] : null);
      const ambiguous = !manual && matches.length > 1;
      flag.textContent = inherit
        ? "跟随 Antigravity"
        : !path
          ? "待选择"
          : ambiguous
            ? "请选择同目录项目"
            : match
              ? match.available
                ? "已有项目"
                : "目录不存在"
              : "待核对";
      flag.classList.toggle("found", !!match?.available && !inherit);
      hint.textContent = inherit
        ? ""
        : match
          ? match.name + " · " + match.path
          : ambiguous
            ? "同一文件夹有多个项目，请展开列表选择。"
            : path
              ? isCC(m)
                ? "Claude Code 使用此文件夹。"
                : "未匹配到已有项目，将在核对时检查是否需要新建。"
              : "";
      hint.hidden = !hint.textContent;
    }
  }
  function refreshSelectors() {
    $("bindings").innerHTML = participants.map(member).join("");
    for (const m of participants) {
      select("native-" + m).onchange = () => {
        const option = select("native-" + m).value;
        const pick = rows(m)[Number(option)];
        if (pick) {
          if (!common || derivedFrom === m) {
            common = pick.path;
            derivedFrom = m;
            input("primaryPath").value = common;
          }
          paths[m] = pick.path;
          picks[m] = pick.id;
        } else {
          picks[m] = option;
          if (option === "custom" && !paths[m]) {
            paths[m] = common;
            input("folder-" + m).value = common;
          }
        }
        $("own-" + m).hidden = option !== "custom";
        update();
      };
      input("folder-" + m).oninput = () => {
        paths[m] = input("folder-" + m).value;
        update();
      };
    }
    update();
  }
  async function show() {
    const step = ++sequence,
      linked = mode === "linked";
    open(
      room ? "关联现有讨论" : "新建讨论",
      `
      ${
        room
          ? ""
          : `<label>讨论名称<input id="roomTitle" class="field" maxlength="60" placeholder="可留空" value="${esc(name)}"></label>
        <div class="choice">${btn("newIndependent", "独立讨论", linked ? "" : "picked")}${btn("newLinked", "关联项目", linked ? "picked" : "")}</div>`
      }
      ${
        linked
          ? `<label>项目文件夹<div class="row">
        <input class="field" id="primaryPath" list="projectFolders" placeholder="粘贴完整路径，或直接在下方选已有项目" value="${esc(common)}">
        ${btn("chooseFolder", "浏览", "ghost")}</div></label>
        <datalist id="projectFolders"></datalist>
        <div class="row"><small id="catalogStatus">正在读取本机的 Codex 和 Antigravity 项目…</small>${btn("refreshCatalog", icon("refresh") + "刷新", "toRight")}</div>
        <div id="bindings"></div>
        <p>下一步选择共享范围。确认后才会补建项目或文件夹。</p>
        ${footer("previewSetup", "核对项目")}`
          : `<p>之后可在设置中关联项目，或直接交付开工文档。</p>${footer("makeRoom", "创建讨论")}`
      }`,
      linked,
    );
    if (!linked) {
      input("roomTitle").focus();
      return;
    }
    input("primaryPath").oninput = () => {
      common = input("primaryPath").value;
      derivedFrom = "";
      if ($("bindings")?.children.length) update();
    };
    const button = dialog().querySelector('button[data-do="previewSetup"]');
    if (!(button instanceof HTMLButtonElement)) return;
    button.disabled = true;
    if (!catalog) {
      const r = await post("/api/projects/catalog", {}, false);
      if (!dialog().open || step !== sequence || !$("bindings")) return;
      catalog = r;
    }
    const errors = Object.entries(catalog.errors || {});
    $("catalogStatus").textContent = errors.length
      ? errors.map(([k, v]) => labels[k] + " 读取失败，" + v).join("。")
      : `已读取 ${catalog.codex.length} 个 Codex 目录、${catalog.agy.length} 个 Antigravity 目录`;
    if (errors.length) return;
    const unique = new Map();
    for (const p of [...catalog.codex, ...catalog.agy, ...data().projects]) {
      if (p.available !== false) unique.set(key(p.path), p);
    }
    $("projectFolders").innerHTML = [...unique.values()].map((r) => option(r.path, r.name, false)).join("");
    for (const m of participants) {
      if (!["auto", "inherit", "custom"].includes(picks[m]) && !selected(m)) {
        picks[m] = "custom";
        toast("原来的项目已变化，请重新核对文件夹");
      }
    }
    refreshSelectors();
    button.disabled = false;
  }
  async function preview() {
    const request = { name, room };
    for (const m of participants) {
      if (picks[m] === "inherit") continue;
      const path = chosen(m).trim();
      if (!path) throw new Error("请填写项目文件夹，或为 " + labels[m] + " 选择已有项目");
      request[m] = { path, id: selected(m)?.id || "" };
    }
    const step = ++sequence;
    const plan = await post("/api/projects/preview", request, false);
    if (step !== sequence || !dialog().open || !$("bindings")) return;
    confirmed = { room, name };
    const summaries = Object.keys(plan)
      .map((m) => {
        const row = plan[m];
        confirmed[m] = { id: row.id, path: row.path };
        const shared = m === "claude" && !row.id && row.path === plan.agy.path;
        return `<div class="chunk"><div class="row"><b>${esc(titleFor(m, row))}</b>
        <strong>${row.local ? (row.available ? "使用本地文件夹" : "新建文件夹") : shared ? "与 Antigravity 共用" : row.id ? "连接已有项目" : row.available ? "新建项目" : "新建文件夹和项目"}</strong></div>
        <p>${esc(row.path)}</p>${row.id ? `<small>项目 ID · ${esc(row.id)}</small>` : ""}</div>`;
      })
      .join("");
    open(
      "核对项目关联",
      `<div>${summaries}</div>
      ${plan.claude ? "" : "<p>Claude 与 Antigravity 共用项目。</p>"}
      <div class="project-policy">
        <label>检索项目文档和源码<input type="checkbox" id="linkFiles" ${includeFiles ? "checked" : ""}></label>
        <label>参考项目历史对话<input type="checkbox" id="linkHistory" ${includeHistory ? "checked" : ""}></label>
        <label>让全体成员共享以上来源<input type="checkbox" id="linkShared" ${share ? "checked" : ""}></label>
      </div>
      <small>开启后，成员能查阅彼此的项目资料。关闭后各自只读自己的项目。</small>
      <p>${room ? "本讨论的已有公开历史和后续消息" : "新讨论的公开消息"}将同步到所选项目的讨论目录。本次不会启动模型或交付任务。</p>
      ${footer("connectSetup", room ? "确认关联" : "确认并创建讨论", btn("editSetup", "返回修改"))}`,
      true,
    );
    input("linkFiles").onchange = () => (includeFiles = input("linkFiles").checked);
    input("linkHistory").onchange = () => (includeHistory = input("linkHistory").checked);
    input("linkShared").onchange = () => (share = input("linkShared").checked);
  }
  async function finish(request) {
    const result = await request;
    end();
    await load(result.id);
    area("draft").focus();
  }
  async function handle(b) {
    const { do: key, name: who } = b.dataset;
    if (key.startsWith("pick")) return picker(b);
    if (input("roomTitle")) name = input("roomTitle").value.trim();
    switch (key) {
      case "new":
        return start(false);
      case "linkRoom":
        return start(true);
      case "newIndependent":
        mode = "independent";
        return show();
      case "newLinked":
        mode = "linked";
        return show();
      case "refreshCatalog":
        catalog = null;
        return show();
      case "makeRoom":
      case "makeTemporary":
        return finish(
          post("/api/rooms", { ...(name ? { name } : {}), temporary: key === "makeTemporary" }, false),
        );
      case "previewSetup":
        return preview();
      case "editSetup":
        return show();
      case "connectSetup":
        b.disabled = true;
        const label = b.textContent;
        b.textContent = "正在关联…";
        try {
          await finish(
            post(
              "/api/projects/connect",
              {
                ...confirmed,
                project_files: includeFiles,
                project_history: includeHistory,
                project_shared: share,
              },
              false,
            ),
          );
        } finally {
          b.disabled = false;
          b.textContent = label;
        }
        return;
      case "chooseFolder": {
        const inputBox = input(who ? "folder-" + who : "primaryPath");
        const result = await post("/api/browse", {}, false);
        if (result.path && inputBox.isConnected) {
          inputBox.value = result.path;
          inputBox.dispatchEvent(new Event("input"));
        }
      }
    }
  }
  return handle;
}
