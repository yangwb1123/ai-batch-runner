"""Real Chrome through the local Web command; synthetic existing tasks, no provider."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

import pytest
from playwright.sync_api import expect, sync_playwright

from pbatch import config, task_sources

TOKEN = "synthetic-existing-task-browser-token"
TITLE = "已有任务 <script>window.untrustedTask = true</script>"
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def existing_web(tmp_path, monkeypatch):
    home = tmp_path / "runtime"
    monkeypatch.setenv("PBATCH_RUNTIME_HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    workspace = tmp_path / "existing-project"
    workspace.mkdir()
    for index in range(task_sources.MAX_SOURCES):
        directory = home / "projects" / f"test-window-{index:03}"
        directory.mkdir(parents=True)
        task_sources.register_source(task_sources.source(directory.name, str(directory)))
    catalog = task_sources.catalog_path().read_bytes()
    data = config.data_dir(str(workspace))
    ledger = data / "agents" / "ledger.jsonl"
    ledger.parent.mkdir(parents=True)
    ledger.write_text(json.dumps({"run_id": "existing-web-run", "task_id": "existing-task",
        "stage": "implement", "attempt": 1, "phase": "execution", "status": "succeeded",
        "ts": "2026-11-13T00:00:00Z", "elapsed_ms": 10000,
        "task_brief": TITLE, "agent": "codex", "model": "synthetic-model"}) + "\n")
    assert all(row["data_dir"] != str(data) for row in task_sources.discover_sources()[0])
    token = tmp_path / "access-token"
    token.write_text(TOKEN)
    token.chmod(0o600)
    environment = dict(os.environ, PYTHONPATH=str(ROOT))
    environment.pop("PBATCH_OPS_TOKEN", None)
    environment.pop("PBATCH_OPS_TOKEN_FILE", None)
    command = [sys.executable, "-u", str(ROOT / "pi-batch.py"), "web", "--port", "0",
               "--token-file", str(token)]
    with (tmp_path / "server.log").open("w+") as output:
        process = subprocess.Popen(command, cwd=workspace, env=environment,
                                   stdout=output, stderr=subprocess.STDOUT)
        try:
            base = _server_url(process, output)
            yield base, data
            output.seek(0)
            assert TOKEN not in output.read()
            assert task_sources.catalog_path().read_bytes() == catalog
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


def _server_url(process, output):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        output.seek(0)
        text = output.read()
        match = re.search(r"http://127\.0\.0\.1:([1-9][0-9]*)/", text)
        if match:
            return match[0]
        assert process.poll() is None, text
        time.sleep(0.05)
    pytest.fail("local Web command did not publish its bound URL within 15 seconds")


@pytest.mark.parametrize("width,height", [(1440, 1000), (390, 844)])
def test_web_command_shows_existing_project_even_when_default_sources_are_full(existing_web, width, height):
    base, data = existing_web
    executable = shutil.which("google-chrome") or shutil.which("chromium")
    assert executable, "install Chrome/Chromium for this explicit browser check"
    with sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=executable, headless=True)
        context = browser.new_context(viewport={"width": width, "height": height})
        try:
            _verify_existing_task_page(context, base, data, width)
        finally:
            context.close()
            browser.close()


def _verify_existing_task_page(context, base, data, width):
    page = context.new_page()
    page.goto(base, wait_until="domcontentloaded")
    assert context.request.get(base + "api/tasks").status == 401
    page.locator("#token-input").fill(TOKEN)
    page.locator("#token-form").evaluate("form => form.requestSubmit()")
    expect(page.locator("#tasks tr")).to_have_count(1)
    response = context.request.get(base + "api/tasks", headers={"Authorization": "Bearer " + TOKEN})
    view = response.json()
    assert len(view["sources"]) <= task_sources.MAX_SOURCES
    current = next(row for row in view["sources"] if row["data_dir"] == str(data))
    task = view["tasks"][0]
    assert task["title"] == TITLE and task["source_id"] == current["source_id"]
    assert view["diagnostics"], "the bounded discovery window must disclose omitted sources"
    button = page.locator("#mobile-tasks") if width < 600 else page.locator("#tasks")
    button.get_by_role("button", name="详情", exact=width >= 600).click()
    summary = page.get_by_role("region", name="任务详情摘要")
    expect(summary).to_be_visible()
    expect(summary).to_contain_text(TITLE)
    expect(summary).to_contain_text("succeeded")
    expect(summary).to_contain_text("existing-web-run")
    assert summary.evaluate("element => document.activeElement === element")
    box = summary.bounding_box()
    assert box and 0 <= box["y"] < page.viewport_size["height"]
    assert page.evaluate("window.untrustedTask") is None
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert TOKEN not in page.url
    assert page.evaluate("localStorage.length === 0 && sessionStorage.length === 0")
    assert context.request.post(base + "api/sessions", headers={"Authorization": "Bearer " + TOKEN},
                                data="{}").status == 403
    page.locator("#source").select_option(current["source_id"])
    expect(page.locator("#tasks tr")).to_have_count(1)
    other = next(row for row in view["sources"] if row["source_id"] != current["source_id"])
    page.locator("#source").select_option(other["source_id"])
    expect(page.locator("#tasks tr")).to_have_count(0)
    expect(summary).to_be_hidden()
    page.locator("#source").select_option(current["source_id"])
    expect(page.locator("#tasks tr")).to_have_count(1)
    button.get_by_role("button", name="详情", exact=width >= 600).click()
    evidence = os.environ.get("PBATCH_BROWSER_EVIDENCE_DIR")
    if evidence:
        target = Path(evidence)
        target.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(target / f"local-existing-tasks-{width}.png"), full_page=True)
