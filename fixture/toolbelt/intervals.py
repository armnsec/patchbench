"""Time spans as (start, end) pairs. The end is not part of the span."""


def merge(spans):
    """Join spans that overlap or touch. Empty spans disappear."""
    out = []
    for start, end in sorted(spans):
        if start > end:
            raise ValueError(f"span ({start}, {end}) runs backwards")
        if start == end:
            continue
        if out and start <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], end))
        else:
            out.append((start, end))
    return out


def subtract(spans, holes):
    """What is left of `spans` after cutting out `holes`."""
    out, holes = [], merge(holes)
    for start, end in merge(spans):
        for hole_start, hole_end in holes:
            if hole_end <= start or hole_start >= end:
                continue
            if hole_start > start:
                out.append((start, hole_start))
            start = max(start, hole_end)
        if start < end:
            out.append((start, end))
    return out


def free_slots(busy, start, end, minimum):
    """Gaps of at least `minimum` between `start` and `end`."""
    return [(a, b) for a, b in subtract([(start, end)], busy) if b - a >= minimum]
