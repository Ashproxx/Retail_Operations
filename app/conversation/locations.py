"""Resolve only authorized locations, preferring longer names over partial matches."""

import re

from app.conversation.taxonomy import key


def resolve_locations(message, stores):
    text = key(message)
    spans = {}
    for sid, name in stores.items():
        for value in {key(sid), key(name)} - {""}:
            for match in re.finditer(r"(?<!\w)" + re.escape(value) + r"(?!\w)", text):
                spans.setdefault(match.span(), set()).add(sid)
    selected = []
    last = 0
    for start, end in sorted(spans, key=lambda span: (span[0], -span[1])):
        if start < last:
            continue
        ids = spans[start, end]
        if len(ids) != 1:
            return None
        if last and not re.fullmatch(r"(?:,|and|versus|vs\.?|&|or|to|with|\s)+", text[last:start]):
            return None
        sid = next(iter(ids))
        if sid not in selected:
            selected.append(sid)
        last = end
    if selected:
        # Never turn an unresolved second location into a one-store comparison.
        prefix = text[: min(spans)[0]]
        suffix = text[last:]
        if re.search(r"(?:,|&|\b(?:and|or|versus|vs\.?))\s*$", prefix) or (
            re.match(r"\s*(?:,|&|and\b|or\b|versus\b|vs\.?)\s*\w+", suffix)
            and not re.match(
                r"\s*(?:,|and\b)\s*(?:units|sales|revenue|stock|inventory|prices?|costs?|profit|returns?|forecast|show|compare|graph|chart|delivery|quantity|orders?)\b",
                suffix,
            )
        ):
            return None
    elif re.search(r"\b(?:at|in|for)\s+(?:store|location)\s+[\w-]+", text) or re.search(
        r"\b(?:at|in)\s+(?!(?:all|the|this|last|my|[0-9]+|stock|each|available)\b)[a-z][\w-]*", text
    ):
        return None
    return selected
