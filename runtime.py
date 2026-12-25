"""One task entry for the local workbench. No global repository state."""
from dataclasses import dataclass
import core
from policy_demo import Monitor, Rules, parse_rules, outcome


@dataclass
class Run:
    mode: str
    question: str
    model: str
    limit: int
    session: dict
    engine: object

    @classmethod
    def prepare(cls, d, model):
        q = d["q"].strip()[:5000]
        if not q:
            raise ValueError("请输入问题")
        limit = d.get("max_calls")
        if limit is not None and (type(limit) is not int or not 1 <= limit <= 50):
            raise ValueError("请求上限需为 1 到 50 的整数")
        enabled = model if d.get("model") else ""
        if d.get("rag"):
            mode = "rag" if enabled else "retrieve"
        elif enabled:
            mode = "edit" if d.get("allow_edit") is True else "read"
        else:
            mode = "offline"
        text = d.get("constraints", "").strip()
        if text and mode != "edit":
            raise ValueError("约束仅支持模型修改模式")
        rules = parse_rules(text) if text else Rules((), False, False)
        session = dict(text=text, monitor=Monitor(rules))
        engine = next((v for k,v in (("symbols","symbols"),("python_only","python"),
                       ("hybrid","hybrid")) if d.get(k)), bool(d.get("semantic")))
        return cls(mode, q, enabled, limit, session, engine)

    def execute(self, files, history, steps, trace):
        q = self.question
        if self.mode in ("rag", "retrieve"):
            from rag import ask
            answer = ask(core.source(files), q, self.model, trace, semantic=self.engine)
            changes = {}
        elif self.mode == "offline":
            answer, changes = core.offline(files, q, trace)
            if "运行测试" in q and not changes and answer.startswith(("退出码", "未安装", "测试超时", "测试环境异常")):
                record_test(trace, 0, answer)
        else:
            answer, changes = core.model_agent(files, q, history, steps, trace,
                readonly=self.mode == "read", policy=self.session, max_calls=self.limit)
        draft = core.propose(files, changes)
        monitor = self.session["monitor"]
        if draft and self.mode == "offline":
            monitor = monitor.changed()
        return answer, draft, monitor if draft else None


def record_test(trace, revision, log):
    status = outcome(log)
    trace.add("测试判定",版本=revision,结果=status)
    if status != "pass":
        trace.stop("TEST_FAILED" if status == "fail" else "TEST_UNAVAILABLE")
    return status
