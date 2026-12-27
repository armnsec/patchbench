"""A small search language:  status:open (invoice OR "credit note") NOT archived

The operators are written in capitals. NOT binds strongest, then AND, then OR. Two terms next to each other mean AND.
"""
import re

TOKEN = re.compile(r'\s*(?:(?P<paren>[()])|(?P<field>\w+):(?:"(?P<fq>[^"]*)"|(?P<fv>[^\s()"]+))|"(?P<quoted>[^"]*)"|(?P<word>[^\s()"]+))')


class QueryError(ValueError):
    pass


def _tokens(text):
    out, at = [], 0
    text = text.rstrip()
    while at < len(text):
        m = TOKEN.match(text, at)
        if not m:
            raise QueryError(f"cannot read the query at position {at}")
        at = m.end()
        if m["paren"]:
            out.append((m["paren"], None))
        elif m["field"]:
            out.append(("field", (m["field"], (m["fq"] if m["fq"] is not None else m["fv"]).lower())))
        elif m["quoted"] is not None:
            out.append(("text", m["quoted"].lower()))
        elif m["word"] in ("AND", "OR", "NOT"):
            out.append((m["word"], None))
        else:
            out.append(("text", m["word"].lower()))
    return out


class _Parser:
    def __init__(self, tokens):
        self.tokens, self.at = tokens, 0

    def peek(self):
        return self.tokens[self.at][0] if self.at < len(self.tokens) else None

    def take(self):
        self.at += 1
        return self.tokens[self.at - 1]

    def either(self):
        parts = [self.both()]
        while self.peek() == "OR":
            self.take()
            parts.append(self.both())
        return parts[0] if len(parts) == 1 else lambda doc: any(p(doc) for p in parts)

    def both(self):
        parts = [self.unary()]
        while self.peek() not in (None, "OR", ")"):
            if self.peek() == "AND":
                self.take()
            parts.append(self.unary())
        return parts[0] if len(parts) == 1 else lambda doc: all(p(doc) for p in parts)

    def unary(self):
        kind = self.peek()
        if kind == "NOT":
            self.take()
            inner = self.unary()
            return lambda doc: not inner(doc)
        if kind == "(":
            self.take()
            inner = self.either()
            if self.peek() != ")":
                raise QueryError("missing closing parenthesis")
            self.take()
            return inner
        if kind == "field":
            name, value = self.take()[1]
            return lambda doc: str(doc.get(name, "")).lower() == value
        if kind == "text":
            value = self.take()[1]
            return lambda doc: any(value in str(v).lower() for v in doc.values())
        raise QueryError(f"expected a search term, found {kind or 'the end'}")


def compile_query(text):
    """Turn a query into a function that says whether a document (a dict) matches. An empty query matches all."""
    parser = _Parser(_tokens(text))
    if not parser.tokens:
        return lambda doc: True
    test = parser.either()
    if parser.peek() is not None:
        raise QueryError("unexpected closing parenthesis")
    return test
