// 只从用户安装的 npm 包准备本地页面所需的文件，生成目录不进版本库。
const fs = require("node:fs");
const path = require("node:path");
const root = path.resolve(__dirname, "..");
const modules = process.env.AI_GROUP_NODE_MODULES || path.join(root, "node_modules");
const vendor = path.join(root, "static", "vendor");

function copy(pkg, file, target = file) {
  const dest = path.join(vendor, pkg, target);
  fs.mkdirSync(path.dirname(dest), { recursive: true });
  fs.copyFileSync(path.join(modules, pkg, file), dest);
}

for (const [pkg, name] of [
  ["katex", "katex.min.js"],
  ["katex", "katex.min.css"],
  ["mermaid", "mermaid.min.js"],
]) {
  copy(pkg, "dist/" + name, name);
}
for (const pkg of ["katex", "mermaid"]) copy(pkg, "LICENSE");
for (const name of fs.readdirSync(path.join(modules, "katex", "dist", "fonts"))) {
  if (/\.(woff2?|ttf)$/.test(name)) copy("katex", "dist/fonts/" + name, "fonts/" + name);
}
