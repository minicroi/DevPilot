"""Small exhaustive instance of the runtime rank. No model or API needed."""
from itertools import combinations
from progress_rank import Progress, MAX_REVISIONS


def check(bound=3):
    # Each version has 0..bound lines. Abstract their identities to integers.
    todo = [Progress(edits, n, tested=readonly) for readonly, edits in
            [(True, 0), (False, MAX_REVISIONS)] for n in range(bound + 1)]
    seen = set(todo)
    edges = stops = 0
    while todo:
        state = todo.pop()
        events = [dict(tested=True)]
        if state.asks_left:
            events.append(dict(asked=True))
        if state.edits_left:
            events.extend(dict(new_lines=n) for n in range(bound+1))
        # Empty evidence also models every denied, erroneous or ineffective action.
        for size in range(state.lines+1):
            events.extend(dict(evidence=ids) for ids in combinations(range(state.lines),size))
        for event in events:
            target = state.advance(**event)
            if target is None:
                stops += 1
                continue
            if min(target.rank) < 0 or not target.rank < state.rank:
                raise AssertionError((state,event,target))
            edges += 1
            if target not in seen:
                seen.add(target)
                todo.append(target)
    return len(seen), edges, stops


if __name__ == "__main__":
    print("每版 0–3 行，状态 %d，严格下降转移 %d，停止分支 %d" % check())
