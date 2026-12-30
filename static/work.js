import { $, area, button, select, labels, avatar, option, icon, esc, dialog, reportActions } from "./ui.js";
import { rich } from "./rich.js";
import { countFiles, groupFiles, fileInfo } from "./output-files.js";
import { sessionLine } from "./task-picker.js";

const stages = { running: "执行中", returned: "已回报", interrupted: "已中断", failed: "执行失败" };
function stageName(task) {
  const relay = task.delivery?.relay || task.relay;
  if (relay === "withdrawn") return "已撤回";
  if (relay && task.state === "interrupted") return "已停止跟踪";
  return stages[task.state];
}
const fileType = "application/x-heyi-delivery";
const quoteType = "application/x-heyi-quote";
const guideType = "application/x-heyi-guidance";
const quoted = (title, text) => `> ${title}\n> ${text.trim().replaceAll("\n", "\n> ")}\n\n`;

export function workPanel({ data, post, request, toast, updateInput, hide, showPanel }) {
  const live = () => data()?.work?.[room];
  const base = () => "/api/rooms/" + room;
  let room = "",
    taskId = 0,
    detail,
    visible = false,
    timer,
    version = 0,
    previousTask = 0;
  let files = [],
    pendingQuote = "",
    pendingGuide = null,
    previewId = 0,
    openTask = 0;
  const mode = () => !!live() && live().task === taskId;
  const guide = area("workGuide");
  // 同一讨论室的任务、侧栏和待共享文件随窗口保留。文件正文始终由服务端按群校验。
  const chosenFiles = new Map();
  function restoreFiles(rid) {
    if (chosenFiles.has(rid)) return chosenFiles.get(rid);
    try {
      const list = JSON.parse(sessionStorage.getItem("work-draft:" + rid) || "[]");
      if (Array.isArray(list))
        return list
          .filter((f) => Number.isSafeInteger(f?.id) && f.id > 0 && typeof f.name === "string")
          .slice(0, 8);
    } catch {}
    return [];
  }
  function storeFiles(rid, list) {
    if (!rid) return;
    chosenFiles.set(rid, list);
    try {
      if (list.length) sessionStorage.setItem("work-draft:" + rid, JSON.stringify(list));
      else sessionStorage.removeItem("work-draft:" + rid);
    } catch {}
  }
  function savePlace() {
    if (!room) return;
    try {
      const tab = visible
        ? "desk"
        : !$("libraryPane").hidden
          ? "library"
          : !$("memoryPane").hidden
            ? "memory"
            : "people";
      sessionStorage.setItem("sidebar:" + room, JSON.stringify({ taskId, tab, latest: previousTask }));
    } catch {}
  }
  function lastPlace() {
    try {
      return JSON.parse(sessionStorage.getItem("sidebar:" + room) || "{}") || {};
    } catch {
      return {};
    }
  }
  window.addEventListener("pagehide", savePlace);

  function setVisible(on, library = false, memory = false, restore = false) {
    if (restore && !on) showPanel(localStorage.getItem("roomPanel") === "open");
    else if (on || visible || library || memory) showPanel(true);
    visible = on;
    $("layout").classList.toggle("working", on);
    $("peoplePane").hidden = on || library || memory;
    $("memoryPane").hidden = !memory;
    $("memoryTab").classList.toggle("picked", memory);
    $("libraryPane").hidden = !library;
    $("taskSide").hidden = !on;
    $("peopleTab").classList.toggle("picked", !on && !library && !memory);
    $("libraryTab").classList.toggle("picked", library);
    $("workTab").classList.toggle("picked", on);
    if (on) {
      hide();
      $("right").scrollTop = 0;
      refresh();
    } else {
      clearTimeout(timer);
      version++;
      if (innerWidth <= 1100 && !library && !memory) hide();
      if (library || memory) {
        $("right").scrollTop = 0;
        if (innerWidth <= 1100) {
          $("right").classList.add("shown");
          $("veil").hidden = false;
        }
      }
    }
  }

  function selectTask(id) {
    if (id && taskId === id) return;
    taskId = id;
    detail = null;
    pendingQuote = "";
    previewId = 0;
    guide.value = sessionStorage.getItem("guide:" + taskId) || "";
    $("workScroll").scrollTop = 0;
    for (const key of ["workFiles", "filePreview", "workBrief", "workProgress", "workReport", "workLive"])
      $(key).replaceChildren();
    delete $("workFiles").dataset.content;
    $("filePreview").hidden = true;
    if (id) $("taskInfo").textContent = "正在读取工作记录…";
    else {
      const brief = data().messages.findLast((m) => m.kind === "brief");
      const action = brief
        ? `<button data-do="document" data-id="${brief.id}" class="ell">查看开工文档 #${brief.id}</button>`
        : '<button data-do="brief">准备开工文档</button>';
      $("taskInfo").innerHTML =
        `<div class="noDocs">${icon("folder")}<span>还没有开工任务</span>${data().webDevice?.permission === "view" ? "" : action}</div>`;
    }
    $("taskActions").hidden = !id;
    if (id) select("taskPick").value = String(id);
    version++;
    clearTimeout(timer);
  }

  function showTask(id) {
    selectTask(id);
    setVisible(true);
  }
  function sync() {
    const changed = room !== data().room.id;
    if (changed) {
      savePlace();
      room = data().room.id;
      previousTask = 0;
      pendingGuide = null;
      files = restoreFiles(room);
      selectionChips();
      selectTask(0);
    }
    const tasks = data()
      .messages.filter((m) => m.kind === "task")
      .reverse();
    const latest = tasks[0]?.id || 0;
    $("workTab").innerHTML = live()
      ? '<i class="dots"></i>开工中'
      : "开工" + (tasks.length ? " · " + tasks.length : "");
    const picker = select("taskPick");
    picker.hidden = !tasks.length;
    picker.innerHTML = tasks
      .map((t) => option(t.id, `#${t.id} · ${t.body.slice(0, 46)} · ${stageName(t)}`, t.id === taskId))
      .join("");
    if (changed || !taskId || latest !== previousTask) {
      const place = changed ? lastPlace() : {};
      const previous = place.latest === latest && tasks.some((t) => t.id === place.taskId);
      selectTask(previous ? place.taskId : latest);
      if ((live() && !previous) || (!changed && latest !== previousTask && latest)) setVisible(true);
      else if (changed) {
        const tab = innerWidth > 1100 ? place.tab : "people";
        setVisible(tab === "desk" && !!taskId, tab === "library", tab === "memory", true);
      }
    }
    previousTask = latest;
    if (
      !changed &&
      visible &&
      latest &&
      (!detail || detail.state !== tasks.find((t) => t.id === taskId)?.state)
    )
      refresh();
    updateLive();
  }

  function updateLive() {
    const active = live();
    const relay = active?.main?.relay;
    $("layout").classList.toggle("hasWork", !!active && !relay);
    const current = mode();
    let review = $("workAutoReview");
    if (visible && current && typeof active?.autoReview === "boolean") {
      if (!review) {
        review = document.createElement("button");
        review.id = review.dataset.do = "workAutoReview";
        review.className = "review-toggle";
        review.setAttribute("role", "switch");
        review.title = "由 Codex 自动审核后续权限请求，仅影响本次开工";
        review.textContent = "本次开工自动审批";
        $("workQuestion").before(review);
      }
      review.setAttribute("aria-checked", String(active.autoReview));
      review.dataset.id = String(taskId);
    } else review?.remove();
    if (!visible) return;
    const question = current && active.workQuestions?.[0];
    $("workQuestion").hidden = !question;
    if (question)
      $("workQuestion").textContent = data().messages.find((m) => m.id === question)?.decision?.approval
        ? "审批开工权限"
        : "回答开工提问";
    $("workQuestion").dataset.id = question ? String(question) : "";
    $("guideArea").hidden = !current || !!relay || !!question;
    $("stopWork").hidden = !current;
    button("stopWork").disabled = !!active?.halt || (!!relay && !["waiting", "claimed"].includes(relay));
    button("stopWork").textContent = !relay ? "停止执行" : relay === "claimed" ? "停止跟踪" : "撤回排队";
    $("taskActions").hidden = !taskId;
    if (current) {
      const who = labels[active.executor];
      $("guideTip").textContent =
        active.executor === "codex" ? "即时补充给 " + who : "本步骤后补充给 " + who;
      const state = active.main || {};
      if (!window.getSelection()?.toString().trim())
        $("workLive").textContent =
          (state.text || state.step || "正在连接执行者…") +
          (relay === "claimed" ? "\n请在原 Codex 任务中引导或停止执行。" : "");
    } else $("workLive").textContent = "";
  }

  function section(title, html, opened = false) {
    return `<details class="work-section" ${opened ? "open" : ""}><summary>${esc(title)}</summary>
      <section class="markdown">${html}</section></details>`;
  }

  function draw() {
    const d = detail;
    const state = d.state === "returned" && d.missing.length ? "已回报 · 有缺交" : stageName(d);
    $("taskInfo").innerHTML = `<section class="work-info">
      <div class="row">${avatar(d.member)}<b>${labels[d.member]}</b><span class="toRight stage ${d.state}">${state}</span></div>
      <strong>${esc(d.body)}</strong>
      <small>${esc(d.project_name)} · ${d.relay ? "原 Codex 客户端配置" : esc(d.model || "CLI 默认")}</small>
      ${sessionLine(d.session)}
      ${d.retry_session ? `<button data-do="retryWriter" data-id="${d.id}" class="primary">重新核对交付</button>` : ""}
      <small class="work-path" title="${esc(d.path)}">${esc(d.path)}</small>
    </section>`;
    const list = groupFiles(
      d.files,
      (
        file,
      ) => `<div class="work-file" draggable="true" data-attachment="${file.id || 0}" data-source="${esc(file.source || "")}" title="${file.id ? "拖到群聊，或点击预览" : "拖动或预览将保存当前的过程快照"}">
      ${icon("file")}
      <button class="ell" data-do="previewFile" data-id="${file.id || 0}">
        <b class="ell">${esc(file.name)}</b><small>${fileInfo(file) || (file.id ? (d.generated.includes(file.name) ? "系统整理" : "执行者交付") : "写入中")} · ${Math.ceil(file.size / 1024)} KB</small>
      </button>
      <button class="icon" data-do="shareFile" data-id="${file.id || 0}" title="放入群聊输入框">${icon("plus")}</button>
      ${file.id ? `<a href="${base()}/attachments/${file.id}" download title="下载">${icon("download")}</a>` : ""}
    </div>`,
    );
    const output = `<div class="work-label">交付文件 <small>${countFiles(d.files)} 份</small></div>
       ${list || "<small>尚未交付文件</small>"}
       ${d.missing.length ? `<p class="missing">未独立交付 · ${esc(d.missing.join("、"))}</p>` : ""}`;
    if ($("workFiles").dataset.content !== output) {
      $("workFiles").innerHTML = output;
      $("workFiles").dataset.content = output;
    }
    if (openTask !== d.id || !$("workBrief").children.length) {
      openTask = d.id;
      $("workBrief").innerHTML =
        section("开工内容", d.brief.html, true) +
        (d.config
          ? section(
              "本次执行指令",
              `<div class="raw">${esc(d.config.text)}</div><p>${esc(d.config.files.join("、"))}</p>`,
            )
          : "");
      $("workBrief").dataset.mid = d.brief.id;
      rich($("workBrief"));
    }
    if (!window.getSelection()?.toString().trim()) {
      $("workProgress").innerHTML =
        `<div class="work-label">执行记录</div>` +
        d.events
          .map(
            (e) =>
              `<div class="event"><time>${new Date(e.created * 1000).toLocaleTimeString("zh-CN", { hour12: false })}</time><span>${esc(e.text)}</span></div>`,
          )
          .join("");
    }
    if (d.report && !$("workReport").children.length) {
      $("workReport").innerHTML = reportActions(d.report.id) + section("工作回报", d.report.html, true);
      $("workReport").dataset.mid = d.report.id;
      rich($("workReport"));
    }
    updateLive();
  }
  async function refresh() {
    clearTimeout(timer);
    if (!visible || !taskId) return;
    const seq = ++version;
    try {
      const d = await request(base() + "/tasks/" + taskId);
      if (seq !== version) return;
      detail = d;
      draw();
    } catch (err) {
      if (seq === version) $("taskInfo").textContent = err.message;
    } finally {
      if (seq === version && mode()) timer = setTimeout(refresh, 2500);
    }
  }

  async function preview(id) {
    if (previewId === id && !$("filePreview").hidden) {
      $("filePreview").hidden = true;
      previewId = 0;
      return;
    }
    const original = room;
    previewId = id;
    const file = await request(base() + "/attachments/" + id + "/preview");
    if (room !== original || previewId !== id) return;
    const target = $("filePreview");
    target.hidden = false;
    target.innerHTML = `<div class="row"><b class="ell">${esc(file.name)} · 附件 #${file.id}</b><button class="icon toRight" data-do="previewFile" data-id="${file.id}">${icon("x")}</button></div><section class="markdown">${file.html || esc(file.error)}</section>`;
    rich(target);
    target.scrollIntoView({ block: "nearest" });
  }
  async function snapshot(source) {
    const rid = room,
      mid = taskId;
    const result = await post("/tasks/" + mid + "/snapshot", { source }, false);
    if (rid !== room || mid !== taskId) throw new Error("任务已切换，请重新选择文件");
    return result.id;
  }
  function selectionChips() {
    storeFiles(room, files);
    $("materials").hidden = !files.length;
    $("materials").innerHTML = files
      .map(
        (f) =>
          `<span class="chip">${icon("file")}<span class="ell">${esc(f.name)}</span><button data-do="removeMaterial" data-id="${f.id}" title="取消分享">${icon("x")}</button></span>`,
      )
      .join("");
    updateInput();
  }
  async function addFile(id, previewName = "") {
    if (files.some((f) => f.id === id)) return toast("这个附件已在输入框中");
    if (files.length >= 8) throw new Error("一次最多分享 8 个文件");
    const original = room;
    const f = previewName
      ? { name: previewName, text: true }
      : await request(base() + "/attachments/" + id + "/preview");
    if (original !== room || files.some((file) => file.id === id)) return;
    if (!f.text) throw new Error(f.error || "该附件无法读取正文，请下载后引用选段");
    if (files.length >= 8) throw new Error("一次最多分享 8 个文件");
    if (previewName && dialog().open) dialog().close();
    files.push({ id, name: f.name + " · #" + id });
    selectionChips();
    if (innerWidth < 780) setVisible(false);
    area("draft").focus();
    toast("已添加到输入框，发送后全群可见");
  }

  function insertQuote(text) {
    if (!text) throw new Error("请先在侧栏选中一段文字");
    const draft = area("draft");
    if (text.length + draft.value.length > draft.maxLength) throw new Error("选段太长，请缩短后引用");
    draft.value = text + draft.value;
    if (innerWidth < 780) setVisible(false);
    draft.focus();
    draft.setSelectionRange(draft.value.length, draft.value.length);
    draft.dispatchEvent(new Event("input"));
  }
  function addGuide(text) {
    if (!text || !live()) return;
    if (live().main?.relay) throw new Error("请在原 Codex 任务中引导");
    showTask(live().task);
    if (guide.value.length + text.length + 2 > guide.maxLength) throw new Error("引导文字太长，请缩短选段");
    guide.value = (guide.value + "\n" + text).trim() + "\n";
    guide.dispatchEvent(new Event("input"));
    guide.focus();
  }
  function selectedText() {
    const selected = window.getSelection();
    if (!selected?.anchorNode || selected.isCollapsed) return;
    const node = selected.anchorNode.parentElement;
    const contents = selected.toString().trim();
    if (!contents) return;
    if (node?.closest("#workScroll")) {
      const file = node.closest("#filePreview") ? $("filePreview").querySelector("b")?.textContent : null;
      return {
        type: quoteType,
        text: quoted("任务 #" + taskId + " · " + (file || detail?.body || "开工记录"), contents),
      };
    }
    if (node?.closest("#log,#live"))
      return {
        type: guideType,
        text: contents,
        mid: Number(node.closest("[data-mid]")?.getAttribute("data-mid")),
      };
  }
  document.addEventListener("selectionchange", () => {
    const s = selectedText();
    if (s?.type === quoteType) pendingQuote = s.text;
    if (s?.type === guideType) pendingGuide = s;
  });
  document.addEventListener("dragstart", (event) => {
    if (!(event.target instanceof Node) || !event.dataTransfer) return;
    const target = event.target instanceof Element ? event.target : event.target.parentElement;
    const row = target?.closest("[data-attachment]");
    const s = selectedText();
    if (row)
      event.dataTransfer.setData(
        fileType,
        JSON.stringify({
          room,
          taskId,
          source: row.getAttribute("data-source"),
          id: Number(row.getAttribute("data-attachment")),
        }),
      );
    else if (s) event.dataTransfer.setData(s.type, s.text);
    else return;
    event.dataTransfer.effectAllowed = "copy";
  });
  function dropZone(zone, types, handler) {
    zone.addEventListener("dragover", (e) => {
      if (!types.some((t) => e.dataTransfer.types.includes(t))) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = "copy";
      zone.classList.add("drop-target");
    });
    zone.addEventListener("dragleave", (e) => {
      if (!zone.contains(e.relatedTarget)) zone.classList.remove("drop-target");
    });
    zone.addEventListener("drop", async (e) => {
      zone.classList.remove("drop-target");
      if (!types.some((t) => e.dataTransfer.types.includes(t))) return;
      e.preventDefault();
      try {
        await handler(e.dataTransfer);
      } catch (error) {
        toast(error.message);
      }
    });
  }
  dropZone(document.querySelector("main"), [fileType, quoteType], async (dt) => {
    if (dt.types.includes(fileType)) {
      const file = JSON.parse(dt.getData(fileType));
      if (file.room !== room || file.taskId !== taskId || !Number.isSafeInteger(file.id))
        throw new Error("请回到原讨论分享文件");
      await addFile(file.id || (await snapshot(file.source)));
    } else insertQuote(dt.getData(quoteType));
  });
  dropZone($("taskSide"), [guideType], (dt) => addGuide(dt.getData(guideType)));
  document.addEventListener("dragend", () =>
    document.querySelectorAll(".drop-target").forEach((el) => el.classList.remove("drop-target")),
  );
  select("taskPick").onchange = () => showTask(Number(select("taskPick").value));
  guide.oninput = () => {
    sessionStorage.setItem("guide:" + taskId, guide.value);
  };
  async function handle(key, id, element) {
    if ((key === "previewFile" || key === "shareFile") && !id)
      id = await snapshot(element.closest("[data-source]").dataset.source);
    switch (key) {
      case "desk":
        setVisible(true);
        return;
      case "library":
        return setVisible(false, true);
      case "memory":
        return setVisible(false, false, true);
      case "people":
        setVisible(false);
        return;
      case "task":
        dialog().close();
        return showTask(id);
      case "previewFile":
        return preview(id);
      case "shareFile":
        return addFile(id, element.dataset.previewName);
      case "quoteWork":
        return insertQuote(pendingQuote);
      case "toGuide": {
        const m = data().messages.find((v) => v.id === id);
        addGuide(pendingGuide?.mid === id ? pendingGuide.text : labels[m.author] + "：" + m.body);
        pendingGuide = null;
        return;
      }
      case "removeMaterial":
        files = files.filter((f) => f.id !== id);
        selectionChips();
        return;
      case "sendGuide": {
        if (!guide.value.trim() || !mode()) throw new Error("请填写要发给执行者的补充要求");
        const text = guide.value,
          mid = taskId;
        const r = await post("/talk", { task: mid, text, insert: "direct" });
        if (r.delivery === "unsent") throw new Error("补充未送达，文字已保留");
        if (taskId === mid && guide.value === text) {
          guide.value = "";
          sessionStorage.removeItem("guide:" + mid);
        }
        toast(r.delivery === "queued" ? "已排队，将在当前步骤后发送" : "执行者已收到引导");
        return;
      }
      case "workAutoReview": {
        const current = live();
        if (!mode() || id !== taskId || typeof current?.autoReview !== "boolean")
          throw new Error("审批状态已变化，请重新打开本次开工");
        const enabled = !current.autoReview;
        await post("/tasks/" + id + "/auto-review", { enabled });
        toast(enabled ? "后续申请由 Codex 自动审批" : "已恢复手动审批");
        return;
      }
      case "stopWork":
        if (
          live()?.main?.relay === "claimed" &&
          !window.confirm("停止跟踪后，AI群将不再接收本次回报。原 Codex 任务仍会继续执行。确定停止跟踪吗？")
        )
          return;
        if (mode()) await post("/control/stop?task=" + taskId);
        return;
    }
  }
  return {
    handle,
    sync,
    updateLive,
    showTask,
    live,
    close: () => setVisible(false),
    files: () => files.map((f) => f.id),
    clear: (rid, ids) => {
      if (!ids.length) return;
      const rest = restoreFiles(rid).filter((f) => !ids.includes(f.id));
      if (rid === room) {
        files = rest;
        selectionChips();
      } else storeFiles(rid, rest);
    },
  };
}
