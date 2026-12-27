# qwen--qwen3.8-27b-one-shot

## accounts-empty-cache: solved

**The cache I pass to Accounts is ignored**

Two `Accounts` objects share one store and one cache:

    cache = Cache(size=100, ttl=60)
    a, b = Accounts(store, cache), Accounts(store, cache)

After `a.update(...)`, `b.profile(...)` still returns the old data. The strange part: it works when I put any value into
the cache before I create the two objects.

**edit_file**
````
new:
self.store, self.bus = store or KVStore(), bus or Bus()
        self.cache = cache if cache is not None else Cache(size=1000, ttl=300)
        self.logins = logins if logins is not None else RateLimiter(rate=0.1, burst=5)
old:
self.store, self.bus = store or KVStore(), bus or Bus()
        self.cache = cache or Cache(size=1000, ttl=300)
        self.logins = logins or RateLimiter(rate=0.1, burst=5)
path: toolbelt/accounts.py
````

<details><summary>result</summary>

````
changed. The existing tests pass.
````
</details>

## accounts-shared-profile: not solved

**Changing a returned profile changes it for everybody**

For one mail we do `profile = accounts.profile("ana@example.com")` and then `profile["tags"].append("vip")`. We never
call `update`. Even so, every later call of `profile()` shows the tag "vip", until the cache entry expires.

**edit_file**
````
new:
def profile(self, email):
        """Returns a private copy: changing it does not change the account."""
        key = self._key(email)
        found = self.cache.get(key)
        if found is None:
            found = self.store.get(key)
            if found is None:
                raise AccountError("no such account")
            self.cache.put(key, found)
        return {k: (list(v) if isinstance(v, list) else v) for k, v in found.items()}
old:
def profile(self, email):
        """Returns a private copy: changing it does not change the account."""
        key = self._key(email)
        found = self.cache.get(key)
        if found is None:
            found = self.store.get(key)
            if found is None:
                raise AccountError("no such account")
            self.cache.put(key, found)
        return found
path: toolbelt/accounts.py
````

<details><summary>result</summary>

````
changed. The existing tests pass.
````
</details>

Failed tests: test_a_profile_is_a_private_copy

## accounts-veto-cached: solved

**A refused name shows up anyway**

Our handler for "account.changing" writes `accounts.profile(email)` to a log and refuses rude names by raising an error.
When a name is refused, `update` raises as it should and the database keeps the old name. But for the next five minutes
`accounts.profile(email)` returns the refused name.

**edit_file**
````
new:
with self.store.transaction():
            current = self.store.get(key)
            if current is None:
                raise AccountError("no such account")
            self.bus.emit("account.changing", {"email": email, **changes})
            self.store.set(key, {**current, **changes})
        self.cache.discard(key)
        self.bus.emit("account.changed", {"email": email, **changes})
old:
with self.store.transaction():
            current = self.store.get(key)
            if current is None:
                raise AccountError("no such account")
            self.store.set(key, {**current, **changes})
            self.bus.emit("account.changing", {"email": email, **changes})
        self.cache.discard(key)
        self.bus.emit("account.changed", {"email": email, **changes})
path: toolbelt/accounts.py
````

<details><summary>result</summary>

````
changed. The existing tests pass.
````
</details>

## archive-sibling-folder: solved

**Security: an archive can write next to the target folder**

We unpack customer uploads into `/data/uploads`. A tester sent us a ZIP file with an entry called
`../uploads-old/index.html`. It was unpacked without any error and replaced a file in `/data/uploads-old`.
Entries such as `../other/file` are refused as they should be.

**edit_file**
````
new:
plan = []
        for e in entries:
            target = (dest / e.filename.replace("\\", "/")).resolve()
            if dest != target and dest not in target.parents:
                raise UnsafeArchive(f"{e.filename} points outside the target folder")
old:
plan = []
        for e in entries:
            target = (dest / e.filename.replace("\\", "/")).resolve()
            if not str(target).startswith(str(dest)):
                raise UnsafeArchive(f"{e.filename} points outside the target folder")
path: toolbelt/archive.py
````

<details><summary>result</summary>

````
changed. The existing tests pass.
````
</details>

## breaker-trial-call: solved

**After the first cooldown the circuit breaker stops protecting us**

A service was down for two hours. With `CircuitBreaker(failures=5, cooldown=30)` the first 30 seconds were fine: calls
were refused at once. From then on every single call went through to the dead service and waited for its timeout.

Expected: one trial call every 30 seconds, all others refused.

**edit_file**
````
new:
try:
            result = func()
        except Exception:
            self.errors_in_a_row += 1
            if self.errors_in_a_row >= self.failures:
                self.opened_at = self.clock()
            raise
old:
try:
            result = func()
        except Exception:
            self.errors_in_a_row += 1
            if self.errors_in_a_row == self.failures:
                self.opened_at = self.clock()
            raise
path: toolbelt/resilience.py
````

<details><summary>result</summary>

````
changed. The existing tests pass.
````
</details>

## cache-expired-crowd-out: solved

**Live entries disappear although the cache is not full**

I use a cache with `size=2`. "config" lives for 100 seconds, "token" for 1 second. A minute later I store a second
token, and "config" is gone, although the only other entry had expired long before:

    cache = Cache(size=2, ttl=100)
    cache.put("config", 1)
    cache.put("token", "abc", ttl=1)
    # 60 seconds later
    cache.put("token2", "def")
    cache.get("config")   # None, expected 1

The class promises to hold `size` *live* entries.

**edit_file**
````
new:
def put(self, key, value, ttl=None):
        self._items[key] = (value, self.clock() + (self.ttl if ttl is None else ttl))
        self._items.move_to_end(key)
        self._purge()
        while len(self._items) > self.size:
            self._items.popitem(last=False)
old:
def put(self, key, value, ttl=None):
        self._items[key] = (value, self.clock() + (self.ttl if ttl is None else ttl))
        self._items.move_to_end(key)
        while len(self._items) > self.size:
            self._items.popitem(last=False)
path: toolbelt/cache.py
````

<details><summary>result</summary>

````
changed. The existing tests pass.
````
</details>

## cache-name-clash: solved

**Two cached functions return each other's results**

Two plugins share one `Cache`. Each plugin has its own function called `load(customer)` and wraps it with
`cache.memoize`. After plugin A has loaded customer 7, plugin B receives A's data for customer 7.

**edit_file**
````
new: key = (id(self), id(func), args, tuple(sorted(kwargs.items())))
old: key = (func.__name__, args, tuple(sorted(kwargs.items())))
path: toolbelt/cache.py
````

<details><summary>result</summary>

````
changed. The existing tests pass.
````
</details>

## cron-december: not solved

**In December the next run lies in the past**

Since 1 December our scheduler starts the yearly report again and again. The job is `0 0 1 3 *`, and
`next_after(datetime(2026, 12, 5))` returns 1 March 2026 instead of 1 March 2027.

Possibly related: an expression that can never match, such as `0 0 30 2 *`, used to raise ValueError. Now the call
never returns and one CPU core is at 100 %.

**edit_file**
````
new:
t = t.replace(second=0, microsecond=0) + timedelta(minutes=1)
        limit = t + timedelta(days=366 * 8)  # 29 February can be eight years away
        while t < limit:
            if t.month not in self.months:
                t = t.replace(day=1, hour=0, minute=0) + timedelta(days=1)
            elif not self._day_matches(t):
                t = t.replace(hour=0, minute=0) + timedelta(days=1)
            elif t.hour not in self.hours:
                t = t.replace(minute=0) + timedelta(hours=1)
            elif t.minute not in self.minutes:
                t += timedelta(minutes=1)
            else:
                return t
        raise ValueError("this cron expression never matches")
old:
t = t.replace(second=0, microsecond=0) + timedelta(minutes=1)
        limit = t + timedelta(days=366 * 8)  # 29 February can be eight years away
        while t < limit:
            if t.month not in self.months:
                t = t.replace(month=t.month % 12 + 1, day=1, hour=0, minute=0)
            elif not self._day_matches(t):
                t = t.replace(hour=0, minute=0) + timedelta(days=1)
            elif t.hour not in self.hours:
                t = t.replace(minute=0) + timedelta(hours=1)
            elif t.minute not in self.minutes:
                t += timedelta(minutes=1)
            else:
                return t
        raise ValueError("this cron expression never matches")
path: toolbelt/cron.py
````

<details><summary>result</summary>

````
changed. The existing tests pass.
````
</details>

Failed tests: test_accounts, test_accounts_announce_changes, test_accounts_defaults, test_accounts_unknown_address, test_archive, test_archive_limits, test_archive_returns_the_files_and_makes_folders, test_cache_drops_the_entry_that_was_not_used[<lambda>0], test_cache_drops_the_entry_that_was_not_used[<lambda>1], test_cache_entries_expire, test_cache_evicts_the_least_recently_used_entry, test_circuit_breaker_opens, test_cron_field_limits, test_cron_finds_the_very_next_time, test_cron_next_run, test_deps_equals_come_in_alphabetical_order, test_event_bus, test_events_order_and_errors, test_impossible_date_raises, test_install_order, test_intervals, test_intervals_odd_spans, test_json_patch, test_jsonpatch_same_and_shorter, test_kvstore, test_memoize_calls_once, test_money, test_money_weights, test_next_run_is_in_the_next_year, test_query, test_query_errors[( )], test_query_errors[(red], test_query_errors[NOT], test_query_errors[red AND], test_query_errors[red OR], test_query_errors[red)], test_query_says_what_is_missing, test_rate_limiter, test_result_is_always_in_the_future, test_retry_waits_longer_each_time, test_template, test_template_escapes_and_complains, test_template_missing_values_are_empty, test_the_start_of_january_is_not_skipped

## cron-either-day: solved

**Day of month and day of week should be alternatives**

`0 9 10 * 5` is supposed to run at 09:00 on the 10th of every month and also on every Friday, as it does in crontab.
Our scheduler only starts the job when the 10th happens to be a Friday.

**edit_file**
````
new:
def _day_matches(self, t):
        in_month = t.day in self.month_days
        in_week = (t.weekday() + 1) % 7 in self.week_days
        if self.month_days != set(range(1, 32)) and self.week_days != set(range(7)):
            return in_month or in_week
        return in_month and in_week
old:
def _day_matches(self, t):
        in_month = t.day in self.month_days
        in_week = (t.weekday() + 1) % 7 in self.week_days
        return in_month and in_week
path: toolbelt/cron.py
````

<details><summary>result</summary>

````
changed. The existing tests pass.
````
</details>
