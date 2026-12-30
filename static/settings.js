import { $, dialog, esc, icon, input, option, select, remainingTime, updateQuotaTimes } from "./ui.js";
import { modelEditors, modelChoice } from "./members.js";
import { summaryLabel, summaryOptions } from "./summary.js";
import { modes as knowledgeModes } from "./knowledge.js";

/** @type {Array<[string, string[][]]>} */
const groups = [
  [
    "当前讨论",
    [
      [
        "preferences",
        "讨论偏好",
        "sliders",
        "名称 标题 重命名 短聊 深入 详略 总结 解释 提示词 prompt 选句 选项 工作回报 默认模型 向我提问 分歧 争议 裁定 全自动 自动交付 长期目标 讨论文档 过期 折叠 删除 联网搜索 查资料 运行代码 小规模验证 算例 python 沙箱",
      ],
      [
        "schedule",
        "发言与分工",
        "switch",
        "顺序 发言安排 次数 上限 结束条件 目标 额度 周 五小时 5小时 暂停 复核 角色 自由讨论 规则",
      ],
      [
        "models",
        "成员与模型",
        "group",
        "启用 开关 停用 思考强度 Claude Code 渠道 Antigravity Gemini Codex 额度 重置时间",
      ],
      ["watch", "自动旁听", "ear", "间隔 频率 次数"],
      ["retrieval", "记忆与检索", "layers", "自动保存 语义 索引 上下文 服务器 知识库 Notebase"],
      ["skills", "技能管理", "spark", "skill 共用 导入"],
      ["rules", "讨论约定", "list", "全局 本群 表决 提案 规则"],
      [
        "mode",
        "项目关联",
        "link",
        "讨论模式 同步 独立 绑定 连接 项目上下文 项目文件 源码 原生 旧会话 个人历史 共享 原任务 临时讨论",
      ],
    ],
  ],
  [
    "所有讨论",
    [
      ["styles", "风格指导", "light", "成员 个人 共享 全体"],
      ["templates", "执行设置", "edit", "开工 指令 模板 工作日志 报告 交付"],
      ["projects", "项目库", "folder", "本地 目录 添加项目"],
      [
        "notifications",
        "桌面与提醒",
        "bell",
        "声音 提示音 消息 弹窗 红点 通知 任务栏 托盘 后台运行 最小化 关闭窗口 退出 自动归档 临时讨论",
      ],
      [
        "webAccess",
        "网页访问",
        "device",
        "手机 外网 内网穿透 密码 修改密码 改密 登录 远程 设备 二维码 端口 退出",
      ],
    ],
  ],
];
const pages = groups.flatMap(([, rows]) => rows);
const instant = ["preferences", "models", "retrieval"];

function shell(data) {
  const pending = [data.charter, data.roomCharter]
    .flatMap((c) => c?.versions || [])
    .filter((v) => v.status === "pending").length;
  /** @type {Array<[string, string[][]]>} */
  const visibleGroups = data.webDevice
    ? groups.map(([title, rows]) => [title, rows.filter(([key]) => key !== "notifications")])
    : groups;
  const nav = visibleGroups
    .map(
      ([title, rows]) => `<section>
    <h3>${title}</h3>${rows
      .map(
        ([key, label, symbol]) => `<button type="button" data-do="settingsPage" data-page="${key}">
      ${icon(symbol)}${label}${key === "rules" && pending ? `<small class="toRight">${pending} 待处理</small>` : ""}
    </button>`,
      )
      .join("")}</section>`,
    )
    .join("");
  const narrow = visibleGroups
    .map(
      ([title, rows]) =>
        `<optgroup label="${title}">${rows.map(([key, label]) => option(key, label, false)).join("")}</optgroup>`,
    )
    .join("");
  return `<div class="settings-rail">
    <h2>设置</h2>
    <label class="settings-search">${icon("search")}<input type="search" id="settingsSearch" aria-label="搜索设置" placeholder="搜索设置"></label>
    <nav id="settingsNav" aria-label="设置分类">${nav}<small id="settingsEmpty" hidden>找不到此设置，试试其他关键词。</small></nav>
  </div>
  <section class="settings-main">
    <div class="settings-header">
       <button id="settingsBack" class="icon" data-do="settingsPage" aria-label="返回当前分类" hidden>${icon("back")}</button>
       <div><h2 id="settingsTitle"></h2><div class="settings-info"><small class="ell" id="settingsScope"></small><small id="settingsSaveState" role="status"></small></div></div>
       <select id="settingsSection" aria-label="设置分类">${narrow}</select>
       <span class="toRight"></span>
       <button id="settingsRefresh" title="刷新模型与额度" aria-label="刷新模型与额度" class="icon" data-do="refresh" hidden>${icon("refresh")}</button>
       <button class="icon" data-do="cancel" aria-label="关闭设置">${icon("x")}</button>
    </div>
    <div class="dialog" id="settingsBody"></div>
  </section>`;
}

function row(title, description, control) {
  return `<div class="preference-row"><div><b>${title}</b>${description ? `<small>${description}</small>` : ""}</div>${control}</div>`;
}
function toggle(id, name, checked) {
  return `<button id="${id}" class="member-switch" role="switch" aria-label="${name}" aria-checked="${!!checked}" data-do="preferenceSwitch"></button>`;
}
function preferences(data) {
  const cfg = data.room.settings;
  return `<section class="preference-section">
    ${row("讨论名称", "", `<button class="room-title-edit" data-do="rename" title="修改讨论名称"><span class="ell">${esc(data.room.name)}</span>${icon("edit")}</button>`)}
    ${cfg.mode === "paired" ? "" : row("临时讨论", data.notifications.archive_on_close ? "退出桌面版时，空闲且无未读和待办的临时讨论会归档。" : "在列表中单独分组，保留消息和项目关联。", toggle("temporaryRoom", "临时讨论", cfg.temporary))}
    ${row("过期讨论文档", "", `<button data-do="documentList">${{ all: "全部显示", fold: "自动折叠", hide: "自动从列表移除" }[cfg.document_list?.mode || "fold"]}${icon("right")}</button>`)}
    ${row("回答详略", "成员有单独要求时，以分工为准。", `<div class="choice" id="style">${["short", "detailed"].map((v) => `<button data-do="style" data-name="${v}" class="${cfg.style === v ? "picked" : ""}" aria-pressed="${cfg.style === v}">${v === "short" ? "短聊" : "深入"}</button>`).join("")}</div>`)}
  </section>
  ${
    data.quickCheckAvailable !== undefined
      ? `<h3>讨论工具</h3>
  <section class="preference-section">
    ${row("联网查资料", "需要核对事实时，成员可用客户端搜索公开资料并附上来源。", toggle("discussionWeb", "联网查资料", cfg.web_search))}
    ${row("小规模验证", data.quickCheckAvailable ? "每次发言可运行一个隔离的 Python 算例，无法访问项目或网络。" : "尚未安装验证环境。请在本机更新依赖后重启服务。", data.quickCheckAvailable ? toggle("discussionCheck", "小规模验证", cfg.quick_check) : "<small>未安装</small>")}
    ${
      data.quickCheckAvailable && cfg.quick_check && cfg.check_limits
        ? `<button class="preference-row prompt-entry" data-do="checkLimits">
      <b>算例运行上限</b><span>${cfg.check_limits.seconds} 秒 · ${cfg.check_limits.memory_mb} MB${icon("right")}</span>
    </button>`
        : ""
    }
  </section>`
      : ""
  }
  <h3>总结与自动化</h3>
  <section class="preference-section">
    ${row("默认总结模型", "用于总结讨论、解释选项和解读回报。", `<select id="summaryChoice" aria-label="默认总结模型">${summaryOptions(data)}</select>`)}
    <button class="preference-row prompt-entry" data-do="readingPrompts">
      <b>总结与解释提示词</b><span>${cfg.summary_prompt || cfg.explanation_prompt ? "已自定义" : "编辑"}${icon("right")}</span>
    </button>
    ${row("争议时向我提问", "意见僵持时，列出选项，暂停等你决定。开启后会关闭全自动。", toggle("askOnDispute", "向我提问", cfg.ask_on_dispute))}
    ${row("全自动模式", data.automation?.active ? esc(data.automation.destination) + " · 已回报 " + data.automation.cycles + " 次" : esc(data.automation?.reason || "自动复核、派发开工文档，收到回报后继续讨论。不限复核次数。"), `<div class="row">${data.automation?.resumable ? '<button class="skill-link" data-do="showResume">接着上次继续</button>' : ""}${toggle("autoMode", "全自动模式", data.automation?.active)}</div>`)}
  </section>`;
}
function models(data) {
  return `<div class="model-settings">${modelEditors(data)}</div>
    <section class="preference-section">${row("额度重置时间", "本机所有讨论共用", `<select id="resetMode" aria-label="额度重置时间"><option value="date">日期和时间</option><option value="remaining" ${remainingTime() ? "selected" : ""}>剩余时长</option></select>`)}</section>`;
}
function retrieval(data) {
  const cfg = data.room.settings;
  const mode = cfg.knowledge_mode;
  return `<section class="preference-section">
    ${row("自动识别并保存", "从发言中保存你的长期要求。关闭后仍可手动保存。", toggle("autoMemory", "自动识别并保存", data.autoMemory))}
    ${row("多语语义检索", "用本地模型查找相关资料和发言。关闭后只匹配关键词。", toggle("useSemantic", "多语语义检索", cfg.semantic_enabled))}
  </section>
  <h3>服务器知识库</h3>
  <section class="preference-section">
    ${row(
      "Notebase",
      "向你的服务器发送简短查询，与成员共享相关段落。",
      `<select id="knowledgeMode" aria-label="服务器知识库检索模式">${Object.entries(knowledgeModes)
        .map(([k, v]) => option(k, v, k === mode))
        .join("")}</select>`,
    )}
    ${mode === "assisted" ? "<p>每名成员每轮可补查一次。Antigravity 和 Claude 补查后会多调用一次模型。</p>" : ""}
  </section>`;
}

export function settingsCenter({ data, save, post, toast, job, show }) {
  const box = dialog();
  let current = "",
    dirty = false,
    content = "";
  const autoPages = { preferences, models, retrieval };
  function present(title, inner) {
    const target = $("settingsBody");
    if (!target || !box.open) return false;
    const item = pages.find(([key]) => key === current);
    const root = item[1] === title;
    $("settingsBack").hidden = root;
    $("settingsBack").dataset.page = current;
    $("settingsTitle").textContent = title;
    $("settingsTitle").classList.toggle("page-root", root);
    $("settingsRefresh").hidden = current !== "models" || !root;
    $("settingsRefresh").toggleAttribute(
      "disabled",
      Object.values(data().providers).some((provider) => provider.loading),
    );
    $("settingsScope").textContent = groups[1][1].includes(item) ? "所有讨论" : data().room.name;
    const same = $("settingsTitle").dataset.previous === title;
    if (!same) dirty = false;
    const y = same ? target.scrollTop : 0;
    $("settingsTitle").dataset.previous = title;
    target.innerHTML = inner;
    target.scrollTop = y;
    content = "";
    return true;
  }
  function refresh(initial = false) {
    if (!box.open || !$("settingsBody") || !instant.includes(current)) return;
    if (!initial && $("settingsSaveState").getAttribute("aria-busy") === "true") return;
    if (!initial && !$("settingsBody").querySelector(".instant-settings")) return;
    const html = autoPages[current](data());
    if (content === html) return;
    const focused = box.contains(document.activeElement) ? document.activeElement?.id : "";
    present(pages.find(([k]) => k === current)[1], `<div class="instant-settings">${html}</div>`);
    content = html;
    if (focused) $(focused)?.focus({ preventScroll: true });
  }
  function mount() {
    if (box.contains($("toast"))) document.body.append($("toast"));
    box.classList.remove("large");
    box.classList.add("settings-center");
    box.setAttribute("aria-label", "设置");
    box.innerHTML = shell(data());
    if (!box.open) box.showModal();
    const search = input("settingsSearch");
    search.oninput = () => {
      const query = search.value.toLowerCase().replace(/\s+/g, "");
      for (const [key, label, , terms] of pages) {
        const button = $("settingsNav").querySelector(`[data-page="${key}"]`);
        if (!button) continue;
        button.toggleAttribute(
          "hidden",
          !(label + terms).toLowerCase().replace(/\s+/g, "").includes(query),
        );
      }
      for (const section of $("settingsNav").querySelectorAll("section"))
        section.hidden = !section.querySelector("button:not([hidden])");
      $("settingsEmpty").hidden = !!$("settingsNav").querySelector("button:not([hidden])");
    };
    search.onkeydown = (e) => {
      if (e.key === "Enter" && !e.isComposing) {
        e.preventDefault();
        const first = $("settingsNav").querySelector("button:not([hidden])");
        if (first instanceof HTMLButtonElement) first.click();
      }
    };
    select("settingsSection").onchange = () =>
      navigate(select("settingsSection").value).catch((e) => toast(e.message));
  }
  async function navigate(key = "preferences", member = "") {
    if (dirty && !window.confirm("放弃未保存的修改并切换页面？")) {
      select("settingsSection").value = current;
      return;
    }
    if (!box.open || !$("settingsBody")) mount();
    const search = input("settingsSearch");
    if (search.value) {
      search.value = "";
      search.dispatchEvent(new Event("input"));
    }
    dirty = false;
    current = key;
    content = "";
    $("settingsBody").scrollTop = 0;
    select("settingsSection").value = key;
    for (const button of $("settingsNav").querySelectorAll("button")) {
      if (button.getAttribute("data-page") === key) button.setAttribute("aria-current", "page");
      else button.removeAttribute("aria-current");
    }
    if (instant.includes(key)) {
      refresh(true);
      if (key === "models" && member) {
        const field = $("settingsBody").querySelector(`[data-agent="${member}"][data-field="model"]`);
        if (field instanceof HTMLSelectElement) field.focus();
      }
      return;
    }
    await show(key, member);
  }
  // 操作时先反馈选中状态，最终显示以服务端确认的值为准。
  async function persist(action) {
    const status = $("settingsSaveState");
    const count = Number(status.dataset.count || 0);
    if (!count) delete status.dataset.failed;
    status.dataset.count = String(count + 1);
    status.setAttribute("aria-busy", "true");
    status.textContent = "正在保存…";
    try {
      await action();
    } catch (error) {
      status.dataset.failed = "true";
      throw error;
    } finally {
      const pending = Number(status.dataset.count) - 1;
      status.dataset.count = String(pending);
      if (!pending && status.isConnected) {
        status.setAttribute("aria-busy", "false");
        status.textContent = status.dataset.failed ? "未保存" : "已保存";
        content = "";
        refresh();
        setTimeout(() => {
          if (status.isConnected && status.textContent === "已保存") status.textContent = "";
        }, 1500);
      }
    }
  }
  function editCheckLimits() {
    const { room, webDevice } = data();
    const limits = room.settings.check_limits;
    if (webDevice?.permission === "view" || !limits || !room.settings.quick_check) return;
    present(
      "算例运行上限",
      `<form id="checkLimitsEditor">
        <div class="check-limit-fields">
          <label>最长运行时间（秒）
            <input id="checkSeconds" class="field" type="number" inputmode="numeric" min="1" max="300" required value="${limits.seconds}">
            <small>1–300 秒</small>
          </label>
          <label>最多使用内存（MB）
            <input id="checkMemory" class="field" type="number" inputmode="numeric" min="16" max="2048" required value="${limits.memory_mb}">
            <small>16–2048 MB</small>
          </label>
        </div>
        <p>按单个算例计，从本群下一次发言起生效。多个群同时验证时，内存用量会叠加。</p>
        <div class="actions">
          <button type="button" class="ghost" id="resetCheckLimits">恢复默认</button>
          <button type="submit" class="primary" id="saveCheckLimits" disabled>保存</button>
        </div>
      </form>`,
    );
    const editor = $("checkLimitsEditor");
    const seconds = input("checkSeconds");
    const memory = input("checkMemory");
    const submit = /** @type {HTMLButtonElement} */ ($("saveCheckLimits"));
    function update() {
      dirty = seconds.valueAsNumber !== limits.seconds || memory.valueAsNumber !== limits.memory_mb;
      submit.disabled = !dirty || !seconds.validity.valid || !memory.validity.valid;
    }
    editor.oninput = update;
    $("resetCheckLimits").onclick = () => {
      seconds.value = "1";
      memory.value = "16";
      update();
    };
    editor.onsubmit = async (event) => {
      event.preventDefault();
      if (submit.disabled || data().room.id !== room.id) return;
      const check_limits = { seconds: seconds.valueAsNumber, memory_mb: memory.valueAsNumber };
      submit.disabled = true;
      const reset = /** @type {HTMLButtonElement} */ ($("resetCheckLimits"));
      seconds.disabled = memory.disabled = reset.disabled = true;
      try {
        await persist(() => save({ check_limits }));
        if (!editor.isConnected) return;
        dirty = false;
        await navigate("preferences");
        document
          .querySelector('#settingsBody [data-do="checkLimits"]')
          ?.scrollIntoView({ block: "nearest" });
      } catch (error) {
        seconds.disabled = memory.disabled = reset.disabled = false;
        update();
        toast(error.message);
      }
    };
  }

  async function editPrompts(focus) {
    if (data().webDevice?.permission === "view") return;
    if (!box.open || !$("settingsBody")) await navigate("preferences");
    const { room, readingDefaults } = data();
    const fields = [
      ["summary_prompt", "总结", "用于讨论总结、中途总结和争议摘要。"],
      ["explanation_prompt", "解释", "用于整条发言、选句、选择题和工作回报。"],
    ];
    present(
      "总结与解释提示词",
      `
      <div id="readingPrompts">
        ${fields
          .map(
            ([key, label, description]) => `<section>
          <div class="prompt-heading">
            <label for="${key}">${label}</label>
            <button type="button" data-reset-prompt="${key}" aria-label="恢复默认${label}提示词">恢复默认</button>
          </div>
          <small id="${key}_hint">${description}</small>
          <textarea id="${key}" class="field" rows="5" aria-describedby="${key}_hint" placeholder="留空使用默认提示词">${esc(room.settings[key] || readingDefaults[key])}</textarea>
        </section>`,
          )
          .join("")}
      </div>
      <div class="actions">
        <small>仅对本讨论生效。原文和材料会自动附上。</small>
        <button data-do="cancel">取消</button>
        <button type="button" id="saveReadingPrompts" class="primary" disabled>保存</button>
      </div>`,
    );
    const editor = $("readingPrompts");
    const submit = /** @type {HTMLButtonElement} */ ($("saveReadingPrompts"));
    const inputs = [...editor.querySelectorAll("textarea")];
    const resets = [...editor.querySelectorAll("button")];
    const changes = () => {
      const patch = {};
      for (const field of inputs) {
        const key = field.id;
        const value = field.value.trim();
        const custom = value === readingDefaults[key] ? "" : value;
        if (custom !== (room.settings[key] || "")) patch[key] = custom;
      }
      return patch;
    };
    function update() {
      dirty = !!Object.keys(changes()).length;
      submit.disabled = !dirty;
      for (const field of inputs) resetFor(field).disabled = field.value === readingDefaults[field.id];
    }
    function resetFor(field) {
      return resets.find((item) => item.dataset.resetPrompt === field.id);
    }
    editor.oninput = update;
    for (const field of inputs) {
      resetFor(field).onclick = () => {
        field.value = readingDefaults[field.id];
        update();
        field.focus();
      };
    }
    submit.onclick = async () => {
      if (data().room.id !== room.id) return toast("已切换讨论，请重新打开提示词设置");
      const patch = changes();
      if (!Object.keys(patch).length) return;
      submit.disabled = true;
      for (const field of inputs) field.readOnly = true;
      for (const button of resets) button.disabled = true;
      try {
        await persist(() => save(patch));
        if (!editor.isConnected) return;
        dirty = false;
        box.close();
        toast("提示词已保存，下次使用时生效");
      } catch (err) {
        toast(err.message);
        for (const field of inputs) field.readOnly = false;
        update();
      }
    };
    update();
    const target = inputs.find((item) => item.id === focus);
    if (target) target.focus();
  }

  function confirmClose() {
    if (!dirty) return true;
    if ($("checkLimitsEditor")) return window.confirm("放弃未保存的算例上限？");
    return !$("readingPrompts") || window.confirm("放弃未保存的提示词修改？");
  }
  box.addEventListener("cancel", (event) => {
    if (!confirmClose()) event.preventDefault();
  });
  async function control(b) {
    const { do: key, name } = b.dataset;
    const next = b.getAttribute("aria-checked") !== "true";
    if (b.matches('[role="switch"]')) b.setAttribute("aria-checked", String(next));
    if (key === "preferenceSwitch") {
      if (b.id === "temporaryRoom") return save({ temporary: next });
      if (b.id === "autoMemory") {
        await post("/memory/automatic", { enabled: next });
        return toast(next ? "已开启自动记忆" : "已关闭自动识别，仍可手动保存");
      }
      if (b.id === "useSemantic") return save({ semantic_enabled: next });
      if (b.id === "discussionWeb") return save({ web_search: next });
      if (b.id === "discussionCheck") return save({ quick_check: next });
      if (b.id === "askOnDispute") {
        if (next) $("autoMode")?.setAttribute("aria-checked", "false");
        await save({ ask_on_dispute: next });
        toast(next ? "争议时由总结模型解释并提问" : "已关闭争议总结提问");
      }
      return;
    }
    if (key === "toggleMember") {
      b.disabled = true;
      try {
        await post("/members/" + name, { enabled: next });
      } finally {
        b.disabled = false;
      }
      return;
    }
    if (key === "style") {
      for (const item of b.parentElement.querySelectorAll("button")) {
        item.classList.toggle("picked", item === b);
        item.setAttribute("aria-pressed", String(item === b));
      }
      await save({ style: name });
      if (job()) toast("下轮讨论生效");
      return;
    }
  }

  async function change(field) {
    const value = field.value;
    field.disabled = true;
    try {
      if (field.id === "knowledgeMode") {
        await post("/knowledge/settings", { mode: value });
        toast("本群知识库已设为" + knowledgeModes[value]);
      } else if (field.id === "summaryChoice") {
        const [member, ...parts] = value.split(":");
        await save({ summary_member: member, summary_model: parts.join(":") });
        toast("默认总结模型已切换到 " + summaryLabel(data()));
      } else if (field.id === "resetMode") {
        if (remainingTime() !== (value === "remaining")) updateQuotaTimes(true);
      } else if (field.id === "claudeChannel") {
        await post("/claude-channel", { channel: value });
        toast("Claude 已切换到 " + (value === "cc" ? "Claude Code" : "Antigravity"));
      } else if (field.dataset.agent) {
        await save(modelChoice(data(), field));
        if (job()) toast("下轮讨论生效");
      }
    } finally {
      field.disabled = false;
    }
  }
  box.addEventListener("change", (e) => {
    if (e.target instanceof HTMLSelectElement && e.target.closest(".instant-settings"))
      persist(() => change(e.target)).catch((error) => toast(error.message));
  });
  box.addEventListener("input", (e) => {
    const field = e.target;
    if (
      field instanceof HTMLElement &&
      field.closest("#settingsBody") &&
      !field.closest(".instant-settings, #readingPrompts, #checkLimitsEditor, #webPasswordForm") &&
      !field.matches(
        "[type=search],#skillFilter,#templateScope,#projectActor,#projectFilter,#project_files,#project_history,#project_shared,#webRole",
      )
    )
      dirty = true;
  });
  box.addEventListener("close", () => {
    if (!box.classList.contains("settings-center") || box.open) return;
    if (box.contains($("toast"))) document.body.append($("toast"));
    box.classList.remove("settings-center");
    box.removeAttribute("aria-label");
    box.replaceChildren();
    current = content = "";
    dirty = false;
  });
  window.addEventListener("rules-refresh", () => refresh());
  return {
    navigate,
    present,
    editPrompts,
    editCheckLimits,
    confirmClose,
    control: (b) => persist(() => control(b)),
  };
}
