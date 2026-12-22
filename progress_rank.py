"""A lexicographic rank at successive entries to plan, independent of call count."""
from dataclasses import dataclass, replace

MAX_REVISIONS = 2
RECOVERY = 2


@dataclass(frozen=True)
class Progress:
    edits_left: int
    lines: int
    seen: frozenset = frozenset()
    tested: bool = False
    recovery: int = RECOVERY

    @property
    def rank(self):
        return (self.edits_left, self.lines - len(self.seen) + int(not self.tested),
                self.recovery)

    def advance(self, *, new_lines=None, evidence=(), tested=False):
        if new_lines is not None:
            if self.edits_left <= 0:
                return None
            nxt = Progress(self.edits_left - 1, new_lines)
        else:
            nxt = replace(self, seen=self.seen.union(evidence), tested=self.tested or tested)
            if nxt.rank[1] < 0:
                raise ValueError("证据超出当前版本范围")
            if nxt.rank[1] < self.rank[1]:
                nxt = replace(nxt, recovery=RECOVERY)
            elif self.recovery:
                nxt = replace(nxt, recovery=self.recovery - 1)
            else:
                return None
        if not nxt.rank < self.rank:
            raise RuntimeError("返回 plan 前排名未下降")
        return nxt
