import asyncio
import time

from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright, expect
import pytest

from room.app import make_app
from room.automatic import Flow
from room.dialogue import Job
from room.store import Choice, FreeRules, Watch
from test_free_rules import setup
from ui_helpers import open_settings


HELIUM = "gemini-helium"
CARBON = "gemini-4-carbon"
MODELS = [
    {
        "id": family,
        "label": label,
        "efforts": levels,
        "default": "medium",
        "variants": {level: f"{family}-{level}" for level in levels},
    }
    for family, label, levels in [
        (HELIUM, "Gemini Helium", ["medium", "high", "xhigh"]),
        (CARBON, "Gemini Carbon", ["low", "medium", "high"]),
    ]
]


@pytest.fixture
def environment(tmp_path, monkeypatch):
    h, rid, cfg = setup(tmp_path / "data")
    h.providers["agy"]["models"] = MODELS
    cfg.agy = Choice(model=HELIUM + "-xhigh", effort="xhigh")
    cfg.watch = Watch()
    cfg.free_rules = FreeRules(
        mode="custom",
        steps=[
            {"title": "主提人", "member": "codex"},
            {"title": "建议人", "member": "agy", "model": HELIUM, "effort": "xhigh"},
            {"title": "复核人", "member": "agy", "model": CARBON, "effort": "high"},
        ],
    )
    h.store.update(rid, "测试", cfg)
    sleep = asyncio.sleep

    async def fast(t):
        await sleep(0 if t == 1.6 else t)

    monkeypatch.setattr(asyncio, "sleep", fast)
    return h, rid, cfg


def models(h):
    return [(member, model) for member, _, model, _ in h.factory.calls]


@pytest.mark.asyncio
@pytest.mark.parametrize("goal", [False, True])
async def test_custom_roles_same_member_different_models(environment, goal):
    h, rid, cfg = environment
    if goal:
        cfg.free_rules.goal_text = "回答并验证"
        cfg.free_rules.until_goal = True
        h.store.update(rid, "测试", cfg)
    h.factory.answers = ["提案", "已核验", "依据：算例成立\n[目标达成]" if goal else "复核通过"]
    h.start(rid, "chat")
    await h.discussions[rid].task
    assert models(h) == [("codex", ""), ("agy", HELIUM + "-xhigh"), ("agy", CARBON + "-high")]
    assert h.store.room(rid)["settings"]["agy"] == cfg.agy.model_dump()
    messages = h.store.messages(rid)
    h.memory.annotate(rid, messages)
    assert [m["contextInfo"]["model"]["id"] for m in messages[1:]] == [HELIUM, CARBON]
    flow = Flow(goal="长期验证", destination="测试项目", target={"member": "codex"})
    cycle = h.automation.cycle(rid, flow)
    assert [r.model for r in cycle.roles] == ["", HELIUM, CARBON]
    await h.close()


@pytest.mark.asyncio
async def test_review_and_order_and_watcher_use_their_own_model(environment):
    h, rid, cfg = environment
    cfg.free_rules = FreeRules(
        mode="review",
        lead={"member": "codex"},
        advisor={"member": "agy", "model": HELIUM},
        reviewer={"member": "agy", "model": CARBON},
    )
    h.store.update(rid, "测试", cfg)
    h.factory.answers = ["建议\n[提交方案]", "同意\n[同意方案]", "证据已经齐全\n[复核通过]"]
    h.start(rid, "chat")
    await h.jobs[rid].task
    assert models(h)[1:] == [("agy", HELIUM + "-xhigh"), ("agy", CARBON + "-medium")]
    cfg.rotation = "ordered"
    cfg.order = ["agy", "agy"]
    cfg.order_models = [CARBON, HELIUM]
    cfg.watch = Watch(members=["agy"], models={"agy": CARBON})
    h.store.update(rid, "测试", cfg)
    h.start(rid, "chat")
    await h.jobs[rid].task
    assert models(h)[-2:] == [("agy", CARBON + "-medium"), ("agy", HELIUM + "-xhigh")]
    job = Job(h, rid, "chat", "codex", 0, "")
    await job.invoke("agy", "watch", "请核实", "", speaker="codex")
    assert models(h)[-1] == ("agy", CARBON + "-medium")
    await h.close()


def test_single_use_models_are_isolated_and_delivery_receipt_matches(environment, tmp_path):
    h, rid, cfg = environment
    pid = h.store.add_project("工程", str(tmp_path))
    base = f"/api/rooms/{rid}"
    with TestClient(
        make_app(hub=h, probe=False), base_url="http://localhost", headers={"X-Heyi": "local"}
    ) as client:

        def run(suffix, payload):
            result = client.post(base + suffix, json=payload)
            assert result.is_success, result.text
            for _ in range(110):
                s = client.get("/api/state").json()
                if not s["jobs"] and not s["work"]:
                    return s["messages"][-1]
                time.sleep(0.01)
            pytest.fail("调用未结束")

        for bad in [{"agy": "wrong"}, {"codex": CARBON}]:
            assert (
                client.post(base + "/talk", json={"text": "@Antigravity 说明", "models": bad}).status_code
                == 400
            )
        assert not h.factory.calls
        answer = run("/talk", {"text": "@Antigravity 说明", "models": {"agy": CARBON}})
        assert answer["contextInfo"]["model"]["id"] == CARBON
        run("/talk", {"text": "@Antigravity 说明"})
        assert models(h) == [("agy", CARBON + "-medium"), ("agy", HELIUM + "-xhigh")]
        phrase = run(f"/messages/{answer['id']}/explain", {"selection": "回答追问"})
        assert phrase["kind"] == "explanation" and models(h)[-1] == ("agy", CARBON + "-medium")
        h.factory.answers = ["# 讨论结果\n\n只有讨论稿。"]
        archive = run("/organize", {"member": "agy", "model": CARBON})
        assert archive["kind"] == "discussion" and models(h)[-1] == ("agy", CARBON + "-medium")
        doc = run("/summarize/agy", {"model": CARBON})
        assert doc["kind"] == "brief" and models(h)[-1] == ("agy", CARBON + "-medium")
        payload = {"member": "agy", "model": CARBON, "document": doc["id"], "confirm": True, "project": pid}
        assert client.post(base + "/execute", json={**payload, "model": "wrong"}).status_code == 400
        report = run("/execute", payload)
        assert report["kind"] == "report" and models(h)[-1] == ("agy", CARBON + "-medium")
        delivery = h.store.messages(rid)[-2]["delivery"]
        assert (delivery["model"], delivery["effort"]) == (CARBON + "-medium", "medium")
        cfg.rotation = "manual"
        h.store.update(rid, "手动", cfg)
        run(f"/documents/{report['id']}/discuss", {"members": ["agy"], "models": {"agy": CARBON}})
        assert models(h)[-1] == ("agy", CARBON + "-medium")
        assert h.store.room(rid)["settings"]["agy"] == cfg.agy.model_dump()


def test_model_picker_ui(local):
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        page.set_default_timeout(9500)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))

        def state(route):
            snapshot = route.fetch().json()
            snapshot["providers"]["agy"]["models"] = MODELS
            route.fulfill(json=snapshot)

        page.route("**/api/state?*", state)
        page.goto(local)
        open_settings(page, "schedule")
        page.locator("[data-do=freeMode][data-name=custom]").click()
        for index, name in enumerate(["codex", "agy", "agy"]):
            page.locator(f"#member-{index}").select_option(name)
        page.locator("#model-1").select_option(HELIUM)
        page.locator("#effort-1").select_option("xhigh")
        page.locator("#model-2").select_option(CARBON)
        expect(page.locator("#effort-2 option[value=xhigh]")).to_have_count(0)
        page.locator("#effort-2").select_option("high")
        page.locator("[data-do=saveSchedule]").click()
        expect(page.locator("#modal")).to_be_hidden()
        page.reload()
        open_settings(page, "schedule")
        expect(page.locator("#model-1")).to_have_value(HELIUM)
        expect(page.locator("#model-2")).to_have_value(CARBON)
        page.locator('[data-do=stepUp][data-id="2"]').click()
        expect(page.locator("#model-1")).to_have_value(CARBON)
        page.locator("#member-1").select_option("codex")
        expect(page.locator("#model-1")).to_have_value("")
        page.set_viewport_size({"width": 390, "height": 800})
        assert page.locator(".role-card").evaluate_all(
            "cards=>cards.every(el=>el.scrollWidth<=el.clientWidth+1)"
        )
        page.keyboard.press("Escape")
        page.locator("#draft").fill("@Antigravity 解释一下")
        page.locator("#mention-model-agy").select_option(CARBON)
        page.locator("#draft").fill("普通发言")
        expect(page.locator("#mentionModels")).to_be_hidden()
        assert not errors
        browser.close()
