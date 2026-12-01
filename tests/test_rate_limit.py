from time import sleep

from backend.realtime.rate_limit import SlidingWindowRateLimiter


def test_sliding_window_limiter_blocks_after_limit():
    limiter = SlidingWindowRateLimiter(limit=2, window_seconds=60)
    assert limiter.allow("ip:1") is True
    assert limiter.allow("ip:1") is True
    assert limiter.allow("ip:1") is False
    assert limiter.retry_after("ip:1") > 0
    assert limiter.allow("ip:2") is True


def test_sliding_window_limiter_cleanup():
    limiter = SlidingWindowRateLimiter(limit=1, window_seconds=1)
    assert limiter.allow("k") is True
    sleep(2.1)
    limiter.cleanup()
    assert limiter.allow("k") is True
