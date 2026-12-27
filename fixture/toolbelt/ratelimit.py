"""Token bucket rate limiter."""
import time


class RateLimiter:
    """Every key earns `rate` tokens per second and can save up at most `burst` of them."""

    def __init__(self, rate, burst, clock=time.monotonic):
        if rate <= 0 or burst <= 0:
            raise ValueError("rate and burst must be positive")
        self.rate, self.burst, self.clock = rate, burst, clock
        self._buckets = {}  # key -> (tokens, time of the last update)

    def _refill(self, key):
        now = self.clock()
        tokens, last = self._buckets.get(key, (self.burst, now))
        tokens = min(self.burst, tokens + (now - last) * self.rate)
        self._buckets[key] = (tokens, now)
        return tokens

    def _check(self, cost):
        if not 0 < cost <= self.burst:
            raise ValueError("cost must be above 0 and at most the burst size")

    def allow(self, key, cost=1):
        """Take `cost` tokens and return True, or take nothing and return False."""
        self._check(cost)
        tokens = self._refill(key)
        if tokens < cost - 1e-9:  # tolerance for rounding, so that a call works after exactly `wait_time` seconds
            return False
        self._buckets[key] = (max(0.0, tokens - cost), self._buckets[key][1])
        return True

    def wait_time(self, key, cost=1):
        """Seconds until `allow(key, cost)` can succeed."""
        self._check(cost)
        return max(0.0, (cost - self._refill(key)) / self.rate)
