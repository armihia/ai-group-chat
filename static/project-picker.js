import { $, area, avatar, dialog, esc, icon, input, labels, option, select, time } from "./ui.js";

const origins = {
  codex: "Codex",
  agy: "Antigravity",
  claude: "Claude · Antigravity",
  cc: "Claude Code",
};

function simpleDate(updated) {
  return updated > 0 ? time(updated, true) : "";
}

function briefPath(path) {
  const parts = path.replaceAll("\\", "/").split("/");
  return path.length > 45 && parts.length > 3 ? parts[0] + "/…/" + parts.slice(-2).join("/") : path;
}

function providerText(row) {
  return (
    [row.codex.length || row.tasks.length ? "Codex" : "", row.agy.length ? "Antigravity" : ""]
      .filter(Boolean)
      .join(" · ") || "本机项目"
  );
}

export function projectPicker({ data, open, post, load, end, toast }) {
  let projects = [],
    tasks = [],
    selected,
    task,
    room = "",
    name = "",
    query = "",
    tab = "projects",
    channel = "codex",
    warnings = [];
  let generation = 0;
  const current = () => data().room.id;
  const rememberTitle = () => {
    if ($("roomTitle")) name = input("roomTitle").value.trim();
  };
  const source = () => ({
    path: selected.path,
    codex: select("pick-codex")?.value || selected.codex[0]?.id || "",
    agy: select("pick-agy")?.value || selected.agy[0]?.id || "",
  });
  const rows = (list, kind) =>
    list
      .map(({ item, n }) => {
        const project = kind === "pickProject";
        return `<button type="button" class="source-pick" data-do="${kind}" data-index="${n}">
      ${project ? `<span class="pick-folder">${icon("folder")}</span>` : avatar(item.member)}
      <span class="pick-info"><b class="ell" title="${esc(project ? item.name : item.title)}">${esc(project ? item.name : item.title)}</b>
      <small class="ell" title="${esc(item.path)}">${esc(project ? briefPath(item.path) : item.folder + " · " + item.id.slice(0, 8))}</small></span>
      <small>${esc(project ? providerText(item) : simpleDate(item.updated))}</small>${icon("right")}
    </button>`;
      })
      .join("");
  function filter() {
    const list = $("sourceList");
    if (!list) return;
    const q = query
      .trim()
      .toLowerCase()
      .replace(/^codex:\/\/threads\//, "")
      .replaceAll("\\", "/");
    const includes = (s) => s.toLowerCase().replaceAll("\\", "/").includes(q);
    const projectRows = projects
      .map((item, n) => ({ item, n }))
      .filter(({ item: p }) =>
        includes([p.name, p.path, ...p.codex.map((r) => r.name), ...p.agy.map((r) => r.name)].join(" ")),
      );
    const recent = tasks
      .map((item, n) => ({ item, n }))
      .filter(({ item: t }) => includes([t.title, t.folder, t.id, t.path].join(" ")));
    const useTask = tab === "tasks" || (q && !projectRows.length && recent.length);
    for (const b of document.querySelectorAll("[data-do=pickTab]")) {
      b.classList.toggle("picked", b.getAttribute("data-name") === (useTask ? "tasks" : "projects"));
      b.setAttribute("aria-pressed", String(b.classList.contains("picked")));
    }
    const html = useTask ? rows(recent, "pickTask") : rows(projectRows, "pickProject");
    if (!html && /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/.test(q)) {
      list.innerHTML = `<button class="pick-one" data-do="pickById" data-id="${q}">${icon("search")}到 Codex 查找这条旧任务</button>`;
      return;
    }
    list.innerHTML =
      html ||
      `<p class="pick-empty">${q ? "没找到匹配项，试试项目名、任务标题或编号。" : useTask ? "还没有可读取的 Codex 任务。" : "还没有找到可用项目。"}</p>`;
    list.scrollTop = 0;
  }
  async function browse(refresh = false) {
    const request = ++generation;
    open(
      room ? "选择项目背景" : "新建讨论",
      `<section class="source-picker">
      ${
        room
          ? ""
          : `<div class="new-choices">
        <button data-do="makeRoom"><span>${icon("chat")}</span><span><b>空白讨论</b><small>保留在讨论列表</small></span></button>
        <button data-do="makeTemporary"><span>${icon("temporary")}</span><span><b>临时讨论</b><small>${data().notifications.archive_on_close ? "退出时归档空闲讨论" : "在列表中单独分组"}</small></span></button>
      </div>
      <input id="roomTitle" maxlength="60" aria-label="讨论名称" class="field" placeholder="讨论名称（选填）" value="${esc(name)}">
      <div class="source-divider"><span>从项目或任务开始</span></div>`
      }
      <div class="pick-tools"><label class="pick-search">${icon("search")}<input type="search" id="sourceQuery" placeholder="项目、任务或 Codex 链接" aria-label="搜索项目、任务或粘贴 Codex 链接" value="${esc(query)}"></label>
      <button data-do="pickRefresh" class="icon" aria-label="刷新项目和任务" title="刷新项目和任务">${icon("refresh")}</button></div>
      <div class="pick-tabs choice" role="group" aria-label="从哪里开始">
        <button data-do="pickTab" data-name="projects" class="${tab === "projects" ? "picked" : ""}">已有项目</button>
        <button data-do="pickTab" data-name="tasks" class="${tab === "tasks" ? "picked" : ""}">最近任务</button>
      </div>
      <div id="sourceList" class="pick-list" aria-live="polite"><p class="pick-empty">正在读取项目和任务…</p></div>
      <small id="sourceNotice"></small>
      </section>
      <div class="actions pick-actions">
      ${!room && !data().webDevice ? '<button data-do="newLinked" title="分别选择或创建成员项目，并同步群聊">长期同步…</button>' : ""}
      <button data-do="cancel" class="ghost">取消</button>
      </div>`,
      true,
    );
    const list = $("sourceList"),
      search = input("sourceQuery");
    search.oninput = () => {
      query = search.value;
      filter();
    };
    search.onkeydown = (e) => {
      if (e.key === "Enter" && !e.isComposing) {
        e.preventDefault();
        const first = list.querySelector("button");
        if (first instanceof HTMLButtonElement) first.click();
      }
    };
    if (!matchMedia("(pointer:coarse)").matches) search.focus();
    if (refresh) {
      try {
        const result = await post("/api/projects/existing", {}, false);
        if (!list.isConnected || !dialog().open || request !== generation) return;
        projects = result.projects;
        warnings = result.warnings;
      } catch (error) {
        if (list.isConnected)
          list.innerHTML = `<p class="pick-empty">${esc(error.message)} · 可刷新重试</p>`;
        return;
      }
    }
    tasks = projects
      .flatMap((p, i) => p.tasks.map((t) => ({ ...t, index: i, folder: p.name })))
      .sort((a, b) => b.updated - a.updated);
    $("sourceNotice").textContent = warnings.join("。");
    filter();
  }
  function choose(project, focus = null) {
    selected = project;
    task = focus;
    const members = data().members || [];
    const role = task?.member;
    const title = task?.title || selected.name;
    const existing =
      !room &&
      task &&
      data().rooms.find(
        (r) =>
          r.sourceTask === task.id &&
          r.sourceChannel === task.source &&
          data().projects.some((p) => p.id === r.sourceProject && p.path === project.path),
      );
    const duplicate = ["codex", "agy"]
      .map((m) => {
        const values = project[m];
        if (values.length < 2 || (task && m !== (task.member === "codex" ? "codex" : "agy"))) return "";
        return `<label>${labels[m]} 此目录有多个项目<select id="pick-${m}" aria-label="${labels[m]} 项目">
         ${option("", "选择要参考的项目", !task?.project)}${values.map((r) => option(r.id, r.name + " · " + r.id.slice(0, 8), m === "codex" && r.id === task?.project)).join("")}
      </select></label>`;
      })
      .join("");
    open(
      task ? "从任务开始" : "从项目开始",
      `<section class="pick-detail">
      <button class="pick-back" data-do="pickBack">${icon("back")}重新选择</button>
      <div class="pick-current">${task ? avatar(role) : `<span class="pick-folder">${icon("folder")}</span>`}
        <div><b>${esc(title)}</b><small>${esc(task ? project.name + " · " + labels[role] + " · " + task.id.slice(0, 8) : providerText(project))}</small><small title="${esc(project.path)}">${esc(briefPath(project.path))}</small></div></div>
      ${existing ? `<button class="pick-one" data-do="pickExistingRoom" data-id="${existing.id}">${icon("resume")}接着上次聊<span class="ell">${esc(existing.name)}</span>${icon("right")}</button>` : ""}
      ${duplicate}
      ${
        task
          ? room
            ? "<small>保留本群当前的发言安排。</small>"
            : `<div><h3>想听谁的意见？</h3>
        <div class="invitees">${members
          .map((m) => {
            const available =
              m.enabled && !m.reason && (m.id !== "claude" || !!data().room.settings.claude.model);
            return `<label><input type="checkbox" data-invite="${m.id}" ${available && m.id !== role ? "checked" : ""} ${available ? "" : "disabled"}>
            ${avatar(m.id)}<b>${labels[m.id]}</b>${available ? "" : `<small>${esc(m.reason || "未就绪")}</small>`}</label>`;
          })
          .join("")}</div>
        <small>每人先说一次，之后可追问或带回原任务。</small></div>`
          : `<button class="pick-one" data-do="pickOne">${icon("chat")}只讨论其中一条任务${icon("right")}</button>`
      }
      <div class="pick-scope">
        <b>成员可查阅的内容</b>
        ${task ? "<small>仅此任务的提问和最终答复</small>" : '<label><input type="checkbox" id="includeHistory" checked>同目录下各成员的旧会话</label>'}
        <label><input type="checkbox" id="includeProjectFiles" checked>项目文档和源码</label>
      </div>
      <label class="temporary-option"><input id="temporaryChoice" type="checkbox" ${(room ? data().room.settings.temporary : !!task) ? "checked" : ""}>设为临时讨论<small>${data().notifications.archive_on_close ? "退出桌面版时自动归档" : "单独列在临时讨论里"}</small></label>
      ${room ? "" : `<input id="roomTitle" maxlength="60" aria-label="讨论名称" class="field" placeholder="${esc(title.slice(0, 60))}" value="${esc(name)}">`}
      <small class="pick-note">成员发言时才会读到所选内容。讨论记录不会写入原项目。</small>
    </section><div class="actions"><button data-do="cancel">取消</button>
       <button class="primary" data-do="pickStart">${room ? "使用这些背景" : existing ? "另开讨论" : "开始讨论"}${icon("right")}</button></div>`,
      true,
    );
  }
  function checkedSource() {
    for (const m of ["codex", "agy"]) {
      if (select("pick-" + m) && !select("pick-" + m).value) {
        select("pick-" + m).focus();
        throw new Error("请先选定 " + labels[m] + " 的项目");
      }
    }
    return source();
  }
  let binding,
    sessionRows = [];
  async function taskList() {
    const request = ++generation;
    open(
      "选择原任务",
      `<div class="source-picker">
      <button class="pick-back" data-do="pickPrevious">${icon("back")}${esc(selected.name)}</button>
      <select aria-label="任务来源" id="taskSource">${Object.entries(origins)
        .map(([k, v]) => option(k, v, k === channel))
        .join("")}</select>
      <input id="taskSearch" class="field" type="search" placeholder="搜索任务标题或编号">
      <div class="pick-list" id="taskMatches"><p class="pick-empty">正在读取 ${origins[channel]} 的任务…</p></div>
      <small id="taskNotice"></small></div>`,
      true,
    );
    const node = $("taskMatches");
    select("taskSource").onchange = () => {
      channel = select("taskSource").value;
      taskList().catch((e) => toast(e.message));
    };
    const member = channel === "cc" ? "claude" : channel;
    const answer = await post(
      `/api/projects/existing/tasks?member=${member}&cc=${channel === "cc"}`,
      binding,
      false,
    );
    if (!node.isConnected || !dialog().open || request !== generation) return;
    sessionRows = answer.tasks.map((t) => ({
      ...t,
      path: selected.path,
      folder: t.source === "agy_desktop" ? "Antigravity 桌面" : origins[channel],
    }));
    const draw = () => {
      const q = input("taskSearch").value.toLowerCase();
      const list = sessionRows
        .map((item, n) => ({ item, n }))
        .filter(({ item: t }) => (t.title + t.id).toLowerCase().includes(q));
      node.innerHTML = rows(list, "pickSessionSource") || '<p class="pick-empty">没有找到任务</p>';
    };
    input("taskSearch").oninput = draw;
    $("taskNotice").textContent = answer.errors.join("。");
    draw();
  }
  return async (b) => {
    const { do: key, index, name: which } = b.dataset;
    if (key === "new" || key === "pickReplace") {
      tab = "projects";
      query = name = "";
      projects = [];
      tasks = [];
      warnings = [];
      room = key === "pickReplace" ? current() : "";
      return browse(true);
    }
    rememberTitle();
    if (key === "pickById") {
      const result = await post(
        "/api/projects/existing?thread=" + encodeURIComponent(b.dataset.id),
        {},
        false,
      );
      if (!b.isConnected || !dialog().open) return;
      const project = result.projects.find((p) => p.tasks.some((t) => t.id === b.dataset.id));
      if (!project) throw new Error(result.warnings.join("。") || "没找到这条可读取的 Codex 任务");
      return choose(
        project,
        project.tasks.find((t) => t.id === b.dataset.id),
      );
    }
    if (key === "pickExistingRoom") {
      const same = current() === b.dataset.id;
      end();
      await load(b.dataset.id);
      if (same || !data().messages.length)
        window.dispatchEvent(new CustomEvent("project-updated", { detail: true }));
      return;
    }
    if (key === "pickTab") {
      tab = which;
      filter();
      return;
    }
    if (key === "pickBack" || key === "pickRefresh") return browse(key === "pickRefresh");
    if (key === "pickProject") return choose(projects[Number(index)]);
    if (key === "pickTask") {
      const t = tasks[Number(index)];
      return choose(projects[t.index], t);
    }
    if (key === "pickOne") {
      binding = checkedSource();
      channel =
        selected.codex.length || selected.tasks.length ? "codex" : selected.agy.length ? "agy" : "cc";
      return taskList();
    }
    if (key === "pickPrevious") return choose(selected);
    if (key === "pickSessionSource") return choose(selected, sessionRows[Number(index)]);
    if (key === "pickStart") {
      const origin = checkedSource();
      const invite =
        task && !room
          ? [...dialog().querySelectorAll("[data-invite]:checked")].map((e) =>
              e.getAttribute("data-invite"),
            )
          : undefined;
      if (invite && !invite.length) throw new Error("选一位成员来提意见，或先在设置中开启成员");
      const form = {
        ...origin,
        room,
        from_room: current(),
        name,
        invite,
        task: task ? { source: task.source, id: task.id } : null,
        member: task?.member || "codex",
        files: input("includeProjectFiles").checked,
        temporary: input("temporaryChoice").checked,
        history: !!task || input("includeHistory").checked,
      };
      const old = b.textContent;
      b.textContent = "正在接入…";
      try {
        const response = await post("/api/projects/discuss", form, false);
        if (!dialog().open || !b.isConnected || current() !== form.from_room) return;
        end();
        await load(response.id);
        if (!matchMedia("(pointer:coarse)").matches) area("draft").focus();
      } finally {
        if (b.isConnected) b.textContent = old;
      }
    }
  };
}
