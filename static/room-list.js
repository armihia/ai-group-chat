import { $, button, input, icon, esc, time } from "./ui.js";

let viewingArchive = false;

export function showRooms(data, unread) {
  const list = $("rooms"),
    field = input("search"),
    q = field.value.trim().toLowerCase();
  const rid = data.room.id;
  const canEdit = data.webDevice?.permission !== "view";
  const archive = data.rooms.filter((r) => r.archived);
  const matches = data.rooms.filter((r) =>
    q
      ? [r.name, r.preview || "", r.sourceTask || ""].join(" ").toLowerCase().includes(q)
      : !!r.archived === viewingArchive,
  );
  const previous = list.querySelector(".past-consults");
  const showTemporary = previous ? previous.hasAttribute("open") : true;
  const row = (r) => {
    const current = r.id === rid;
    const active = !!(data.jobs[r.id] || data.work?.[r.id]);
    const mark = r.temporary ? "temporary" : r.hasProject ? "folder" : "chat";
    const status = r.pending ? "待决定" : r.archived && q ? "已归档" : "";
    const preview = data.work?.[r.id]
      ? "开工中"
      : data.jobs[r.id]
        ? "讨论中"
        : r.preview?.replace(/^[#*\s]+/, "");
    const label = r.archived ? "恢复" : "归档";
    return `<div class="room-item ${current ? "selected" : ""}">
      <button data-do="room" data-id="${r.id}" class="${current ? "picked" : ""}" ${current ? 'aria-current="page"' : ""}>
      <span class="room-mark ${mark}">${icon(mark)}${unread.has(r.id) ? '<span class="red-dot"></span>' : ""}</span>
      <span class="room">
        <span class="row"><b class="ell">${esc(r.name)}</b>${status ? `<span class="list-state ${r.pending ? "waiting" : ""}">${status}</span>` : `<time>${time(r.updated)}</time>`}</span>
        <small class="ell ${active ? "active-preview" : ""}">${esc(preview || (r.temporary ? "临时讨论" : "暂无消息"))}</small>
      </span></button>
      ${canEdit && !active && !r.pending ? `<button class="room-action" data-do="archiveRoom" data-room-key="${r.id}" data-restore="${!!r.archived}" title="${label}" aria-label="${label}「${esc(r.name)}」">${icon(r.archived ? "restore" : "archive")}</button>` : ""}
    </div>`;
  };
  const showGroups = !q && !viewingArchive;
  const regular = showGroups ? matches.filter((r) => !r.temporary) : matches;
  const temporary = showGroups ? matches.filter((r) => r.temporary) : [];
  $("roomListTitle").textContent = q ? "搜索结果" : viewingArchive ? "已归档" : "我的讨论";
  $("archiveBack").hidden = !viewingArchive;
  $("archiveCount").textContent = String(archive.length);
  button("archiveButton").setAttribute("aria-pressed", String(viewingArchive));
  $("archivedNotice").hidden = !data.room.settings.archived;
  if (data.room.settings.archived)
    $("archiveLabel").textContent = canEdit ? "已归档，发言后自动恢复" : "已归档";
  const prior = list.querySelector('[aria-current="page"]')?.getAttribute("data-id");
  list.innerHTML = matches.length
    ? regular.map(row).join("") +
      (temporary.length
        ? `<details class="past-consults" ${showTemporary || temporary.some((r) => r.id === rid) ? "open" : ""}><summary>临时讨论 · ${temporary.length}</summary>${temporary.map(row).join("")}</details>`
        : "")
    : `<p class="room-empty">${q ? "没有找到讨论" : viewingArchive ? "还没有归档的讨论" : "还没有讨论"}</p>`;
  if (!q && prior !== rid)
    list.querySelector('[aria-current="page"]')?.scrollIntoView({ block: "nearest" });
}
export function switchArchive(value) {
  viewingArchive = value ?? !viewingArchive;
  input("search").value = "";
  $("rooms").scrollTop = 0;
}
