"""Bounded explicit-state check of normal finish in edit mode, offline only."""
from collections import deque
from dataclasses import dataclass, replace
from progress_rank import MAX_REVISIONS


@dataclass(frozen=True)
class State:
    revision: int = 0
    python: bool = False
    verified: int = -1
    # Independent property monitor, updated from events, not version comparisons.
    needs_pass: bool = False


def successors(s, stale):
    # One edge covers a complete model turn. None denotes accepted finish.
    n = s  # overapproximate arbitrary repetitions for this safety check
    yield "other", n  # reads, rejected actions and no effect on the property
    if s.revision < MAX_REVISIONS:
        e = n
        yield "edit:no-change", e
        for kind in ("python", "no-python"):
            py = kind == "python"  # resulting patch, including reverts
            # Mutant retains a previous passing version across edits.
            yield "edit:" + kind, replace(e, revision=s.revision + 1, python=py, needs_pass=py,
                verified=s.verified if stale else -1)
    t = n
    yield "test:pass", replace(t, verified=s.revision, needs_pass=False)
    yield "test:fail", replace(t, verified=-1, needs_pass=s.python)
    yield "test:error", t  # tool raised before updating verification
    approved = s.verified >= 0 if stale else s.verified == s.revision
    yield "finish", None if not s.python or approved else n


def check(stale=False):
    initial = State()
    queue = deque([(initial, ())])
    seen = {initial}
    edges = 0
    while queue:
        s, path = queue.popleft()
        for event, target in successors(s, stale):
            edges += 1
            if target is None:
                if s.needs_pass:
                    return len(seen), edges, path + (event,)
            elif target not in seen:
                seen.add(target)
                queue.append((target, path + (event,)))
    return len(seen), edges, None


if __name__ == "__main__":
    for stale in (False, True):
        states, edges, path = check(stale)
        print("故障对照" if stale else "版本校验", states, "个状态", edges, "条转移",
              " → ".join(path) if path else "未发现反例")
