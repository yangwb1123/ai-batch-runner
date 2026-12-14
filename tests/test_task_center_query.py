"""Search/page only admitted candidates, preserving evidence coverage and read budgets."""
import json
from pathlib import Path

import pytest

from pbatch import task_center
from pbatch.task_center_adapters import identity
from test_task_center import agent_row, ledger, source, write_rows


def populate(source, count=240):
    rows = [agent_row(run_id=f"run-{index}", task_id=f"task-{index}", ts=1000 + index,
                      task_brief="Straße [needle]" if index == 0 else f"work {index}",
                      status="failed" if index % 3 == 0 else "running",
                      outputs=[f"output-{index}.txt"], usage={"totalTokens": index})
            for index in range(count)]
    ledger(source, rows)
    return rows


def query(**values):
    from pbatch.task_center_query import TaskQuery
    return TaskQuery(**values)


def test_exact_detail_finds_candidate_beyond_first_200_without_projecting_all(source, monkeypatch):
    populate(source)
    task_id = "tc-" + identity([source["source_id"], "agent", "run-0", "task-0"])
    calls = []
    original = task_center._task
    def project(*args):
        calls.append(args[1][-1]["local_task_id"])
        return original(*args)
    monkeypatch.setattr(task_center, "_task", project)
    result = task_center.detail(task_id, source["source_id"])
    assert result is not None and result["local_task_id"] == "task-0"
    assert calls == ["task-0"]
    assert task_center.detail("tc-" + "0" * 32, source["source_id"]) is None


def test_search_casefold_literal_and_status_before_slice_and_projection(source, monkeypatch):
    populate(source)
    calls = []
    original = task_center._artifact
    def artifact(*args):
        calls.append(args[0])
        return original(*args)
    monkeypatch.setattr(task_center, "_artifact", artifact)
    view = task_center.browse(query(search="STRASSE [NEEDLE]", status="FAILED", limit=1))
    assert [task["local_task_id"] for task in view["tasks"]] == ["task-0"]
    assert calls == ["output-0.txt"]
    assert view["observed_task_count"] == 240 and view["omitted_tasks"] == 239
    assert view["browse"]["matched_count"] == view["browse"]["returned_count"] == 1
    assert view["browse"]["search"] == "strasse [needle]"
    assert view["browse"]["status"] == "failed"
    assert view["browse"]["request_search"] == "STRASSE [NEEDLE]"
    assert view["browse"]["request_status"] == "FAILED"
    assert task_center.browse(query(search=".*"))["tasks"] == []


def test_pages_are_disjoint_and_revision_does_not_include_clock_or_page_size(source):
    populate(source, 130)
    first = task_center.browse(query(limit=50), now=2000)
    revision = first["browse"]["window_revision"]
    second = task_center.browse(query(limit=50, offset=50, revision=revision), now=3000)
    third = task_center.browse(query(limit=50, offset=100, revision=revision), now=4000)
    ids = [row["task_id"] for view in (first, second, third) for row in view["tasks"]]
    assert len(ids) == len(set(ids)) == 130
    assert second["browse"]["window_revision"] == third["browse"]["window_revision"] == revision
    assert second["browse"]["previous_offset"] == 0 and second["browse"]["next_offset"] == 100
    assert third["browse"]["has_next"] is False and third["browse"]["next_offset"] is None
    smaller = task_center.browse(query(limit=25))
    assert smaller["browse"]["window_revision"] == revision
    oldest = task_center.browse(query(order="oldest", limit=1))
    assert oldest["tasks"][0]["local_task_id"] == "task-0"


@pytest.mark.parametrize("change", ["append", "rewrite", "source", "coverage", "query", "order"])
def test_changed_observed_evidence_or_query_rejects_old_page_revision(source, change):
    from pbatch.task_center_query import TaskQueryError
    rows = populate(source, 80)
    first = task_center.browse(query(limit=20))
    values = {"offset": 20, "limit": 20, "revision": first["browse"]["window_revision"]}
    if change == "append":
        ledger(source, rows + [agent_row(run_id="new", task_id="new", ts=9999)])
    elif change == "rewrite":
        rows[0]["usage"] = {"totalTokens": 999}; ledger(source, rows)
    elif change == "source":
        from pbatch import task_sources
        updated = dict(source, name="renamed")
        task_sources.unregister_source(source["source_id"])
        task_sources.register_source(updated)
    elif change == "coverage":
        with (Path(source["data_dir"]) / "agents/ledger.jsonl").open("a") as handle:
            handle.write("not-json\n")
    elif change == "query":
        values["search"] = "work"
    else:
        values["order"] = "oldest"
    with pytest.raises(TaskQueryError) as error:
        task_center.browse(query(**values))
    assert error.value.status == 409 and error.value.code == "window_changed"


def test_filters_do_not_change_attention_or_window_status_counts(source):
    populate(source, 90)
    full = task_center.browse(query(limit=90), now=2000)
    filtered = task_center.browse(query(status="failed", limit=1), now=2000)
    assert filtered["attention"] == full["attention"]
    assert filtered["execution_mapping"] == full["execution_mapping"]
    assert filtered["browse"]["statuses"] == full["browse"]["statuses"] == [
        {"value": "failed", "count": 30}, {"value": "running", "count": 60}]
    assert filtered["status_counts"] == {"failed": 1}
    assert filtered["observed_task_count"] == 90 and filtered["browse"]["matched_count"] == 30


def test_source_filter_is_applied_before_reading_any_foreign_feed(source, tmp_path, monkeypatch):
    from pbatch import task_sources
    populate(source, 3)
    foreign = tmp_path / "foreign"; foreign.mkdir()
    task_sources.register_source(task_sources.source("foreign", str(foreign)))
    original = task_center.read_source
    reads = []
    def read(item):
        reads.append(item["source_id"])
        assert item["source_id"] == source["source_id"]
        return original(item)
    monkeypatch.setattr(task_center, "read_source", read)
    assert task_center.browse(query(source=source["source_id"]))["observed_task_count"] == 3
    assert reads == [source["source_id"]]


def test_status_facets_are_bounded_without_inventing_truncated_status_values(source):
    rows = [agent_row(run_id=f"r-{i}", task_id=f"t-{i}", status=f"state-{i:03}") for i in range(70)]
    rows.append(agent_row(run_id="unicode", task_id="unicode", status="界" * 40))
    ledger(source, rows)
    view = task_center.browse(query(limit=1))
    assert len(view["browse"]["statuses"]) == 64 and view["browse"]["statuses_truncated"] is True
    assert all(len(item["value"].encode()) <= 80 for item in view["browse"]["statuses"])
    assert view["observed_task_count"] == 71


def test_page_cannot_escape_existing_512_record_feed_window(source):
    populate(source, 600)
    first = task_center.browse(query(limit=200))
    assert first["observed_task_count"] == 512
    assert task_center.browse(query(search="strasse"))["tasks"] == []
    feed = next(row for row in first["sources"][0]["coverage"] if row["feed"] == "agents")
    assert feed["truncated"] is True and feed["records"] == 512


@pytest.mark.parametrize("values", [{"limit": 0}, {"limit": 201}, {"limit": True},
    {"offset": 1}, {"offset": -1}, {"offset": 163841}, {"order": ""}, {"order": "random"},
    {"search": "界" * 86}, {"search": "a\n"}, {"search": "\ud800"}, {"status": "x" * 81}])
def test_invalid_options_fail_before_source_reads(values, monkeypatch):
    from pbatch.task_center_query import TaskQueryError
    monkeypatch.setattr(task_center, "read_source", lambda *_: pytest.fail("unexpected feed read"))
    with pytest.raises(TaskQueryError):
        query(**values)


def test_unknown_source_and_out_of_range_page_are_explicit_errors(source):
    from pbatch.task_center_query import TaskQueryError
    populate(source, 3)
    with pytest.raises(TaskQueryError) as unknown:
        task_center.browse(query(source="unknown"))
    assert unknown.value.status == 404 and unknown.value.code == "source_not_found"
    first = task_center.browse(query())
    with pytest.raises(TaskQueryError):
        task_center.browse(query(offset=3, revision=first["browse"]["window_revision"]))


def test_source_removed_between_pages_rejects_old_revision_as_window_changed(source, monkeypatch):
    from pbatch.task_center_query import TaskQueryError
    populate(source, 3)
    first = task_center.browse(query(source=source["source_id"], limit=1))
    monkeypatch.setattr(task_center, "discover_sources", lambda **_kwargs: ([], []))
    with pytest.raises(TaskQueryError) as stale:
        task_center.browse(query(source=source["source_id"], offset=1, limit=1,
                                revision=first["browse"]["window_revision"]))
    assert stale.value.status == 409 and stale.value.code == "window_changed"


def test_catalog_error_between_pages_invalidates_revision_without_empty_success(source, monkeypatch):
    from pbatch.task_center_query import TaskQueryError
    populate(source, 3)
    first = task_center.browse(query(limit=1))
    def unavailable(**_kwargs):
        raise ValueError("catalog changed to invalid data")
    monkeypatch.setattr(task_center, "discover_sources", unavailable)
    with pytest.raises(TaskQueryError) as stale:
        task_center.browse(query(offset=1, limit=1, revision=first["browse"]["window_revision"]))
    assert stale.value.status == 409 and stale.value.code == "window_changed"
    with pytest.raises(TaskQueryError) as first_page:
        task_center.browse(query())
    assert first_page.value.status == 503 and first_page.value.code == "window_unavailable"


def test_exact_detail_preserves_legacy_lineage_context_without_projecting_other_tasks(source, monkeypatch):
    from pbatch import task_lifecycle
    from test_task_lifecycle import plan
    monkeypatch.setenv("PBATCH_DATA_DIR", source["data_dir"])
    facts, token = task_lifecycle.open_scope(plan(source), source["workspace"], False)
    try:
        ledger(source, [agent_row(parent_run_id=facts.state["run_id"],
                                 parent_source_id=source["source_id"])])
        listed = task_center.snapshot()["tasks"]
        parent = next(row for row in listed if row["kind"] == "pipeline")
        child = next(row for row in listed if row["kind"] == "agent")
        assert task_center.detail(parent["task_id"])["lineage"] == parent["lineage"]
        assert task_center.detail(child["task_id"])["lineage"] == child["lineage"]
        page = task_center.browse(query(search="fix recovery", limit=1))
        assert page["tasks"][0]["lineage"] == child["lineage"]
        from pbatch import task_sources
        data = Path(source["data_dir"]).parent / "child-source"; data.mkdir()
        child_source = task_sources.source("child-source", str(data), source["workspace"])
        task_sources.register_source(child_source)
        ledger(child_source, [agent_row(parent_run_id=facts.state["run_id"],
                                       parent_source_id=source["source_id"])])
        original = task_center.read_source
        def only_child(item):
            assert item["source_id"] == child_source["source_id"]
            return original(item)
        monkeypatch.setattr(task_center, "read_source", only_child)
        filtered = task_center.browse(query(source=child_source["source_id"]))
        assert filtered["tasks"][0]["lineage"]["resolution"] == "unavailable_in_window"
    finally:
        task_lifecycle.close_scope(facts, token, False, [], False)
