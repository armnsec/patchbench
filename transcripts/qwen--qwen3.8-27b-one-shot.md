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

Failed tests: test_a_profile_is_a_private_copy, test_deeper_values_are_private_too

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

## cache-name-clash: not solved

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

Failed tests: test_a_reloaded_plugin_starts_with_nothing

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

Failed tests: test_a_leap_day_is_found_even_if_it_is_far_away, test_accounts, test_accounts_announce_changes, test_accounts_can_be_refused_inside_another_event, test_accounts_defaults, test_accounts_unknown_address, test_archive, test_archive_limits, test_archive_returns_the_files_and_makes_folders, test_cache_drops_the_entry_that_was_not_used[<lambda>0], test_cache_drops_the_entry_that_was_not_used[<lambda>1], test_cache_entries_expire, test_cache_evicts_the_least_recently_used_entry, test_circuit_breaker_opens, test_cron_field_limits, test_cron_finds_the_very_next_time, test_cron_next_run, test_deps_equals_come_in_alphabetical_order, test_event_bus, test_events_order_and_errors, test_impossible_date_raises, test_install_order, test_intervals, test_intervals_odd_spans, test_json_patch, test_jsonpatch_same_and_shorter, test_kvstore, test_memoize_calls_once, test_money, test_money_weights, test_next_run_is_in_the_next_year, test_query, test_query_errors[( )], test_query_errors[(red], test_query_errors[NOT], test_query_errors[red AND], test_query_errors[red OR], test_query_errors[red)], test_rate_limiter, test_result_is_always_in_the_future, test_retry_waits_longer_each_time, test_template, test_template_escapes_and_complains, test_template_missing_values_are_empty, test_the_start_of_january_is_not_skipped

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

## deps-cycle-path: solved

**The cycle error blames packages that are not part of the cycle**

`api` needs `db`, `db` needs `cache` and `cache` needs `db`. The error message is

    CycleError: api -> db -> cache -> api

but `cache` does not need `api` at all. We spent an hour looking at the wrong package. The error, and its `cycle`
attribute, should only name packages that really need each other.

**edit_file**
````
new:
def _find_cycle(needs, stuck):
    name, path = min(stuck), []
    while name not in path:
        path.append(name)
        name = min(needs[name] & stuck)
    return path[path.index(name):]
old:
def _find_cycle(needs, stuck):
    name, path = min(stuck), []
    while name not in path:
        path.append(name)
        name = min(needs[name] & stuck)
    return path
path: toolbelt/deps.py
````

<details><summary>result</summary>

````
changed. The existing tests pass.
````
</details>

## deps-duplicate: solved

**ValueError when a package lists the same dependency twice**

One of our packages lists "db" twice, once directly and once through a merge mistake:

    install_order({"app": ["db", "db"], "db": []})

This ends in `ValueError: min() iterable argument is empty`. The duplicate is harmless and should have no effect.

**edit_file**
````
new:
for name, deps in needs.items():
        missing[name] = len(deps)
        for dep in deps:
old:
for name, deps in needs.items():
        missing[name] = len(graph[name])
        for dep in deps:
path: toolbelt/deps.py
````

<details><summary>result</summary>

````
changed. The existing tests pass.
````
</details>

## events-once-twice: solved

**A handler registered with once() ran twice**

`bus.once("stock.low", order_goods)` ordered the goods twice. Another handler with a higher priority reacts to the first
"stock.low" by emitting "stock.low" again with more details. After that `order_goods` ran for the second event and then
also for the first one.

**edit_file**
````
new:
def once(self, topic, handler, priority=0):
        """Like `on`, but the handler runs a single time, also if it or another handler emits the same event again."""
        state = {"done": False}

        def run(event, payload):
            if state["done"]:
                return
            state["done"] = True
            off()
            handler(event, payload)
        off = self.on(topic, run, priority)
        return off
old:
def once(self, topic, handler, priority=0):
        """Like `on`, but the handler runs a single time, also if it or another handler emits the same event again."""
        def run(event, payload):
            off()
            handler(event, payload)
        off = self.on(topic, run, priority)
        return off
path: toolbelt/events.py
````

<details><summary>result</summary>

````
changed. The existing tests pass.
````
</details>

## events-skipped-handler: solved

**A handler is skipped when the one before it removes itself**

For "user.created" we register a welcome mail with `bus.once(...)` and after it an audit handler with `bus.on(...)`. The
audit log misses the very first user. From the second user on it is complete.

**edit_file**
````
new:
errors = []
        for _, _, topic, handler in list(self._handlers):
old:
errors = []
        for _, _, topic, handler in self._handlers:
path: toolbelt/events.py
````

<details><summary>result</summary>

````
changed. The existing tests pass.
````
</details>

## intervals-lost-meeting: solved

**free_slots offers time in the middle of a workshop**

A workshop runs from 9 to 17 and one participant has a call from 10 to 11. The planner offered the time from 11 to 18:

    free_slots([(9, 17), (10, 11)], 8, 18, 1)
    # got      [(8, 9), (11, 18)]
    # expected [(8, 9), (17, 18)]

**edit_file**
````
new: out[-1] = (out[-1][0], max(out[-1][1], end))
old: out[-1] = (out[-1][0], end)
path: toolbelt/intervals.py
````

<details><summary>result</summary>

````
changed. The existing tests pass.
````
</details>

## jsonpatch-round-trip: not solved

**apply(old, diff(old, new)) does not always give new**

We generated random documents and checked that `apply(old, diff(old, new)) == new`. Most of them pass. Two that do not:

    old, new = {"items": [1, 2, 3, 4]}, {"items": [1]}      # PatchError: bad list position '3'
    old, new = {}, {"~1": "tilde one"}                      # gives {"/": "tilde one"}

**edit_file**
````
new:
if type(old) is type(new) is list:
        ops = []
        for i in range(min(len(old), len(new))):
            ops += diff(old[i], new[i], f"{path}/{i}")
        if len(new) < len(old):
            ops += [{"op": "remove", "path": f"{path}/{i}"} for i in range(len(new), len(old), -1)]
        else:
            ops += [{"op": "add", "path": f"{path}/-", "value": v} for v in new[len(old):]]
        return ops
old:
if type(old) is type(new) is list:
        common = min(len(old), len(new))
        ops = [op for i in range(common) for op in diff(old[i], new[i], f"{path}/{i}")]
        ops += [{"op": "remove", "path": f"{path}/{i}"} for i in range(common, len(old))]
        return ops + [{"op": "add", "path": f"{path}/-", "value": v} for v in new[common:]]
path: toolbelt/jsonpatch.py
````

<details><summary>result</summary>

````
changed. The existing tests pass.
````
</details>

Failed tests: test_jsonpatch_same_and_shorter, test_random_documents_survive_the_round_trip, test_the_two_reported_documents

## jsonpatch-true-vs-one: solved

**A setting changed from 1 to true is not synchronised**

We send `diff(old, new)` to other machines. When somebody changes `"retries": 1` to `"retries": true`, the patch is
empty and the other machines keep the 1. In JSON those are different values. The same happens with 0 and false.

**edit_file**
````
new:
if type(old) is not type(new) or old != new:
        return [{"op": "replace", "path": path, "value": new}]
    return []
old: return [] if old == new else [{"op": "replace", "path": path, "value": new}]
path: toolbelt/jsonpatch.py
````

<details><summary>result</summary>

````
changed. The existing tests pass.
````
</details>

## kvstore-inner-rollback: solved

**One bad row destroys the whole import**

Our import runs in one transaction, and every row in a transaction of its own, so that bad rows can be skipped:

    with store.transaction():
        for row in rows:
            try:
                with store.transaction():
                    save(row)          # may raise ValueError
            except ValueError:
                continue

With one bad row the import ends in `sqlite3.OperationalError: no such savepoint: level_0`, and the good rows before
it are gone. Without bad rows everything works.

**edit_file**
````
new:
name = f"level_{self.depth}"
        self.db.execute(f"SAVEPOINT {name}")
        self.depth += 1
        try:
            yield self
            self.db.execute(f"RELEASE {name}")
        except BaseException:
            self.db.execute(f"ROLLBACK TO {name}")
            self.db.execute(f"RELEASE {name}")
            raise
        finally:
            self.depth -= 1
old:
name = f"level_{self.depth}"
        self.db.execute(f"SAVEPOINT {name}")
        self.depth += 1
        try:
            yield self
            self.db.execute(f"RELEASE {name}")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        finally:
            self.depth -= 1
path: toolbelt/kvstore.py
````

<details><summary>result</summary>

````
changed. The existing tests pass.
````
</details>

## kvstore-prefix: not solved

**delete_prefix deletes the data of other customers**

We called `store.delete_prefix("user_1:")` to remove one customer. It also removed every key of the customer "userA1".
`scan("user_1:")` lists those keys too. Both functions promise to look for keys that start with exactly the given text.

**edit_file**
````
new:
@staticmethod
    def _starts_with(prefix):
        return prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
old:
@staticmethod
    def _starts_with(prefix):
        return prefix + "%"
path: toolbelt/kvstore.py
````

<details><summary>result</summary>

````
changed. The existing tests pass.
````
</details>

Failed tests: test_prefixes_are_taken_literally[50%], test_prefixes_are_taken_literally[USER_1:], test_prefixes_are_taken_literally[back\\\\], test_prefixes_are_taken_literally[user_1:]

## money-refund-split: not solved

**A refund is not split like the charge it belongs to**

A charge of 100 cents for three people is split into 34, 33 and 33. When we refund it, `Money(-100, "USD").split([1, 1, 1])`
gives -33, -33 and -34. After a full refund the first person still owes one cent and the third got one too many.

A refund has to be the exact mirror image of the charge, for all weights.

**edit_file**
````
new:
exact = [divmod(self.units * w, total) for w in weights]
        parts = [whole for whole, _ in exact]
        left = self.units - sum(parts)
        order = sorted(range(len(parts)), key=lambda i: (-exact[i][1], i))
        for i in order[:left]:
            parts[i] += 1
        for i in order[:left]:
            parts[i] -= 1
old:
exact = [divmod(self.units * w, total) for w in weights]
        parts = [whole for whole, _ in exact]
        left = self.units - sum(parts)
        for i in sorted(range(len(parts)), key=lambda i: -exact[i][1])[:left]:
            parts[i] += 1
path: toolbelt/money.py
````

<details><summary>result</summary>

````
changed. The existing tests FAIL:
......F..........                                                        [100%]
=================================== FAILURES ===================================
__________________________________ test_money __________________________________
tests/test_toolbelt.py:80: in test_money
    assert Money(100, "USD").split([1, 1, 1]) == [Money(34, "USD"), Money(33, "USD"), Money(33, "USD")]
E   AssertionError: assert [Money(units=...rrency='USD')] == [Money(units=...rrency='USD')]
E     
E     At index 0 diff: Money(units=33, currency='USD') != Money(units=34, currency='USD')
E     Use -v to get more diff
=========================== short test summary info ============================
FAILED tests/test_toolbelt.py::test_money - AssertionError: assert [Money(uni...
1 failed, 16 passed
````
</details>

Failed tests: test_charges_are_unchanged, test_leftovers_go_to_the_parts_that_were_cut_the_most, test_money, test_refund_mirrors_the_charge

## money-tax-cent: not solved

**Tax is off by one cent for some prices**

Our accountant found that `Money(180, "GBP").percent(17.5)` gives 0.31 GBP. The exact value is 31.5 pence, and with
"round half to even" that has to be 0.32. 3.40 GBP is wrong as well (59 instead of 60 pence). Most prices are right.

**edit_file**
````
new: return Money(round(self.units * rate / 100), self.currency)
old: return Money(round(self.units * (rate / 100)), self.currency)
path: toolbelt/money.py
````

<details><summary>result</summary>

````
changed. The existing tests pass.
````
</details>

Failed tests: test_all_prices_are_exact, test_long_rates_and_large_prices

## query-not-scope: solved

**NOT swallows the rest of the query**

`NOT archived status:open` should find open documents without the word "archived". It also returns
`{"title": "archived notes", "status": "closed"}`. It looks as if NOT applied to everything that follows it.

**edit_file**
````
new:
if kind == "NOT":
            self.take()
            inner = self.unary()
            return lambda doc: not inner(doc)
old:
if kind == "NOT":
            self.take()
            inner = self.both()
            return lambda doc: not inner(doc)
path: toolbelt/query.py
````

<details><summary>result</summary>

````
changed. The existing tests pass.
````
</details>

## ratelimit-polling: solved

**A client that polls often is locked out for ever**

Our limit is one request per second with a burst of 5. A client used up its burst and then tried again every 0.3
seconds. It never got through again. Another client that waited two seconds between attempts had no problem.

Polling more often must not earn fewer tokens: in the long run each client should get one request per second.

**edit_file**
````
new: tokens = min(self.burst, tokens + (now - last) * self.rate)
old: tokens = min(self.burst, tokens + int((now - last) * self.rate))
path: toolbelt/ratelimit.py
````

<details><summary>result</summary>

````
changed. The existing tests pass.
````
</details>

## template-empty-loop: solved

**Page fails when a list is empty**

The cart page works as long as there is something in the cart. For an empty cart rendering stops with
`TemplateError: 'end' without a block`:

    render("Cart:{% for item in items %} {{ item }}{% end %} Total: 0", {"items": []})
    # expected "Cart: Total: 0"

**edit_file**
````
new:
elif m := re.fullmatch(r"for\s+([A-Za-z]\w*)\s+in\s+(\S+)", tag):
            start = at
            items = _lookup(m[2], context) or []
            if items:
                for item in items:
                    inner, at = _block(parts, start, {**context, m[1]: item}, nested=True)
                    out += inner
            else:
                _, at = _block(parts, start, context, nested=True)
old:
elif m := re.fullmatch(r"for\s+([A-Za-z]\w*)\s+in\s+(\S+)", tag):
            start = at
            for item in _lookup(m[2], context) or []:
                inner, at = _block(parts, start, {**context, m[1]: item}, nested=True)
                out += inner
path: toolbelt/template.py
````

<details><summary>result</summary>

````
changed. The existing tests pass.
````
</details>

## template-private-names: solved

**Security: templates can read private attributes**

Customers may edit their mail templates. One of them wrote `{{ user._password_hash }}` and got the hash. Also
`{{ user.__class__ }}` works. Names that start with an underscore are documented as private.

**edit_file**
````
new:
value = context
    for part in name.split("."):
        if part.startswith("_"):
            raise TemplateError(f"'{part}' is private")
        if isinstance(value, dict):
old:
value = context
    for part in name.split("."):
        if isinstance(value, dict):
path: toolbelt/template.py
````

<details><summary>result</summary>

````
changed. The existing tests pass.
````
</details>
