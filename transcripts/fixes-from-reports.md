# Fixes written from the reports alone

Six AI agents (Claude) each got one copy of the library with three to five of the bugs in it, the visible tests and the reports of these bugs. They did not get the
healthy code, the hidden tests or any hint about what had been broken. Every fix below passes the visible and the hidden tests of its task.

## accounts-empty-cache

Report: The cache I pass to Accounts is ignored

Cause, in the words of the agent: `Accounts` used `cache or Cache(...)`. `Cache` has a `__len__`, so an empty cache counts as false and each object silently made its own private cache; it now checks `cache is None`.

```diff
--- a/toolbelt/accounts.py
+++ b/toolbelt/accounts.py
@@ -16,3 +16,3 @@
         self.store, self.bus = store or KVStore(), bus or Bus()
-        self.cache = cache or Cache(size=1000, ttl=300)
+        self.cache = Cache(size=1000, ttl=300) if cache is None else cache  # an empty cache is falsy
         self.logins = logins or RateLimiter(rate=0.1, burst=5)
```

## accounts-shared-profile

Report: Changing a returned profile changes it for everybody

Cause, in the words of the agent: profile() returned the very object that is held in the cache, on the first call as well as on later ones, so changing the result changed the cache entry. It now returns a deep copy, which also protects nested values such as the tags list.

```diff
--- a/toolbelt/accounts.py
+++ b/toolbelt/accounts.py
@@ -1,2 +1,4 @@
 """User accounts: ties the store, the cache, the event bus and the rate limiter together."""
+import copy
+
 from .cache import Cache
@@ -36,3 +38,3 @@
             self.cache.put(key, found)
-        return found
+        return copy.deepcopy(found)
```

## accounts-veto-cached

Report: A refused name shows up anyway

Cause, in the words of the agent: update() writes the new name before it emits 'account.changing', so a handler calling profile() read the uncommitted name and profile() cached it for 300 seconds; the refusal rolled back the database but not the cache. profile() now does not cache while the store has an open transaction; it reads KVStore.depth for this, so a home-made store object passed to Accounts would need that attribute too.

```diff
--- a/toolbelt/accounts.py
+++ b/toolbelt/accounts.py
@@ -37,3 +37,4 @@
                 raise AccountError("no such account")
-            self.cache.put(key, found)
+            if not self.store.depth:  # inside a transaction the value may still be rolled back
+                self.cache.put(key, found)
         return copy.deepcopy(found)
```

## archive-sibling-folder

Report: Security: an archive can write next to the target folder

Cause, in the words of the agent: The check compared the paths as plain text with `startswith`, so every neighbour whose name begins with the target folder's name (`uploads-old`, `uploads2`, `uploads.txt`) counted as inside. It now compares whole path parts with `is_relative_to`.

```diff
--- a/toolbelt/archive.py
+++ b/toolbelt/archive.py
@@ -24,3 +24,3 @@
             target = (dest / e.filename.replace("\\", "/")).resolve()
-            if not str(target).startswith(str(dest)):
+            if not target.is_relative_to(dest):
                 raise UnsafeArchive(f"{e.filename} points outside the target folder")
```

## breaker-trial-call

Report: After the first cooldown the circuit breaker stops protecting us

Cause, in the words of the agent: The cooldown was restarted only when the error count was exactly equal to `failures`, so after the first failed trial (error 6 of 5) it never restarted and every call went through. It now restarts on every error from that count on. The trial call also restarts it when it begins, so other callers are refused while the trial waits for its timeout.

```diff
--- a/toolbelt/resilience.py
+++ b/toolbelt/resilience.py
@@ -36,4 +36,7 @@
     def call(self, func):
-        if self.opened_at is not None and self.clock() - self.opened_at < self.cooldown:
-            raise CircuitOpen("service is paused after repeated errors")
+        if self.opened_at is not None:
+            now = self.clock()
+            if now - self.opened_at < self.cooldown:
+                raise CircuitOpen("service is paused after repeated errors")
+            self.opened_at = now  # this is the trial call: others are refused while it waits for the service
         try:
@@ -42,3 +45,3 @@
             self.errors_in_a_row += 1
-            if self.errors_in_a_row == self.failures:
+            if self.errors_in_a_row >= self.failures:
                 self.opened_at = self.clock()
```

## cache-expired-crowd-out

Report: Live entries disappear although the cache is not full

Cause, in the words of the agent: put() made room by dropping the least recently used entry without removing expired entries first, so a dead entry took up a place and a live one was thrown out. It now removes expired entries after writing the new one and before making room.

```diff
--- a/toolbelt/cache.py
+++ b/toolbelt/cache.py
@@ -32,2 +32,3 @@
         self._items.move_to_end(key)
+        self._purge()
         while len(self._items) > self.size:
```

## cache-name-clash

Report: Two cached functions return each other's results

Cause, in the words of the agent: memoize built its cache key from func.__name__, so different functions with the same name shared entries in one cache. The key now contains the function object itself.

```diff
--- a/toolbelt/cache.py
+++ b/toolbelt/cache.py
@@ -47,3 +47,3 @@
         def wrapper(*args, **kwargs):
-            key = (func.__name__, args, tuple(sorted(kwargs.items())))
+            key = (func, args, tuple(sorted(kwargs.items())))
             value = self.get(key, _MISSING)
```

## cron-december

Report: In December the next run lies in the past

Cause, in the words of the agent: When `next_after` skipped from December to January it did not increase the year, so the search jumped back to January of the same year. That gave a date in the past, and for expressions that never match the eight-year limit was never reached, so the loop never ended.

```diff
--- a/toolbelt/cron.py
+++ b/toolbelt/cron.py
@@ -68,3 +68,3 @@
             if t.month not in self.months:
-                t = t.replace(month=t.month % 12 + 1, day=1, hour=0, minute=0)
+                t = t.replace(year=t.year + t.month // 12, month=t.month % 12 + 1, day=1, hour=0, minute=0)
             elif not self._day_matches(t):
```

## cron-either-day

Report: Day of month and day of week should be alternatives

Cause, in the words of the agent: Cron._day_matches always required day of month AND day of week to fit. It now takes either one when both fields are limited, and still requires both when one of the fields starts with '*'.

```diff
--- a/toolbelt/cron.py
+++ b/toolbelt/cron.py
@@ -49,2 +49,4 @@
         self.week_days = {d % 7 for d in _parse_field(dow, 0, 7, DAYS)}
+        # as in crontab, a field that starts with '*' does not count as limited, not even '*/2'
+        self.both_limited = not (dom.startswith("*") or dow.startswith("*"))
 
@@ -53,3 +55,3 @@
         in_week = (t.weekday() + 1) % 7 in self.week_days
-        return in_month and in_week
+        return (in_month or in_week) if self.both_limited else (in_month and in_week)
```

## deps-cycle-path

Report: The cycle error blames packages that are not part of the cycle

Cause, in the words of the agent: _find_cycle() returned the whole path it had walked, including packages that only lead to the cycle (here `api`). It now returns only the part from the first repeated package on, so the message is `db -> cache -> db`.

```diff
--- a/toolbelt/deps.py
+++ b/toolbelt/deps.py
@@ -50,3 +50,3 @@
         name = min(needs[name] & stuck)
-    return path
+    return path[path.index(name):]  # without the packages that only lead to the cycle
```

## deps-duplicate

Report: ValueError when a package lists the same dependency twice

Cause, in the words of the agent: install_order counted the open dependencies of a package from the raw list (len(graph[name])), while the edges come from a de-duplicated set. A duplicate therefore left the counter above zero forever, and the package was wrongly treated as part of a cycle; it now counts len(deps), the set.

```diff
--- a/toolbelt/deps.py
+++ b/toolbelt/deps.py
@@ -27,3 +27,3 @@
     for name, deps in needs.items():
-        missing[name] = len(graph[name])
+        missing[name] = len(deps)
         for dep in deps:
```

## events-once-twice

Report: A handler registered with once() ran twice

Cause, in the words of the agent: emit works through a snapshot of the handlers. When a nested emit had already run and removed the once-handler, the outer emit still had it in its snapshot and called it again; once now remembers that it has run.

```diff
--- a/toolbelt/events.py
+++ b/toolbelt/events.py
@@ -27,3 +27,9 @@
         """Like `on`, but the handler runs a single time, also if it or another handler emits the same event again."""
+        done = False
+
         def run(event, payload):
+            nonlocal done
+            if done:  # an outer emit that started before `off` still calls this
+                return
+            done = True
             off()
```

## events-skipped-handler

Report: A handler is skipped when the one before it removes itself

Cause, in the words of the agent: `emit` looped over the live handler list. The once handler removes itself while it runs, the list moves up by one, and the handler after it is skipped for that event; emit now loops over a copy of the list.

```diff
--- a/toolbelt/events.py
+++ b/toolbelt/events.py
@@ -46,3 +46,3 @@
         errors = []
-        for _, _, topic, handler in self._handlers:
+        for _, _, topic, handler in list(self._handlers):
             if self._fits(topic, event):
```

## intervals-lost-meeting

Report: free_slots offers time in the middle of a workshop

Cause, in the words of the agent: merge() always took the end of the later span when joining two spans, so a short span lying completely inside a longer one cut the longer one off (9-17 plus 10-11 became 9-11). It now keeps the larger of the two ends.

```diff
--- a/toolbelt/intervals.py
+++ b/toolbelt/intervals.py
@@ -12,3 +12,3 @@
         if out and start <= out[-1][1]:
-            out[-1] = (out[-1][0], end)
+            out[-1] = (out[-1][0], max(out[-1][1], end))
         else:
```

## jsonpatch-round-trip

Report: apply(old, diff(old, new)) does not always give new

Cause, in the words of the agent: Two separate faults in one file. `diff` listed the removals of surplus list items from front to back, so each removal shifted the positions of the next ones; and `_unescape` decoded `~0` before `~1`, so the key `~1` (written as `~01`) came back as `/`.

```diff
--- a/toolbelt/jsonpatch.py
+++ b/toolbelt/jsonpatch.py
@@ -13,3 +13,3 @@
 def _unescape(part):
-    return part.replace("~0", "~").replace("~1", "/")
+    return part.replace("~1", "/").replace("~0", "~")  # in this order, or "~01" becomes "/" instead of "~1"
 
@@ -26,3 +26,4 @@
         ops = [op for i in range(common) for op in diff(old[i], new[i], f"{path}/{i}")]
-        ops += [{"op": "remove", "path": f"{path}/{i}"} for i in range(common, len(old))]
+        # from the end, because every removal moves the items behind it
+        ops += [{"op": "remove", "path": f"{path}/{i}"} for i in reversed(range(common, len(old)))]
         return ops + [{"op": "add", "path": f"{path}/-", "value": v} for v in new[common:]]
```

## jsonpatch-true-vs-one

Report: A setting changed from 1 to true is not synchronised

Cause, in the words of the agent: diff() compared single values with ==, and in Python 1 == True and 0 == False, so the change was not seen. A boolean and a number now always count as different, in both directions and at any depth.

```diff
--- a/toolbelt/jsonpatch.py
+++ b/toolbelt/jsonpatch.py
@@ -28,3 +28,4 @@
         return ops + [{"op": "add", "path": f"{path}/-", "value": v} for v in new[common:]]
-    return [] if old == new else [{"op": "replace", "path": path, "value": new}]
+    same = old == new and isinstance(old, bool) == isinstance(new, bool)  # to Python 1 == True, to JSON they differ
+    return [] if same else [{"op": "replace", "path": path, "value": new}]
```

## kvstore-inner-rollback

Report: One bad row destroys the whole import

Cause, in the words of the agent: When an inner transaction failed, `transaction()` ran a plain ROLLBACK, which ends the whole SQLite transaction with all outer savepoints, so the good rows were lost and the outer RELEASE found no level_0. Inner levels now use ROLLBACK TO plus RELEASE of their own savepoint; the outermost level keeps the plain ROLLBACK, because in my test a RELEASE there left the transaction open when the commit failed on a locked database.

```diff
--- a/toolbelt/kvstore.py
+++ b/toolbelt/kvstore.py
@@ -22,3 +22,7 @@
         except BaseException:
-            self.db.execute("ROLLBACK")
+            if self.depth > 1:
+                self.db.execute(f"ROLLBACK TO {name}")
+                self.db.execute(f"RELEASE {name}")
+            else:  # not RELEASE: on the outermost level that is a commit, which fails while the database is locked
+                self.db.execute("ROLLBACK")
             raise
```

## kvstore-prefix

Report: delete_prefix deletes the data of other customers

Cause, in the words of the agent: scan() and delete_prefix() used SQL LIKE, where `_` and `%` in the prefix are wildcards and upper and lower case count as equal. Both now use `instr(key, ?) = 1`, which compares exactly; the helper `_starts_with` had no use left and is removed.

```diff
--- a/toolbelt/kvstore.py
+++ b/toolbelt/kvstore.py
@@ -46,9 +46,6 @@
 
-    @staticmethod
-    def _starts_with(prefix):
-        return prefix + "%"
-
     def scan(self, prefix=""):
         """All (key, value) pairs whose key starts with exactly this text, in key order."""
-        rows = self.db.execute("SELECT key, value FROM kv WHERE key LIKE ? ORDER BY key", (self._starts_with(prefix),))
+        # instr, because LIKE has wildcards and ignores upper and lower case
+        rows = self.db.execute("SELECT key, value FROM kv WHERE instr(key, ?) = 1 ORDER BY key", (prefix,))
         return [(k, json.loads(v)) for k, v in rows]
@@ -57,2 +54,2 @@
         """Delete every key that starts with exactly this text and return how many there were."""
-        return self.db.execute("DELETE FROM kv WHERE key LIKE ?", (self._starts_with(prefix),)).rowcount
+        return self.db.execute("DELETE FROM kv WHERE instr(key, ?) = 1", (prefix,)).rowcount
```

## money-refund-split

Report: A refund is not split like the charge it belongs to

Cause, in the words of the agent: Money.split used divmod on the negative amount, and divmod rounds down (away from zero), so the leftover cents reduced the first parts instead of enlarging them. A negative amount is now split as the positive charge with the signs flipped; compared with the old code for about 35,000 amount/weight combinations, charges are unchanged and every refund mirrors its charge.

```diff
--- a/toolbelt/money.py
+++ b/toolbelt/money.py
@@ -43,2 +43,4 @@
         """
+        if self.units < 0:  # mirror the charge: divmod would round a negative amount the other way
+            return [Money(-p.units, self.currency) for p in Money(-self.units, self.currency).split(weights)]
         total = sum(weights)
```

## money-tax-cent

Report: Tax is off by one cent for some prices

Cause, in the words of the agent: percent() first divided the rate by 100 as a float, so 180 * 0.175 became 31.499999999999996 and was rounded down. It now calculates with an exact Fraction made from the rate as it is written.

```diff
--- a/toolbelt/money.py
+++ b/toolbelt/money.py
@@ -3,2 +3,3 @@
 from dataclasses import dataclass
+from fractions import Fraction
 
@@ -34,3 +35,4 @@
         """`rate` percent of this amount, rounded half to even."""
-        return Money(round(self.units * (rate / 100)), self.currency)
+        # str: a rate of 8.1 means exactly 8.1, but the float itself is slightly less
+        return Money(round(self.units * Fraction(str(rate)) / 100), self.currency)
```

## query-not-scope

Report: NOT swallows the rest of the query

Cause, in the words of the agent: After NOT the parser read a whole AND chain (both()) instead of a single term (unary()), so 'NOT archived status:open' meant NOT (archived AND status:open). NOT now takes only the next term or parenthesis; 20,000 random queries agree with Python's own not/and/or precedence.

```diff
--- a/toolbelt/query.py
+++ b/toolbelt/query.py
@@ -64,3 +64,3 @@
             self.take()
-            inner = self.both()
+            inner = self.unary()
             return lambda doc: not inner(doc)
```

## ratelimit-polling

Report: A client that polls often is locked out for ever

Cause, in the words of the agent: `_refill` cut the earned tokens to a whole number with int() but still moved the time of the last update to now, so every call less than a second after the previous one threw its fraction of a token away. I removed the int(), so fractions are kept.

```diff
--- a/toolbelt/ratelimit.py
+++ b/toolbelt/ratelimit.py
@@ -16,3 +16,3 @@
         tokens, last = self._buckets.get(key, (self.burst, now))
-        tokens = min(self.burst, tokens + int((now - last) * self.rate))
+        tokens = min(self.burst, tokens + (now - last) * self.rate)
         self._buckets[key] = (tokens, now)
```

## template-empty-loop

Report: Page fails when a list is empty

Cause, in the words of the agent: The `for` branch only moved its read position forward while it rendered items. With no items the loop body was read again as normal text, and its `{% end %}` had no open block; a loop without items now goes through its block once, without looking anything up, just to find the end.

```diff
--- a/toolbelt/template.py
+++ b/toolbelt/template.py
@@ -19,2 +19,4 @@
         raise TemplateError(f"'{name}' is not a valid name")
+    if context is None:  # inside a loop without items, where nothing is shown
+        return ""
     value = context
@@ -61,2 +63,4 @@
                 out += inner
+            if at == start:  # no items: go through the block once, only to find its end
+                at = _block(parts, start, None, nested=True)[1]
         else:
```

## template-private-names

Report: Security: templates can read private attributes

Cause, in the words of the agent: The pattern for valid names (NAME) accepted parts that start with an underscore, so _lookup passed them on to getattr or the dict. Such names are now invalid at every position, which covers value tags, |raw, if, for, dict keys and top-level names.

```diff
--- a/toolbelt/template.py
+++ b/toolbelt/template.py
@@ -9,3 +9,3 @@
 TAG = re.compile(r"\{\{\s*(.+?)\s*\}\}|\{%\s*(.+?)\s*%\}", re.S)
-NAME = re.compile(r"\w+(?:\.\w+)*")
+NAME = re.compile(r"(?!_)\w+(?:\.(?!_)\w+)*")  # no part may start with an underscore
```
