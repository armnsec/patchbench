"""Describe the difference between two JSON values and apply it elsewhere (a subset of RFC 6902)."""
import copy


class PatchError(ValueError):
    pass


def _escape(key):
    return key.replace("~", "~0").replace("/", "~1")


def _unescape(part):
    return part.replace("~1", "/").replace("~0", "~")


def diff(old, new, path=""):
    """List of operations that turn `old` into `new`."""
    if type(old) is type(new) is dict:
        ops = [{"op": "remove", "path": f"{path}/{_escape(k)}"} for k in sorted(old.keys() - new.keys())]
        for k in sorted(old.keys() & new.keys()):
            ops += diff(old[k], new[k], f"{path}/{_escape(k)}")
        return ops + [{"op": "add", "path": f"{path}/{_escape(k)}", "value": new[k]} for k in sorted(new.keys() - old.keys())]
    if type(old) is type(new) is list:
        common = min(len(old), len(new))
        ops = [op for i in range(common) for op in diff(old[i], new[i], f"{path}/{i}")]
        ops += [{"op": "remove", "path": f"{path}/{i}"} for i in reversed(range(common, len(old)))]
        return ops + [{"op": "add", "path": f"{path}/-", "value": v} for v in new[common:]]
    return [] if type(old) is type(new) and old == new else [{"op": "replace", "path": path, "value": new}]


def _index(text, limit):
    if not text.isdecimal() or (text != "0" and text[0] == "0") or int(text) >= limit:
        raise PatchError(f"bad list position '{text}'")
    return int(text)


def apply(doc, patch):
    """Return a changed copy of `doc`. The original is never modified, also when an operation fails."""
    doc = copy.deepcopy(doc)
    for op in patch:
        kind, path = op["op"], op["path"]
        if path == "":
            if kind not in ("replace", "add"):
                raise PatchError("only add and replace work on the whole document")
            doc = copy.deepcopy(op["value"])
            continue
        *parents, last = [_unescape(p) for p in path.split("/")[1:]]
        node = doc
        try:
            for part in parents:
                node = node[_index(part, len(node))] if isinstance(node, list) else node[part]
        except (KeyError, TypeError):
            raise PatchError(f"path '{path}' does not exist") from None
        if isinstance(node, list):
            if kind == "add":
                node.insert(len(node) if last == "-" else _index(last, len(node) + 1), copy.deepcopy(op["value"]))
                continue
            last = _index(last, len(node))
        elif not isinstance(node, dict) or (kind != "add" and last not in node):
            raise PatchError(f"path '{path}' does not exist")
        if kind == "remove":
            del node[last]
        elif kind in ("add", "replace"):
            node[last] = copy.deepcopy(op["value"])
        else:
            raise PatchError(f"unknown operation '{kind}'")
    return doc
