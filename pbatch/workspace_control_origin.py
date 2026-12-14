"""One origin policy for explicit local Web control startup and request binding."""
import ipaddress
import re
from urllib.parse import urlsplit


def _host(value, scheme):
    if not value or "%" in value:
        raise ValueError("invalid workspace control origin host")
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        address = None
    host = value.lower()
    if scheme == "http" and host != "localhost" and not (address and address.is_loopback):
        raise ValueError("plain HTTP workspace origin requires literal loopback or localhost")
    if address is not None:
        return "[" + address.compressed + "]" if address.version == 6 else str(address)
    labels = host.rstrip(".").split(".")
    if (len(host) > 253 or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part)
                              for part in labels)):
        raise ValueError("invalid workspace control origin host")
    return host


def checked_origin(value):
    """Canonicalize an exact HTTP loopback or explicit HTTPS origin; never accept URL credentials."""
    if (not isinstance(value, str) or not value or len(value) > 2048 or not value.isascii()
            or any(ord(char) < 33 or ord(char) > 126 for char in value)
            or any(char in value for char in ("?", "#", "\\"))):
        raise ValueError("workspace control origin must be bounded ASCII without whitespace or suffixes")
    try:
        parsed = urlsplit(value)
        port = parsed.port
        invalid = (parsed.scheme not in {"http", "https"} or parsed.path not in {"", "/"}
                   or parsed.username is not None or parsed.password is not None
                   or not parsed.netloc or parsed.netloc.endswith(":"))
        if invalid or port is not None and not 1 <= port <= 65535:
            raise ValueError("invalid workspace control origin")
        host = _host(parsed.hostname, parsed.scheme)
    except (ValueError, TypeError):
        raise ValueError("workspace control origin must be an exact permitted origin") from None
    suffix = "" if port is None or port == (80 if parsed.scheme == "http" else 443) else ":" + str(port)
    return parsed.scheme + "://" + host + suffix
