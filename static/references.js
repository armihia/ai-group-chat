// 在已排版的普通正文里识别编号。代码、公式、链接和不可见内容保留原样。
const catalogs = new WeakMap();
function catalog(d) {
  if (!catalogs.has(d)) {
    const memory = new Set(d.memory.flatMap((e) => [e.id, ...(e.supersedes || [])]));
    catalogs.set(d, {
      memory,
      attachments: new Map(d.messages.flatMap((m) => (m.files || []).map((f) => [f.id, f]))),
      messages: new Map(d.messages.map((m) => [m.id, m])),
      files: new Map(d.library.map((f) => [f.id, f])),
    });
  }
  return catalogs.get(d);
}

const ref = /(?<![a-zA-Z0-9_/#])([#＃M])([1-9]\d{0,14})(?![a-zA-Z0-9_])/g;
const series = /^(?:[\s、,，和与及或/]|以及|还有|对比|比较|对照|或者|vs\.?)+$/i;
const pageAfter = /^\s*(?:的\s*)?(?:第\s*\d{1,6}\s*[、,，~～\-–—至到页]|(?:pp?|pages?)\.?\s*\d)/i;

function referenceKind(before, after, previous) {
  if (/附件\s*$/.test(before)) return "attachment";
  if (/(?:文档库|资料|文件|材料)\s*$/.test(before)) return "file";
  if (/(?:消息|发言|开工文档|开工稿?|任务|工作台|回报|选择题|决定)\s*$/.test(before)) return "message";
  if (pageAfter.test(after)) return "file";
  return previous && series.test(before) ? previous : "";
}

export function bindReferences(container, message, d) {
  if (!message.body || !/[#＃M]\d/.test(message.body)) return;
  const known = catalog(d);
  for (const root of container.querySelectorAll(".message")) {
    const tree = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    const texts = [];
    while (tree.nextNode()) {
      const n = tree.currentNode;
      if (!(n instanceof Text)) continue;
      if (
        !/[#＃M]\d/.test(n.textContent) ||
        n.parentElement.closest("a,button,code,pre,.math,.katex,.ops,.message-files,svg")
      )
        continue;
      texts.push(n);
    }
    for (const node of texts) {
      const text = node.textContent;
      const fragment = document.createDocumentFragment();
      let start = 0;
      let previous = "",
        end = 0;
      for (const m of text.matchAll(ref)) {
        const id = Number(m[2]);
        const memory = m[1] === "M";
        const before = text.slice(end, m.index);
        end = m.index + m[0].length;
        previous = memory ? "" : referenceKind(before, text.slice(end), previous);
        const attachmentOnly = previous === "attachment";
        const attachment = attachmentOnly && known.attachments.get(id);
        const fileOnly = previous === "file";
        const msgOnly = previous === "message";
        const file = !attachmentOnly && !msgOnly && known.files.get(id),
          row = !attachmentOnly && !fileOnly && known.messages.get(id);
        if (memory ? !known.memory.has(id) : !file && !row && !attachment) continue;
        const token = document.createElement("button");
        token.type = "button";
        token.className = "room-ref";
        token.textContent = m[0];
        token.dataset.id = String(id);
        if (memory) {
          token.dataset.do = "openMemoryRef";
          token.title = "核对记忆 M" + id;
        } else if (attachment) {
          token.dataset.do = "sharedFile";
          token.title = attachment.name;
        } else if (row && file) {
          token.dataset.do = "roomFind";
          token.dataset.query = "#" + id;
          token.title = "这个编号同时对应消息和资料，选择要看的内容";
        } else if (file) {
          token.dataset.do = "libraryFile";
          token.title = file.name;
        } else {
          token.dataset.do = ["discussion", "brief", "report"].includes(row.kind)
            ? "document"
            : row.kind === "task"
              ? "task"
              : "locate";
          token.title = (row.title || row.body).slice(0, 135);
        }
        fragment.append(text.slice(start, m.index), token);
        start = m.index + m[0].length;
      }
      if (start) {
        fragment.append(text.slice(start));
        node.replaceWith(fragment);
      }
    }
  }
}
