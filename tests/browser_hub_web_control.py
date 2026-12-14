"""Real Chrome workbench acceptance; real Hub/Gateway, synthetic identity/provider."""

import re
import json
from urllib.parse import parse_qs, urlsplit

import pytest
from playwright.sync_api import expect

from browser_hub_web_catalog import dispatch_response, dispatch_row
from browser_hub_web_follow import browser_posts, external_start
from browser_hub_web_support import controlled_hub, task_page, create_task, send_prompt, complete_turn, until
from test_hub_auth import signed
from test_hub_web import web_env


def conversation(page):
    return page.get_by_label("任务对话", exact=True)


def confirm_operation(page, name):
    summary = page.locator("summary").filter(has_text="任务操作与连接信息")
    if summary.locator("..").get_attribute("open") is None:
        summary.click()
    page.get_by_label("我确认操作当前会话；取消或关闭不会回滚已发生的代码改动。", exact=True).check()
    page.get_by_role("button", name=name, exact=True).click()


@pytest.mark.parametrize("task_page", [(1440, 1000), (390, 844)], indirect=True)
def test_task_workflow_through_actual_gateway(task_page):
    page, _, store, runtimes = task_page
    session = create_task(page, store)
    first = send_prompt(page, store, runtimes, session, "inspect synthetic project")
    runtime = runtimes[0]
    runtime.emit("message.delta", {"text": "working preview"})
    expect(conversation(page)).to_contain_text("working preview")
    output = '<img src=x onerror="window.compromised=1"> verified fixture output'
    complete_turn(runtime, output)
    until(lambda: store.turn("team", first)["state"] == "completed")
    expect(conversation(page)).to_contain_text(output)
    expect(conversation(page)).not_to_contain_text("working preview")
    assert conversation(page).locator("img, script").count() == 0
    assert conversation(page).inner_text().count("verified fixture output") == 1
    expect(page.get_by_label("发送下一条指令")).to_be_enabled()
    second = send_prompt(page, store, runtimes, session, "continue with the second instruction", keyboard=True)
    complete_turn(runtime, "second fixture result")
    until(lambda: store.turn("team", second)["state"] == "completed")
    expect(conversation(page)).to_contain_text("second fixture result")
    assert runtime.prompts == ["inspect synthetic project", "continue with the second instruction"]
    page.get_by_role("tab", name="轮次记录", exact=True).click()
    expect(page.get_by_role("list", name="轮次记录", exact=True)).to_contain_text("inspect synthetic project")
    expect(page.get_by_role("list", name="轮次记录", exact=True)).to_contain_text("continue with the second instruction")
    page.get_by_role("button", name=f"查看轮次 {first}", exact=True).click()
    page.get_by_role("tab", name="对话", exact=True).click()
    expect(conversation(page)).to_contain_text(output)
    expect(conversation(page)).not_to_contain_text("second fixture result")
    confirm_operation(page, "关闭空闲会话")
    until(lambda: store.session("team", session)["status"] == "closed")
    expect(page.get_by_label("发送下一条指令")).to_be_disabled()


def test_failed_turn_can_continue_and_cancellation_waits_for_gateway(task_page):
    page, _, store, runtimes = task_page
    session = create_task(page, store, "failure-recovery")
    failed = send_prompt(page, store, runtimes, session, "first instruction fails")
    runtime = runtimes[0]
    runtime.emit("turn.failed", {"reason": "synthetic provider refusal"})
    until(lambda: store.turn("team", failed)["state"] == "failed")
    expect(conversation(page)).to_contain_text("synthetic provider refusal")
    expect(page.get_by_label("发送下一条指令")).to_be_enabled()
    cancelled = send_prompt(page, store, runtimes, session, "second instruction will be cancelled")
    confirm_operation(page, "请求取消活动轮次")
    until(lambda: store.turn("team", cancelled)["state"] == "interrupted")
    expect(page.get_by_label("发送下一条指令")).to_be_enabled()
    recovered = send_prompt(page, store, runtimes, session, "third instruction continues explicitly")
    complete_turn(runtime, "recovered fixture result")
    until(lambda: store.turn("team", recovered)["state"] == "completed")
    expect(conversation(page)).to_contain_text("recovered fixture result")
    assert runtime.prompts == ["first instruction fails", "second instruction will be cancelled",
                               "third instruction continues explicitly"]


def test_live_reads_preserve_draft_and_refresh_restores_selected_task(task_page):
    page, _, store, runtimes = task_page
    session = create_task(page, store, "draft-task")
    draft = "unsent instruction must survive reads"
    page.get_by_label("发送下一条指令").fill(draft)
    page.get_by_role("button", name="刷新任务现场", exact=True).click()
    expect(page.get_by_label("发送下一条指令")).to_have_value(draft)
    page.get_by_role("tab", name="轮次记录", exact=True).click()
    page.get_by_role("tab", name="对话", exact=True).click()
    expect(page.get_by_label("发送下一条指令")).to_have_value(draft)
    page.get_by_role("button", name="工作台", exact=True).click()
    page.get_by_role("button", name="Agent 任务", exact=True).click()
    expect(page.get_by_label("发送下一条指令")).to_have_value(draft)
    assert runtimes[0].prompts == []
    page.reload()
    expect(page).to_have_url(re.compile(r"#tasks/" + re.escape(session) + r"$"))
    expect(page.get_by_label("发送下一条指令")).to_be_enabled()
    expect(page.get_by_label("发送下一条指令")).to_have_value("")
    assert runtimes[0].prompts == []  # In-memory drafts are not sent or persisted by reloading.


def test_back_forward_selection_and_memory_drafts_never_cross_sessions(task_page):
    page, _, store, runtimes = task_page
    first = create_task(page, store, "first-draft-task")
    page.get_by_label("发送下一条指令").fill("first private draft")
    second = create_task(page, store, "second-draft-task")
    page.get_by_label("发送下一条指令").fill("second private draft")
    page.go_back()
    expect(page).to_have_url(re.compile(r"#tasks/" + re.escape(first) + r"$"))
    expect(page.get_by_label("发送下一条指令")).to_have_value("first private draft")
    page.go_forward()
    expect(page).to_have_url(re.compile(r"#tasks/" + re.escape(second) + r"$"))
    expect(page.get_by_label("发送下一条指令")).to_have_value("second private draft")
    assert all(runtime.prompts == [] for runtime in runtimes)
    page.get_by_role("button", name="退出本地 abr 会话").click()
    expect(page.get_by_label("任务对话", exact=True)).to_have_count(0)
    assert "private draft" not in page.locator("body").inner_text()


def test_many_events_stream_without_manual_paging_or_duplicate_completed_text(task_page):
    page, _, store, runtimes = task_page
    session = create_task(page, store, "streaming-task")
    turn = send_prompt(page, store, runtimes, session, "produce a multi-page reply")
    runtime = runtimes[0]
    parts = [f"part-{index:03d} " for index in range(65)]
    for part in parts:
        runtime.emit("message.delta", {"text": part})
    text = "".join(parts) + "界" * 6000 + "final marker"
    complete_turn(runtime, text)
    until(lambda: store.turn("team", turn)["state"] == "completed")
    expect(conversation(page)).to_contain_text("final marker")
    rendered = conversation(page).inner_text()
    assert rendered.count("part-000") == 1
    assert rendered.count("part-064") == 1
    assert rendered.count("final marker") == 1
    assert rendered.count("界") == 6000
    page.get_by_role("tab", name="执行事件", exact=True).click()
    expect(page.get_by_label("执行事件窗口", exact=True)).to_contain_text("turn.completed")


@pytest.mark.parametrize("bad_page", ["reused_identity", "non_progress_cursor"])
def test_invalid_event_continuation_clears_reply_stops_reads_and_keeps_receipt_without_replay(task_page, bad_page):
    """Corrupt one read response after actual Hub delivery; never mutate the Hub event ledger."""
    page, context, store, runtimes = task_page
    prompt, reply = "one real instruction before a corrupt read", "private reply before corrupt continuation"
    session = create_task(page, store, "invalid-event-page")
    turn = send_prompt(page, store, runtimes, session, prompt)
    complete_turn(runtimes[0], reply)
    until(lambda: store.turn("team", turn)["state"] == "completed")
    expect(conversation(page)).to_contain_text(reply)
    known = next(row for row in store.events("team", session, limit=100, turn_id=turn)
                 if row["kind"] == "message.completed")
    reads, writes = [], []

    def corrupt(route):
        after = int(parse_qs(urlsplit(route.request.url).query).get("after", ["0"])[0])
        if after == 0:
            route.continue_()
            return
        reads.append(after)
        row = {**known, "cursor": after + (bad_page == "reused_identity"), "kind": "message.delta",
               "event_id": known["event_id"] if bad_page == "reused_identity" else f"invalid-cursor-{after}",
               "payload": {"text": "corrupt continuation must never be displayed"}}
        route.fulfill(status=200, content_type="application/json",
                      body=json.dumps({"data": [row], "next_cursor": row["cursor"]}))

    pattern = "**/web/api/sessions/" + session + "/events?*"
    context.route(pattern, corrupt)
    page.on("request", lambda request: writes.append(request.url) if request.method == "POST" else None)
    try:
        page.get_by_role("button", name="刷新任务现场", exact=True).click()
        expect(page.get_by_role("alert")).to_contain_text("格式、目标绑定或大小校验")
        expect(page.get_by_text("更新已暂停", exact=True)).to_be_visible()
        expect(conversation(page)).to_have_count(0)
        assert reply not in page.locator("body").inner_text()
        assert "corrupt continuation must never be displayed" not in page.locator("body").inner_text()
        receipt = page.get_by_role("status", name="最近一次请求回执", exact=True)
        expect(receipt).to_be_visible()
        expect(receipt).to_contain_text("此回执保留响应当时的结果")
        observed = len(reads)
        assert observed == 1
        page.wait_for_timeout(2200)
        assert len(reads) == observed and writes == [] and runtimes[0].prompts == [prompt]
    finally:
        context.unroute(pattern, corrupt)


def test_lost_write_response_reconciles_same_key_without_duplicate_execution(task_page):
    page, context, store, runtimes = task_page
    session = create_task(page, store, "unknown-submit")
    sent = []

    def drop_first_response(route):
        sent.append((route.request.post_data, route.request.headers.get("idempotency-key")))
        if len(sent) == 1:
            response = route.fetch()
            assert response.status == 202
            route.abort("failed")
        else:
            route.continue_()

    pattern = "**/web/api/sessions/" + session + "/turns"
    context.route(pattern, drop_first_response)
    send_prompt(page, store, runtimes, session, "execute this instruction exactly once")
    expect(page.get_by_role("alert").filter(has_text="提交结果未知")).to_be_visible()
    expect(page.get_by_role("button", name="发送指令", exact=True)).to_be_disabled()
    page.get_by_role("button", name="用原目标、原内容和原 key 核对重试", exact=True).click()
    expect(page.get_by_role("alert")).to_have_count(0)
    assert len(sent) == 2 and sent[0] == sent[1]
    assert runtimes[0].prompts == ["execute this instruction exactly once"]
    complete_turn(runtimes[0], "once-only fixture result")
    expect(conversation(page)).to_contain_text("once-only fixture result")
    context.unroute(pattern, drop_first_response)


def test_invalid_new_task_does_not_inherit_previous_receipt(task_page):
    page, _, store, _ = task_page
    create_task(page, store, "valid-first-task")
    page.get_by_role("button", name="新建任务", exact=True).click()
    page.get_by_label("目标实例 / 固定项目").select_option("alpha")
    page.get_by_label("任务名称", exact=True).fill("字" * 100)
    page.get_by_role("button", name="创建任务", exact=True).click()
    expect(page.get_by_role("alert")).to_contain_text("校验")
    expect(page.get_by_label("任务名称", exact=True)).to_have_value("字" * 100)
    assert len(store.session_operations("team")["data"]) == 1
    assert len(store.sessions("team", "alpha")) == 1


def test_read_permission_loss_clears_reply_draft_and_late_polling(task_page):
    page, context, store, runtimes = task_page
    session = create_task(page, store, "revoked-access")
    turn = send_prompt(page, store, runtimes, session, "read this authorized reply")
    complete_turn(runtimes[0], "sensitive fixture answer")
    until(lambda: store.turn("team", turn)["state"] == "completed")
    expect(conversation(page)).to_contain_text("sensitive fixture answer")
    page.get_by_label("发送下一条指令").fill("sensitive unsent draft")
    pattern = "**/web/api/**"
    context.route(pattern, lambda route: route.fulfill(status=403, content_type="application/json", body='{"error":{"code":"forbidden"}}'))
    page.get_by_role("button", name="刷新任务现场", exact=True).click()
    expect(page.get_by_role("alert")).to_contain_text("权限")
    assert "sensitive fixture answer" not in page.locator("body").inner_text()
    assert page.get_by_label("发送下一条指令").count() == 0
    context.unroute(pattern)
    page.get_by_role("button", name="刷新任务现场", exact=True).click()
    page.get_by_role("button", name="revoked-access", exact=True).click()
    expect(page.get_by_label("发送下一条指令")).to_have_value("")


def test_bfcache_restoration_reauthorizes_and_never_restores_unsent_content(task_page):
    page, _, store, runtimes = task_page
    create_task(page, store, "bfcache-task")
    page.get_by_label("发送下一条指令").fill("discard on pagehide")
    page.evaluate("window.dispatchEvent(new PageTransitionEvent('pagehide'))")
    expect(page.get_by_label("Agent 任务列表", exact=True)).not_to_contain_text("bfcache-task")
    page.evaluate("window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted: true}))")
    expect(page.get_by_label("Agent 任务列表", exact=True)).to_contain_text("bfcache-task")
    expect(page.get_by_label("发送下一条指令")).to_have_value("")
    assert runtimes[0].prompts == []


def test_invalid_task_link_clears_selected_content_without_unhandled_error(task_page):
    page, _, store, runtimes = task_page
    create_task(page, store, "valid-before-bad-link")
    page.evaluate("location.hash = 'tasks/%2E%2E%2Fbad'")
    expect(page.get_by_role("alert")).to_contain_text("任务链接无效")
    expect(page.get_by_label("发送下一条指令")).to_have_count(0)
    assert runtimes[0].prompts == []


def test_cancelled_leave_keeps_account_controls_and_unsent_draft(task_page):
    page, _, store, runtimes = task_page
    create_task(page, store, "cancelled-navigation")
    page.get_by_label("发送下一条指令").fill("keep this unsent draft")
    page.remove_listener("dialog", page._abr_dialog_handler)
    page.on("dialog", lambda dialog: dialog.dismiss())
    page.get_by_role("button", name="退出本地 abr 会话").click()
    expect(page.get_by_role("button", name="退出本地 abr 会话")).to_be_enabled()
    page.get_by_role("button", name="刷新任务现场", exact=True).click()
    expect(page.get_by_label("发送下一条指令")).to_have_value("keep this unsent draft")
    assert runtimes[0].prompts == []


def open_dispatch_control(page):
    with page.expect_response(lambda response: dispatch_response(response, "all")):
        page.get_by_role("button", name="指令追踪", exact=True).click()
    return page.get_by_role("region", name="指令追踪", exact=True)


def prepare_dispatch_cancel(page, panel, session, turn):
    dispatch_row(panel, turn).get_by_role("button", name="准备取消", exact=True).click()
    form = page.get_by_role("region", name="确认取消轮次", exact=True)
    for binding in (session, turn, "alpha"):
        expect(form).to_contain_text(binding)
    confirm = form.get_by_role("checkbox", name="确认取消此轮次", exact=True)
    submit = form.get_by_role("button", name="请求取消此轮次", exact=True)
    expect(confirm).not_to_be_checked()
    expect(submit).to_be_disabled()
    return form, confirm, submit


def cancel_response(response, turn):
    return response.request.method == "POST" and urlsplit(response.url).path == f"/web/api/turns/{turn}/cancel"


def open_dispatch_turn_with_draft(page, panel, session, turn, draft):
    dispatch_row(panel, turn).get_by_role("button", name="查看轮次", exact=True).click()
    expect(page).to_have_url(re.compile(rf"#tasks/{re.escape(session)}/turns/{re.escape(turn)}$"))
    expect(page.get_by_label("发送下一条指令")).to_have_value(draft)


@pytest.mark.parametrize("task_page", [(1440, 1000), (390, 844)], indirect=True)
def test_dispatch_cancel_keeps_other_running_turn_and_both_existing_drafts(task_page):
    page, _, store, runtimes = task_page
    session = create_task(page, store, "specific-dispatch-cancel-target")
    selected = send_prompt(page, store, runtimes, session, "run the exact cancel target")
    composer = page.get_by_label("发送下一条指令")
    original = "Unsent draft for the cancellation target"
    composer.fill(original)
    other_name, other_draft = "independent-running-task", "Unsent draft for the independent session"
    other = create_task(page, store, other_name)
    running = send_prompt(page, store, runtimes, other, "continue this other turn")
    composer.fill(other_draft)
    until(lambda: all(store.turn("team", turn)["state"] == "running" for turn in (selected, running)))

    writes = browser_posts(page)
    panel = open_dispatch_control(page)
    form, _, submit = prepare_dispatch_cancel(page, panel, session, selected)
    submit.evaluate("button => button.click()")
    form.get_by_role("button", name="返回指令列表", exact=True).click()
    expect(form).to_have_count(0)
    assert writes == []
    _, confirm, submit = prepare_dispatch_cancel(page, panel, session, selected)
    confirm.check()
    assert writes == []
    with page.expect_response(lambda response: cancel_response(response, selected)) as cancelled:
        submit.click()
    receipt = cancelled.value
    assert receipt.status == 202
    assert receipt.request.post_data_json == {}
    assert receipt.request.headers.get("idempotency-key") and receipt.request.headers.get("x-abr-context")
    result = receipt.json()["data"]
    assert (result["session_id"], result["turn_id"], result["state"]) == (session, selected, "cancel_requested")
    until(lambda: store.turn("team", selected)["state"] == "interrupted")
    assert store.turn("team", running)["state"] == "running"
    expect(dispatch_row(panel, selected)).to_contain_text("中断")
    expect(dispatch_row(panel, running)).to_contain_text(re.compile("执行中|运行中"))
    with page.expect_response(lambda response: dispatch_response(response, "active")):
        panel.get_by_role("combobox", name="指令状态", exact=True).select_option("active")
    expect(dispatch_row(panel, running)).to_be_visible()
    expect(dispatch_row(panel, selected)).to_have_count(0)
    receipt_panel = page.get_by_role("status", name="最近一次请求回执", exact=True)
    receipt_panel.get_by_role("button", name="查看请求轮次", exact=True).click()
    expect(page).to_have_url(re.compile(rf"#tasks/{re.escape(session)}/turns/{re.escape(selected)}$"))
    expect(composer).to_have_value(original)
    page.get_by_role("button", name=other_name, exact=True).click()
    expect(page).to_have_url(re.compile(rf"#tasks/{re.escape(other)}$"))
    expect(composer).to_have_value(other_draft)
    assert writes == [receipt.url] and [len(runtime.prompts) for runtime in runtimes] == [1, 1]
    complete_turn(runtimes[1], "Finish the independently running test turn")
    until(lambda: store.turn("team", running)["state"] == "completed")


def test_dispatch_cancel_conflict_after_natural_completion_never_retargets_successor(task_page):
    page, _, store, runtimes = task_page
    session = create_task(page, store, "dispatch-cancel-then-natural-completion")
    selected = send_prompt(page, store, runtimes, session, "let the original turn finish naturally")
    draft = "Original draft remains after the cancel conflict"
    page.get_by_label("发送下一条指令").fill(draft)
    writes = browser_posts(page)
    panel = open_dispatch_control(page)
    form, confirm, submit = prepare_dispatch_cancel(page, panel, session, selected)
    successors, conflicts = [], []

    def complete_before_cancel(route):
        complete_turn(runtimes[0], "Original turn finished naturally before cancellation")
        until(lambda: store.turn("team", selected)["state"] == "completed")
        successors.append(external_start(task_page, session, "start a later independent turn"))
        reply = route.fetch(max_redirects=0)
        conflicts.append((reply.status, reply.json()["error"]["code"]))
        route.fulfill(response=reply)

    page.route(f"**/web/api/turns/{selected}/cancel", complete_before_cancel, times=1)
    confirm.check()
    assert writes == []
    with page.expect_response(lambda response: cancel_response(response, selected)) as cancelled:
        submit.click()
    response = cancelled.value
    assert response.status == 409 and conflicts == [(409, "turn_terminal")]
    expect(panel).to_be_visible()
    expect(form).to_have_count(0)
    panel.get_by_role("button", name="刷新指令记录", exact=True).click()
    expect(dispatch_row(panel, selected)).to_contain_text("完成")
    assert len(successors) == 1
    successor = successors[0]
    expect(dispatch_row(panel, successor)).to_contain_text(re.compile("执行中|运行中"))
    assert store.turn("team", successor)["state"] == "running"
    open_dispatch_turn_with_draft(page, panel, session, selected, draft)
    expect(conversation(page)).to_contain_text("Original turn finished naturally before cancellation")
    assert writes == [response.url] and len(runtimes[0].prompts) == 2
    complete_turn(runtimes[0], "Finish the uncancelled successor fixture")
    until(lambda: store.turn("team", successor)["state"] == "completed")


def lose_dispatch_cancel_response(page, turn):
    accepted = []

    def drop_response(route):
        response = route.fetch(max_redirects=0)
        accepted.append((route.request, response.status, response.json()["data"]))
        route.abort("failed")

    page.route(f"**/web/api/turns/{turn}/cancel", drop_response, times=1)
    return accepted


def check_original_dispatch_state(page, unknown, turn, expected_state):
    path, records = f"/web/api/turns/{turn}", []

    def capture(route):
        response = route.fetch(max_redirects=0)
        records.append((response.status, response.json()["data"]))
        route.fulfill(response=response)

    page.route("**" + path, capture, times=1)
    with page.expect_response(lambda response: urlsplit(response.url).path == path, timeout=5000):
        unknown.get_by_role("button", name="核对原轮次状态", exact=True).click(timeout=2500)
    [(status, record)] = records
    assert status == 200 and record["turn_id"] == turn and record["state"] == expected_state


def resolve_lost_dispatch_cancel(task_page, monkeypatch):
    page, _, store, runtimes = task_page
    session = create_task(page, store, "dispatch-cancel-recovery-with-old-draft")
    turn = send_prompt(page, store, runtimes, session, "run until the interruption is confirmed")
    draft = "Unsent next step retained until recovery"
    page.get_by_label("发送下一条指令").fill(draft)
    runtime = runtimes[0]
    interrupts = []
    monkeypatch.setattr(runtime, "interrupt_turn", interrupts.append)
    writes = browser_posts(page)
    panel = open_dispatch_control(page)
    state = panel.get_by_label("指令状态", exact=True)
    with page.expect_response(lambda response: dispatch_response(response, "active")):
        state.select_option("active")
    _, confirm, submit = prepare_dispatch_cancel(page, panel, session, turn)
    accepted = lose_dispatch_cancel_response(page, turn)
    confirm.check()
    submit.click()

    unknown = page.get_by_role("alert").filter(has_text="提交结果未知")
    expect(unknown).to_be_visible()
    until(lambda: bool(interrupts))
    assert interrupts[0].turn_id == runtime.handle.turn_id
    assert len(accepted) == 1
    request, status, result = accepted[0]
    assert status == 202 and request.post_data_json == {}
    assert (result["session_id"], result["turn_id"], result["state"]) == (session, turn, "cancel_requested")
    key = request.headers["idempotency-key"]
    unknown.get_by_text("请求核对信息", exact=True).click()
    expect(unknown.get_by_text(key, exact=True)).to_be_visible()
    check_original_dispatch_state(page, unknown, turn, "cancel_requested")
    expect(unknown).to_contain_text("已请求取消")
    expect(unknown).to_contain_text("新的写操作已暂停")
    expect(unknown.get_by_text(key, exact=True)).to_be_visible()
    assert writes == [request.url]

    runtime.emit("turn.interrupted")
    until(lambda: store.turn("team", turn)["state"] == "interrupted")
    expect(dispatch_row(panel, turn)).to_have_count(0)
    expect(state).to_have_value("active")
    check_original_dispatch_state(page, unknown, turn, "interrupted")
    assert writes == [request.url]
    assert all(interrupt.turn_id == runtime.handle.turn_id for interrupt in interrupts)
    return session, turn, draft, request.url, writes


@pytest.mark.parametrize("task_page", [(1440, 1000), (390, 844)], indirect=True)
def test_dispatch_cancel_unknown_response_uses_terminal_read_without_reposting(task_page, monkeypatch):
    page, _, store, runtimes = task_page
    session, turn, draft, cancel_url, writes = resolve_lost_dispatch_cancel(task_page, monkeypatch)
    recovered = page.get_by_role("status", name="原轮次状态核对", exact=True)
    expect(recovered).to_contain_text("已恢复任务操作")
    expect(recovered).to_contain_text("中断")
    expect(page.get_by_role("status", name="最近一次请求回执", exact=True)).to_have_count(0)
    expect(page.get_by_role("alert").filter(has_text="提交结果未知")).to_have_count(0)
    recovered.get_by_role("button", name="查看原轮次", exact=True).click()
    expect(page).to_have_url(re.compile(rf"#tasks/{re.escape(session)}/turns/{re.escape(turn)}$"))
    expect(page.get_by_label("发送下一条指令")).to_have_value(draft)
    assert writes == [cancel_url] and len(runtimes[0].prompts) == 1

    following = send_prompt(page, store, runtimes, session, draft)
    assert following != turn and runtimes[0].prompts[-1] == draft
    assert len(writes) == 2 and urlsplit(writes[-1]).path == f"/web/api/sessions/{session}/turns"
    complete_turn(runtimes[0], "Explicit next step after cancellation recovery")
    expect(conversation(page)).to_contain_text("Explicit next step after cancellation recovery")
