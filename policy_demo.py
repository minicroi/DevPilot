"""Runtime policy shared by graph, manual tests and draft application."""
from dataclasses import dataclass, replace
from typing import Optional
import re
from core import safe


@dataclass(frozen=True)
class Rules:
    protected: tuple
    baseline: bool
    require_pass: bool


def parse_rules(text):
    """Parse a separate, user-confirmable constraints field, not arbitrary task text."""
    paths = []
    baseline = require_pass = False
    for part in re.split(r"[，,；;。\n]", text):
        part = part.strip()
        if not part:
            continue
        match = re.fullmatch(r"(?:禁止修改|不要修改|不要改)\s*([\w./-]+)", part)
        if match:
            paths.append(safe(match[1].removesuffix("/")).casefold())
        elif part in ("修改前先跑测试", "先运行测试再修改"):
            baseline = True
        elif part in ("修改后必须通过测试", "测试通过后才能提交"):
            require_pass = True
        else:
            raise ValueError("无法解析，请明确规则后重新确认：" + part)
    if not (paths or baseline or require_pass):
        raise ValueError("缺少约束")
    return Rules(tuple(paths), baseline, require_pass)


@dataclass(frozen=True)
class Monitor:
    rules: Rules
    revision: int = 0
    baseline_done: bool = False
    passed: Optional[int] = None

    def reject(self, action, paths=()):
        if action == "edit":
            if not paths:
                return "缺少修改路径"
            for path in paths:
                name = safe(path).casefold()
                if any(name == p or name.startswith(p + "/") for p in self.rules.protected):
                    return "禁止修改 " + path
            if self.rules.baseline and not self.baseline_done:
                return "请先运行原版测试"
        if action in ("finish", "apply") and self.revision and self.rules.require_pass:
            if self.passed != self.revision:
                return "当前版本尚未通过测试"
        return None

    # Only the host reports committed changes and observed test outcomes.
    def changed(self):
        return replace(self, revision=self.revision+1, passed=None)

    def tested(self, revision, result):
        if revision != self.revision:
            return self
        valid = result in ("pass", "fail")  # nonempty, completed test run
        return replace(self, baseline_done=self.baseline_done or (revision == 0 and valid),
                       passed=revision if result == "pass" else None)


def outcome(log):
    counts = re.search(r"(?m)^Ran ([1-9]\d*) tests? in ",log)
    if not counts:
        return "error"
    skipped = re.search(r"(?m)^OK \(.*skipped=(\d+)",log)
    if skipped and int(skipped[1]) >= int(counts[1]):
        return "error"
    if log.startswith("退出码 0\n") and re.search(r"(?m)^OK(?: \(.*\))?\s*$", log):
        return "pass"
    return "fail" if log.startswith("退出码 1\n") and "FAILED (" in log else "error"


if __name__ == "__main__":
    m = Monitor(parse_rules("不要修改 tests/，修改前先跑测试，修改后必须通过测试"))
    print(m.rules)
    for action, path in [("edit","tests/test_api.py"), ("edit","service.py"),
                         ("test","fail"), ("edit","service.py"), ("test","pass"),
                         ("edit","service.py"), ("apply",""), ("test","pass"), ("finish",""), ("apply","")]:
        reason = m.reject(action, [path])
        if not reason:
            if action == "edit":
                m = m.changed()
            elif action == "test":
                m = m.tested(m.revision, path)
        print(action, path, reason or "允许", "版本", m.revision, "通过版本", m.passed)


def completion_error(monitor, patch, action):
    """Both graph finish and explicit user approval check the same revision."""
    if monitor is None:
        return "缺少草稿验证记录，请重新生成草稿。" if patch else None
    reason = monitor.reject(action)
    if reason:
        return reason
    if any(name.endswith(".py") for name in patch) and (
            monitor.revision < 1 or monitor.passed != monitor.revision):
        return "当前 Python 草稿尚未通过测试，请先测试当前版本。"
