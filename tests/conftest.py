import asyncio
import socket
import threading
import time

import pytest
import uvicorn

from room.app import make_app
from room.cli import Codex
from room.dialogue import Hub
from room.store import Store
from test_projects import SampleProjects


@pytest.fixture
def local(tmp_path, monkeypatch):
    async def describe_cc(base):
        return {
            "models": [
                {
                    "id": "sonnet",
                    "label": "Sonnet",
                    "efforts": ["low", "medium", "high"],
                    "default": "medium",
                },
                {"id": "opus", "label": "Opus", "efforts": ["medium", "high"], "default": "medium"},
            ],
            "preferred": {"model": "sonnet", "effort": "medium"},
            "limits": [],
            "loggedIn": True,
        }

    monkeypatch.setattr("room.dialogue.describe_cc", describe_cc)

    async def update_balance(provider, base):
        if provider == "codex":
            return {"limits": [{"group": "codex", "window": "weekly", "left": 54}]}
        return {
            "limits": [
                {"group": "Gemini Models", "window": "5h", "left": 48},
                {"group": "Claude and GPT models", "window": "5h", "left": 0},
                {"group": "Claude and GPT models", "window": "weekly", "left": 15},
            ]
        }

    class Demo(Codex):
        def __init__(self, name, notify, write):
            super().__init__(notify, write)
            self.guided = asyncio.Event()
            self.name, self.notify, self.write = name, notify, write

        async def steer(self, text, images=None):
            self.guided.set()
            return True

        async def run(self, cwd, prompt, model, effort):
            if "请独立评议" in prompt:
                answer = '{"agree":true,"reason":"依据明确，可以执行。"}'
            elif self.write:
                answer = "工作已经完成。\n\n## 检查结果\n已在当前项目生成示例。"
                (cwd / "完成.txt").write_text("已执行", encoding="utf-8")
                outputs = max(cwd.rglob("开工文档.md"), key=lambda f: f.stat().st_mtime_ns).parent / "附件"
                outputs.mkdir()
                (outputs / "示例.md").write_text("已验证的附件", encoding="utf-8")
                if "项目并行验证" in prompt:
                    self.notify("step", "正在验证并行方案")
                    await asyncio.wait_for(self.guided.wait(), 30)
                    (outputs.parent / "工作日志.md").write_text("已经按照引导处理", encoding="utf8")
                    (outputs.parent / "结果报告.md").write_text("引用中的结论已核对。", encoding="utf8")
                    answer = "已按群聊引导完成"
            elif "整理成一份可独立阅读的本群讨论文档" in prompt:
                answer = "# 讨论纪要\n\n讨论中确认了测量范围，频率题还需要验证。"
            elif "仅输出文档正文" in prompt:
                answer = "## 目标\n检查这份量表。\n\n## 验收方式\n逐条核对。"
            elif "【你的原发言 #" in prompt:
                answer = "这条发言的意思是，先确认题目有没有歧义，再决定怎么改。"
            elif "【用户选中的原句】" in prompt:
                answer = "说白了，就是先找几个人试着答题，看看大家对同一句话的理解是否一样。"
            elif "【争议裁定摘要】" in prompt:
                from test_decisions import ANSWER

                answer = "一方担心用起来不顺手，另一方担心回复太慢。" + ANSWER
            elif "分歧裁定演示" in prompt and "你是本轮目标复核人" in prompt:
                answer = "有人希望先优化交互，有人要先量延迟。\n[请用户裁定]"
            elif "【通俗总结】" in prompt:
                answer = "简单说，大家同意先统一量表的时间范围，但还要验证题目好不好懂。"
            elif "本机测试卡片的节选内容" in prompt:
                answer = "知识库给出了相关出处 [K1]。"
            elif self.name == "cc":
                answer = "由 Claude Code 渠道回答。"
            elif "目标复核演示" in prompt and "你是本轮目标复核人" in prompt:
                answer = "依据：已核对两个情境和各自的推导。\n[目标达成]"
            elif "语音只能走外部接口" in prompt and "[长期记忆]" in prompt:
                answer = "已理解接口要求。\n[长期记忆] 用户要求｜语音接口｜语音只能走外部接口。"
            elif "使用紫色小球作为例子" in prompt:
                answer = "用紫色小球说明。"
            elif "你现在负责主提。" in prompt:
                answer = "我建议以过去一周为时间范围，同时评估频率。\n[提交方案]"
            elif "你现在负责建议。" in prompt:
                answer = "时间范围明确，也便于回答，我认可该版本。\n[同意方案]"
            elif "你现在负责复核。" in prompt:
                answer = "再检查一次频率选项是否互斥。\n[打回修改]"
            elif "你现在负责修订。" in prompt:
                answer = "把重叠的频率选项改为互斥区间。\n[提交方案]"
            elif "测试选项演示" in prompt:
                from test_decisions import ANSWER

                answer = ANSWER
            elif "已验证的附件" in prompt:
                answer = "已收到附件内容。"
            elif "双人接话测试" in prompt and self.name == "agy":
                answer = (
                    "我想先验证方案里最难成立的假设。\n\n@Codex @Claude 先核对时间范围，还是先看题目措辞？"
                )
            elif "指定质询演示" in prompt:
                hub.balances.reader = update_balance
                answer = "@Claude 请解释你的判断依据？" if self.name == "codex" else "这里需要对照实验。"
            elif self.name == "codex":
                answer = "先定好要测的时间范围。比如问过去一周的紧张程度，可以把时间写在整组题目前。"
            elif self.name == "claude":
                answer = "我建议先做一轮认知访谈，确认大家对时间范围的理解一致。[收束]"
            else:
                answer = "我同意统一时间范围。还有一个问题，频率和强度需要分成两题，否则很难解释分数。[收束]"
            self.notify("step", "正在组织回答")
            self.notify("text", answer[:12])
            await asyncio.sleep(0.45)
            return answer

    hub = Hub(Store(tmp_path / "data"), Demo)
    for name in ("agy", "codex"):
        hub.providers[name] = {
            "models": [
                {"id": "sample", "label": "示例模型", "efforts": ["low", "medium"], "default": "medium"}
            ],
            "limits": [{"window": "weekly", "group": "Gemini Models" if name == "agy" else name, "left": 75}],
        }
    hub.providers["agy"]["limits"].append({"window": "5h", "group": "Gemini Models", "left": 88})
    hub.providers["claude"] = {
        "models": [
            {
                "id": "claude-sonnet",
                "label": "Claude Sonnet",
                "efforts": ["medium", "high"],
                "variants": {"medium": "claude-sonnet-medium", "high": "claude-sonnet-high"},
            }
        ],
        "limits": [
            {"window": "weekly", "group": "Claude and GPT models", "left": 92},
            {"window": "5h", "group": "Claude and GPT models", "left": 99},
        ],
        "preferred": {"model": "claude-sonnet-medium", "effort": "medium"},
    }
    monkeypatch.setattr("room.app.Projects", SampleProjects)
    monkeypatch.setattr("room.dialogue.check_agy_project", lambda pid, path: None)
    app = make_app(probe=False, hub=hub)
    for key in ("示例应用", "甲方"):
        root = tmp_path / key
        root.mkdir()
        app.state.projects.existing("codex", root, key)
        if key == "示例应用":
            app.state.projects.existing("agy", root, "项目乙")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        config = uvicorn.Config(app, log_level="error", ws="none", timeout_graceful_shutdown=2)
        server = uvicorn.Server(config)
        app.state.server = server
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.05)
            yield f"http://127.0.0.1:{sock.getsockname()[1]}"
        finally:
            server.should_exit = True
            thread.join(5)
