"""Bounded retries for public discovery GETs; normal TLS and proxy rules apply."""
from __future__ import annotations

import time

import requests


def get(url, *, http_get=None, attempts=2, **kwargs):
    """Retry a transient read once, without affecting model requests or global DNS."""
    transport = http_get or requests.get
    kwargs.setdefault("timeout", (5, 15))
    for attempt in range(attempts):
        try:
            response = transport(url, **kwargs)
        except (requests.exceptions.SSLError, requests.exceptions.ProxyError):
            raise
        except (requests.ConnectionError, requests.Timeout):
            if attempt + 1 == attempts:
                raise
        else:
            if getattr(response, "status_code", 200) not in (502, 503, 504) or attempt + 1 == attempts:
                return response
            response.close()
        time.sleep(0.5)


def error_message(error) -> str:
    """Keep transport internals and credential-bearing proxy URLs out of the UI."""
    text = str(error)
    lower = text.lower()
    if any(word in lower for word in ("nameresolutionerror", "getaddrinfo", "failed to resolve",
                                       "name or service not known", "nodename nor servname")):
        return "Cannot resolve the server address (DNS). Check your network or VPN, then retry."
    if "proxy" in lower:
        return "Cannot connect through the configured proxy. Check its settings, then retry."
    if "ssl" in lower or "certificate" in lower:
        return "Cannot verify the server certificate. Check your clock and network certificate settings."
    if "timeout" in lower or "timed out" in lower:
        return "The server did not respond in time. Please retry."
    if isinstance(error, requests.ConnectionError) or any(word in lower for word in (
            "connectionpool", "connection refused", "connection reset", "network is unreachable")):
        return "Cannot connect to the server. Check your internet connection, then retry."
    if "rate-limit" in lower or "rate limit" in lower:
        return text[:300]
    if isinstance(error, requests.HTTPError) or "client error" in lower or "server error" in lower:
        response = getattr(error, "response", None)
        status = getattr(response, "status_code", None)
        if status in (403, 429) or "429" in lower:
            return "The source is limiting requests. Wait a moment, then retry or choose another source."
        return "The source is temporarily unavailable. Retry or choose another source."
    return "Could not load this source. Please retry or choose another source."
