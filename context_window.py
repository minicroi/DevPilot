"""Deduplicate exact line runs in read-only tool feedback without touching the trace."""
from difflib import SequenceMatcher


def compact(messages):
    output = []
    prior = []
    for msg in messages:
        text = msg["content"]
        if msg["role"] != "user" or not text.startswith("工具结果\n"):
            output.append(msg)
            continue
        lines = text.splitlines(keepends=True)
        number = len(prior) + 1
        matches = []
        for source, previous in enumerate(prior, 1):
            for block in SequenceMatcher(None, previous, lines, autojunk=False).get_matching_blocks():
                if block.size >= 4 and len("".join(lines[block.b:block.b+block.size])) >= 120:
                    matches.append((block.b, -block.size, source, block.a))
        cursor = 0
        visible = []
        for start, neg_length, source, offset in sorted(matches):
            if start < cursor:
                continue
            visible.extend(lines[cursor:start])
            visible.append(f"[重复内容见第{source}次工具返回的第{offset+1}至{offset-neg_length}行]\n")
            cursor = start-neg_length
        visible.extend(lines[cursor:])
        # Only point to lines present in the actual transmitted version.
        prior.append(visible)
        output.append(dict(msg, content="".join(visible)))
    return output
