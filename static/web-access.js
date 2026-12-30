import { $, button, dialog, esc, icon, input, select, time } from "./ui.js";

let locked = false;
export const webLocked = () => locked;

export function leaveWeb() {
  if (locked) return;
  locked = true;
  document.body.replaceChildren();
  try {
    for (const key of Object.keys(sessionStorage))
      if (
        /^(draft:|draft-target:|attachments:|reading:|sidebar:|guide:|work-draft:|decision:|ruling:)/.test(
          key,
        )
      )
        sessionStorage.removeItem(key);
  } catch {}
  location.replace("/");
}

export function webSession(device) {
  if (!device) return;
  document.body.dataset.access = device.permission;
  $("webInfo").hidden = false;
  $("webInfo").textContent = (device.permission === "view" ? "仅查看" : "已登录") + " · " + device.name;
  $("webInfo").title = "管理当前网页设备";
  $("viewOnly").hidden = device.permission !== "view";
}

export function webPanel({ data, open, request, toast }) {
  const base = "/api/web/access";
  const deviceRole = (v) => (v === "view" ? "仅查看" : "可操作");
  const visible = (node) => node?.isConnected && dialog().open;
  let timer;

  function devices(result) {
    const node = $("webDevices");
    if (!node) return;
    const list = result.devices
      .map(
        (device) => `
    <div class="signed-device">
      ${icon("device")}
      <span><b>${esc(device.name)}</b><small>${deviceRole(device.permission)} · ${time(device.issued, true)} 登录 · ${time(device.expires, true)} 到期</small></span>
      <button class="ghost" data-do="webRevoke" data-id="${device.id}">移除</button>
    </div>`,
      )
      .join("");
    if (node.dataset.version === list) return;
    node.dataset.version = list;
    node.innerHTML = `<h3>已登录设备 · ${result.devices.length}</h3>${list || "<small>暂无其他设备登录</small>"}`;
  }

  async function show() {
    clearInterval(timer);
    const device = data().webDevice;
    if (device) {
      open(
        "网页访问",
        `<div class="web-panel">
        <section class="web-device"><div class="web-icon">${icon("device")}</div><div>
        <b>${esc(device.name)}</b><p>${deviceRole(device.permission)} · ${time(device.issued, true)} 登录 · ${time(device.expires, true)} 到期</p></div></section>
        <p>修改密码或网页权限，请在电脑上打开「设置 → 网页访问」。</p>
        <button class="ghost" data-do="webLogout">退出这台设备</button></div>`,
      );
      return;
    }
    open("网页访问", '<div class="web-panel" id="webPanel"><small>正在读取访问设置…</small></div>');
    const root = $("webPanel");
    const result = await request(base);
    if (!visible(root)) return;
    const on = result.enabled;
    const passwordPanel = `<section class="web-password">
        <div class="web-setting">
          <div><h3>网页密码</h3>
          ${result.initialPassword ? '<small class="initial-password">正在使用初始密码，建议尽快修改。</small>' : ""}</div>
          ${result.passwordSet ? '<button type="button" class="ghost" id="editWebPassword" aria-expanded="false" aria-controls="webPasswordForm">修改密码</button>' : ""}
        </div>
        <form id="webPasswordForm" method="post" action="/api/web/access/password" ${result.passwordSet ? "hidden" : ""}>
          <div class="password-fields">
            <label>新密码<input class="field" type="password" id="newWebPassword" autocomplete="new-password" minlength="8" maxlength="128" required placeholder="至少 8 位"></label>
            <label>确认新密码<input class="field" type="password" id="confirmWebPassword" autocomplete="new-password" minlength="8" maxlength="128" required placeholder="再输入一次"></label>
          </div>
          <div id="webPasswordError" role="alert" class="web-error" hidden></div>
          <div class="web-setting">
            <small>${result.passwordSet ? "改密后，所有网页设备都需要重新登录。" : "设置密码后，其他设备就能用密码登录。"}</small>
            <button class="primary" type="submit" id="saveWebPassword">保存密码</button>
          </div>
        </form>
      </section>`;
    const config = `<div class="web-address">
      <label for="publicOrigin">独立 HTTPS 地址</label>
      <input id="publicOrigin" class="field" type="url" spellcheck="false" placeholder="https://heyi.example.com" value="${esc(result.origin)}">
      <small>穿透工具选择 HTTP，目标 127.0.0.1:${result.port}，路径 /。本机桌面端口不能用于穿透。</small>
      <button class="primary" data-do="webEnable" ${result.passwordSet ? "" : "disabled"}>${on ? "保存新地址" : "开启网页访问"}</button>
    </div>`;
    if (!result.port) {
      root.innerHTML = "<p>网页服务未启动。请检查端口是否被占用，或重新启动 AI群。</p>";
      return;
    }
    root.innerHTML = `${result.warning ? `<p class="web-error">${esc(result.warning)}</p>` : ""}
      ${
        on
          ? `<section class="web-location">
        <button id="zoomSiteQr" type="button" aria-pressed="false" data-do="webQr" title="放大二维码" hidden><img id="siteQr" width="165" height="165" alt="扫码打开网页地址"></button>
        <div><b class="web-on">网页访问已开启</b>
          <a target="_blank" rel="noopener noreferrer" href="${esc(result.origin)}/">${esc(result.origin)}</a>
          <small>扫码或打开网址，输入网页密码登录</small>
          <button class="ghost" data-do="webCopy">${icon("copy")}复制链接</button>
        </div>
      </section>
      ${passwordPanel}
      <section>
        <div class="web-setting">
          <h3>网页权限</h3>
          <select id="webRole" aria-label="网页权限">
            <option value="control">可操作</option><option value="view">仅查看</option>
          </select>
        </div>
        <small id="webScope"></small>
      </section>
      <section id="webDevices"></section>
      <details class="web-advanced"><summary>穿透设置 · 本机端口 ${result.port}</summary>${config}
        <button data-do="webDisable" class="danger">关闭访问并移除所有设备</button>
      </details>`
          : `${passwordPanel}${config}`
      }`;
    root.dataset.origin = result.origin;
    bindPassword(root);
    if (!on) return;
    const role = select("webRole");
    role.value = result.permission;
    $("webScope").textContent =
      role.value === "control"
        ? "可查看讨论、发言、审批和派发任务。请只在可信设备上登录。"
        : "可查看讨论、工作回报和已分享的文件，不能发言、审批或启动任务。";
    role.onchange = async () => {
      if (
        $("webDevices").querySelector(".signed-device") &&
        !confirm("更改权限将退出所有网页设备，继续吗？")
      ) {
        role.value = result.permission;
        return;
      }
      role.disabled = true;
      try {
        await request(base, { origin: result.origin, enabled: true, permission: role.value });
        if (visible(root)) await show();
        toast("网页权限已更新");
      } catch (error) {
        role.value = result.permission;
        toast(error.message);
      } finally {
        role.disabled = false;
      }
    };
    devices(result);
    // 刷新设备列表时不重建正在输入密码的表单。
    let busy = false;
    timer = setInterval(async () => {
      if (!visible(root)) return clearInterval(timer);
      if (busy || document.hidden) return;
      busy = true;
      try {
        const current = await request(base);
        if (visible(root)) devices(current);
      } catch {
        // 断线提示由主页面处理。
      } finally {
        busy = false;
      }
    }, 3000);
    const qr = /** @type {HTMLImageElement} */ ($("siteQr"));
    request(base + "/qr")
      .then((r) => {
        if (visible(qr) && r.image) {
          qr.src = r.image;
          button("zoomSiteQr").hidden = false;
        }
      })
      .catch(() => {});
  }

  function bindPassword(root) {
    const form = /** @type {HTMLFormElement} */ ($("webPasswordForm"));
    const edit = button("editWebPassword");
    const first = input("newWebPassword");
    const repeat = input("confirmWebPassword");
    const error = $("webPasswordError");
    const submit = button("saveWebPassword");
    if (edit)
      edit.onclick = () => {
        form.hidden = !form.hidden;
        edit.setAttribute("aria-expanded", String(!form.hidden));
        edit.textContent = form.hidden ? "修改密码" : "取消";
        error.hidden = true;
        form.reset();
        if (!form.hidden) first.focus();
      };
    form.oninput = () => {
      error.hidden = true;
    };
    form.onsubmit = async (event) => {
      event.preventDefault();
      if (submit.disabled) return;
      if (first.value !== repeat.value) {
        error.textContent = "两次输入的密码不一致。";
        error.hidden = false;
        repeat.focus();
        return;
      }
      submit.disabled = first.readOnly = repeat.readOnly = true;
      if (edit) edit.disabled = true;
      submit.textContent = "正在保存…";
      try {
        await request(base + "/password", { password: first.value });
        form.reset();
        if (!visible(root)) return;
        const address = input("publicOrigin").value;
        await show();
        if ($("publicOrigin")) input("publicOrigin").value = address;
        toast("网页密码已保存");
      } catch (err) {
        error.textContent = err.message;
        error.hidden = false;
      } finally {
        submit.disabled = first.readOnly = repeat.readOnly = false;
        if (edit) edit.disabled = false;
        submit.textContent = "保存密码";
      }
    };
  }

  return async (b) => {
    const key = b.dataset.do;
    if (key === "webAccess") return show();
    if (key === "webLogout") {
      if (!confirm("退出这台设备？下次使用需要重新登录。")) return;
      await request("/api/web/logout", {});
      return leaveWeb();
    }
    const panel = $("webPanel");
    if (!visible(panel)) return;
    if (key === "webQr") {
      const big = b.getAttribute("aria-pressed") !== "true";
      b.setAttribute("aria-pressed", String(big));
      b.title = big ? "缩小二维码" : "放大二维码";
      return;
    }
    if (key === "webCopy") {
      await navigator.clipboard.writeText(panel.dataset.origin + "/");
      return toast("已复制网页链接");
    }
    if (key === "webRevoke") {
      if (!confirm("移除此设备并退出 AI群？下次使用需要重新登录。")) return;
      const state = await request(base + "/revoke/" + b.dataset.id, {});
      if (visible(panel)) devices(state);
      return;
    }
    if (key === "webEnable" || key === "webDisable") {
      const enabled = key === "webEnable";
      const origin = enabled ? input("publicOrigin").value.trim() : panel.dataset.origin;
      if (
        $("webDevices") &&
        (!enabled || origin !== panel.dataset.origin) &&
        !confirm("这会让所有网页设备退出。继续吗？")
      )
        return;
      await request(base, { origin, enabled });
    }
    if (visible(panel)) return show();
  };
}
