# AI群

把 Codex、Antigravity 和 Claude 拉进同一个讨论室。可以让它们轮流讨论，也可以把已有项目里的一段对话交给其他成员复核，把选定的结论带回原任务。支持浏览器和 Windows 桌面端。

**源码公开，限非商业授权。** 适用 [PolyForm Noncommercial 1.0.0](LICENSE)。个人学习、非商业研究和教学等用途可按许可使用、修改和分发。许可明确允许的范围之外，商业使用须另获授权。授权咨询请联系 [armihia](https://github.com/armihia)。分发时请保留许可证及 [NOTICE](NOTICE)。

Source available under the [PolyForm Noncommercial License 1.0.0](LICENSE). Commercial uses outside the license require separate permission. This repository does not include AI clients, credentials, models, or third-party libraries.

## 在 Windows 上启动

建议使用 Windows x64、Python 3.13、Node.js 22 或 24 和 npm。在 PowerShell 中执行以下命令。安装包会下载到本机，启动后可直接使用浏览器。

```powershell
git clone https://github.com/armihia/ai-group-chat.git
cd ai-group-chat
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm.cmd install
npm.cmd run build
.\.venv\Scripts\python.exe -X utf8 start.py
```

默认打开 [本机讨论室](http://127.0.0.1:18763/)。以后可双击 `启动讨论室.cmd`。不想自动打开浏览器可加 `--no-browser`。若端口冲突，可用 `--port 18765` 启动独立的本地浏览器入口。不要用两个进程同时操作一份数据。

- 前端构建会从 npm 安装目录准备 KaTeX、字体和 Mermaid，用 esbuild 生成 HTTPS 网页需要的合并文件。更新前端后重新运行 `npm.cmd run build`。如果界面停在启动页，先确认这个命令成功，且 `static/vendor` 与 `static/dist` 都已生成。
- 已有 Conda 环境也可以直接使用对应的 Python 安装依赖和运行 `start.py`。双击和桌面启动器优先使用环境变量 `AI_GROUP_PYTHON` 指定的解释器，其次使用项目中的 `.venv`，最后从 PATH 查找 Python。
- 仓库只提供本应用的代码、图标、测试、构建脚本和依赖清单。第三方包请自行安装，并遵守各自的许可和服务条款。

## 接入成员

至少安装并登录一个希望使用的客户端。先在终端中确认它能正常使用，然后再启动 AI群。可以沿用客户端已有的本机登录，无需把凭据粘贴到聊天或写进代码。

| 成员 | 安装与登录 | 命令 | 可执行文件路径变量 |
| --- | --- | --- | --- |
| Codex | [Codex CLI](https://developers.openai.com/codex/cli/) | `codex` | `ROOM_CODEX` |
| Antigravity | [Antigravity CLI](https://antigravity.google/docs/cli/overview) | `agy` | `ROOM_AGY` |
| Claude | 可走 Antigravity 的可用模型，或另装 [Claude Code](https://code.claude.com/docs/en/setup) | `claude` | `ROOM_CLAUDE` |

命令在 PATH 中时一般无需配置。找不到程序时，将对应变量设为可执行文件的完整路径，再从同一环境启动。模型、额度、审批和联网能力取决于各自客户端、账号及运行环境。没有安装的成员请在设置中关闭。模型请求可能消耗额度或产生费用。

## 第一次讨论

1. 点「新建」。临时征求意见可以选择已有项目和原任务。只想聊想法可以直接开独立讨论。
2. 在设置里选择成员、各自的模型和分工。比如一位提出方案，一位找反例，另一位判断还有哪些问题。也可以直接 `@` 某一位。
3. 在气泡里划词后右键点「解释」，或在输入框旁点「总结」。没讲清楚时点「重新解释」直接换个说法。点「补充反馈」可指出哪里不懂，反馈只用于这次讲解。选择题里也能这样做，已经选好的答案会保留。
4. 将需要反复参考的材料放进文档库。目标和长期要求放进本群记忆。讨论结果可以保存成讨论文档，或做成开工文档。
5. 交付前核对执行项目、任务、文档和权限。可以在侧栏查看进展与交付文件，收到工作回报后继续讨论。只需要第二意见时，选中结论带回原任务即可。

## Windows 桌面端（可选）

先完成前端构建。另装 [.NET 10 SDK 和桌面运行时](https://dotnet.microsoft.com/download/dotnet/10.0) 以及 [WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/)。在仓库根目录构建，NuGet 会还原项目文件声明的 SDK。

```powershell
dotnet publish desktop/Heyi.csproj -c Release -o 桌面版
.\桌面版\AI群.exe
```

请把 `桌面版` 文件夹保留在项目根目录。需要桌面及开始菜单快捷方式时，运行 `.\.venv\Scripts\python.exe desktop/install_shortcuts.py`。

点 × 或按 Alt+F4 默认收起到任务栏右侧的系统托盘，仍可接收提醒。单击托盘图标或再次打开「AI群」即可恢复原窗口。桌面版的「设置 → 桌面与提醒 → 关闭窗口时」也可选择「最小化到任务栏」或「退出桌面版」。右键托盘图标选「退出 AI群」会退出桌面版，本机服务继续运行。要停止服务，请先确认讨论和开工任务已结束，再从「使用说明」关闭本地服务。

## 网页访问和数据边界

- 主入口 `127.0.0.1:18763` 只供本机使用，**不要将这个端口转发到公网**。无需远程访问时可以加 `--web-port 0`。
- 远程访问默认关闭，无通用初始密码。在本机设置中设置独立的强密码、权限和 HTTPS 域名。使用自己的 HTTPS 反向代理或隧道，只转发至 `127.0.0.1:18764` 的根路径。保留原始 Host 和浏览器 Origin，代理应覆盖 `X-Forwarded-Proto` 为 `https`，为 `/api/events` 关闭响应缓冲。网页和本机共用同一后台。
- 聊天、记忆、附件、项目绑定和网页授权保存在本机 `.data/` 中。启用项目同步还会写入所选项目。备份前请先关闭服务。不要公开数据目录、CLI 配置、令牌、日志或项目副本。
- 共享上下文会把相关材料传给所选模型。交付、自动模式与审批会影响真实项目文件和费用。只连接你有权共享的项目，启用前检查权限和额度限制。请勿在议题、附件或命令中包含密钥。

## 可选检索服务

不开启这些服务也可以讨论和使用关键词检索。

- **本地语义检索**。自行准备 [多语 MiniLM](https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2) 的模型和分词器，在独立 Python 环境中安装 torch、transformers、safetensors 和 numpy。将 `HEYI_EMBED_MODEL` 设为包含 `model.safetensors` 的本地模型目录，将 `HEYI_EMBED_PYTHON` 设为该环境的 Python 可执行文件。重启后在「记忆与检索」启用。
- **OpenViking**。如需通过独立进程分配早期消息篇幅，在根目录执行 `.\.venv\Scripts\python.exe -m pip --isolated install --only-binary=:all: --target .data/openviking-runtime -r requirements-openviking.txt`。平台缺少对应依赖时可跳过此项。
- **自建知识库**。仅在有兼容的本机只读服务时启用。Windows 下，服务须监听 `127.0.0.1:18766`，将 `AI_GROUP_KB_EXE` 设为实际监听服务的可信专用程序绝对路径。在 Windows 凭据管理器中添加名为 `AIGroup/Knowledge` 的普通凭据，将只读令牌保存在密码栏。程序核对监听进程后通过 Bearer 请求访问服务，仓库不含服务端和令牌。接口细节见 [room/notebase.py](room/notebase.py)。
  - 搜索使用 `GET /api/knowledge/search?source=notebase&q=关键词`，返回带 `hits` 数组的对象。
  - 原文使用 `GET /api/knowledge/notebase/{table}/{id}`，返回单张卡片。卡片字段为 `source`（`main_data` 或 `individual_data`）、正整数 `id`、`title` 和 `text`。

## 验证与开发

先完成前端构建，并安装 Chrome。随库测试使用临时数据和模拟成员。

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q tests
.\.venv\Scripts\python.exe -m ruff check room tests start.py
.\.venv\Scripts\python.exe -m mypy --ignore-missing-imports room start.py
```

后端入口为 [start.py](start.py) 和 [room/app.py](room/app.py)，讨论编排在 [room/dialogue.py](room/dialogue.py)，前端入口在 [static/app.js](static/app.js)。提交问题时请提供复现步骤和脱敏后的报错，不要上传 `.data` 或客户端日志原件。
