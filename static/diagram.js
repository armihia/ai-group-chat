const diagramEngine = Reflect.get(window, "mermaid");
const scheme = matchMedia("(prefers-color-scheme: dark)");
function configureDiagram() {
  // 图表在独立沙箱内只允许内联样式，不能加载外层调色板。
  const dark = scheme.matches;
  const paper = dark ? "#2f322e" : "#fffefa";
  const ink = dark ? "#f1eee6" : "#31342f";
  diagramEngine.initialize({
    startOnLoad: false,
    securityLevel: "strict",
    maxTextSize: 24000,
    theme: "base",
    themeVariables: {
      darkMode: dark,
      background: paper,
      primaryColor: dark ? "#354339" : "#e4ece2",
      primaryTextColor: ink,
      primaryBorderColor: dark ? "#92b39b" : "#74907a",
      lineColor: dark ? "#d7d8cd" : "#4c5149",
      secondaryColor: dark ? "#303b40" : "#e9eef0",
      tertiaryColor: dark ? "#42342e" : "#f4eae3",
      edgeLabelBackground: paper,
      fontFamily: "Segoe UI, Microsoft YaHei UI, sans-serif",
    },
    flowchart: { htmlLabels: false },
    suppressErrorRendering: true,
  });
}
window.addEventListener(
  "message",
  async (event) => {
    if (event.source !== parent || typeof event.data !== "string" || event.data.length > 24000) return;
    const draw = async () => {
      configureDiagram();
      const rendered = await diagramEngine.render("drawing", event.data);
      document.body.innerHTML = rendered.svg;
    };
    try {
      await draw();
      scheme.addEventListener("change", () =>
        draw().catch(() => {
          parent.postMessage({ kind: "heyi-diagram", failed: true }, "*");
        }),
      );
      const report = () =>
        parent.postMessage(
          { kind: "heyi-diagram", height: Math.ceil(document.body.getBoundingClientRect().height) },
          "*",
        );
      new ResizeObserver(report).observe(document.body);
      report();
    } catch {
      parent.postMessage({ kind: "heyi-diagram", failed: true }, "*");
    }
  },
  { once: true },
);
