"""Least-recently-used cache whose entries also expire."""
import functools
import time
from collections import OrderedDict

_MISSING = object()


class Cache:
    """Holds at most `size` live entries. Reading or writing an entry makes it the most recently used one."""

    def __init__(self, size, ttl, clock=time.monotonic):
        if size < 1 or ttl <= 0:
            raise ValueError("size and ttl must be positive")
        self.size, self.ttl, self.clock = size, ttl, clock
        self._items = OrderedDict()  # key -> (value, expiry time), least recently used first

    def _purge(self):
        now = self.clock()
        for key in [k for k, (_, expiry) in self._items.items() if expiry <= now]:
            del self._items[key]

    def get(self, key, default=None):
        self._purge()
        if key not in self._items:
            return default
        self._items.move_to_end(key)
        return self._items[key][0]

    def put(self, key, value, ttl=None):
        self._purge()
        self._items[key] = (value, self.clock() + (self.ttl if ttl is None else ttl))
        self._items.move_to_end(key)
        while len(self._items) > self.size:
            self._items.popitem(last=False)

    def discard(self, key):
        self._items.pop(key, None)

    def __len__(self):
        self._purge()
        return len(self._items)

    def memoize(self, func):
        """Cache the results of `func` by its arguments. Every result is cached, whatever its value."""
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            key = (func, args, tuple(sorted(kwargs.items())))
            value = self.get(key, _MISSING)
            if value is _MISSING:
                value = func(*args, **kwargs)
                self.put(key, value)
            return value
        return wrapper
