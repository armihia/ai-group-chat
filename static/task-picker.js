import { $, dialog, esc, icon, input } from "./ui.js";

const names = {
  codex: "Codex",
  agy: "Antigravity CLI",
  agy_desktop: "Antigravity 桌面",
  cc: "Claude Code",
};

export function sessionLine(session) {
  if (!session) return "";
  return `<small class="session-line" title="${esc(session.session_id)}">${session.resumed ? "接续" : "新建"}${session.previous ? " · 上次开工 #" + session.previous : ""} · ${esc(session.title)} · ${esc(session.session_id.slice(0, 8))}</small>`;
}

export function taskPicker({ data, post, target, update, document: currentDocument }) {
  let serial = 0,
    existing = false,
    loading = false,
    rows = [],
    selected = null,
    query = "",
    error = "";
  function reset() {
    serial++;
    existing = loading = false;
    rows = [];
    selected = null;
    query = error = "";
  }
  function previous() {
    const dest = target();
    if (!dest) return;
    const snapshot = data();
    const related = snapshot.messages.filter((m) => {
      const d = m.delivery;
      if (!d || d.member !== dest.member || m.state === "running") return false;
      if (d.session && (d.session.source === "cc") !== (dest.claude_channel === "cc")) return false;
      if (dest.native && d.native_id && dest.native.id !== d.native_id) return false;
      return dest.project
        ? dest.project === m.project
        : snapshot.projects.find((p) => p.id === m.project)?.path === dest.native.path;
    });
    const doc = currentDocument();
    return (
      related.findLast((m) => m.related === doc.id || m.id === doc.related || m.related === doc.related) ||
      related.at(-1)
    );
  }
  function draw() {
    const panel = $("deliveryTask");
    if (!panel) return;
    const old = previous();
    const picked = selected;
    panel.innerHTML = `<h3>执行任务</h3>
      <div class="choice">
        <button data-do="taskMode" data-name="new" class="${existing ? "" : "picked"}" aria-pressed="${!existing}">新建任务</button>
        <button data-do="taskMode" data-name="existing" class="${existing ? "picked" : ""}" aria-pressed="${existing}" ${target() ? "" : "disabled"}>选择已有任务</button>
      </div>
      ${old ? `<button class="previous-task" data-do="lastDelivery" data-id="${old.id}" ${loading ? "disabled" : ""}>${icon("resume")}<b>接续上次开工 #${old.id}</b><span class="ell">${esc(old.body)}</span></button>` : ""}
      ${
        existing
          ? `<div class="row">
        <input type="search" id="sessionQuery" class="field" aria-label="搜索已有任务" placeholder="按名称或任务编号查找" value="${esc(query)}">
        <button class="icon" data-do="reloadSessions" title="刷新任务" aria-label="刷新任务" ${loading ? "disabled" : ""}>${icon("refresh")}</button>
      </div>
      ${error ? `<small class="role-warning">${esc(error)}</small>` : ""}
      <div id="sessionRows" aria-label="项目下的已有任务"></div>
      <small id="selectedSession" class="session-line">${picked ? `将继续 ${esc(picked.title)} · ${esc(picked.id)}` : ""}</small>`
          : ""
      }`;
    if (existing) {
      input("sessionQuery").oninput = () => {
        query = input("sessionQuery").value;
        drawRows();
      };
      drawRows();
    }
    update();
  }
  function drawRows() {
    const container = $("sessionRows");
    if (!container) return;
    if (loading) {
      container.textContent = "正在核对项目下的已有任务…";
      return;
    }
    const needle = query.trim().toLowerCase();
    container.innerHTML =
      rows
        .map((row, i) => {
          const from = row.previous ? `开工 #${row.previous} · ` : "";
          if (!`${from}${row.title} ${row.id} ${names[row.source]}`.toLowerCase().includes(needle))
            return "";
          const stamp = row.updated
            ? new Date(row.updated * 1000).toLocaleString("zh-CN", {
                year: "numeric",
                month: "2-digit",
                day: "2-digit",
                hour: "2-digit",
                minute: "2-digit",
                hour12: false,
              })
            : "";
          const checked = selected === row;
          return `<button type="button" data-do="pickSession" data-id="${i}" class="session-row ${checked ? "picked" : ""}"
          aria-pressed="${checked}" title="${esc(row.title + " · " + row.id)}" ${row.blocked ? "disabled" : ""}>
        <span class="ell">${from}${esc(row.title)}</span>
        <small>${esc(names[row.source])} · ${esc(row.id.slice(0, 8))} ${esc(stamp)} ${esc(row.blocked)}</small>
        ${checked ? '<b aria-hidden="true">✓</b>' : ""}
      </button>`;
        })
        .join("") || `<p>${needle ? "没有匹配的任务" : "当前成员在此项目下没有可接续的任务"}</p>`;
  }
  async function load(old = 0, saved = null) {
    const destination = target();
    if (!destination) throw new Error("请先选择项目");
    const ticket = ++serial;
    selected = null;
    rows = [];
    query = error = "";
    existing = loading = true;
    draw();
    try {
      const result = await post("/delivery-tasks", destination, false);
      if (ticket !== serial) return;
      rows = result.tasks;
      error = result.errors.join("，");
      if (old || saved) {
        const delivery = data().messages.find((m) => m.id === old)?.delivery;
        const known = saved
          ? { source: saved.source, session_id: saved.id }
          : delivery?.session || delivery?.retry_session;
        const matches = rows.filter((r) =>
          known ? r.source === known.source && r.id === known.session_id : r.previous === old,
        );
        selected = matches.length === 1 && !matches[0].blocked ? matches[0] : null;
        if (!selected)
          error =
            error ||
            (matches.length === 1 && matches[0].blocked) ||
            "没能核实上次开工的原会话。请从下方手动选择，不会自动新建。";
      }
    } catch (e) {
      if (ticket === serial) error = e.message;
    } finally {
      if (ticket === serial) {
        loading = false;
        if (dialog().open && $("deliveryTask")) {
          draw();
          const list = $("sessionRows");
          const row = list?.querySelector(".session-row.picked");
          if (row) list.scrollTop += row.getBoundingClientRect().top - list.getBoundingClientRect().top;
        }
      }
    }
  }
  function handle(b) {
    const { do: key, id, name } = b.dataset;
    if (key === "taskMode") {
      if ((name === "existing") === existing) return;
      if (name === "existing") return load();
      reset();
      draw();
      return;
    }
    if (key === "lastDelivery" || key === "reloadSessions") return load(Number(id) || 0);
    if (key === "pickSession") {
      const item = rows[Number(id)];
      if (!existing || !item || item.blocked) return;
      selected = item;
      const top = $("sessionRows").scrollTop;
      drawRows();
      $("sessionRows").scrollTop = top;
      $("selectedSession").textContent = `将继续 ${item.title} · ${item.id}`;
      update();
    }
  }
  function request() {
    if (!existing) return { task_mode: "new" };
    if (!selected || loading) throw new Error("请明确选择要接续的已有任务");
    return { task_mode: "existing", session: { source: selected.source, id: selected.id } };
  }
  function summary() {
    if (!existing) return "<p>新建任务</p>";
    return `<div class="session-confirm"><b>接续已有任务 · ${esc(selected.title)}</b><small>${esc(names[selected.source])} · ${esc(selected.id)}</small>
      ${selected.previous ? `<small>上次开工 #${selected.previous}</small>` : ""}
      <p>执行成员可以使用这条会话已有的上下文。本次工作日志和报告单独保存。</p></div>`;
  }
  return {
    reset,
    draw,
    handle,
    request,
    summary,
    retry: load,
    ready: () => !existing || (!!selected && !loading),
  };
}
