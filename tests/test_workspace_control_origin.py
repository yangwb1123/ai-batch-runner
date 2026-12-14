"""Origin grammar policy; IPv6 parser checks do not claim an IPv6 listener is available."""
import pytest

from pbatch.workspace_control_origin import checked_origin


@pytest.mark.parametrize("value,expected", [
    ("http://localhost:80/", "http://localhost"),
    ("http://LOCALHOST:8731", "http://localhost:8731"),
    ("http://127.0.0.1:8731/", "http://127.0.0.1:8731"),
    ("http://[0:0:0:0:0:0:0:1]:80/", "http://[::1]"),
    ("https://[2001:db8::1]:443", "https://[2001:db8::1]"),
    ("https://CONTROL.example.test:444/", "https://control.example.test:444"),
])
def test_exact_permitted_origins_are_canonicalized(value, expected):
    assert checked_origin(value) == expected


@pytest.mark.parametrize("value", ["http://localhost.", "http://127.1", "http://2130706433",
    "http://control.example.test", "http://192.168.0.1", "https://user:password@example.test",
    "https://example.test/path", "https://example.test?", "https://example.test#", "https://example.test:",
    "https://example.test:0", "https://example.test:65536", "https://例子.test", "https://example.test/ ",
    "https://example.test\n", "https://[::1%lo]", "file:///tmp/web", "https://a..test", "https://-bad.test",
    "https://" + "a" * 2049])
def test_invalid_or_remote_plaintext_origins_are_rejected(value):
    with pytest.raises(ValueError):
        checked_origin(value)
