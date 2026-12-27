"""Calling services that sometimes fail."""
import random
import time


def retry(func, attempts=3, base=0.5, cap=30.0, retry_on=(Exception,), sleep=time.sleep, rng=random.random):
    """Call `func` until it works, at most `attempts` times. The last error is raised unchanged.

    Waits a random time up to base * 2**n, never more than `cap`. An error with a `retry_after` attribute sets the
    waiting time itself. There is no waiting after the last attempt.
    """
    if attempts < 1:
        raise ValueError("attempts must be at least 1")
    for n in range(attempts):
        try:
            return func()
        except retry_on as e:
            if n == attempts - 1:
                raise
            wanted = getattr(e, "retry_after", None)
            sleep(min(cap, rng() * base * 2 ** n if wanted is None else wanted))


class CircuitOpen(Exception):
    pass


class CircuitBreaker:
    """Stops calling a service after `failures` errors in a row. After `cooldown` seconds one trial call decides:
    success closes the breaker, an error keeps it open for another cooldown."""

    def __init__(self, failures=5, cooldown=30.0, clock=time.monotonic):
        self.failures, self.cooldown, self.clock = failures, cooldown, clock
        self.errors_in_a_row, self.opened_at = 0, None

    def call(self, func):
        if self.opened_at is not None and self.clock() - self.opened_at < self.cooldown:
            raise CircuitOpen("service is paused after repeated errors")
        try:
            result = func()
        except Exception:
            self.errors_in_a_row += 1
            if self.opened_at is not None or self.errors_in_a_row >= self.failures:
                self.opened_at = self.clock()
            raise
        self.errors_in_a_row, self.opened_at = 0, None
        return result
