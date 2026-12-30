// 只合并公开的前端程序和样式，不读取项目、讨论记录或登录信息。
const fs = require("node:fs");
const path = require("node:path");
const esbuild = require("esbuild");
const root = path.resolve(__dirname, "../static");

async function build() {
  const katex = fs.readFileSync(path.join(root, "vendor/katex/katex.min.js"), "utf8");
  const license = fs.readFileSync(path.join(root, "vendor/katex/LICENSE"), "utf8");
  const shared = { absWorkingDir: root, bundle: true, write: false, charset: "utf8", outdir: "dist" };
  const js = await esbuild.build({
    ...shared,
    entryPoints: { room: "app.js" },
    format: "esm",
    target: "es2020",
    minify: true,
    banner: { js: "/*! KaTeX\n" + license + "*/\n" + katex + "\n;" },
  });
  const css = await esbuild.build({
    ...shared,
    entryPoints: { room: "room.css" },
    minifyWhitespace: true,
    plugins: [
      {
        name: "katex-fonts",
        setup(builder) {
          builder.onResolve({ filter: /^fonts\// }, ({ path }) => ({
            path: "/static/vendor/katex/" + path,
            external: true,
          }));
        },
      },
    ],
  });
  fs.mkdirSync(path.join(root, "dist"), { recursive: true });
  for (const { path: target, contents } of [...js.outputFiles, ...css.outputFiles]) {
    if (!fs.existsSync(target) || !fs.readFileSync(target).equals(contents))
      fs.writeFileSync(target, contents);
    console.log(path.basename(target), contents.length);
  }
}
build().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
