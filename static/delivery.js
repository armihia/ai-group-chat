import {
  $,
  area,
  agents,
  efforts,
  avatar,
  dialog,
  esc,
  icon,
  input,
  labels,
  option,
  select,
  reason,
} from "./ui.js";
import { taskPicker } from "./task-picker.js";
import { documentPage } from "./rich.js";
import { modelPicker, familyOf } from "./model-picker.js";
import { automaticSetup, automaticFields, bindAutomatic, automaticSummary } from "./automatic.js";

function accessFields(existing, automatic, draft = "") {
  const prefix = existing ? "新建分支 · " : "";
  return `<section class="chunk codex-access">
    <label>Codex 执行权限
      <select class="field" id="codexAccess">
        ${existing && draft ? '<option value="new:ask">独立新任务 · 按需审批</option><option value="new:network">独立新任务 · 允许联网，其他操作按需审批</option>' : ""}
        ${existing ? '<option value="inherit">接续原任务 · 沿用原权限</option>' : ""}
        <option value="ask">${prefix}按需审批</option>
        <option value="network">${prefix}允许联网，其他操作按需审批</option>
        <option value="offline">${prefix}仅离线，不申请额外权限</option>
      </select>
    </label>
    <small id="accessHint"></small>
    ${automatic ? `<label id="autoHandoffLabel" class="review-toggle"><input type="checkbox" id="autoHandoff">末次输入达到 10 万 token 后，下次起用摘要交接</label>` : ""}
    <div id="autoReviewField">
      <label class="review-toggle"><input type="checkbox" id="autoReview">${automatic ? "本轮全自动的 Codex 开工自动审批" : "本次开工自动审批"}</label>
      <small>由 Codex 审核权限申请，通过后自动继续。业务选择仍由你回答。</small>
    </div>
    <label id="accessScopeLabel">${automatic ? "本轮全自动的" : "本次"}付费接口与预算${draft ? "" : "（可选）"}
      ${draft ? `<small class="scope-warning">开工稿涉及付费。${automatic ? "请填写本轮全自动通用的预算上限。" : "请核对付费接口和预算，按需修改后再授权。"}</small>` : ""}
      <textarea id="accessScope" class="field" rows="2" maxlength="2000" placeholder="仅付费调用需要填写接口和预算上限，请勿填写密钥。"></textarea>
      <small>可向任务所需的命令行工具和模型提供项目材料，严禁发送密钥等凭证。${draft ? "" : "留空禁止付费。"}计费和限额由项目控制。</small>
    </label>
  </section>`;
}

function bindAccess(existing, automatic, draft = "", quick = false) {
  const picker = select("codexAccess");
  const scope = area("accessScope");
  if (draft && !automatic) {
    if (draft !== "请核对付费接口和预算") scope.value = draft;
    scope.rows = Math.min(9, Math.max(3, Math.ceil(scope.value.length / 32)));
  }
  const updateAccess = () => {
    const handoff = picker.value.startsWith("handoff:");
    const fresh = handoff || picker.value.startsWith("new:");
    const mode = picker.value.replace(/^(new|handoff):/, "");
    const fork = existing && !fresh && mode !== "inherit";
    if ($("autoHandoffLabel")) $("autoHandoffLabel").hidden = handoff;
    $("autoReviewField").hidden = mode === "offline";
    const review = input("autoReview");
    if (mode === "offline") review.checked = false;
    const autoReview = review.checked;
    const session = dialog().querySelector(".session-confirm");
    if (session instanceof HTMLElement) session.hidden = fresh;
    const hint = {
      inherit: "沿用 Codex 返回的权限。若原任务已关闭审批，无法申请联网，可改用按需审批的分支。",
      ask: "默认限制网络，可申请临时权限。",
      network: "此任务可直接联网，不限制域名。",
      offline: "仅在项目工作区离线执行，不申请额外权限。",
    };
    $("accessHint").textContent =
      (handoff
        ? "开独立新任务，只带交接摘要和本次交付，旧授权不沿用。"
        : fresh
          ? "在同一项目新建任务，不复制旧会话的消息和派发限制。"
          : fork
            ? "保留原上下文，在同一项目另开任务。原会话设置不变。"
            : "") +
      hint[mode] +
      (automatic ? " 适用于这次全自动的全部开工。" + (fork ? "每次从所选会话新建分支。" : "") : "");
    $("accessScopeLabel").hidden = mode === "offline";
    if (draft && mode === "offline") $("accessHint").textContent += " 本稿的云端步骤将无法执行。";
    if (existing && !fresh && mode !== "offline")
      $("accessHint").textContent += " 原会话中的外发禁令可能仍然有效。";
    const authorize = !!draft && mode !== "offline";
    const quickButton = dialog().querySelector("[data-do=confirmQuick]");
    if (quickButton)
      quickButton.textContent = handoff
        ? authorize
          ? "确认授权并摘要交接"
          : "摘要交接并发放"
        : authorize
          ? "确认本次授权并发放"
          : "确认发放";
    if ($("autoQueue")) {
      input("autoQueue").disabled = fork || fresh || autoReview;
      if (fork || fresh || autoReview) input("autoQueue").checked = false;
    }
    const queue = dialog().querySelector("[data-do=executeWithOwner]");
    if (queue instanceof HTMLButtonElement) queue.hidden = fresh || fork || authorize || autoReview;
    if ($("queueInfo")) $("queueInfo").hidden = fresh || fork || authorize || autoReview;
    const submit = dialog().querySelector("[data-do=execute]");
    if (submit) {
      submit.textContent = handoff
        ? authorize
          ? "确认授权并摘要交接"
          : "摘要交接并发放"
        : fresh
          ? "确认授权并新建任务"
          : authorize
            ? fork
              ? "确认授权并新建分支"
              : "确认授权并执行"
            : fork
              ? "新建分支并执行"
              : existing
                ? "仅直接接续"
                : "确认并执行";
      submit.classList.toggle("primary", !existing || fork || fresh || authorize);
      submit.classList.toggle("ghost", existing && !fork && !fresh && !authorize);
    }
    if (existing && mode === "inherit" && (quick || authorize || autoReview))
      $("accessHint").textContent += " 仅直接接续，若原窗口占用请选择分支。";
    if (automatic && mode === "inherit" && input("autoHandoff")?.checked)
      $("accessHint").textContent += " 自动交接后改为同项目新任务，默认限制网络、按需审批。";
  };
  picker.onchange = updateAccess;
  input("autoReview").onchange = updateAccess;
  if ($("autoHandoff")) input("autoHandoff").onchange = updateAccess;
  updateAccess();
}

function readAccess(required) {
  const value = select("codexAccess").value;
  const mode = value.replace(/^(new|handoff):/, "");
  const handoff = value.startsWith("handoff:") ? Number(select("codexAccess").dataset.handoff) : 0;
  const scope = mode === "offline" ? "" : area("accessScope").value.trim();
  if (required && mode !== "offline" && !scope) {
    area("accessScope").focus();
    throw new Error("请先确认本次付费接口与预算");
  }
  return {
    mode,
    scope,
    fresh: !!handoff || value.startsWith("new:"),
    handoff,
    ...(input("autoReview").checked ? { auto_review: true } : {}),
  };
}

export function deliveryPanel({ data, post, get, open, btn, footer, end, project }) {
  let doc,
    member,
    destination,
    selectedMemory,
    charter,
    catalog,
    pending,
    notice,
    automatic,
    recovery,
    model,
    request,
    sequence = 0;
  const cfg = () => data().room.settings;
  const isCC = () => member === "claude" && cfg().claude_channel === "cc";
  const provider = () => (isCC() ? "cc" : member === "codex" ? "codex" : "agy");
  function target() {
    const dest = selected();
    if (!dest) return null;
    return {
      member,
      claude_channel: member === "claude" ? cfg().claude_channel : undefined,
      ...(dest.native ? { native: dest.native } : { project: dest.project }),
    };
  }
  const tasks = taskPicker({ data, post, target, update, document: () => doc });
  async function offerHandoff(previous, auto = false, restore = false) {
    if (!previous) return;
    const picker = select("codexAccess"),
      room = data().room.id;
    const slot = document.createElement("div");
    slot.className = "handoff";
    slot.textContent = `读取开工 #${previous} 的交接摘要…`;
    picker.closest("label").after(slot);
    function addChoices() {
      picker.dataset.handoff = String(previous);
      for (const [key, label] of [
        ["ask", "按需审批"],
        ["network", "允许联网"],
        ["offline", "仅离线"],
      ]) {
        picker.add(new Option(`摘要交接 #${previous} · ${label}`, "handoff:" + key));
      }
    }
    if (restore) {
      addChoices();
      picker.value = "handoff:" + picker.value;
      picker.dispatchEvent(new Event("change"));
    }
    try {
      const result = await get(`/api/rooms/${room}/tasks/${previous}/handoff`);
      if (!slot.isConnected || data().room.id !== room) return;
      if (!restore) addChoices();
      const size = result.lastInput
        ? `上次开工最后一次输入 ${result.lastInput.toLocaleString()} token`
        : "原会话长度未知";
      const long = result.lastInput >= 100000;
      slot.innerHTML = `<strong>${size}${long ? " · 建议摘要交接" : ""}</strong>
        <small>${auto ? "开启后每次用最新回报交接，不继承整条旧会话。" : "在同一项目另开任务，只带必要进展和回查位置。"}</small>
        <div class="row"><button type="button" class="ghost">使用摘要交接</button><small>${result.body.length.toLocaleString()} 字符</small></div>
        <details><summary>核对交接摘要 #${previous}</summary><div class="raw">${esc(result.body)}</div></details>`;
      slot.querySelector("button").onclick = () => {
        const mode = picker.value.split(":").pop();
        picker.value = "handoff:" + (mode === "inherit" ? "ask" : mode);
        picker.dispatchEvent(new Event("change"));
        picker.focus({ preventScroll: true });
      };
    } catch {
      slot.textContent = "暂时无法读取上次交接摘要，当前选择已保留。";
    }
  }
  // 从本群已回报的交付恢复。临时改选、取消、失败和其他渠道都不覆盖上次的选择。
  function lastDelivery(agent = "") {
    return data().messages.findLast((m) => {
      const d = m.delivery;
      if (m.kind !== "task" || m.state !== "returned" || !d || (agent && d.member !== agent)) return false;
      if (d.member !== "claude") return true;
      const source = d.session?.source || (d.native_id ? "agy" : "");
      return !!source && (source === "cc") === (cfg().claude_channel === "cc");
    });
  }
  function clearBackground() {
    selectedMemory = new Set();
    charter = 0;
    for (const el of dialog().querySelectorAll(".share-memory input")) {
      if (el instanceof HTMLInputElement) el.checked = false;
    }
  }
  function previousBackground(current) {
    const reuse = $("reuseBackground");
    reuse.hidden = true;
    const last = lastDelivery(member);
    if (
      !current ||
      !last ||
      (current.native?.id || "") !== last.delivery.native_id ||
      project(last.project)?.path !== current.path
    )
      return;
    const info = data().messages.find((m) => m.kind === "report" && m.related === last.id)?.contextInfo;
    if (!info) return;
    const entries = data().memory.filter((m) => m.status === "active" && info.memories?.includes(m.id));
    const rules = info.charter && info.charter === data().roomCharter.current.id;
    const count = entries.length + (rules ? 1 : 0);
    if (!count) return;
    reuse.hidden = false;
    reuse.textContent = `勾选上次交付的 ${count} 项背景`;
    reuse.onclick = () => {
      for (const entry of entries) selectedMemory.add(entry.id);
      if (rules) charter = info.charter;
      for (const el of dialog().querySelectorAll(".share-memory input")) {
        if (el instanceof HTMLInputElement)
          el.checked = el.value === "charter" ? !!charter : selectedMemory.has(Number(el.value));
      }
    };
  }
  function binding() {
    const settings = cfg();
    const key = member === "claude" && !settings.claude_project ? "agy" : member;
    return { local: settings[key + "_project"], native: isCC() ? null : settings.native?.[key] };
  }
  function previousModel(task) {
    if (!task) return "";
    const choice = data().messages.find((m) => m.kind === "report" && m.related === task.id)?.contextInfo
      ?.model;
    return choice?.explicit ? choice.id : "";
  }
  function modelName() {
    const current = familyOf(data(), member, model);
    const configured = cfg()[member];
    const effort =
      model && !current?.efforts?.includes(configured.effort) ? current?.default : configured.effort;
    return (
      (current?.label || model || configured.model || "CLI 默认") +
      (effort ? " · 思考强度 " + (efforts[effort] || effort) : "")
    );
  }
  function selected() {
    if (!destination) return null;
    if (destination.startsWith("native:")) {
      const row = catalog?.[provider()]?.[Number(destination.slice(7))];
      if (!row?.available) return null;
      return { name: row.name, path: row.path, native: { id: row.id, path: row.path } };
    }
    const local = project(destination);
    if (!local) return null;
    const bound = binding();
    if (bound.local === local.id && bound.native) {
      return {
        name: bound.native.name,
        path: local.path,
        native: { id: bound.native.id, path: local.path },
      };
    }
    return { name: local.name, path: local.path, project: local.id };
  }
  function nativeDestination(id, path) {
    const rows = catalog?.[provider()] || [];
    const matches = rows.filter((r) => r.available && r.id === id && r.path === path);
    return matches.length === 1 ? "native:" + rows.indexOf(matches[0]) : "";
  }
  function update() {
    const current = selected();
    const detail = $("destPath");
    detail.textContent = current ? current.path : "";
    detail.hidden = !current;
    previousBackground(current);
    const confirm = dialog().querySelector('[data-do="confirm"]');
    if (confirm instanceof HTMLButtonElement)
      confirm.disabled =
        !!reason(member) ||
        !current ||
        !tasks.ready() ||
        (!!model && !familyOf(data(), member, model)) ||
        !cfg()[member] ||
        (member === "claude" && !cfg().claude.model);
  }
  function destinations() {
    const native = catalog?.[provider()] || [];
    const bound = binding();
    let resume = 0;
    let savedSession = null;
    if (recovery?.pending && (!recovery.settings.native || catalog)) {
      recovery.pending = false;
      const prior = recovery.settings;
      const bindingNow = binding();
      const unchanged = member !== "claude" || cfg().claude_channel === (prior.claude_channel || "agy");
      if (unchanged) {
        if (prior.native) destination = nativeDestination(prior.native.id, prior.native.path);
        else if (project(prior.project) && !(prior.project === bindingNow.local && bindingNow.native))
          destination = prior.project;
      }
      if (destination) {
        savedSession = prior.session;
        const checked = (prior.memories || []).filter((i) =>
          data().memory.some((e) => e.id === i && e.status === "active"),
        );
        selectedMemory = new Set(checked);
        if (prior.charter_id && data().roomCharter.current.id === prior.charter_id)
          charter = prior.charter_id;
        const excluded =
          (prior.memories?.length || 0) - checked.length + (prior.charter_id && !charter ? 1 : 0);
        if (excluded)
          notice = `上次勾选的 ${excluded} 项背景已变化。保留其余选择，请在「附带记忆与约定」核对。`;
        for (const el of dialog().querySelectorAll(".share-memory input")) {
          if (el instanceof HTMLInputElement)
            el.checked = el.value === "charter" ? !!charter : selectedMemory.has(Number(el.value));
        }
      } else notice = "上次的项目或渠道已变化，请重新选择交付位置和背景。";
    }
    if (pending && (!pending.delivery.native_id || catalog)) {
      const task = pending;
      pending = null;
      const local = project(task.project);
      const prior = task.delivery;
      if (prior.native_id) {
        destination = nativeDestination(prior.native_id, local?.path);
      } else if (local && !(bound.local === local.id && bound.native)) {
        destination = local.id;
      }
      if (!destination) notice = "无法核实上次交付的项目或目录，请重新选择。";
      else if (prior.session?.resumed || prior.retry_session) resume = task.id;
    }
    const options = native
      .map((r, i) => {
        const linked = bound.native?.id === r.id && project(bound.local)?.path === r.path;
        const duplicate = native.some((other) => other.id !== r.id && other.path === r.path);
        const text =
          (linked ? "本讨论 · " : "") +
          r.name +
          (duplicate ? " [" + r.id.slice(0, 8) + "]" : "") +
          " · " +
          r.path;
        const value = "native:" + i;
        return `<option value="${value}" ${value === destination ? "selected" : ""} ${r.available ? "" : "disabled"}>${esc(text)}${r.available ? "" : "（目录不存在）"}</option>`;
      })
      .join("");
    const localOptions = data()
      .projects.map((p) => option(p.id, p.name + " · " + p.path, p.id === destination))
      .join("");
    const error = catalog?.errors?.[provider()];
    const hint = $("catalogNote");
    hint.textContent =
      notice ||
      (isCC()
        ? "Claude Code 按本地项目目录工作。"
        : !catalog
          ? "正在读取客户端项目…"
          : error
            ? "客户端项目暂不可用，" + error
            : !native.length
              ? "未找到已有项目，可以添加本地目录。"
              : "");
    hint.hidden = !hint.textContent;
    const picker = select("dest");
    picker.innerHTML =
      option(
        "",
        pending ? "正在核对上次项目 · " + pending.delivery.project_name : "请选择项目",
        !destination,
      ) +
      (options
        ? `<optgroup label="${provider() === "codex" ? "Codex" : "Antigravity"} 原生项目">${options}</optgroup>`
        : "") +
      (localOptions ? `<optgroup label="本地项目库">${localOptions}</optgroup>` : "");
    picker.onchange = () => {
      if (recovery) recovery.pending = false;
      if (destination && destination !== picker.value) clearBackground();
      pending = null;
      notice = "";
      destination = picker.value;
      tasks.reset();
      destinations();
    };
    if (resume) return tasks.retry(resume);
    if (savedSession) return tasks.retry(0, savedSession);
    tasks.draw();
  }
  function show() {
    open(
      recovery ? "调整后继续全自动" : automatic ? "设置全自动模式" : "选择执行成员、项目和任务",
      `
      ${automatic ? automaticFields(data, automatic) : `<div class="chunk"><b>${esc(doc.title)}</b><p>${esc(doc.body.slice(0, 125))}${doc.body.length > 125 ? "…" : ""}</p></div>`}
      <div class="executor">
        <h3>执行成员</h3>
        <div class="choice">${agents.map((agent) => btn("executor", avatar(agent) + labels[agent], agent === member ? "picked" : "", `data-name="${agent}" aria-pressed="${member === agent}" ${reason(agent) ? `disabled title="${esc(reason(agent))}"` : ""}`)).join("")}</div>
        <label>执行模型${modelPicker(data(), member, "deliveryModel", model, "执行模型")}</label>
        <small><span id="deliveryChoice">${esc(modelName())}</span>${member === "claude" ? " · 通过 " + (isCC() ? "Claude Code" : "Antigravity") + " 调用" : ""}</small>
      </div>
      <label>执行项目<select id="dest"></select><small id="destPath"></small></label>
      <small id="catalogNote"></small>
      <div class="row">${btn("addProject", icon("plus") + "添加本地项目", "ghost")}${btn("reloadTargets", icon("refresh") + "刷新", "toRight")}</div>
      <section id="deliveryTask"></section>
      <details class="share-memory"><summary>附带记忆与约定（可选）</summary>
        <button type="button" id="reuseBackground" class="ghost" hidden></button>
        ${data().roomCharter.current.body ? `<label><input type="checkbox" value="charter" ${charter ? "checked" : ""}>本群生效约定 · 全文</label>` : ""}
        ${
          data()
            .memory.filter((m) => m.status === "active")
            .map(
              (m) =>
                `<label><input type="checkbox" value="${m.id}" ${selectedMemory.has(m.id) ? "checked" : ""}>${esc(m.title)}${m.file ? " · 资料 #" + m.file + (m.reading === "full" ? " 全文" : " 节选") : ""}</label>`,
            )
            .join("") || "<small>还没有生效的记忆</small>"
        }
      </details>
      <p>${automatic ? "每次都会附带勾选的背景。选新建则每次另开任务，选已有任务则持续接续它。" : "只交付这份文档和勾选的背景。已有任务会保留历史，本群项目关联不变。"}</p>
      ${footer("confirm", automatic ? "核对全自动设置" : "核对交付内容")}`,
      true,
    );
    destinations();
    select("deliveryModel").onchange = () => {
      model = select("deliveryModel").value;
      $("deliveryChoice").textContent = modelName();
      update();
    };
    if (automatic) bindAutomatic(data, automatic);
    for (const el of dialog().querySelectorAll(".share-memory input")) {
      if (el instanceof HTMLInputElement)
        el.onchange = () => {
          if (el.value === "charter") charter = el.checked ? data().roomCharter.current.id : 0;
          else if (el.checked) selectedMemory.add(Number(el.value));
          else selectedMemory.delete(Number(el.value));
        };
    }
  }
  async function loadCatalog() {
    const id = ++sequence;
    const result = await post("/api/projects/catalog", {}, false);
    if (id !== sequence) return;
    // 按当前选择的项目编号和目录重新定位，刷新期间用户可能已经改选。
    const native = destination.startsWith("native:") ? selected()?.native : null;
    catalog = result;
    if (native) {
      destination = nativeDestination(native.id, native.path);
      if (!destination) {
        notice = "所选项目或目录已变化，请重新选择。";
        tasks.reset();
        clearBackground();
      }
    }
    if (dialog().open && $("dest")) return destinations();
  }
  function confirm() {
    const dest = selected();
    if (!dest) throw new Error("请先选择执行项目");
    const plan = automatic ? automaticSummary(data, automatic) : "";
    const draft =
      (automatic ? data().messages.find((m) => m.id === automatic.document) : doc)?.scopeDraft || "";
    request = {
      ...target(),
      ...tasks.request(),
      memories: [...selectedMemory],
      charter_id: charter,
      document: doc.id,
      ...(automatic || {}),
      choice: cfg()[member],
      model,
      template: data().templates?.[member] || data().templates?.shared,
      confirm: true,
    };
    open(
      (automatic ? "确认自动交付给 " : "确认交付给 ") + labels[member],
      `
      <div class="chunk">
        <div class="row">${avatar(member)}<b>${labels[member]}</b><span>${esc(modelName())}</span></div>
        <h3>${esc(dest.name)}</h3><p>${esc(dest.path)}</p>
        <small>${dest.native ? "项目 ID · " + esc(dest.native.id) : "本地项目目录"}</small>
        ${tasks.summary()}
      </div>
      ${member === "codex" ? accessFields(!!request.session, automatic, draft) : ""}
      ${plan || `<h3>${esc(doc.title)}</h3>${documentPage(doc)}`}
      ${charter ? `<details class="chunk"><summary>附带本群约定 #${charter}</summary><p class="raw">${esc(data().roomCharter.current.body)}</p></details>` : ""}
      ${data()
        .memory.filter((m) => selectedMemory.has(m.id))
        .map(
          (m) =>
            `<details class="chunk"><summary>${esc(m.title)}${m.file ? " · 资料 #" + m.file + (m.reading === "full" ? " 全文" : " 节选") : ""}</summary><p class="raw">${esc(m.body)}</p></details>`,
        )
        .join("")}
      ${
        request.template
          ? `<details><summary>执行指令与交付要求</summary><p class="raw">${esc(request.template.text)}</p></details>
      <div class="chunk">要求交付 · ${esc(request.template.files.join("、") || "未指定额外文件")}</div>`
          : ""
      }
      <p>确认后，${isCC() ? "Claude Code 可以在所选项目内读写文件，不运行终端命令" : labels[member] + (member === "claude" ? "（Antigravity）" : "") + " 可以在所选项目内修改文件、运行沙箱命令"}。开工文档与工作回报会保存在项目内的交付目录，回报发回本群。${cfg().mode === "paired" ? "已关联的项目也会同步回报正文。" : ""}</p>
      ${
        automatic
          ? `<p>开启后将持续消耗所选成员的额度，允许在此项目执行自动生成的工程任务。可随时关闭自动派发。${member === "codex" ? "需要本人确认的权限申请仍会暂停执行。禁止部署。" : "禁止付费和部署，严禁发送凭证。"}</p>
          ${request.session?.source === "codex" ? `<label class="archive-option"><input type="checkbox" id="autoQueue">任务被占用时允许自动排队，沿用原 Codex 客户端的模型、权限与审批设置</label>` : ""}
          ${footer("startAutomatic", recovery ? "确认调整并恢复" : "开启全自动", btn("backDelivery", "重新选择"))}`
          : request.session?.source === "codex"
            ? `<section class="owner-queue">
             <div class="chunk" id="queueInfo"><b>原任务已在 Codex 打开时</b>
               <p>「仅直接接续」遇到写入冲突会停止。允许排队后，AI群会先尝试直接接续，遇到冲突才交给原客户端。</p>
               <p>排队执行沿用原客户端的模型、权限和审批设置，可能与上方不同。领取前可以撤回，领取后请在原会话审批、引导或停止。回报仍发回本群。</p>
             </div>
             <div class="actions">${btn("backDelivery", "重新选择")}${btn("execute", "仅直接接续", "ghost")}${btn("executeWithOwner", "允许排队并执行", "primary")}</div>
           </section>`
            : footer("execute", "确认并执行", btn("backDelivery", "重新选择"))
      }`,
      true,
    );
    if (member === "codex") {
      bindAccess(!!request.session, automatic, draft);
      const past = recovery?.settings;
      let priorHandoff = 0;
      if (
        past?.member === "codex" &&
        (past.native
          ? past.native.id === dest.native?.id && past.native.path === dest.path
          : past.project === dest.project) &&
        (past.session?.id || "") === (request.session?.id || "")
      ) {
        if (past.access && [...select("codexAccess").options].some((o) => o.value === past.access.mode)) {
          select("codexAccess").value = past.access.mode;
          area("accessScope").value = past.access.scope || "";
          input("autoReview").checked = !!past.access.auto_review;
          if (input("autoQueue")) input("autoQueue").checked = !!past.allow_owner_queue;
          input("autoHandoff").checked = !!recovery.auto_handoff;
          if (!request.session && past.handoff) priorHandoff = past.handoff;
          select("codexAccess").dispatchEvent(new Event("change"));
        }
      }
      const prior = data().messages.findLast(
        (m) =>
          m.kind === "task" &&
          m.state === "returned" &&
          m.delivery?.member === "codex" &&
          project(m.project)?.path === dest.path &&
          (!request.session || m.delivery.session?.session_id === request.session.id),
      );
      offerHandoff(priorHandoff || prior?.id, !!automatic, !!priorHandoff);
    }
  }
  return {
    quick(document, previous) {
      const target = data().quickTarget;
      if (
        !document ||
        !target ||
        target.member !== "codex" ||
        target.id !== previous ||
        data().pendingBrief !== document.id
      )
        throw new Error("待发放文档或项目已变化，请重新核对");
      open(
        `核对本次发放 #${document.id}`,
        `<div class="chunk"><b>${esc(document.title)}</b>
          <p>Codex · ${esc(target.project_name)} · 上次开工 #${previous}</p>
          <small>${esc(target.path)}</small></div>
          ${accessFields(!!target.resumed, false, document.scopeDraft)}
          <details><summary>查看开工稿原文</summary>${documentPage(document)}</details>
          <div class="actions">${btn("cancel", "取消")}${btn("confirmQuick", "确认发放", "primary", `data-id="${document.id}" data-previous="${previous}"`)}</div>`,
        true,
      );
      bindAccess(!!target.resumed, false, document.scopeDraft, true);
      offerHandoff(previous);
    },
    open(document, retryTask = null, auto = false, saved = null) {
      automatic = auto ? automaticSetup(data()) : null;
      recovery = saved ? { ...saved, pending: true } : null;
      doc = document;
      tasks.reset();
      clearBackground();
      pending = recovery ? null : retryTask || lastDelivery();
      notice = "";
      member = pending?.delivery.member || agents.find((n) => !reason(n)) || "codex";
      if (!retryTask && pending && reason(member)) {
        notice = `上次执行的 ${labels[member]} 当前不可用，请重新选择。`;
        pending = null;
        member = agents.find((n) => !reason(n)) || "codex";
      }
      destination = "";
      catalog = null;
      model = previousModel(pending);
      if (recovery) {
        automatic.resume_after = recovery.after;
        automatic.goal = recovery.goal;
        automatic.document = recovery.next.kind === "deliver" ? recovery.next.brief : 0;
        member = recovery.settings.member;
        model = recovery.settings.model || "";
      }
      show();
      return loadCatalog();
    },
    added(id) {
      if (recovery) recovery.pending = false;
      pending = null;
      notice = "";
      clearBackground();
      tasks.reset();
      destination = id;
      show();
    },
    async handle(b) {
      const { do: key, name } = b.dataset;
      switch (key) {
        case "taskMode":
        case "lastDelivery":
        case "pickSession":
        case "reloadSessions":
          return tasks.handle(b);
        case "executor":
          if (name !== member) {
            if (recovery) recovery.pending = false;
            tasks.reset();
            clearBackground();
            member = name;
            pending = lastDelivery(name);
            model = previousModel(pending);
            notice = "";
            destination = "";
            show();
          }
          return;
        case "reloadTargets":
          notice = "";
          if (!destination) pending ||= lastDelivery(member);
          return loadCatalog();
        case "backDelivery":
          return show();
        case "confirm":
          return confirm();
        case "confirmQuick": {
          const current = data();
          const brief = current.messages.find((m) => m.id === Number(b.dataset.id));
          if (
            !brief ||
            current.pendingBrief !== brief.id ||
            current.quickTarget?.id !== Number(b.dataset.previous)
          )
            throw new Error("开工稿或上次任务已变化，请重新核对");
          const { fresh, handoff, ...access } = readAccess(brief.scopeDraft);
          await post("/documents/" + brief.id + "/quick", {
            previous: Number(b.dataset.previous),
            confirm: true,
            codex_access: access,
            ...(fresh ? { new_task: true } : {}),
            ...(handoff ? { handoff } : {}),
          });
          if (b.isConnected) end();
          return;
        }
        case "executeWithOwner":
        case "startAutomatic":
        case "execute": {
          const submission = { ...request };
          if (member === "codex") {
            const { fresh, handoff, ...access } = readAccess(
              data().messages.find((m) => m.id === request.document)?.scopeDraft,
            );
            submission.codex_access = access;
            if (handoff) submission.handoff = handoff;
            if (fresh) {
              submission.task_mode = "new";
              submission.session = null;
            }
          }
          const choices = Array.from(dialog().querySelectorAll("button"));
          const label = b.textContent;
          for (const button of choices) button.disabled = true;
          b.textContent = automatic ? "正在核对自动交付位置…" : "正在交付…";
          try {
            if (key === "startAutomatic")
              await post("/automation/start", {
                ...submission,
                auto_handoff: !!input("autoHandoff")?.checked,
                allow_owner_queue: !!input("autoQueue")?.checked,
              });
            else await post("/execute", { ...submission, allow_owner_queue: key === "executeWithOwner" });
            end();
          } finally {
            for (const button of choices) button.disabled = false;
            b.textContent = label;
          }
          return;
        }
      }
    },
  };
}
