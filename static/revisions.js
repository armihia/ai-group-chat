import { area, select, icon, esc, labels, option, time, download } from "./ui.js";

export function revisionCard(m) {
  return `<section class="revision-card">
    <div class="row">${icon("file")}<strong>讨论文档已更新</strong><time class="toRight">${time(m.created)}</time></div>
    <button class="revision-title" data-do="document" data-id="${m.related}">${esc(m.title)}${icon("right")}</button>
    <p>${esc(m.body)}</p>
    <div class="row">
      <button data-do="viewRevision" data-id="${m.related}" data-ver="${m.revision}">查看变更</button>
      <button data-do="versions" data-id="${m.related}">版本记录</button>
      <button class="toRight picked" data-do="discussDoc" data-id="${m.related}">围绕当前版讨论</button>
    </div>
  </section>`;
}

function changeLines(diff) {
  return diff
    .split("\n")
    .map((line) => {
      const cls = line.startsWith("+")
        ? "added"
        : line.startsWith("-")
          ? "removed"
          : line.startsWith("@@")
            ? "position"
            : "";
      return `<span class="${cls}">${esc(line)}</span>`;
    })
    .join("\n");
}

export function revisionPanel({ data, request, post, open, btn, end, toast }) {
  let selected, editor;
  const prefix = (room, mid) => "/api/rooms/" + room + "/documents/" + mid;
  const roomId = () => data().room.id;
  const note = (mid) => data().messages.find((m) => m.id === mid && m.kind === "discussion");
  const attrs = (id, ver) => `data-id="${id}" data-ver="${ver}"`;

  async function history(id) {
    const room = roomId();
    const result = await request(prefix(room, id) + "/versions");
    if (room !== roomId()) return;
    open(
      "版本记录",
      `<strong class="version-name">${esc(note(id).title)}</strong>
      <div class="version-list">${result.versions
        .map(
          (v) => `<button data-do="viewRevision" ${attrs(id, v.revision)}>
        <span><b>第 ${v.revision} 版${v.revision === result.revision ? " · 当前" : ""}</b>　${esc(v.section || "初稿")}
        <small>${esc(v.title)} · ${esc(labels[v.author])} · ${time(v.created, true)}</small></span>${icon("right")}
      </button>`,
        )
        .join("")}</div>
      <div class="actions">${btn("document", "返回原稿", "ghost", attrs(id, result.revision))}</div>`,
      true,
    );
  }

  async function view(id, ver) {
    const room = roomId();
    const item = await request(prefix(room, id) + "/versions/" + ver);
    if (room !== roomId()) return;
    const current = note(id).revision || 1;
    selected = { room, id, ver, current, item };
    const back = attrs(id, ver);
    open(
      `第 ${ver} 版${current === ver ? " · 当前" : ""}`,
      `
      <div class="row"><b>${esc(item.section || "初稿")}</b><small>${esc(labels[item.author])} · ${time(item.created, true)}</small>
      ${item.source ? btn("locate", "来源 #" + item.source, "toRight", `data-id="${item.source}"`) : ""}</div>
      <div class="row version-tools">${btn("versions", "全部版本", "ghost", back)}
      ${btn("downloadRevision", "下载此版", "ghost")}
      ${current > ver ? btn("restoreRevision", "恢复此版", "toRight ghost") : ""}</div>
      ${item.diff ? `<details open><summary>与第 ${ver - 1} 版对比</summary><pre class="version-diff">${changeLines(item.diff)}</pre></details>` : ""}
      <div class="markdown" data-mid="${id}">${item.html}</div>`,
      true,
    );
  }

  async function edit(id) {
    const room = roomId();
    const detail = await request(prefix(room, id) + "/versions");
    if (room !== roomId()) return;
    if (!detail.sections.length)
      throw new Error("没有可单独替换的 Markdown 章节，可先使用「修订副本」添加二级标题。");
    editor = { room, id, base: detail.revision };
    open(
      "修订原稿",
      `<strong class="version-name">${esc(note(id).title)} · 第 ${detail.revision} 版</strong>
      <label>替换章节<select id="editSection">${detail.sections.map((s, i) => option(i, s.title, i === 0)).join("")}</select></label>
      <label>章节原文与下级小节<textarea id="revisionText" class="field" rows="13" maxlength="120000"></textarea></label>
      <small>保留该节的标题层级和编号。保存后自动更新本群文档库，可从版本记录恢复。</small>
      <div class="actions">${btn("cancel", "取消")}${btn("saveRevision", "替换并保存新版", "primary")}</div>`,
      true,
    );
    const pick = select("editSection"),
      field = area("revisionText");
    function change() {
      const section = detail.sections[Number(pick.value)];
      editor.section = section.key;
      field.value = section.body;
    }
    change();
    pick.onchange = change;
    field.oninput = () => {
      pick.disabled = field.value !== detail.sections[Number(pick.value)].body;
    };
  }

  async function commit(record, path, body) {
    if (roomId() !== record.room) throw new Error("请回到原讨论室再操作");
    const result = await post(prefix(record.room, record.id) + path, body);
    if (roomId() !== record.room) return;
    end();
    toast(result.unchanged ? "章节内容没有变化" : "已保存第 " + result.revision + " 版，原版本已保留");
  }

  return async (b) => {
    const id = Number(b.dataset.id);
    switch (b.dataset.do) {
      case "versions":
        return history(id);
      case "viewRevision":
        return view(id, Number(b.dataset.ver));
      case "reviseDoc":
        return edit(id);
      case "saveRevision":
        return commit(editor, "/revise", {
          base: editor.base,
          section: editor.section,
          body: area("revisionText").value,
        });
      case "downloadRevision":
        return download(selected.item.title, selected.item.body);
      case "restoreRevision":
        return open(
          "恢复历史版本",
          `<p>确定将《${esc(selected.item.title)}》恢复为第 ${selected.ver} 版的内容吗？当前第 ${selected.current} 版也会保留在历史中。</p>
        <div class="actions">${btn("viewRevision", "返回", "ghost", attrs(selected.id, selected.ver))}${btn("confirmRestore", "确认恢复", "primary")}</div>`,
        );
      case "confirmRestore":
        return commit(selected, "/versions/" + selected.ver + "/restore", { base: selected.current });
    }
  };
}
