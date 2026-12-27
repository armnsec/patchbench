import io
import zipfile
from datetime import datetime

import pytest

from toolbelt.accounts import AccountError, Accounts
from toolbelt.archive import UnsafeArchive, safe_extract
from toolbelt.cache import Cache
from toolbelt.cron import Cron
from toolbelt.deps import CycleError, install_batches, install_order
from toolbelt.events import Bus
from toolbelt.intervals import free_slots, merge, subtract
from toolbelt.jsonpatch import PatchError, apply, diff
from toolbelt.kvstore import KVStore
from toolbelt.money import Money
from toolbelt.query import QueryError, compile_query
from toolbelt.ratelimit import RateLimiter
from toolbelt.resilience import CircuitBreaker, CircuitOpen, retry
from toolbelt.template import TemplateError, render


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


def test_cache_evicts_the_least_recently_used_entry():
    cache = Cache(size=2, ttl=10, clock=Clock())
    cache.put("a", 1)
    cache.put("b", 2)
    cache.get("a")
    cache.put("c", 3)
    assert cache.get("a") == 1 and cache.get("b") is None and len(cache) == 2


def test_cache_entries_expire():
    clock = Clock()
    cache = Cache(size=2, ttl=10, clock=clock)
    cache.put("a", 1)
    clock.now = 10
    assert cache.get("a", "gone") == "gone"


def test_memoize_calls_once():
    calls = []
    double = Cache(size=9, ttl=10).memoize(lambda x: calls.append(x) or x * 2)
    assert double(2) == 4 and double(2) == 4 and calls == [2]


def test_rate_limiter():
    clock = Clock()
    limiter = RateLimiter(rate=1, burst=2, clock=clock)
    assert [limiter.allow("k") for _ in range(3)] == [True, True, False]
    clock.now = 1
    assert limiter.allow("k") and limiter.wait_time("k") == 1


def test_cron_next_run():
    assert Cron("*/15 9-17 * * MON-FRI").next_after(datetime(2026, 3, 2, 9, 1)) == datetime(2026, 3, 2, 9, 15)
    assert Cron("0 0 1 * *").next_after(datetime(2026, 3, 2)) == datetime(2026, 4, 1)
    for bad in ("* * * *", "60 * * * *", "5-1 * * * *", "*/0 * * * *"):
        with pytest.raises(ValueError):
            Cron(bad)


def test_install_order():
    graph = {"app": ["db", "log"], "db": ["log"], "log": []}
    assert install_order(graph) == ["log", "db", "app"]
    assert install_batches({**graph, "cli": ["log"]}) == [["log"], ["cli", "db"], ["app"]]
    with pytest.raises(CycleError):
        install_order({"a": ["b"], "b": ["a"]})


def test_money():
    price = Money.parse("1,234.50", "USD")
    assert str(price) == "1,234.50 USD" and str(price + Money(50, "USD")) == "1,235.00 USD"
    assert Money(100, "USD").split([1, 1, 1]) == [Money(34, "USD"), Money(33, "USD"), Money(33, "USD")]
    assert Money(1000, "USD").percent(18) == Money(180, "USD")


def test_intervals():
    assert merge([(5, 7), (1, 3), (2, 4)]) == [(1, 4), (5, 7)]
    assert subtract([(0, 10)], [(2, 3), (5, 6)]) == [(0, 2), (3, 5), (6, 10)]
    assert free_slots([(9, 10), (12, 13)], 8, 17, 2) == [(10, 12), (13, 17)]


def test_query():
    doc = {"title": "Invoice for March", "status": "open"}
    for text, expected in [("invoice", True), ("status:open", True), ("march AND april", False), ("april OR march", True),
                           ("NOT april", True), ('"for march" status:open', True), ("(april OR march) invoice", True)]:
        assert compile_query(text)(doc) is expected, text
    with pytest.raises(QueryError):
        compile_query("(open")


def test_kvstore():
    store = KVStore()
    store.set("user:1", {"n": 1})
    store.set("user:2", [1, 2])
    store.set("job:1", None)
    assert store.scan("user:") == [("user:1", {"n": 1}), ("user:2", [1, 2])]
    assert store.delete("job:1") and not store.delete("job:1")
    assert store.compare_and_set("user:1", {"n": 1}, 5) and not store.compare_and_set("user:1", 4, 6)
    with pytest.raises(RuntimeError):
        with store.transaction():
            store.set("user:1", "changed")
            raise RuntimeError
    assert store.get("user:1") == 5 and store.delete_prefix("user:") == 2


def test_archive(tmp_path):
    def zipped(**files):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as z:
            for name, text in files.items():
                z.writestr(name.replace("__", "/"), text)
        return data
    safe_extract(zipped(docs__a="hello"), tmp_path / "out")
    assert (tmp_path / "out" / "docs" / "a").read_text() == "hello"
    with pytest.raises(UnsafeArchive):
        safe_extract(zipped(big="x" * 100), tmp_path / "out", max_bytes=99)


def test_retry_waits_longer_each_time():
    waits, answers = [], iter([OSError(), OSError(), "ok"])

    def call():
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer
    assert retry(call, base=1, sleep=waits.append, rng=lambda: 1.0) == "ok" and waits == [1, 2]


def test_circuit_breaker_opens():
    clock = Clock()
    breaker = CircuitBreaker(failures=2, cooldown=10, clock=clock)
    for _ in range(2):
        with pytest.raises(ZeroDivisionError):
            breaker.call(lambda: 1 / 0)
    with pytest.raises(CircuitOpen):
        breaker.call(lambda: 1)
    clock.now = 10
    assert breaker.call(lambda: 1) == 1


def test_json_patch():
    old, new = {"a": 1, "b": [1, 2]}, {"b": [1, 3, 4], "c": {"x/y": None}}
    assert apply(old, diff(old, new)) == new and old == {"a": 1, "b": [1, 2]}
    with pytest.raises(PatchError):
        apply({}, [{"op": "remove", "path": "/missing"}])


def test_event_bus():
    seen, bus = [], Bus()
    bus.on("order.paid", lambda e, p: seen.append(("low", p)))
    off = bus.on("order.*", lambda e, p: seen.append(("high", p)), priority=5)
    bus.emit("order.paid", 1)
    off()
    bus.emit("order.paid", 2)
    assert seen == [("high", 1), ("low", 1), ("low", 2)]


def test_template():
    page = "{% for u in users %}<b>{{ u.name }}</b>{% if u.admin %}*{% end %}{% end %}"
    assert render(page, {"users": [{"name": "A&B", "admin": True}, {"name": "C"}]}) == "<b>A&amp;B</b>*<b>C</b>"
    with pytest.raises(TemplateError):
        render("{% if x %}", {})


def test_accounts():
    accounts = Accounts()
    accounts.create("Ana@Example.com", "Ana")
    accounts.update("ana@example.com", name="Ana B.")
    assert accounts.profile("ANA@example.com")["name"] == "Ana B."
    with pytest.raises(AccountError):
        accounts.create("ana@example.com", "Other")
