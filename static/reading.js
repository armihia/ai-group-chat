import { $, icon } from "./ui.js";

// 只记本窗口的阅读位置。消息可能分批排版，不能用整个列表的绝对滚动距离定位。
export function readingPlace(flow, log, rows, fill) {
  const jump = $("jump"),
    back = $("readingBack");
  const trail = [];
  let seen = 0,
    latest = 0,
    pin = null,
    alignedTop = 0;
  const atEnd = () => flow.scrollHeight - flow.clientHeight - flow.scrollTop < 85;
  const storageKey = () => "reading:" + log.dataset.room;
  const visibleId = (id) => {
    if (rows.has(id)) return id;
    for (const row of rows.values()) {
      if (row.message.earlierAttempts?.some((item) => item.id === id)) return row.message.id;
    }
    return id;
  };

  function capture() {
    if (!log.children.length || atEnd()) return null;
    const top = flow.getBoundingClientRect().top;
    const list = log.children;
    let lo = 0,
      hi = list.length;
    while (lo < hi) {
      const i = (lo + hi) >> 1;
      if (list[i].getBoundingClientRect().bottom < top + 12) lo = i + 1;
      else hi = i;
    }
    const node = list[lo];
    if (!node) return null;
    return { id: Number(node.dataset.mid), offset: Math.round(node.getBoundingClientRect().top - top) };
  }
  function save() {
    if (!log.dataset.room) return;
    try {
      const pos = capture();
      if (pos) sessionStorage.setItem(storageKey(), JSON.stringify({ ...pos, seen }));
      else sessionStorage.removeItem(storageKey());
    } catch {}
  }
  window.addEventListener("pagehide", save);
  function update() {
    const end = atEnd();
    if (end) seen = latest;
    jump.hidden = end;
    back.hidden = !trail.length;
    const n =
      latest > seen && seen
        ? log.children.length - (rows.get(seen)?.index ?? log.children.length - 1) - 1
        : 0;
    const label = n > 0 ? `${n} 条新消息` : "回到底部";
    if (jump.dataset.label !== label) {
      jump.innerHTML = icon("down") + label;
      jump.dataset.label = label;
    }
  }
  function bottom() {
    trail.length = 0;
    pin = null;
    flow.scrollTop = flow.scrollHeight;
    seen = latest;
    update();
  }
  function align() {
    if (!pin) return;
    pin.id = visibleId(pin.id);
    const row = rows.get(pin.id);
    if (!row) return;
    const rect = row.node.getBoundingClientRect();
    const offset =
      pin.offset === null
        ? Math.max(12, Math.round((flow.clientHeight - rect.height) / 2))
        : Math.max(pin.offset, 24 - rect.height);
    flow.scrollTop += rect.top - flow.getBoundingClientRect().top - offset;
    alignedTop = flow.scrollTop;
  }
  function position(pos, highlight) {
    pos.id = visibleId(pos.id);
    const row = rows.get(pos.id);
    if (!row) return false;
    pin = pos;
    fill(row);
    align();
    if (highlight) {
      row.node.classList.add("attention");
      setTimeout(() => row.node.classList.remove("attention"), 2200);
    }
    update();
    return true;
  }
  function locate(id) {
    const to = visibleId(Number(id));
    if (!rows.has(to)) return;
    const from = capture();
    if (from && from.id !== to && trail.at(-1)?.id !== from.id) {
      trail.push(from);
      if (trail.length > 8) trail.shift();
    }
    position({ id: to, offset: null }, true);
  }
  function previous() {
    while (trail.length) if (position(trail.pop(), true)) return;
    update();
  }
  function restore() {
    trail.length = 0;
    pin = null;
    try {
      const pos = JSON.parse(sessionStorage.getItem(storageKey()) || "null");
      if (pos && Number.isFinite(pos.offset) && rows.has(visibleId(pos.id))) {
        seen = rows.has(visibleId(pos.seen)) ? visibleId(pos.seen) : latest;
        return position(pos, false);
      }
    } catch {}
    bottom();
  }
  // 用户主动滚动后停止校正，慢速响应不能把用户拉回旧位置。
  function release() {
    pin = null;
  }
  // 输入框增高、展开侧栏或旋转屏幕时，只有原本在底部的读者才跟随末条消息。
  new ResizeObserver(() => {
    if (!flow.isConnected) return;
    if (pin) align();
    else if (jump.hidden && $("bubbleMenu").hidden && window.getSelection()?.isCollapsed)
      flow.scrollTop = flow.scrollHeight;
    update();
  }).observe(flow);
  for (const type of ["wheel", "touchstart", "pointerdown"])
    flow.addEventListener(type, release, { passive: true });
  flow.addEventListener("keydown", release);
  flow.addEventListener(
    "scroll",
    () => {
      if (pin && Math.abs(flow.scrollTop - alignedTop) > 1) release();
      update();
    },
    { passive: true },
  );
  return {
    save,
    restore,
    locate,
    previous,
    bottom,
    update,
    align,
    release,
    atEnd,
    received(last) {
      latest = last || 0;
    },
  };
}
