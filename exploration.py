"""Per-task diagnostics only. Never changes prompts or graph transitions."""
from bisect import bisect_right
from dataclasses import dataclass
from typing import Tuple

PROTOCOL = (
    "每轮先评估已有证据，再选择动作。所有动作（包括 finish）严格按以下顺序输出 JSON 字段："
    "confidence → missing_information → action → 动作参数。前三个字段必填。\n"
    "1. confidence：0 到 1 的数字。仅以本次任务最初的用户问题（question）为标准，"
    "评估只凭已有证据立即作答，答案正确且完整的把握。不要计入未来可能得到的结果，"
    "不要根据动作类型或动作成功率打分。示例分值只展示格式。\n"
    '2. missing_information：只写可能实质影响原问题答案正确性或完整性的关键缺口，最多 200 字。'
    '用户未要求的扩展知识不算缺口，不因此降分。无缺口时必须返回空字符串 ""。\n'
    "3. 最后根据以上评估选择 action，再填写该动作的参数。"
)
LEVELS = ("强烈倾向结束","倾向结束","谨慎探索","正常探索","积极探索")


@dataclass(frozen=True)
class ExplorationConfig:
    mode: str = "observe"
    budget: int = 24_000
    thresholds: Tuple[float, ...] = (.10, .25, .50, .75)
    low_confidence: float = .45
    tight_budget: float = .80

    def __post_init__(self):
        if self.mode != "observe":
            raise ValueError("未知的探索模式")
        if type(self.budget) is not int or not 1 <= self.budget <= 10**9:
            raise ValueError("Token 预算应为 1 到 10 亿的整数")
        cuts = (0, *self.thresholds, 1)
        if len(self.thresholds) != 4 or not all(a < b for a,b in zip(cuts,cuts[1:])):
            raise ValueError("探索阈值须在 0 和 1 之间且严格递增")
        if not (0 <= self.low_confidence <= 1 and 0 <= self.tight_budget <= 1):
            raise ValueError("置信度与预算阈值应在 0 到 1 之间")

    @classmethod
    def from_request(cls, data):
        return cls(budget=data.get("token_budget",cls.budget))


def encouragement(confidence, fraction):
    return (1-confidence) * (1-fraction)


def tokens_used(usage):
    if not isinstance(usage,dict):
        return None
    parts = [usage.get(k) for k in ("prompt_tokens","completion_tokens")]
    if all(type(n) is int and n >= 0 for n in parts):
        return sum(parts)
    total = usage.get("total_tokens")
    return total if type(total) is int and total >= 0 else None


class Exploration:
    """One instance per sequential graph invocation, never shared across tasks."""
    def __init__(self, config):
        self.config = config
        self.used = 0
        self.complete = True

    def record(self, trace, number, action, usage):
        cfg = self.config
        spent = tokens_used(usage)
        if spent is None:
            self.complete = False
        else:
            self.used += spent
        fraction = min(1., self.used / cfg.budget) if self.complete else None
        confidence = action.get("confidence")
        gap = action.get("missing_information","")
        metadata = {}
        issues = []
        if type(confidence) not in (int,float) or not 0 <= confidence <= 1:
            confidence = None
            issues.append("置信度缺失或无效")
        else:
            metadata["confidence"] = confidence
        if not isinstance(gap,str):
            gap = ""
            issues.append("信息缺口格式无效")
        elif "missing_information" not in action:
            issues.append("信息缺口字段缺失")
        metadata["missing_information"] = gap.strip()[:200]
        if not self.complete:
            issues.append("累计用量不完整")
        score = None
        focused = False
        label = "正常探索"
        if confidence is not None and fraction is not None:
            score = encouragement(confidence, fraction)
            label = LEVELS[bisect_right(cfg.thresholds,round(score,12))]
            focused = confidence < cfg.low_confidence and fraction >= cfg.tight_budget
        event = trace.add("置信度记录", 轮次=number, 模式=cfg.mode, 动作=action.get("action"),
                          置信度=confidence, 信息缺口=metadata["missing_information"], 本轮Token=spent,
                          累计已知Token=self.used, Token预算=cfg.budget, 预算比例=fraction,
                          探索鼓励度=score, 映射等级=label, 聚焦关键证据=focused,
                          提示说明="；".join(issues))
        if issues:
            event["warning"] = True
        if trace.publish:
            trace.publish(f"第 {number} 轮 · 置信度 {confidence if confidence is not None else '未知'}"
                          f" · 已知用量 {self.used}/{cfg.budget}（仅记录）")
        return metadata
