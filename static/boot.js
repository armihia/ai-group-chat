// 网页首屏只请求一份脚本和一份样式。桌面端直接读取源文件，便于本机开发。
const remote = location.protocol === "https:";
const startup = document.getElementById("startup");
const statusText = document.getElementById("startupStatus");
const reload = document.getElementById("startupReload");
reload.addEventListener("click", (event) => {
  event.preventDefault();
  location.reload();
});

async function retry(label, run) {
  for (let attempt = 0; ; attempt++) {
    try {
      return await run(attempt ? "?retry=" + attempt : "");
    } catch (error) {
      if (!remote || attempt >= 2) throw error;
      statusText.textContent = label + "加载失败，正在重试…";
      await new Promise((resolve) => setTimeout(resolve, 700 * (attempt + 1)));
    }
  }
}

function loadStyles(suffix) {
  return new Promise((resolve, reject) => {
    const sheet = document.createElement("link");
    sheet.rel = "stylesheet";
    sheet.href = (remote ? "/static/dist/room.css" : "/static/room.css") + suffix;
    sheet.onload = () => resolve(true);
    sheet.onerror = () => {
      sheet.remove();
      reject(new Error("样式加载失败"));
    };
    document.head.append(sheet);
  });
}

async function loadProgram(suffix) {
  if (remote) return import("/static/dist/room.js" + suffix);
  await import(new URL("./vendor/katex/katex.min.js", import.meta.url).href);
  return import("./app.js");
}

async function start() {
  const [, app] = await Promise.all([retry("样式", loadStyles), retry("聊天程序", loadProgram)]);
  statusText.textContent = "正在读取讨论…";
  await app.init(retry);
  startup.hidden = true;
}

start().catch(async () => {
  if (remote) {
    // 登录恰好过期时，直接回登录页，不重复加载需要登录的脚本。
    try {
      if ((await fetch("/api/web/session", { cache: "no-store" })).status === 401) {
        location.reload();
        return;
      }
    } catch {}
  }
  statusText.textContent = "无法打开讨论，请检查连接后重试。";
  startup.hidden = false;
});
