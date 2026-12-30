import { esc } from "./ui.js";
import { readingPlace } from "./reading.js";

// 同一条提问卡在同一步时只展示最新错误，保留每次尝试的编号和时间。
function foldRetries(messages) {
  const display = [];
  for (const m of messages) {
    const last = display.at(-1);
    if (
      m.kind === "error" &&
      m.author === "system" &&
      m.step?.retryMember &&
      last?.kind === "error" &&
      last.author === "system" &&
      last.step?.retryMember === m.step.retryMember &&
      last.step.request === m.step.request &&
      last.step.document === m.step.document &&
      last.body === m.body
    ) {
      const earlier = last.earlierAttempts || [];
      earlier.push({ id: last.id, created: last.created });
      display[display.length - 1] = { ...m, earlierAttempts: earlier };
    } else display.push(m);
  }
  return display;
}
// 保留每条消息的定位点。长记录只在视口附近挂载气泡、公式和操作按钮。
export function transcript(log, flow, draw, renderOlder) {
  const rows = new Map();
  const queue = new Set();
  const loading = new Set();
  let frame = 0;
  let sending = false;
  const reading = readingPlace(flow, log, rows, fill);

  async function loadOlder() {
    if (sending || !loading.size) return;
    sending = true;
    const batch = [...loading].slice(0, 24);
    const rid = log.dataset.room;
    let html = {};
    try {
      html = await renderOlder(
        rid,
        batch.map((r) => r.message.id),
      );
    } catch {
      // 连接中断仍可阅读和复制已收到的原文。
    } finally {
      sending = false;
      for (const row of batch) {
        loading.delete(row);
        const m = row.message;
        if (log.dataset.room !== rid || rows.get(m.id) !== row || !m.deferredHtml) continue;
        const failed = typeof html[m.id] !== "string";
        m.fallbackHtml = failed;
        m.html = failed ? `<p class="raw">${esc(m.body)}</p>` : html[m.id];
        m.deferredHtml = false;
        queue.add(row);
      }
      if (queue.size && !frame) frame = requestAnimationFrame(paint);
      if (loading.size) queueMicrotask(loadOlder);
    }
  }

  function fill(row) {
    if (row.ready) return;
    const { node, message, notices } = row;
    queue.delete(row);
    if (message.deferredHtml) {
      loading.add(row);
      queueMicrotask(loadOlder);
      return;
    }
    row.ready = true;
    node.classList.remove("waiting-bubble");
    node.style.removeProperty("height");
    draw(node, message, notices);
    if (message.fallbackHtml) {
      const retry = document.createElement("button");
      retry.className = "retry-layout";
      retry.textContent = "排版失败，重试";
      retry.onclick = () => {
        retry.disabled = true;
        retry.textContent = "正在排版…";
        row.ready = false;
        message.deferredHtml = true;
        fill(row);
      };
      node.querySelector(".content")?.append(retry);
    }
  }

  function placeholder(row, height) {
    const { node, message } = row;
    row.ready = false;
    node.classList.add("waiting-bubble");
    node.style.height = Math.ceil(height) + "px";
    // 浏览器页内查找仍能匹配未排版的原话。
    const text = document.createElement("span");
    text.setAttribute("hidden", "until-found");
    text.textContent = message.body;
    text.addEventListener("beforematch", () => fill(row), { once: true });
    node.replaceChildren(text);
  }

  function paint() {
    frame = 0;
    const top = flow.getBoundingClientRect().top;
    const bottom = top + flow.clientHeight;
    const waiting = [];
    for (const row of queue) {
      const rect = row.node.getBoundingClientRect();
      const distance = Math.max(0, top - rect.bottom, rect.top - bottom);
      if (distance > 1100) queue.delete(row);
      else waiting.push({ row, distance, above: rect.bottom <= top });
    }
    waiting.sort((a, b) => a.distance - b.distance);
    const start = performance.now();
    for (const { row, above } of waiting) {
      const anchor = above ? row.node.nextElementSibling : null;
      const before = anchor?.getBoundingClientRect().top;
      fill(row);
      // 补齐上方消息时以其后继为锚点，防止推走正在阅读的内容。
      if (anchor) flow.scrollTop += anchor.getBoundingClientRect().top - before;
      if (performance.now() - start > 7) break;
    }
    reading.align();
    if (queue.size) frame = requestAnimationFrame(paint);
  }

  const observer = new IntersectionObserver(
    (entries) => {
      const selection = window.getSelection();
      for (const entry of entries) {
        const node = entry.target;
        const row = rows.get(Number(node.getAttribute("data-mid")));
        if (!row || row.node !== node) continue;
        if (entry.isIntersecting) {
          if (!row.ready) queue.add(row);
        } else {
          queue.delete(row);
          if (
            !row.ready ||
            node.contains(document.activeElement) ||
            (selection && !selection.isCollapsed && selection.containsNode(node, true)) ||
            node.querySelector("details[open],img.figure,iframe")
          )
            continue;
          placeholder(row, entry.boundingClientRect.height);
        }
      }
      if (queue.size && !frame) frame = requestAnimationFrame(paint);
    },
    { root: flow, rootMargin: "950px 0px" },
  );

  function render(room, messages, notifications, continueFrom) {
    messages = foldRetries(messages);
    if (log.dataset.room !== room) {
      reading.release();
      observer.disconnect();
      rows.clear();
      queue.clear();
      loading.clear();
      log.replaceChildren();
      log.dataset.room = room;
    }
    const fragment = document.createDocumentFragment();
    const windowed = messages.length > 30 || messages.reduce((n, m) => n + m.body.length, 0) > 32000;
    const cols = Math.max(14, Math.floor((Math.min(flow.clientWidth - 36, 900) * 0.76) / 15));
    for (let i = 0; i < messages.length; i++) {
      const m = messages[i];
      const notices = notifications.get(m.id) || [];
      const key = [
        m.id,
        m.state,
        m.approvalInfo?.autoReview,
        m.files?.length,
        m.revision,
        !!m.canExtractBrief,
        m.pendingBrief,
        m.choiceId,
        !!m.choicePreview,
        m.briefStatus,
        m.briefVerdict,
        m.quickTargetId,
        m.replyMessage,
        m.earlierAttempts?.length,
        continueFrom === m.id,
        !!m.contextInfo,
        ...notices.map((n) => n.id),
      ].join("-");
      const old = rows.get(m.id);
      const virtual =
        windowed &&
        ["text", "review", "reply", "explanation"].includes(m.kind) &&
        !m.decision &&
        !m.choicePreview &&
        m.author !== "system";
      if (old?.key === key) {
        old.message = m;
        old.index = i;
        if (virtual && !old.virtual) {
          old.virtual = true;
          observer.observe(old.node);
        }
        continue;
      }
      const node = old?.node || document.createElement("article");
      if (old) {
        observer.unobserve(node);
        queue.delete(old);
      } else {
        node.dataset.mid = String(m.id);
        fragment.append(node);
      }
      node.className = m.author;
      const row = { node, key, message: m, notices, ready: false, virtual, index: i };
      rows.set(m.id, row);
      if (!virtual || old?.ready || i >= messages.length - 2) fill(row);
      else {
        const lines = m.body.split("\n").reduce((n, s) => n + Math.max(1, Math.ceil(s.length / cols)), 0);
        placeholder(row, 80 + lines * 26);
      }
      if (virtual) observer.observe(node);
    }
    if (fragment.childElementCount) log.append(fragment);
    if (rows.size > messages.length) {
      const ids = new Set(messages.map((m) => m.id));
      for (const [id, row] of rows)
        if (!ids.has(id)) {
          observer.unobserve(row.node);
          queue.delete(row);
          row.node.remove();
          rows.delete(id);
        }
    }
    reading.received(messages.at(-1)?.id);
  }
  return { render, ...reading };
}
