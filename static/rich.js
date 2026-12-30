const katex = Reflect.get(window, "katex");

export function documentPage(doc) {
  const pending = `<p class="caption" data-load-doc="${Number(doc.revision || 1)}" role="status">正在排版文档…</p>`;
  return `<section class="markdown" data-mid="${Number(doc.id)}">${doc.html ?? pending}</section>`;
}

function typeset(node, display) {
  const raw = node.textContent.trim();
  const math = raw
    .replace(/^\\begin\{(?:equation\*?)\}([\s\S]*)\\end\{(?:equation\*?)\}$/, "$1")
    .replace(/\\(begin|end)\{align\*?\}/g, "\\$1{aligned}")
    .replace(/\\(begin|end)\{(?:gather|multline)\*?\}/g, "\\$1{gathered}")
    .replace(/\\(begin|end)\{tabular\}/g, "\\$1{array}")
    .replace(/\\(?:toprule|midrule|bottomrule)\b/g, "\\hline");
  try {
    katex.render(math, node, {
      displayMode: display,
      throwOnError: true,
      trust: false,
      strict: "ignore",
      maxSize: 25,
      maxExpand: 1000,
    });
    node.title = raw;
    return true;
  } catch {
    node.textContent = raw;
    node.classList.add("math-fallback");
    node.title = "暂时无法排版，已显示原公式";
    return false;
  }
}

// 有些成员把数学式写进了 Markdown 反引号。先找明确的 TeX，再处理同段中的短算式。
function mathHint(source) {
  if (
    !source ||
    source.length > 4096 ||
    /[$`#@]|^[a-z]:[\\/]|^\\\\|:\/\/|\\[()[\]]|\\(?:href|url|html\w*|includegraphics)\b/i.test(source)
  )
    return "";
  if (/\\[a-z]{2,}/i.test(source)) return "tex";
  // 相邻大写变量可以表示矩阵乘积，例如 MB_0。这里只归一化判别用的副本。
  const compact = source.replace(/([_^])\{[a-z]+\}/gi, "$1{x}").replace(/\b[A-Z]{2}(?=[_^][0-9{])/g, "X");
  if (
    !/^[a-z0-9α-ω\s_.^{}()[\],:'|=+−*/<>≤≥≈×÷±→⇒↔∈∞-]+$/i.test(compact) ||
    /[a-z]{2}|==|=>|\*\*|\/\/|\|\||__|(?:\.\d+){2}|\[K\d+\]/i.test(compact)
  )
    return "";
  if (/[a-z0-9α-ω][_^][{a-z0-9+−-]/i.test(compact)) return "script";
  const value = /^(?:[a-zα-ω]|[+−-]?\d+(?:\.\d+)?|[a-z]\([a-z0-9]+\))$/i.test(compact);
  const expression = /[=<>≤≥≈×÷±→⇒↔∈,]|[\w)]\s*[+−*/-]\s*[+−(\w-]/.test(compact);
  return value || expression ? "short" : "";
}

function replaceFormula(code, raw) {
  const node = document.createElement("span");
  node.className = "math inline";
  node.textContent = raw;
  // 在脱离页面的节点试排，失败时原样保留代码。
  if (!typeset(node, false)) return false;
  code.replaceWith(node);
  return true;
}

function inlineFormulas(block, priorMath) {
  const ambiguous = [];
  let mathNearby = priorMath || !!block.querySelector(".math .katex");
  for (const code of block.querySelectorAll("code")) {
    if (code.closest("pre, a, button, .math")) continue;
    const raw = code.textContent.trim();
    const hint = mathHint(raw);
    if (!hint) continue;
    if (hint === "short" || /^[a-z]_[a-z]$|^[A-Z]{2}_\d+$/i.test(raw)) ambiguous.push({ code, raw });
    else if (replaceFormula(code, raw)) mathNearby = true;
  }
  if (mathNearby) for (const { code, raw } of ambiguous) replaceFormula(code, raw);
}

function diagram(code) {
  const source = code.textContent;
  if (source.length > 24000) return;
  const frame = document.createElement("iframe");
  frame.sandbox.add("allow-scripts");
  frame.className = "diagram";
  frame.title = "Mermaid 图";
  frame.loading = "lazy";
  frame.onload = () => frame.contentWindow.postMessage(source, "*");
  frame.src = "/static/diagram.html";
  const details = document.createElement("details");
  details.innerHTML = "<summary>图表源码</summary>";
  const block = code.parentElement;
  block.replaceWith(frame, details);
  details.append(block);
}
window.addEventListener("message", (event) => {
  if (event.data?.kind !== "heyi-diagram") return;
  for (const frame of document.querySelectorAll("iframe.diagram")) {
    if (frame instanceof HTMLIFrameElement && frame.contentWindow === event.source) {
      if (event.data.failed) {
        const details = frame.nextElementSibling;
        if (details instanceof HTMLDetailsElement) details.open = true;
        frame.remove();
      } else if (Number.isFinite(event.data.height)) {
        frame.height = String(Math.min(Math.max(event.data.height, 40), 1600));
      }
    }
  }
});

export function rich(container, live = false, priorMath = false) {
  for (const a of container.querySelectorAll("a")) {
    a.target = "_blank";
    a.rel = "noopener noreferrer";
  }
  for (const node of container.querySelectorAll(".math")) {
    if (!node.querySelector(".katex")) typeset(node, node.tagName === "DIV");
  }
  const blocks = container.matches(".message, .markdown")
    ? [container]
    : container.querySelectorAll(".message, .markdown");
  for (const block of blocks) inlineFormulas(block, priorMath);
  for (const code of container.querySelectorAll("pre > code")) {
    if (code.classList.contains("language-mermaid")) {
      if (!live) diagram(code);
    } else if (/language-(?:latex|tex|math)\b/i.test(code.className)) {
      const node = document.createElement("div");
      node.className = "math block";
      node.textContent = code.textContent
        .trim()
        .replace(/^\$\$([\s\S]*?)\$\$$/, "$1")
        .replace(/^\\\[([\s\S]*?)\\\]$/, "$1");
      code.parentElement.replaceWith(node);
      typeset(node, true);
    }
  }
}

const streams = new WeakMap();
export function streamMessage(container, html) {
  const previous = streams.get(container);
  if (previous?.html === html) return;
  // 追加一段文本也可能改变前一个表格或围栏。只复用解析结果完全相同的前缀。
  const tail = document.createElement("div");
  tail.className = "message";
  tail.innerHTML = html;
  const parts = Array.from(tail.childNodes, (n) => (n instanceof Element ? n.outerHTML : n.textContent));
  let same = 0;
  while (same < parts.length && previous?.parts[same] === parts[same]) {
    tail.firstChild.remove();
    same++;
  }
  while (container.childNodes.length > same) container.lastChild.remove();
  rich(tail, true, !!container.querySelector(".katex"));
  while (tail.firstChild) container.append(tail.firstChild);
  streams.set(container, { html, parts });
}

export function preparePictures(roomPath, toast) {
  document.addEventListener("click", async (event) => {
    if (!(event.target instanceof Element)) return;
    const button = event.target.closest("button[data-figure]");
    if (!(button instanceof HTMLButtonElement) || button.disabled) return;
    const source = button.dataset.figure;
    const message = Number(button.closest("[data-mid]")?.getAttribute("data-mid") || 0);
    if (!window.confirm("加载这张图片？\n" + source)) return;
    button.disabled = true;
    try {
      const response = await fetch(roomPath() + "/picture", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Heyi": "local" },
        body: JSON.stringify({ source, message }),
      });
      if (!response.ok) throw new Error((await response.json()).detail || "加载图片失败");
      const image = new Image();
      image.className = "figure";
      image.alt = button.textContent;
      const url = URL.createObjectURL(await response.blob());
      image.src = url;
      try {
        await image.decode();
      } finally {
        URL.revokeObjectURL(url);
      }
      button.replaceWith(image);
    } catch (error) {
      toast(String(error.message || error));
    } finally {
      button.disabled = false;
    }
  });
}
