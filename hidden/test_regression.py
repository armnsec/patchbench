"""Hidden from the agent and run for every task: a fix must not break any other promise of the library.

Most of these tests were added because `python -m patchbench mutate` showed damage that nothing else noticed.
"""
import inspect
import io
import stat
import zipfile
from datetime import datetime

import pytest

from toolbelt.accounts import AccountError, Accounts
from toolbelt.archive import UnsafeArchive, safe_extract
from toolbelt.cache import Cache
from toolbelt.cron import Cron
from toolbelt.deps import install_order
from toolbelt.events import Bus
from toolbelt.intervals import merge
from toolbelt.jsonpatch import apply, diff
from toolbelt.money import Money
from toolbelt.query import QueryError, compile_query
from toolbelt.ratelimit import RateLimiter
from toolbelt.template import TemplateError, render


# ---------- accounts ----------

def test_accounts_defaults():
    accounts = Accounts()
    assert (accounts.cache.size, accounts.cache.ttl) == (1000, 300)
    assert [accounts.may_try_login("Ana@Example.com ") for _ in range(6)] == [True] * 5 + [False]
    assert accounts.may_try_login("bo@example.com")
    strict = Accounts(logins=RateLimiter(rate=1, burst=1))
    assert [strict.may_try_login("ana@example.com") for _ in range(2)] == [True, False]


def test_accounts_unknown_address():
    accounts = Accounts()
    with pytest.raises(AccountError):
        accounts.profile("nobody@example.com")
    with pytest.raises(AccountError):
        accounts.update("nobody@example.com", name="x")
    assert accounts.store.scan() == []


def test_accounts_announce_changes():
    seen, accounts = [], Accounts()
    for topic in ("account.created", "account.changing", "account.changed"):
        accounts.bus.on(topic, lambda event, payload: seen.append((event, payload)))
    accounts.create("ana@example.com", "Ana")
    accounts.update("ana@example.com", name="Ana B.")
    change = {"email": "ana@example.com", "name": "Ana B."}
    assert seen == [("account.created", "ana@example.com"), ("account.changing", change), ("account.changed", change)]


def test_accounts_can_be_refused_inside_another_event():
    def refuse(event, payload):
        raise ValueError("no")
    accounts = Accounts()
    accounts.create("ana@example.com", "Ana")
    accounts.bus.on("account.changing", refuse)
    accounts.bus.on("rename", lambda event, name: accounts.update("ana@example.com", name=name))
    with pytest.raises(ExceptionGroup):
        accounts.bus.emit("rename", "Rude")
    assert accounts.profile("ana@example.com")["name"] == "Ana"


# ---------- archive ----------

def zipped(*names, link=None):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        for name in names:
            z.writestr(name, "" if name.endswith("/") else "text")
        if link:
            entry = zipfile.ZipInfo(link)
            entry.create_system, entry.external_attr = 3, (stat.S_IFLNK | 0o777) << 16
            z.writestr(entry, "/etc/passwd")
    return data


def test_archive_returns_the_files_and_makes_folders(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for _ in range(2):  # a second time into the same folder
        written = safe_extract(zipped("deep/er/", "a/b.txt", "c.txt"), "out")
        assert [p.resolve() for p in written] == [(tmp_path / "out" / n).resolve() for n in ("a/b.txt", "c.txt")]
    assert (tmp_path / "out/deep/er").is_dir() and (tmp_path / "out/c.txt").read_text() == "text"


def test_archive_limits(tmp_path):
    limits = inspect.signature(safe_extract).parameters
    assert (limits["max_bytes"].default, limits["max_files"].default) == (100_000_000, 10_000)
    assert len(safe_extract(zipped("a", "b"), tmp_path / "ok", max_bytes=8, max_files=2)) == 2
    for limit in ({"max_files": 1}, {"max_bytes": 7}):
        with pytest.raises(UnsafeArchive):
            safe_extract(zipped("a", "b"), tmp_path / "bad", **limit)
    with pytest.raises(UnsafeArchive):
        safe_extract(zipped("a", link="b"), tmp_path / "bad")
    assert not list((tmp_path / "bad").rglob("*"))


# ---------- cache, cron, deps ----------

@pytest.mark.parametrize("use", [lambda c: c.get("a"), lambda c: c.put("a", 1)])
def test_cache_drops_the_entry_that_was_not_used(use):
    cache = Cache(size=2, ttl=10)
    cache.put("a", 1)
    cache.put("b", 2)
    use(cache)
    cache.put("c", 3)
    assert cache.get("a") == 1 and cache.get("b") is None


def test_cron_finds_the_very_next_time():
    assert Cron("* * * * *").next_after(datetime(2026, 1, 1, 0, 0, 30)) == datetime(2026, 1, 1, 0, 1)
    assert Cron("0 0 2 1 *").next_after(datetime(2026, 1, 1)) == datetime(2026, 1, 2)
    for hour in range(24):
        assert Cron("0 3 * * *").next_after(datetime(2026, 1, 1, hour, 30)) == datetime(2026, 1, 1 if hour < 3 else 2, 3)


def test_cron_field_limits():
    with pytest.raises(ValueError, match="five fields"):
        Cron("* * *")
    for good in ("0 0 1 1 0", "59 23 31 12 7", "0 0 1 JAN SUN"):
        Cron(good)
    for bad in ("60 * * * *", "* 24 * * *", "* * 0 * *", "* * 32 * *", "* * * 0 *", "* * * 13 *", "* * * * 8", "* * * *"):
        with pytest.raises(ValueError):
            Cron(bad)
    sunday = datetime(2026, 3, 1)
    assert Cron("0 0 * * 0").matches(sunday) and Cron("0 0 * * 7").matches(sunday) and not Cron("0 0 * * 1").matches(sunday)
    assert Cron("0 0 * 1 *").matches(datetime(2026, 1, 9)) and Cron("0 0 * * *").matches(datetime(2026, 1, 9))


def test_deps_equals_come_in_alphabetical_order():
    assert install_order({"c": [], "b": [], "a": [], "app": ["c", "a"]}) == ["a", "b", "c", "app"]


# ---------- events, intervals, jsonpatch ----------

def test_events_order_and_errors():
    seen, bus = [], Bus()
    bus.on("x", lambda e, p: seen.append("on"))
    bus.once("x", lambda e, p: seen.append("once"))
    bus.once("x", lambda e, p: seen.append("first"), priority=1)
    bus.on("x", lambda e, p: 1 / 0)
    bus.on("x", lambda e, p: {}["missing"])
    bus.on("x", lambda e, p: seen.append("last"))
    with pytest.raises(ExceptionGroup) as e:
        bus.emit("x")
    assert seen == ["first", "on", "once", "last"] and [type(x) for x in e.value.exceptions] == [ZeroDivisionError, KeyError]


def test_intervals_odd_spans():
    assert merge([(4, 4)]) == [] and merge([(1, 2), (2, 2), (5, 6)]) == [(1, 2), (5, 6)]
    with pytest.raises(ValueError):
        merge([(5, 3)])


def test_jsonpatch_same_and_shorter():
    value = {"a": [1, {"b": None}], "c": "x"}
    assert diff(value, value) == [] and apply([1, 2, 3], diff([1, 2, 3], [1])) == [1]


# ---------- money, query, template ----------

def test_money_weights():
    assert [m.units for m in Money(100, "USD").split([1])] == [100] and [m.units for m in Money(7, "USD").split([0, 1])] == [0, 7]
    for weights in ([0, 0], [-1, 2], []):
        with pytest.raises(ValueError):
            Money(100, "USD").split(weights)


@pytest.mark.parametrize("query", ["NOT", "red OR", "red AND", "( )", "(red", "red)"])
def test_query_errors(query):
    with pytest.raises(QueryError):
        compile_query(query)


def test_template_escapes_and_complains():
    assert render("{{ a }}{{ a|raw }}", {"a": "\"'<&"}) == "&quot;&#x27;&lt;&amp;\"'<&"
    for bad in ("{{ a|upper }}", "{% end %}", "{% if a %}", "{% fly %}"):
        with pytest.raises(TemplateError):
            render(bad, {"a": 1})


def test_template_missing_values_are_empty():
    assert render("[{{ users.1 }}{{ users.name }}{{ nobody }}]{{ users.0 }}", {"users": ["Ana"]}) == "[]Ana"
