(() => {
  const enterRoom = () => {
    if (/^#reply\/[a-f0-9]{32}\/[1-9]\d{0,15}$/.test(location.hash)) {
      const link = location.hash;
      location.replace((location.search ? "/" : "/?from=codex") + link);
    } else location.replace("/");
  };
  const form = /** @type {HTMLFormElement} */ (document.getElementById("loginForm"));
  const field = (id) => /** @type {HTMLInputElement} */ (document.getElementById(id));
  const password = field("password"),
    remember = field("remember");
  const issue = document.getElementById("loginError");
  const submit = /** @type {HTMLButtonElement} */ (document.getElementById("login"));
  const name = /iPhone/i.test(navigator.userAgent)
    ? "iPhone"
    : /iPad/i.test(navigator.userAgent)
      ? "iPad"
      : /Android/i.test(navigator.userAgent)
        ? "Android 设备"
        : /Mobile/i.test(navigator.userAgent)
          ? "手机浏览器"
          : "电脑浏览器";
  password.oninput = () => {
    issue.hidden = true;
  };
  remember.onchange = () => {
    document.getElementById("lifetime").textContent = remember.checked
      ? "仅在私人设备上使用。可在电脑端随时移除。"
      : "临时登录最长 12 小时。公共设备用完请退出。";
  };
  form.onsubmit = async (e) => {
    e.preventDefault();
    if (submit.disabled) return;
    issue.hidden = true;
    submit.disabled = true;
    submit.textContent = "正在登录…";
    try {
      const response = await fetch("/api/web/login", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Heyi": "local" },
        body: JSON.stringify({ password: password.value, name, remember: remember.checked }),
      });
      if (response.ok) {
        password.value = "";
        enterRoom();
        return;
      }
      const result = await response.json();
      issue.textContent = typeof result.detail === "string" ? result.detail : "登录失败，请重试。";
      if (response.status === 401) password.select();
    } catch {
      issue.textContent = "暂时连不上电脑，请检查网络和穿透连接后再试。";
    }
    issue.hidden = false;
    submit.disabled = false;
    submit.textContent = "登录";
  };
  // 从外部链接打开时，首次导航可能没有携带 Strict 设备凭据。
  fetch("/api/web/session")
    .then((r) => {
      if (r.ok) enterRoom();
    })
    .catch(() => {});
})();
