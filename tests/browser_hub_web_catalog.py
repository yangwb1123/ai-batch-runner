"""Task catalog acceptance in real Chrome/Hub; only issuer/provider are fixtures."""

import re
import time
from dataclasses import replace
from urllib.parse import parse_qs, urlsplit

import pytest
from playwright.sync_api import expect

from browser_hub_web_support import (
    controlled_hub, task_page, create_task, send_prompt, complete_turn, until,
)
from browser_hub_web_history import finish_prompt
from test_hub_auth import signed
from test_hub_web import web_env
from test_hub_web_control import SCOPES


def catalog(page):
    return page.get_by_role("complementary", name="项目与任务", exact=True)


def task_rows(page):
    return catalog(page).get_by_role("list", name="Agent 任务列表", exact=True)


def query_of(url):
    return {key: values[0] for key, values in parse_qs(urlsplit(url).query).items()}


def search_tasks(page, text, *, keyboard=False):
    search = catalog(page).get_by_role("searchbox", name="搜索任务", exact=True)
    search.fill(text)
    with page.expect_response(lambda response: "/web/api/task-sessions?" in response.url
                             and query_of(response.url).get("q", "").casefold() == text.casefold()
                             and response.status == 200):
        if keyboard:
            search.press("Enter")
        else:
            catalog(page).get_by_role("button", name="搜索任务", exact=True).click()


def list_names(page):
    return task_rows(page).get_by_role("button").evaluate_all(
        "nodes => nodes.map(node => node.getAttribute('aria-label'))")


def seed_catalog(store, auth, count=125, *, names=None):
    """Register read-only ledger records; they are not executing Gateway sessions."""
    auth.grants[0] = replace(auth.grants[0], instances=frozenset({"alpha", "catalog"}))
    instance = store.register_instance("team", "catalog", {
        "boot_id": "catalog-fixture", "project_id": "catalog-project", "name": "Catalog project",
    })
    labels = names if names is not None else [f"catalog-task-{index:03d}" for index in range(count)]
    return [store.upsert_session("team", "catalog", instance["generation"], {
        "local_session_id": f"catalog-record-{index}", "name": name,
        "project_id": "catalog-project", "status": "idle", "controllable": False,
    }) for index, name in enumerate(labels)]


def refresh_all_projects(page):
    page.get_by_role("button", name="刷新任务现场", exact=True).click()
    catalog(page).get_by_label("项目实例", exact=True).select_option("")
    expect(catalog(page).get_by_role("button", name="下一页", exact=True)).to_be_enabled()


def walk_catalog_pages(page, expected):
    """Read bounded windows, never accumulating task rows in the product DOM."""
    seen = []
    page_count = (len(expected) + 19) // 20
    for index in range(page_count):
        expect(catalog(page)).to_contain_text(re.compile(rf"第\s*{index + 1}\s*页"))
        expect(task_rows(page).get_by_role("button")).to_have_count(min(20, len(expected) - len(seen)))
        current = list_names(page)
        assert not set(current).intersection(seen)
        seen.extend(current)
        next_page = catalog(page).get_by_role("button", name="下一页", exact=True)
        if index + 1 < page_count:
            next_page.click()
        else:
            expect(next_page).to_be_disabled()
    assert set(seen) == set(expected)


def test_failed_idle_session_remains_actionable_until_a_later_success(task_page):
    page, _, store, runtimes = task_page
    session = create_task(page, store, "recover-failed-catalog-task")
    first = send_prompt(page, store, runtimes, session, "fail this catalog task")
    runtimes[0].emit("turn.failed", {"reason": "catalog fixture failure"})
    until(lambda: store.turn("team", first)["state"] == "failed")
    assert store.session("team", session)["status"] == "idle"
    catalog(page).get_by_role("button", name="需处理", exact=True).click()
    row = task_rows(page).get_by_role("button", name="recover-failed-catalog-task", exact=True)
    expect(row).to_be_visible()
    expect(row).to_contain_text("空闲")
    expect(row).to_contain_text("最近执行")
    expect(row).to_contain_text("失败")
    row.click()
    expect(page.get_by_label("任务对话", exact=True)).to_contain_text("catalog fixture failure")
    second = send_prompt(page, store, runtimes, session, "explicitly recover the catalog task")
    complete_turn(runtimes[0], "catalog task recovered")
    until(lambda: store.turn("team", second)["state"] == "completed")
    expect(page.get_by_label("任务对话", exact=True)).to_contain_text("catalog task recovered")
    expect(row).to_have_count(0)
    catalog(page).get_by_role("button", name="已完成", exact=True).click()
    expect(row).to_be_visible()
    expect(row).to_contain_text("最近执行")
    expect(row).to_contain_text("完成")
    assert store.session("team", session)["status"] == "idle"
    assert runtimes[0].prompts == ["fail this catalog task", "explicitly recover the catalog task"]


@pytest.mark.parametrize("task_page", [(1440, 1000), (390, 844)], indirect=True)
def test_catalog_search_and_paging_find_beyond_100_without_losing_draft(task_page, web_env):
    page, _, store, runtimes = task_page
    session = create_task(page, store, "selected-task-keeps-draft")
    draft = "preserve this instruction while browsing other catalog pages"
    page.get_by_label("发送下一条指令").fill(draft)
    records = seed_catalog(store, web_env[1])
    beyond = sorted(records, key=lambda row: row["session_id"])[110]
    assert beyond["session_id"] not in {
        row["session_id"] for row in store.sessions("team", limit=100)
    }
    writes = []
    page.on("request", lambda request: writes.append(request.url) if request.method == "POST" else None)
    refresh_all_projects(page)
    search_tasks(page, beyond["name"], keyboard=True)
    expect(task_rows(page).get_by_role("button")).to_have_count(1)
    expect(task_rows(page)).to_contain_text(beyond["name"])
    expect(catalog(page)).to_contain_text(re.compile(r"第\s*1\s*页"))
    search_tasks(page, "")
    expected = [row["name"] for row in records] + ["selected-task-keeps-draft"]
    walk_catalog_pages(page, expected)
    catalog(page).get_by_role("button", name="上一页", exact=True).click()
    expect(catalog(page)).to_contain_text(re.compile(r"第\s*6\s*页"))
    catalog(page).get_by_role("button", name="首页", exact=True).click()
    expect(catalog(page)).to_contain_text(re.compile(r"第\s*1\s*页"))
    expect(catalog(page).get_by_role("button", name="上一页", exact=True)).to_be_disabled()
    expect(page).to_have_url(re.compile(r"#tasks/" + re.escape(session) + r"$"))
    expect(page.get_by_label("发送下一条指令")).to_have_value(draft)
    assert runtimes[0].prompts == [] and writes == []


def test_catalog_search_is_literal_unicode_and_instance_scoped(task_page, web_env):
    page, _, store, _ = task_page
    names = ["literal_%_target", "literal_AX_target", "Straße-需求检查"]
    seed_catalog(store, web_env[1], names=names)
    page.get_by_role("button", name="刷新任务现场", exact=True).click()
    search_tasks(page, "_%_")
    expect(task_rows(page).get_by_role("button")).to_have_count(1)
    expect(task_rows(page)).to_contain_text("literal_%_target")
    search_tasks(page, "STRASSE-需求", keyboard=True)
    expect(task_rows(page).get_by_role("button")).to_have_count(1)
    expect(task_rows(page)).to_contain_text("Straße-需求检查")
    catalog(page).get_by_label("项目实例", exact=True).select_option("alpha")
    expect(task_rows(page).get_by_role("button")).to_have_count(0)
    catalog(page).get_by_label("项目实例", exact=True).select_option("catalog")
    expect(task_rows(page).get_by_role("button")).to_have_count(1)
    expect(task_rows(page)).to_contain_text("Straße-需求检查")


def test_revocation_during_real_page_response_clears_catalog_detail_and_draft(task_page, web_env):
    page, context, store, runtimes = task_page
    session = create_task(page, store, "private-selected-task")
    seed_catalog(store, web_env[1], count=25)
    refresh_all_projects(page)
    page.get_by_label("发送下一条指令").fill("private draft before catalog revocation")
    original = list(web_env[1].grants)
    returned = []

    def revoke_after_read(route):
        if not query_of(route.request.url).get("after") or returned:
            route.continue_()
            return
        response = route.fetch()
        assert response.status == 200
        returned.extend(row["name"] for row in response.json()["data"])
        web_env[1].grants = [grant for grant in original if grant.kind == "gateway"]
        route.fulfill(response=response)

    pattern = "**/web/api/task-sessions?*"
    context.route(pattern, revoke_after_read)
    catalog(page).get_by_role("button", name="下一页", exact=True).click()
    expect(page.get_by_role("alert")).to_contain_text("权限")
    expect(task_rows(page).get_by_role("button")).to_have_count(0)
    expect(page.get_by_label("发送下一条指令")).to_have_count(0)
    assert returned and not any(name in page.locator("body").inner_text() for name in returned)
    assert "private-selected-task" not in page.locator("body").inner_text()
    assert runtimes[0].prompts == []
    context.unroute(pattern, revoke_after_read)
    web_env[1].grants = original
    page.get_by_role("button", name="刷新任务现场", exact=True).click()
    search_tasks(page, "private-selected-task")
    task_rows(page).get_by_role("button", name="private-selected-task", exact=True).click()
    expect(page.get_by_label("发送下一条指令")).to_have_value("")
    expect(page).to_have_url(re.compile(r"#tasks/" + re.escape(session) + r"$"))


def test_relogin_clears_catalog_query_and_old_account_selection(task_page, web_env, signed):
    page, _, store, runtimes = task_page
    session = create_task(page, store, "alice-private-task")
    seed_catalog(store, web_env[1], names=["bob-catalog-task"])
    page.get_by_label("发送下一条指令").fill("alice private unsent instruction")
    page.get_by_role("button", name="刷新任务现场", exact=True).click()
    search_tasks(page, "alice-private")
    page.get_by_role("button", name="退出本地 abr 会话").click()
    auth, transport = web_env[1:3]
    auth.grants.append(replace(auth.grants[0], subject="bob", instances=frozenset({"catalog"})))
    transport.token = lambda: signed[1](sub="bob", scope=" ".join(sorted(SCOPES)),
                                       exp=int(time.time()) + 120)
    page.get_by_role("button", name="使用 Snaplink 登录").click()
    page.get_by_role("button", name="Synthetic issuer approval").click()
    page.get_by_role("button", name="Agent 任务", exact=True).click()
    expect(task_rows(page)).to_contain_text("bob-catalog-task")
    expect(catalog(page).get_by_role("searchbox", name="搜索任务", exact=True)).to_have_value("")
    expect(catalog(page).get_by_role("button", name="全部", exact=True)).to_have_attribute("aria-pressed", "true")
    assert "alice-private-task" not in page.locator("body").inner_text()
    assert "alice private unsent instruction" not in page.locator("body").inner_text()
    assert page.get_by_label("发送下一条指令").count() == 0
    assert session not in page.locator("body").inner_text()
    assert runtimes[0].prompts == []


def test_missing_task_link_keeps_catalog_actionable_and_existing_draft(task_page):
    page, _, store, runtimes = task_page
    session = create_task(page, store, "valid-task-after-missing-link")
    page.get_by_label("发送下一条指令").fill("retain this unsent instruction")
    page.evaluate("location.hash = 'tasks/missing-session'")
    expect(page.get_by_role("alert")).to_contain_text("不存在")
    expect(page.get_by_label("发送下一条指令")).to_have_count(0)
    task_rows(page).get_by_role("button", name="valid-task-after-missing-link", exact=True).click()
    expect(page).to_have_url(re.compile(r"#tasks/" + re.escape(session) + r"$"))
    expect(page.get_by_label("发送下一条指令")).to_have_value("retain this unsent instruction")
    assert runtimes[0].prompts == []


def dispatch_response(response, state):
    url = urlsplit(response.url)
    return response.status == 200 and url.path == "/web/api/dispatch-history" and (
        query_of(response.url).get("limit"), query_of(response.url).get("state")) == ("20", state)


def open_dispatch_after_reload(page):
    page.evaluate("history.replaceState(null, '', '#tasks')")
    page.reload()
    expect(page).to_have_url(re.compile(r"#tasks$"))
    expect(page.get_by_label("发送下一条指令")).to_have_count(0)
    with page.expect_response(lambda response: dispatch_response(response, "all")):
        page.get_by_role("button", name="指令追踪", exact=True).click()
    return page.get_by_role("region", name="指令追踪", exact=True)


def dispatch_row(panel, turn):
    return panel.get_by_role("listitem", name=f"指令轮次 {turn}", exact=True)


def assert_dispatch_row(panel, session, turn, name, state):
    row = dispatch_row(panel, turn)
    expect(row).to_contain_text(name)
    expect(row).to_contain_text(session)
    expect(row).to_contain_text(turn)
    expect(row).to_contain_text(state)


def test_dispatch_history_survives_reload_and_opens_exact_older_turn(task_page):
    page, _, store, runtimes = task_page
    completed_name, active_name = "completed-dispatch-task", "running-dispatch-task"
    session = create_task(page, store, completed_name)
    older_reply, newer_reply = "Actual older dispatch result", "Newer result in the same task"
    older = finish_prompt(page, store, runtimes, session, "submit old dispatch", older_reply)
    newer = finish_prompt(page, store, runtimes, session, "submit newer dispatch", newer_reply)
    other = create_task(page, store, active_name)
    running = send_prompt(page, store, runtimes, other, "running dispatch request with private detail")
    until(lambda: store.turn("team", running)["state"] == "running")

    observed = []
    page.on("request", lambda request: observed.append((request.method, request.url)))
    panel = open_dispatch_after_reload(page)
    assert_dispatch_row(panel, session, older, completed_name, re.compile("完成"))
    assert_dispatch_row(panel, session, newer, completed_name, re.compile("完成"))
    assert_dispatch_row(panel, other, running, active_name, re.compile("执行中|运行中"))
    for private_text in (older_reply, newer_reply, "running dispatch request with private detail"):
        expect(panel).not_to_contain_text(private_text)

    state = panel.get_by_label("指令状态", exact=True)
    with page.expect_response(lambda response: dispatch_response(response, "active")):
        state.select_option("active")
    expect(dispatch_row(panel, running)).to_be_visible()
    expect(dispatch_row(panel, older)).to_have_count(0)
    expect(dispatch_row(panel, newer)).to_have_count(0)
    with page.expect_response(lambda response: dispatch_response(response, "completed")):
        state.select_option("completed")
    expect(dispatch_row(panel, older)).to_be_visible()
    expect(dispatch_row(panel, newer)).to_be_visible()
    expect(dispatch_row(panel, running)).to_have_count(0)
    complete_turn(runtimes[1], "Finish the running dispatch fixture")
    until(lambda: store.turn("team", running)["state"] == "completed")
    with page.expect_response(lambda response: dispatch_response(response, "completed")):
        panel.get_by_role("button", name="刷新指令记录", exact=True).click()
    assert_dispatch_row(panel, other, running, active_name, re.compile("完成"))
    assert all("/events" not in url for _, url in observed)

    dispatch_row(panel, older).get_by_role("button", name="查看轮次", exact=True).click()
    expect(page).to_have_url(re.compile(rf"#tasks/{re.escape(session)}/turns/{re.escape(older)}$"))
    expect(page.get_by_role("region", name="轮次查看模式", exact=True)).to_contain_text("固定查看此轮")
    conversation = page.get_by_label("任务对话", exact=True)
    expect(conversation).to_contain_text(older_reply)
    expect(conversation).not_to_contain_text(newer_reply)
    assert any("/events?" in url and query_of(url).get("turn_id") == older for _, url in observed)
    assert all(method != "POST" for method, _ in observed)


COMPARE_ACTIVE_REPLY = "Active turn reports its first saved progress"
COMPARE_FINISHED_REPLY = "Completed result from that same active turn"
COMPARE_OLDER_REPLY = "Pinned older result for this comparison"
COMPARE_LATER_REPLY = "A second selected result in the historical task"
COMPARE_NEWER_REPLY = "Unselected most recent result in the historical task"


def prepare_dispatch_comparison(task_page):
    page, _, store, runtimes = task_page
    live_session = create_task(page, store, "active-for-round-comparison")
    active = send_prompt(page, store, runtimes, live_session, "keep working while comparing turns")
    runtimes[0].emit("message.delta", {"item_id": "compare-active", "text": COMPARE_ACTIVE_REPLY})
    old_session = create_task(page, store, "history-for-round-comparison")
    older = finish_prompt(page, store, runtimes, old_session, "record the older turn", COMPARE_OLDER_REPLY)
    later = finish_prompt(page, store, runtimes, old_session, "record another selected turn", COMPARE_LATER_REPLY)
    newer = finish_prompt(page, store, runtimes, old_session, "record an unselected latest turn", COMPARE_NEWER_REPLY)
    assert store.turn("team", active)["state"] == "running"
    return ((old_session, older), (old_session, later), (live_session, active)), newer


def comparison_event_targets(observed):
    return [(urlsplit(url).path.split("/")[-2], query_of(url).get("turn_id"))
            for method, url in observed if method == "GET" and urlsplit(url).path.endswith("/events")]


def assert_comparison_round(comparison, turn, reply, state):
    row = comparison.get_by_role("region", name=f"对照轮次 {turn}", exact=True)
    expect(row).to_contain_text(turn)
    expect(row).to_contain_text(reply)
    expect(row).to_contain_text(state)
    return row


def assert_initial_comparison(comparison, older, later, active, newer):
    first = assert_comparison_round(comparison, older, COMPARE_OLDER_REPLY, re.compile("完成"))
    second = assert_comparison_round(comparison, later, COMPARE_LATER_REPLY, re.compile("完成"))
    third = assert_comparison_round(comparison, active, COMPARE_ACTIVE_REPLY, re.compile("执行中|运行中"))
    expect(first).not_to_contain_text(COMPARE_LATER_REPLY)
    expect(first).not_to_contain_text(COMPARE_ACTIVE_REPLY)
    expect(second).not_to_contain_text(COMPARE_OLDER_REPLY)
    expect(third).not_to_contain_text(COMPARE_OLDER_REPLY)
    expect(comparison).not_to_contain_text(COMPARE_NEWER_REPLY)
    expect(comparison.get_by_role("region", name=f"对照轮次 {newer}", exact=True)).to_have_count(0)
    return third


def test_dispatch_compares_only_explicit_exact_rounds_and_can_reread(task_page):
    page, _, store, runtimes = task_page
    selected, newer = prepare_dispatch_comparison(task_page)
    old_session, older = selected[0]
    later, active = selected[1][1], selected[2][1]
    observed = []
    page.on("request", lambda request: observed.append((request.method, request.url)))
    panel = open_dispatch_after_reload(page)
    checkboxes = [dispatch_row(panel, turn).get_by_role("checkbox", name=f"加入对照 {turn}", exact=True)
                  for _, turn in selected]
    for checkbox in checkboxes:
        checkbox.check()
    comparison = page.get_by_role("region", name="轮次回复对照", exact=True)
    expect(comparison.get_by_role("region", name=f"对照轮次 {older}", exact=True)).to_have_count(0)
    assert comparison_event_targets(observed) == []

    read = panel.get_by_role("button", name="对照所选轮次", exact=True)
    read.click()
    active_row = assert_initial_comparison(comparison, older, later, active, newer)
    seen = comparison_event_targets(observed)
    assert set(seen) == set(selected)

    runtimes[0].emit("message.completed", {"item_id": "compare-active", "text": COMPARE_FINISHED_REPLY})
    runtimes[0].emit("turn.completed")
    until(lambda: store.turn("team", active)["state"] == "completed")
    expect(active_row).not_to_contain_text(COMPARE_FINISHED_REPLY)
    assert comparison_event_targets(observed) == seen
    read.click()
    assert_comparison_round(comparison, active, COMPARE_FINISHED_REPLY, re.compile("完成"))
    assert_comparison_round(comparison, older, COMPARE_OLDER_REPLY, re.compile("完成"))
    assert_comparison_round(comparison, later, COMPARE_LATER_REPLY, re.compile("完成"))
    assert set(comparison_event_targets(observed)[len(seen):]) == set(selected)

    panel.get_by_role("button", name="清空轮次选择", exact=True).click()
    expect(comparison.get_by_role("region", name=re.compile(r"^对照轮次 "))).to_have_count(0)
    for checkbox in checkboxes:
        expect(checkbox).not_to_be_checked()
    dispatch_row(panel, older).get_by_role("button", name="查看轮次", exact=True).click()
    expect(page).to_have_url(re.compile(rf"#tasks/{re.escape(old_session)}/turns/{re.escape(older)}$"))
    conversation = page.get_by_label("任务对话", exact=True)
    expect(conversation).to_contain_text(COMPARE_OLDER_REPLY)
    expect(conversation).not_to_contain_text(COMPARE_NEWER_REPLY)
    assert all(method != "POST" for method, _ in observed)


def prepare_comparison_review(task_page):
    page, _, store, runtimes = task_page
    source = create_task(page, store, "source-for-exact-review")
    older = finish_prompt(page, store, runtimes, source, "record first exact reply", COMPARE_OLDER_REPLY)
    later = finish_prompt(page, store, runtimes, source, "record second exact reply", COMPARE_LATER_REPLY)
    newer = finish_prompt(page, store, runtimes, source, "record unselected review data", COMPARE_NEWER_REPLY)
    reviewer_name = "idle-exact-reviewer"
    reviewer = create_task(page, store, reviewer_name)
    original = "Existing acceptance notes for the reviewer"
    page.get_by_label("发送下一条指令").fill(original)
    return source, (older, later), newer, reviewer, reviewer_name, original


def open_comparison_review(page, turns):
    panel = page.get_by_role("region", name="指令追踪", exact=True)
    with page.expect_response(lambda response: dispatch_response(response, "all")):
        page.get_by_role("button", name="指令追踪", exact=True).click()
    for turn in turns:
        dispatch_row(panel, turn).get_by_role("checkbox", name=f"加入对照 {turn}", exact=True).check()
    comparison = panel.get_by_role("region", name="轮次回复对照", exact=True)
    comparison.get_by_role("button", name="对照所选轮次", exact=True).click()
    comparison.get_by_role("button", name="准备对照审阅", exact=True).click()
    return comparison.get_by_role("region", name="对照审阅", exact=True)


def choose_comparison_reviewer(page, review, reviewer, reviewer_name):
    def scoped_candidates(response):
        query = query_of(response.url)
        return response.status == 200 and urlsplit(response.url).path == "/web/api/task-sessions" and (
            query.get("instance_id"), query.get("q")) == ("alpha", reviewer_name)

    search = review.get_by_role("searchbox", name="搜索审阅会话", exact=True)
    search.fill(reviewer_name)
    with page.expect_response(scoped_candidates):
        review.get_by_role("button", name="搜索审阅会话", exact=True).click()
    choose = review.get_by_label("审阅会话", exact=True)
    choose.select_option(reviewer)
    expect(review.get_by_text(f"synthetic-project · alpha · {reviewer}", exact=True)).to_be_visible()
    confirm = review.get_by_role("checkbox", name="确认将简报加入所选会话的草稿", exact=True)
    add = review.get_by_role("button", name="加入审阅草稿", exact=True)
    expect(add).to_be_disabled()
    confirm.check()
    return add


def test_dispatch_comparison_review_appends_only_selected_turns_then_explicitly_sends(task_page):
    page, _, store, runtimes = task_page
    source, turns, newer, reviewer, reviewer_name, original = prepare_comparison_review(task_page)
    observed = []
    page.on("request", lambda request: observed.append((request.method, request.url)))
    review = open_comparison_review(page, turns)
    brief = review.get_by_role("textbox", name="对照审阅简报", exact=True)
    expect(brief).not_to_be_editable()
    for value in (source, *turns, COMPARE_OLDER_REPLY, COMPARE_LATER_REPLY):
        expect(brief).to_have_value(re.compile(re.escape(value)))
    quoted = brief.input_value()
    assert all(value not in quoted for value in (newer, COMPARE_NEWER_REPLY, original, "record unselected review data"))
    seen = comparison_event_targets(observed)
    assert set(seen) == {(source, turn) for turn in turns}

    detail_path = f"/web/api/sessions/{reviewer}"
    add = choose_comparison_reviewer(page, review, reviewer, reviewer_name)
    with page.expect_request(lambda request: request.method == "GET" and request.url.endswith(detail_path)):
        add.click()
    expect(page).to_have_url(re.compile(rf"#tasks/{re.escape(reviewer)}$"))
    expect(page.get_by_text("已加入审阅草稿", exact=False)).to_be_visible()
    combined = original + "\n\n" + quoted
    expect(page.get_by_label("发送下一条指令")).to_have_value(combined)
    assert comparison_event_targets(observed) == seen
    assert all(method != "POST" for method, _ in observed)
    assert [len(runtime.prompts) for runtime in runtimes] == [3, 0]

    with page.expect_request(lambda request: request.method == "POST" and
            request.url.endswith(detail_path + "/turns")) as sent:
        page.get_by_role("button", name="发送指令", exact=True).click()
    assert sent.value.post_data_json == {"prompt": combined} and sent.value.headers.get("idempotency-key")
    until(lambda: combined in runtimes[1].prompts and bool(store.session("team", reviewer)["active_turn_id"]))
    turn = store.session("team", reviewer)["active_turn_id"]
    assert store.turn("team", turn)["session_id"] == reviewer
    reply = "Reviewer compared the two pinned replies"
    complete_turn(runtimes[1], reply)
    expect(page.get_by_label("任务对话", exact=True)).to_contain_text(reply)
    assert [url for method, url in observed if method == "POST"] == [sent.value.url]
