"""Key-value store on SQLite with nested transactions."""
import json
import sqlite3
from contextlib import contextmanager


class KVStore:
    def __init__(self, path=":memory:"):
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.execute("CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        self.depth = 0

    @contextmanager
    def transaction(self):
        """All or nothing. Transactions can be nested: a failed inner one undoes only its own changes."""
        name = f"level_{self.depth}"
        self.db.execute(f"SAVEPOINT {name}")
        self.depth += 1
        try:
            yield self
        except BaseException:
            self.db.execute(f"ROLLBACK TO {name}")
            raise
        finally:
            self.depth -= 1
            self.db.execute(f"RELEASE {name}")

    def set(self, key, value):
        self.db.execute("INSERT INTO kv VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                        (key, json.dumps(value)))

    def get(self, key, default=None):
        row = self.db.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def delete(self, key):
        return self.db.execute("DELETE FROM kv WHERE key = ?", (key,)).rowcount == 1

    def compare_and_set(self, key, expected, value):
        """Write only if the stored value still equals `expected`. A missing key counts as None."""
        with self.transaction():
            if self.get(key) != expected:
                return False
            self.set(key, value)
            return True

    @staticmethod
    def _starts_with(prefix):
        # GLOB is case-sensitive; its special characters are made harmless by wrapping them in brackets
        return "".join(f"[{c}]" if c in "*?[" else c for c in prefix) + "*"

    def scan(self, prefix=""):
        """All (key, value) pairs whose key starts with exactly this text, in key order."""
        rows = self.db.execute("SELECT key, value FROM kv WHERE key GLOB ? ORDER BY key", (self._starts_with(prefix),))
        return [(k, json.loads(v)) for k, v in rows]

    def delete_prefix(self, prefix):
        """Delete every key that starts with exactly this text and return how many there were."""
        return self.db.execute("DELETE FROM kv WHERE key GLOB ?", (self._starts_with(prefix),)).rowcount
