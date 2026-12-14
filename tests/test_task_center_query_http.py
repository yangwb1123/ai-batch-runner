"""Actual local HTTP query admission, bounded browsing and legacy compatibility."""
import json
import urllib.error
from urllib.parse import quote

import pytest

from test_task_center_http import request, server


def test_new_browser_endpoint_and_legacy_task_detail_share_identity(server):
    with request(server, "/api/task-browser?limit=1&q=ALERT") as response:
        view = json.loads(response.read())
        assert response.headers["Cache-Control"] == "no-store"
    assert view["browse"]["search"] == "alert" and view["browse"]["returned_count"] == 1
    with request(server, "/api/tasks/" + view["tasks"][0]["task_id"]) as response:
        assert json.loads(response.read())["task_id"] == view["tasks"][0]["task_id"]


@pytest.mark.parametrize("query", ["q=a&q=b", "q=&q=a", "limit=", "offset=", "order=", "revision=",
    "limit=0", "limit=201", "offset=-1", "offset=163841", "offset=1", "limit=nan", "limit=1.0",
    "offset=inf", "order=NEWEST", "status=" + "x" * 81, "q=%FF", "q=%C0%AF", "q=%ZZ",
    "q=%", "q=%00", "q=%0A", "q=%7F", "q=%C2%85", "file=/etc/passwd", "token=private-token",
    "q", "q=" + quote("界" * 86)])
def test_bad_query_is_rejected_without_legacy_coercion(server, query):
    with pytest.raises(urllib.error.HTTPError) as error:
        request(server, "/api/task-browser?" + query)
    assert error.value.code == 400
    value = json.loads(error.value.read())
    assert value["code"] == "invalid_query" and isinstance(value["error"], str)


def test_empty_text_filters_valid_but_unknown_source_is_not_empty_success(server):
    with request(server, "/api/task-browser?source=&q=&status=") as response:
        assert json.loads(response.read())["browse"]["returned_count"] == 1
    with pytest.raises(urllib.error.HTTPError) as error:
        request(server, "/api/task-browser?source=unknown")
    assert error.value.code == 404 and json.loads(error.value.read())["code"] == "source_not_found"
    with request(server, "/api/tasks?source=/etc&file=/etc/passwd") as response:
        assert json.loads(response.read())["tasks"] == []


@pytest.mark.parametrize("token", ["", "wrong"])
def test_new_browser_requires_current_bearer_authentication(server, token):
    with pytest.raises(urllib.error.HTTPError) as error:
        request(server, "/api/task-browser", token=token)
    assert error.value.code == 401


def test_new_browser_cannot_enable_global_scope(server):
    server[1].global_tasks = False
    with pytest.raises(urllib.error.HTTPError) as error:
        request(server, "/api/task-browser")
    assert error.value.code == 404


def test_http_response_budget_measures_actual_utf8_json_without_partial_success(server, monkeypatch):
    from pbatch import task_center_query_http
    monkeypatch.setattr(task_center_query_http, "browse", lambda *_args, **_kwargs: {"value": "界" * 1800000})
    with pytest.raises(urllib.error.HTTPError) as error:
        request(server, "/api/task-browser")
    result = json.loads(error.value.read())
    assert error.value.code == 413, result
    assert result["code"] == "response_budget" and "tasks" not in result


def test_duplicate_authorization_is_rejected_by_actual_http_header_parser(server):
    import http.client
    from urllib.parse import urlsplit
    parsed = urlsplit(server[0])
    connection = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=3)
    try:
        connection.putrequest("GET", "/api/task-browser")
        connection.putheader("Authorization", "Bearer private-token")
        connection.putheader("Authorization", "Bearer private-token")
        connection.endheaders()
        response = connection.getresponse()
        assert response.status == 401 and json.loads(response.read())["code"] == "authorization_required"
    finally:
        connection.close()
