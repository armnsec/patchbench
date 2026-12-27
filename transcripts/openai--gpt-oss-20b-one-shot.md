# openai--gpt-oss-20b-one-shot

## accounts-empty-cache: not solved

**The cache I pass to Accounts is ignored**

Two `Accounts` objects share one store and one cache:

    cache = Cache(size=100, ttl=60)
    a, b = Accounts(store, cache), Accounts(store, cache)

After `a.update(...)`, `b.profile(...)` still returns the old data. The strange part: it works when I put any value into
the cache before I create the two objects.

Agent: (invalid tool call)

Harness: Please continue with a valid tool call. Call `finish` once the bug is fixed.

Failed tests: test_an_empty_cache_is_shared

## accounts-shared-profile: not solved

**Changing a returned profile changes it for everybody**

For one mail we do `profile = accounts.profile("ana@example.com")` and then `profile["tags"].append("vip")`. We never
call `update`. Even so, every later call of `profile()` shows the tag "vip", until the cache entry expires.

**edit_file**
````
new: return dict(found)
old: return found
path: toolbelt/accounts.py
````

<details><summary>result</summary>

````
changed. The existing tests pass.
````
</details>

Failed tests: test_a_profile_is_a_private_copy, test_deeper_values_are_private_too
