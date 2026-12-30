import { esc, icon } from "./ui.js";

export const countFiles = (files) => files.filter((f) => !f.copyOf).length;

export function fileInfo(file) {
  if (file.copyOf) return `附件 #${file.id} · 同 #${file.copyOf}`;
  if (file.hasVariants) return `附件 #${file.id} · 内容不同`;
  return "";
}

export function groupFiles(files, render) {
  const copies = files.filter((f) => f.copyOf);
  const visible = files.filter((f) => !f.copyOf);
  let html = visible
    .map(
      (f) =>
        render(f) +
        (f.compareTo
          ? `<button class="compare-outputs" data-do="compareOutputs" data-id="${f.id}" data-first="${f.compareTo}">${icon("compare")}对比附件 #${f.compareTo} 与 #${f.id}</button>`
          : ""),
    )
    .join("");
  if (copies.length)
    html += `<details class="output-copies"><summary>相同副本 · ${copies.length} 份</summary>${copies.map(render).join("")}</details>`;
  return html;
}

export function reportFiles(room, files) {
  return groupFiles(
    files,
    (f) => `<div class="report-file">
    <a href="/api/rooms/${room}/attachments/${f.id}" download title="下载 ${esc(f.name)}">${icon("download")}<span>${esc(f.name)}${fileInfo(f) ? `<small>${fileInfo(f)}</small>` : ""}</span></a>
    <button data-do="sharedFile" data-id="${f.id}">预览</button>
  </div>`,
  );
}

export function diffView(pair) {
  const { first, second, changes } = pair;
  const addresses = pair.links?.length
    ? `<div class="different-paths"><b>渲染后正文一致，${pair.links.length} 处链接地址不同</b><p>链接指向的实际文件尚未核对。</p>
    <div class="path-list">${pair.links.map(([a, b]) => `<div><span>− ${esc(a)}</span><span>＋ ${esc(b)}</span></div>`).join("")}</div></div>`
    : "";
  const link = (id) =>
    `<button data-do="sharedFile" data-id="${id}">查看附件 #${id}${icon("right")}</button>`;
  const list = changes
    .map(
      (s) =>
        `<span class="${s.startsWith("@@") ? "range" : s.startsWith("+") ? "insert" : s.startsWith("-") ? "remove" : ""}">${esc(s)}</span>`,
    )
    .join("\n");
  return `<div class="diff-head"><b>${esc(pair.name)}</b><small>来自回报 #${pair.report} · 按正文逐行对比</small></div>
    <div class="diff-open"><div>${link(first)}<small>− 仅 #${first} 有的行</small></div><div>${link(second)}<small>＋ 仅 #${second} 有的行</small></div></div>
    ${addresses}${addresses ? "<details><summary>查看完整逐行差异</summary>" : ""}${list ? `<pre class="output-diff" tabindex="0" aria-label="正文差异">${list}</pre>` : "<p>可提取的正文一致。换行、编码或文件格式可能不同，请查看原件。</p>"}${addresses ? "</details>" : ""}`;
}
