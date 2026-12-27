"""User accounts: ties the store, the cache, the event bus and the rate limiter together."""
import copy

from .cache import Cache
from .events import Bus
from .kvstore import KVStore
from .ratelimit import RateLimiter


class AccountError(ValueError):
    pass


class Accounts:
    def __init__(self, store=None, cache=None, bus=None, logins=None):
        self.store, self.bus = store or KVStore(), bus or Bus()
        self.cache = cache if cache is not None else Cache(size=1000, ttl=300)
        self.logins = logins or RateLimiter(rate=0.1, burst=5)

    @staticmethod
    def _key(email):
        """The same person may type 'Ana@Example.com ' or 'ana@example.com'."""
        return "user:" + email.strip().lower()

    def create(self, email, name):
        if not self.store.compare_and_set(self._key(email), None, {"email": email.strip(), "name": name}):
            raise AccountError("this address is already in use")
        self.bus.emit("account.created", email)

    def profile(self, email):
        """Returns a private copy: changing it does not change the account."""
        key = self._key(email)
        found = self.cache.get(key)
        if found is None:
            found = self.store.get(key)
            if found is None:
                raise AccountError("no such account")
            self.cache.put(key, found)
        return copy.deepcopy(found)

    def update(self, email, **changes):
        """Handlers of 'account.changing' may veto a change by raising an error: then nothing is changed at all."""
        key = self._key(email)
        try:
            with self.store.transaction():
                current = self.store.get(key)
                if current is None:
                    raise AccountError("no such account")
                self.store.set(key, {**current, **changes})
                self.bus.emit("account.changing", {"email": email, **changes})
        finally:
            self.cache.discard(key)  # also after a veto: a handler may have read, and so cached, the unsaved change
        self.bus.emit("account.changed", {"email": email, **changes})

    def may_try_login(self, email):
        """Limits password guessing per account."""
        return self.logins.allow(self._key(email))
