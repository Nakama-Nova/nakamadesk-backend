"""Tests for app.core.ratelimit thread safety and bounded key eviction."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.core import ratelimit


def _request(ip: str = "10.0.0.1") -> Request:
    return Request({"type": "http", "headers": [], "client": (ip, 5000)})


@pytest.fixture(autouse=True)
def clear_limiter():
    ratelimit.reset()
    yield
    ratelimit.reset()


def test_concurrent_calls_respect_limit_without_race():
    dep = ratelimit.public_rate_limit("concurrent", per_minute=15)
    req = _request("203.0.113.10")

    def hit(_: int) -> int:
        try:
            dep(req)
            return 200
        except HTTPException as exc:
            return exc.status_code

    with ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(hit, range(60)))

    assert results.count(200) == 15
    assert results.count(429) == 45


def test_expired_keys_are_pruned_after_window(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(ratelimit.time, "monotonic", lambda: clock[0])

    dep = ratelimit.public_rate_limit("prune", per_minute=5)
    dep(_request("192.0.2.1"))
    dep(_request("192.0.2.2"))
    assert len(ratelimit._hits) == 2

    clock[0] += ratelimit._WINDOW_SECONDS + 1
    dep(_request("192.0.2.3"))

    assert ("prune", "192.0.2.1") not in ratelimit._hits
    assert ("prune", "192.0.2.2") not in ratelimit._hits
    assert list(ratelimit._hits.keys()) == [("prune", "192.0.2.3")]


def test_hits_dictionary_is_bounded_by_max_keys(monkeypatch):
    monkeypatch.setattr(ratelimit, "_MAX_KEYS", 5)
    dep = ratelimit.public_rate_limit("cap", per_minute=5)

    for i in range(12):
        dep(_request(f"198.51.100.{i}"))

    assert len(ratelimit._hits) <= 5
    assert ("cap", "198.51.100.11") in ratelimit._hits


def test_429_includes_retry_after_header_reflecting_remaining_window(monkeypatch):
    clock = [200.0]
    monkeypatch.setattr(ratelimit.time, "monotonic", lambda: clock[0])

    dep = ratelimit.public_rate_limit("retry", per_minute=1)
    dep(_request("203.0.113.50"))

    clock[0] += 15.2
    with pytest.raises(HTTPException) as exc_info:
        dep(_request("203.0.113.50"))

    assert exc_info.value.status_code == 429
    assert exc_info.value.headers == {"Retry-After": "45"}


def test_per_minute_zero_blocks_instead_of_falling_back_to_default():
    dep = ratelimit.public_rate_limit("zero", per_minute=0)
    with pytest.raises(HTTPException) as exc_info:
        dep(_request("203.0.113.51"))

    assert exc_info.value.status_code == 429
    assert exc_info.value.headers == {"Retry-After": str(ratelimit._WINDOW_SECONDS)}
