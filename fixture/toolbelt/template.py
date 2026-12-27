"""Tiny HTML templates:  {{ user.name }}  {% if user.admin %} ... {% end %}  {% for x in items %} ... {% end %}

Values are escaped, so user input cannot become markup. `{{ value|raw }}` switches that off for trusted HTML.
Names that start with an underscore are private and never reachable from a template.
"""
import re
from html import escape

TAG = re.compile(r"\{\{\s*(.+?)\s*\}\}|\{%\s*(.+?)\s*%\}", re.S)
NAME = re.compile(r"[A-Za-z]\w*(?:\.[A-Za-z0-9]\w*)*")


class TemplateError(ValueError):
    pass


def _lookup(name, context):
    if not NAME.fullmatch(name):
        raise TemplateError(f"'{name}' is not a valid name")
    value = context
    for part in name.split("."):
        if isinstance(value, dict):
            value = value.get(part, "")
        elif isinstance(value, (list, tuple)) and part.isdigit():
            value = value[int(part)] if int(part) < len(value) else ""
        else:
            value = getattr(value, part, "")
    return value


def render(template, context):
    out, end = _block(TAG.split(template), 0, context, nested=False)
    return "".join(out)


def _block(parts, at, context, nested):
    """parts = [text, value tag, block tag, text, ...]. Returns (output, position after the closing tag)."""
    out = [parts[at]]
    while at + 1 < len(parts):
        value, tag = parts[at + 1], parts[at + 2]
        at += 3
        if value is not None:
            name, _, mode = value.partition("|")
            if mode not in ("", "raw"):
                raise TemplateError(f"unknown filter '{mode}'")
            text = str(_lookup(name.strip(), context))
            out.append(text if mode == "raw" else escape(text, quote=True))
        elif tag == "end":
            if not nested:
                raise TemplateError("'end' without a block")
            return out, at
        elif m := re.fullmatch(r"if\s+(not\s+)?(\S+)", tag):
            inner, after = _block(parts, at, context, nested=True)
            if bool(_lookup(m[2], context)) != bool(m[1]):
                out += inner
            at = after
        elif m := re.fullmatch(r"for\s+([A-Za-z]\w*)\s+in\s+(\S+)", tag):
            items, after = list(_lookup(m[2], context) or []), None
            for item in items or [""]:  # walk the block once for an empty list too, to find its end
                inner, after = _block(parts, at, {**context, m[1]: item}, nested=True)
                if items:
                    out += inner
            at = after
        else:
            raise TemplateError(f"unknown tag '{tag}'")
        out.append(parts[at])
    if nested:
        raise TemplateError("a block is never closed")
    return out, at
