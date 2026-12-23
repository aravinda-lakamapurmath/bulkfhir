import time

from bulkfhir.retry import Backoff, parse_retry_after


def test_parse_delta_seconds():
    assert parse_retry_after("120") == 120.0


def test_parse_http_date():
    now = time.time()
    later = time.strftime("%a, %d %b %Y %H:%M:%S GMT", time.gmtime(now + 60))
    value = parse_retry_after(later, now=now)
    assert value is not None and 55 <= value <= 61


def test_past_date_never_negative():
    now = time.time()
    earlier = time.strftime("%a, %d %b %Y %H:%M:%S GMT", time.gmtime(now - 600))
    assert parse_retry_after(earlier, now=now) == 0.0


def test_missing_and_junk():
    assert parse_retry_after(None) is None
    assert parse_retry_after("") is None
    assert parse_retry_after("soon") is None


def test_backoff_is_capped():
    backoff = Backoff(base=1, factor=2, maximum=10, jitter=False)
    assert backoff.delay(0) == 1
    assert backoff.delay(3) == 8
    assert backoff.delay(50) == 10


def test_server_header_wins_over_backoff():
    backoff = Backoff(base=100, maximum=300, jitter=False)
    assert backoff.wait_for(5, retry_after="7") == 7.0


def test_server_header_still_bounded():
    backoff = Backoff(maximum=30, jitter=False)
    assert backoff.wait_for(0, retry_after="9999") == 30.0
