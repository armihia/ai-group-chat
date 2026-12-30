import { $, area, input, dialog, icon, esc, time } from "./ui.js";

const dragType = "application/x-heyi-library";
const mib = 1024 * 1024;
const size = (n) =>
  n < 1024 ? n + " B" : n < mib ? Math.ceil(n / 1024) + " KB" : (n / mib).toFixed(1) + " MB";
const base = (rid) => "/api/rooms/" + rid + "/library";
const image = (f) => f.mime?.startsWith("image/");

export function libraryPanel({ data, request, toast, updateInput, hide }) {
  let room = "";
  let category = "";
  let listed = [];
  const drafts = new Map();
  const draft = (rid = room) => {
    if (!drafts.has(rid)) {
      const saved = JSON.parse(sessionStorage.getItem("attachments:" + rid) || "[]");
      drafts.set(
        rid,
        saved.filter(
          (f) => Number.isSafeInteger(f.id) && (f.saved || Date.now() / 1000 - f.created < 86400),
        ),
      );
    }
    return drafts.get(rid);
  };
  const contents = () => data()?.library || [];
  const find = (id) => contents().find((f) => f.id === id) || draft().find((f) => f.id === id);
  const url = (id) => base(room) + "/" + id;
  const thumb = (f) =>
    image(f)
      ? `<img class="file-thumb" loading="lazy" draggable="false" src="${url(f.id)}" alt="" />`
      : `<span class="docIcon">${icon("file")}</span>`;
  const info = (f, detail = false) =>
    `<span class="file-info"><b class="ell">${esc(f.name)}</b><small ${f.id ? "" : 'role="status"'}>${detail && f.id ? "#" + f.id + " · " : ""}${f.id ? size(f.size) : esc(f.progress || "准备上传…")}${detail ? (f.historical ? " · 历史参考" : " · " + time(f.created, true)) : ""}</small></span>`;
  const preview = (f, detail = false) =>
    `<button class="file-preview" data-do="libraryFile" data-id="${f.id}" title="${esc(f.name)}" ${!f.id ? "disabled" : ""}>${thumb(f)}${info(f, detail)}</button>`;

  function renderDraft(rid = room) {
    const files = draft(rid);
    const valid = files.filter((f) => f.id);
    if (valid.length) sessionStorage.setItem("attachments:" + rid, JSON.stringify(valid));
    else sessionStorage.removeItem("attachments:" + rid);
    if (room !== rid) return;
    $("libraryDraft").hidden = !files.length;
    $("draftFiles").innerHTML = files
      .map(
        (f) => `<div class="draft-file">${preview(f)}
      ${f.id ? `<button class="icon" data-do="removeUpload" data-id="${f.id}" title="从本条消息移除" aria-label="移除 ${esc(f.name)}">${icon("x")}</button>` : ""}</div>`,
      )
      .join("");
    updateInput();
  }

  function list() {
    const files = contents();
    const filter = input("librarySearch").value.trim().toLowerCase();
    $("libraryCount").textContent = files.length || "";
    $("fileSearch").hidden = !files.length;
    const tabs = $("libraryCategories");
    tabs.hidden = !files.length;
    if (category && !files.some((f) => f.category === category)) category = "";
    tabs.innerHTML = Object.entries({
      "": "全部",
      material: "我的材料",
      discussion: "讨论文档",
      other: "其他",
    })
      .filter(([k]) => k !== "other" || files.some((f) => f.category === k))
      .map(
        ([k, label]) =>
          `<button data-category="${k}" class="${category === k ? "picked" : ""}">${label}${k === "material" ? " " + files.filter((f) => f.category === k).length : ""}</button>`,
      )
      .join("");
    for (const tab of tabs.querySelectorAll("button"))
      tab.onclick = () => {
        category = tab.dataset.category;
        list();
      };
    $("libraryList").innerHTML =
      files
        .filter((f) => (!category || f.category === category) && f.name.toLowerCase().includes(filter))
        .map(
          (
            f,
          ) => `<div class="library-row ${f.category === "material" ? "preferred" : ""}" data-library="${f.id}" draggable="true">
        ${preview(f, true)}
        ${f.mime === "text/plain" ? `<button class="icon" data-do="memoryFile" data-id="${f.id}" title="设为核心资料" aria-label="设为核心资料">${icon("light")}</button>` : ""}
        <button class="icon" data-do="reuseFile" data-id="${f.id}" title="引用到输入框" aria-label="引用 ${esc(f.name)}">${icon("quote")}</button>
      </div>`,
        )
        .join("") ||
      (files.length
        ? '<p class="caption">没有匹配的文件</p>'
        : `<div class="noDocs">${icon("folder")}<span>粘贴或拖入文件，发送后全群可读。</span><button data-do="attach">${icon("clip")}选择文件</button></div>`);
  }

  function check() {
    if (draft().length >= 8) throw new Error("每条消息最多添加 8 份资料");
  }

  function reuse(id) {
    const f = contents().find((file) => file.id === id);
    if (!f) throw new Error("请回到原讨论引用此文件");
    if (!draft().some((item) => item.id === id)) {
      check();
      draft().push({ ...f, saved: true });
      renderDraft();
    }
    if (dialog().open) dialog().close();
    hide();
    area("draft").focus();
  }

  async function upload(file) {
    const rid = room;
    const item = { name: file.name, size: file.size, progress: "准备上传…" };
    try {
      check();
      draft(rid).push(item);
      renderDraft();
      const result = await request(
        base(rid) + "?name=" + encodeURIComponent(file.name),
        file,
        {},
        (percent) => {
          item.progress = percent < 100 ? `上传中 ${percent}%` : "正在解析…";
          if (rid !== room) return;
          const label =
            $("draftFiles").children[draft(rid).indexOf(item)]?.querySelector(".file-info small");
          if (label && label.textContent !== item.progress) label.textContent = item.progress;
        },
      );
      delete item.progress;
      Object.assign(item, result);
    } catch (err) {
      drafts.set(
        rid,
        draft(rid).filter((f) => f !== item),
      );
      if (rid === room) toast(file.name + " · " + err.message);
    } finally {
      renderDraft(rid);
    }
  }

  function add(files) {
    if (!room || !files.length) return;
    hide();
    area("draft").focus();
    for (const file of files) upload(file);
  }

  input("filePicker").onchange = () => {
    const picker = input("filePicker");
    add(Array.from(picker.files));
    picker.value = "";
  };
  input("librarySearch").oninput = list;
  area("draft").addEventListener("paste", (e) => {
    const dt = e.clipboardData;
    if (!dt) return;
    const files = dt.files.length
      ? Array.from(dt.files)
      : Array.from(dt.items)
          .filter((item) => item.kind === "file")
          .map((item) => item.getAsFile())
          .filter(Boolean);
    if (!files.length) return;
    e.preventDefault();
    add(files);
  });
  $("libraryList").addEventListener("dragstart", (e) => {
    if (!(e.target instanceof Element) || !e.dataTransfer) return;
    const row = e.target.closest("[data-library]");
    if (!row) return;
    e.dataTransfer.setData(dragType, row.getAttribute("data-library"));
    e.dataTransfer.effectAllowed = "copy";
  });
  const main = document.querySelector("main");
  const accepts = (dt) => dt?.types.includes("Files") || dt?.types.includes(dragType);
  main.addEventListener("dragover", (e) => {
    if (!accepts(e.dataTransfer)) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = "copy";
    main.classList.add("file-drag");
  });
  main.addEventListener("dragleave", (e) => {
    if (!(e.relatedTarget instanceof Node) || !main.contains(e.relatedTarget))
      main.classList.remove("file-drag");
  });
  document.addEventListener("dragend", () => main.classList.remove("file-drag"));
  document.addEventListener("dragover", (e) => {
    if (accepts(e.dataTransfer)) e.preventDefault();
  });
  document.addEventListener("drop", (e) => {
    main.classList.remove("file-drag");
    const dt = e.dataTransfer;
    if (!accepts(dt)) return;
    e.preventDefault();
    if (!(e.target instanceof Node) || !main.contains(e.target) || dialog().open) return;
    try {
      if (dt.types.includes(dragType)) reuse(Number(dt.getData(dragType)));
      else if (dt.files.length) add(Array.from(dt.files));
      else toast("请拖入具体文件");
    } catch (err) {
      toast(err.message);
    }
  });

  return {
    sync() {
      const changed = room !== data().room.id;
      if (changed) {
        room = data().room.id;
        category = "";
        input("librarySearch").value = "";
        renderDraft();
      }
      const files = contents();
      if (
        changed ||
        files.length !== listed.length ||
        files.some(
          (f, i) =>
            f.id !== listed[i].id ||
            f.name !== listed[i].name ||
            f.size !== listed[i].size ||
            f.category !== listed[i].category ||
            f.historical !== listed[i].historical ||
            f.use !== listed[i].use,
        )
      ) {
        list();
        listed = files;
        for (const item of draft()) {
          if (item.saved)
            Object.assign(
              item,
              files.find((f) => f.id === item.id),
            );
        }
        renderDraft();
      }
    },
    files: () =>
      draft()
        .filter((f) => f.id)
        .map((f) => f.id),
    busy: () => draft().some((f) => !f.id),
    clear(rid, ids) {
      if (!ids.length) return;
      drafts.set(
        rid,
        draft(rid).filter((f) => !ids.includes(f.id)),
      );
      renderDraft(rid);
    },
    async remove(id) {
      const f = draft().find((item) => item.id === id);
      this.clear(room, [id]);
      if (f && !f.saved) await request(url(id) + "/discard", {});
    },
    reuse,
    find,
    url,
    message(files) {
      if (!files?.length) return "";
      return `<div class="message-files">${files
        .map((f) =>
          image(f)
            ? `<button class="photo" data-do="libraryFile" data-id="${f.id}" title="${esc(f.name)}"><img src="${url(f.id)}" alt="${esc(f.name)}" loading="lazy" draggable="false" /></button>`
            : preview(f),
        )
        .join("")}</div>`;
    },
  };
}
