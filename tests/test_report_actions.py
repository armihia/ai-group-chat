import time

import pytest
from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright

from room.app import make_app
from room.store import FreeRules, Watch
from room.work import LOG, RESULT, Template
from test_free_rules import setup


def make_report(h, rid, root, name):
    folder = root / name
    folder.mkdir()
    pid = h.store.add_project(name, str(folder))
    brief = h.add(rid, "user", name + "的开工内容", "brief", title="验收")
    task = h.add(rid, "user", "验收", "task", project=pid, related=brief, state="running")
    h.work.begin(task, Template())
    answer = name + "的回报。" + ("验证完毕。" * 1310) + name + "的最终风险"
    report = h.add(rid, "codex", answer, "report", title=name + " · 工作回报", related=task, project=pid)
    (folder / LOG).write_text(name + "的工作日志", encoding="utf8")
    (folder / RESULT).write_text("查验" * 3800 + name + "的结果报告", encoding="utf8")
    (folder / "附件").mkdir()
    (folder / "附件" / LOG).write_bytes((folder / LOG).read_bytes())
    h.work.archive(task, report, folder, Template(), answer)
    return report


@pytest.fixture
def reports(tmp_path):
    h, rid, cfg = setup(tmp_path / "data", limit=1)
    cfg.free_rules = FreeRules()
    cfg.watch = Watch()
    cfg.summary_member = "agy"
    cfg.summary_model = "gemini"
    h.store.update(rid, "回报测试", cfg)
    older = make_report(h, rid, tmp_path, "第一批")
    newer = make_report(h, rid, tmp_path, "第二批")
    h.add(rid, "user", "和回报无关的后来提问")
    with TestClient(
        make_app(hub=h, probe=False), base_url="http://localhost", headers={"X-Heyi": "local"}
    ) as client:
        yield h, rid, cfg, client, older, newer


def idle(client):
    for _ in range(200):
        state = client.get("/api/state").json()
        if not state["jobs"]:
            assert not state["work"]
            return state
        time.sleep(0.01)
    pytest.fail("讨论未结束")


def check_material(prompt, mid):
    assert f"用户选定的工作回报 #{mid}" in prompt
    assert prompt.count("第一批的工作日志") == 1
    for text in ("第一批的开工内容", "第一批的最终风险", "第一批的工作日志", "第一批的结果报告"):
        assert text in prompt
    assert "第二批的回报" not in prompt and "第二批的开工内容" not in prompt
    assert "第二批的工作日志" not in prompt and "第二批的结果报告" not in prompt


def test_explain_report_uses_fixed_summary_model_and_links_original(reports):
    h, rid, cfg, client, older, newer = reports
    url = f"/api/rooms/{rid}/reports/{older}/explain"
    recent = h.add(rid, "codex", "最新话题与本次回报无关")
    h.store.discussion_finished(rid, recent, True)
    h.factory.answers = ["这一步只验证了第一批。@Claude"]
    assert client.post(url).is_success
    state = idle(client)
    ((who, prompt, model, effort),) = h.factory.calls
    assert (who, model, effort) == ("agy", "gemini-medium", "medium")
    check_material(prompt, older)
    assert "最新话题与本次回报无关" not in prompt and "和回报无关的后来提问" not in prompt
    answer = state["messages"][-1]
    assert answer["kind"] == "explanation" and answer["replyTo"]["id"] == older
    assert answer["title"] == "工作回报解读" and state["continueFrom"] == recent
    assert not h.executions
    cfg.summary_model = "removed"
    h.store.update(rid, "测试", cfg)
    assert client.post(url).status_code == 400 and len(h.factory.calls) == 1


def test_report_discussion_continues_with_original_and_manual_mode_selects_members(reports):
    h, rid, cfg, client, older, newer = reports
    base = f"/api/rooms/{rid}"
    path = base + f"/documents/{older}/discuss"
    assert client.post(path).is_success
    state = idle(client)
    reply = state["messages"][-1]
    assert reply["kind"] == "text" and reply["step"]["document"] == older
    assert state["continueFrom"] == reply["id"]
    assert client.post(base + f"/continue/{reply['id']}").is_success
    idle(client)
    assert len(h.factory.calls) == 2
    for who, prompt, *_ in h.factory.calls:
        assert who == "codex" and f"本轮讨论对象】工作回报 #{older}" in prompt
        check_material(prompt, older)
    cfg.rotation = "manual"
    h.store.update(rid, "手动", cfg)
    assert client.post(path).status_code == 400
    assert client.post(path, json={"members": ["agy", "agy"]}).is_success
    idle(client)
    assert [c[0] for c in h.factory.calls] == ["codex", "codex", "agy"]
    check_material(h.factory.calls[-1][1], older)


def test_no_other_room_or_non_report_can_be_targeted(reports):
    h, rid, _, client, older, _ = reports
    other = h.store.create("其他群")
    for room, mid in [(other, older), (rid, older - 1), (rid, older - 2), (rid, 0)]:
        for path in (f"documents/{mid}/discuss", f"reports/{mid}/explain"):
            assert client.post(f"/api/rooms/{room}/{path}").status_code == 400
    assert not h.factory.calls


def test_report_buttons_and_manual_selection(local):
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1450, "height": 940})
        page.set_default_timeout(10000)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        room = page.request.get(local + "/api/state").json()["room"]
        base = local + "/api/rooms/" + room["id"]
        headers = {"X-Heyi": "local"}
        settings = {**room["settings"], "summary_member": "agy", "rotation": "manual"}
        assert page.request.post(
            base + "/settings", headers=headers, data={"name": "手动", "settings": settings}
        ).ok
        doc = page.request.post(
            base + "/documents", headers=headers, data={"title": "回报操作", "body": "输出说明"}
        ).json()["id"]
        project = page.request.post(local + "/api/projects/catalog", headers=headers, data={}).json()[
            "codex"
        ][0]
        assert page.request.post(
            base + "/execute",
            headers=headers,
            data={"confirm": True, "document": doc, "native": {"id": project["id"], "path": project["path"]}},
        ).ok
        page.goto(local)
        actions = page.locator("#log .report-actions")
        expect(actions).to_have_count(1)
        expect(actions.locator("button")).to_have_count(2)
        mid = actions.locator("[data-do=explainReport]").get_attribute("data-id")
        # 页面载入时如果任务还在执行，工作栏已经自动展开。
        if not page.locator("#workTab").is_visible():
            page.locator("#toggleInfo").click()
        page.locator("#workTab").click()
        expect(page.locator("#workReport .report-actions button")).to_have_count(2)
        page.locator(f'#log [data-do=document][data-id="{mid}"]').click()
        expect(page.locator("#modal .report-actions button")).to_have_count(2)
        page.locator("#modal [data-do=explainReport]").click()
        expect(page.locator("#modal")).not_to_be_visible()
        expect(page.locator("#log article.agy").last).to_contain_text("回报解读")
        expect(page.locator("#log article.agy").last.locator(".reply-link")).to_have_attribute("data-id", mid)
        page.locator("#log [data-do=discussReport]").click()
        page.locator('#reportMembers input[value="codex"]').check()
        page.locator("[data-do=startReportDiscussion]").click()
        expect(page.locator("#log article.codex").last.locator(".phase-label")).to_contain_text(
            "回报 #" + mid
        )
        page.set_viewport_size({"width": 390, "height": 795})
        assert actions.evaluate("el=>el.scrollWidth<=el.clientWidth+1")
        assert not errors
        browser.close()
