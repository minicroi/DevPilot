"""A lexicographic rank at successive entries to plan, independent of call count."""
from dataclasses import dataclass, replace

MAX_REVISIONS = 2
MAX_ASKS = 3
RECOVERY = 2


@dataclass(frozen=True)
class Progress:
    edits_left: int
    lines: int
    seen: frozenset = frozenset()
    tested: bool = False
    recovery: int = RECOVERY
    asks_left: int = MAX_ASKS

    @property
    def rank(self):
        return (self.asks_left, self.edits_left, self.lines - len(self.seen) + int(not self.tested),
                self.recovery)

    def advance(self, *, new_lines=None, evidence=(), tested=False, asked=False):
        if asked:
            if not self.asks_left:
                return None
            nxt = replace(self, asks_left=self.asks_left-1)
        elif new_lines is not None:
            if self.edits_left <= 0:
                return None
            nxt = Progress(self.edits_left - 1, new_lines, asks_left=self.asks_left)
        else:
            nxt = replace(self, seen=self.seen.union(evidence), tested=self.tested or tested)
            if nxt.rank[2] < 0:
                raise ValueError("证据超出当前版本范围")
            if nxt.rank[2] < self.rank[2]:
                nxt = replace(nxt, recovery=RECOVERY)
            elif self.recovery:
                nxt = replace(nxt, recovery=self.recovery - 1)
            else:
                return None
        if not nxt.rank < self.rank:
            raise RuntimeError("返回 plan 前排名未下降")
        return nxt
