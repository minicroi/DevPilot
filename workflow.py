"""One graph per Agent task, with explicit permission and completion gates."""
import json
from context_window import compact
from policy_demo import Rules, Monitor, outcome, completion_error
from resilience import MODEL_ERRORS, failure
import time
from typing import TypedDict

from langgraph.graph import StateGraph, START, END
import core

from progress_rank import MAX_REVISIONS, Progress

TOOLS = ["search", "retrieve", "read", "edit", "test"]
# Cost backstop, separate from the termination argument. Counts message characters.
INPUT_CHARS = 120_000


class State(TypedDict, total=False):
    messages: list
    calls: int
    errors: int
    progress: Progress
    chars: int
    patch: dict
    monitor: Monitor
    action: dict
    route: str
    answer: str


def run_graph(files, messages, steps, trace, readonly, session=None, *, max_calls=None):
    policy = ("只读问答，仅允许 search、retrieve、read、finish。" if readonly else
              "允许修改草稿。每次修改 Python 后需用 test 验证当前版本，再 finish。")
    monitor = session["monitor"] if session else Monitor(Rules((),False,False))
    if session and session["text"]:
        policy += " 用户约束：" + session["text"]
        trace.add("任务约束",规则=session["text"])
    def count_lines(patch):
        return sum(len(text.splitlines()) for text in core.source(core.merged(files,patch)).values())

    initial = Progress(0 if readonly else MAX_REVISIONS, count_lines({}), tested=readonly)
    policy += (f"最多产生 {initial.edits_left} 次有效改稿。请获取新行或首次测试当前版本。"
               "连续三轮没有新进展会停止，请及时 finish。")
    messages[0]["content"] += "\n" + policy
    trace.add("统一任务图",规则=policy,初始排名=initial.rank,累计输入字符上限=INPUT_CHARS)

    def resume(s, updates, **event):
        old = s["progress"]
        new = old.advance(**event)
        trace.add("终止性检查",原排名=old.rank,新排名=new.rank if new else None,
                  动作=updates.get("action",s.get("action",{})).get("action","格式错误"))
        if new is None:
            trace.stop("NO_PROGRESS")
            return dict(updates,route=END,answer="连续三轮没有新进展，已停止。任务未确认完成。")
        if new.rank[:2] == old.rank[:2]:
            msgs = updates["messages"]
            note = f"\n本轮没有新进展。请换用其他证据或给出结论，再连续 {new.recovery+1} 轮无进展将停止。"
            updates["messages"] = msgs[:-1]+[dict(msgs[-1],content=msgs[-1]["content"]+note)]
        return dict(updates,progress=new,route="plan")

    def plan(s):
        n = s["calls"] + 1
        messages = compact(s["messages"]) if readonly else s["messages"]
        final_turn = max_calls is not None and n == max_calls
        if final_turn:
            instruction = "这是最后一次请求。仅返回 finish，证据不足请说明局限，不再调用工具。"
            first = dict(messages[0], content=messages[0]["content"]+"\n"+instruction)
            messages = [first, *messages[1:]]
        size = sum(len(m["content"]) for m in messages)
        chars = s["chars"] + size
        if chars > INPUT_CHARS and not readonly:
            reduced = compact(messages)
            reduced_size = sum(len(m["content"]) for m in reduced)
            if reduced_size < size:
                trace.fallback("INPUT_LIMIT", "COMPACT")
                messages, size, chars = reduced, reduced_size, s["chars"] + reduced_size
        trace.add("上下文预算",轮次=n,发送字符=size,原始字符=sum(len(m["content"]) for m in s["messages"]),
                  保留总结轮=final_turn)
        if chars > INPUT_CHARS:
            trace.stop("INPUT_LIMIT")
            trace.add("输入资源保护",预计累计字符=chars)["warning"] = True
            return dict(route=END,answer="已达到累计输入字符保护阈值，任务未确认完成。")
        if max_calls is not None and n > max_calls:
            trace.stop("CALL_LIMIT")
            trace.add("评测预算耗尽",上限=max_calls)["warning"] = True
            return dict(route=END,answer="模型请求预算已用尽，任务未完成。")
        try:
            raw, limited = core.request_turn(messages,steps,trace,n)
        except MODEL_ERRORS as exc:
            code = failure(exc)
            if (code in ("MODEL_BUSY", "MODEL_NETWORK", "MODEL_TIMEOUT")
                    and not trace.retried and (max_calls is None or n < max_calls)
                    and chars + size <= INPUT_CHARS):
                trace.retried = True
                trace.fallback(code, "RETRY")
                time.sleep(0.25)
                return resume(s,dict(calls=n,chars=chars,messages=messages))
            trace.stop(code)
            trace.fallback(code, "PARTIAL")
            return dict(route=END,calls=n,answer="模型请求失败，任务未完成。已保留已有草稿和工具记录，请查看执行追踪。")
        if limited:
            trace.stop("OUTPUT_LIMIT")
            return dict(calls=n,route=END,answer="输出达到长度限制，任务未完成。")
        try:
            obj = core.parse_action(raw)
        except ValueError as exc:
            stop = s["errors"] >= 1
            feedback = f"上次输出无效（{str(exc)[:100]}）。只返回一个 JSON 动作或实际答案。"
            trace.add("格式校验失败",反馈=feedback,停止=stop)["warning"] = True
            if stop:
                trace.stop("INVALID_ACTION")
                return dict(calls=n,route=END,answer="模型未返回可用动作，已停止重试。")
            last = s["messages"][-1]
            revised = dict(last,content=last["content"]+"\n"+feedback)
            return resume(s,dict(calls=n,chars=chars,errors=1,action={},messages=s["messages"][:-1]+[revised]))
        if final_turn and obj["action"] != "finish":
            trace.stop("CALL_LIMIT")
            trace.add("评测预算耗尽",上限=max_calls)["warning"] = True
            return dict(route=END,answer="模型未在最后一轮给出结论，任务未完成。")
        msg = dict(role="assistant",content=json.dumps(obj,ensure_ascii=False))
        return dict(calls=n,chars=chars,errors=0,action=obj,route="guard",messages=s["messages"]+[msg])

    def feedback(s, result):
        return s["messages"]+[dict(role="user",content="工具结果\n"+result[:9000])]

    def guard(s):
        obj = s["action"]
        a = obj["action"]
        try:
            reason = (completion_error(s["monitor"], s["patch"], a) if a == "finish"
                      else s["monitor"].reject(a, obj.get("files") or ()))
        except (ValueError,TypeError,AttributeError):
            reason = "修改路径无效"
        if reason:
            pass
        elif a=="finish":
            trace.add("完成检查通过",草稿版本=s["monitor"].revision,测试通过版本=s["monitor"].passed)
            return dict(route=END,answer=obj["answer"])
        elif a not in TOOLS:
            reason = "未知工具"
        elif readonly and a in ("edit","test"):
            reason = "只读问答禁止修改和运行测试。"
        elif a=="edit" and not s["progress"].edits_left:
            reason = "有效改稿次数已用完。请验证当前版本或说明局限。"
        if reason:
            trace.add("转移被拒绝",动作=a,原因=reason)["warning"]=True
            return resume(s,dict(messages=feedback(s,reason)))
        trace.add("允许转移",下一节点=a)
        return dict(route=a)

    def execute(s):
        obj = s["action"]
        a = obj["action"]
        start = time.perf_counter()
        changes = {}
        failed = False
        event_args = {}
        evidence = set()
        try:
            result, patch = core.run_tool(files,s["patch"],obj,trace,evidence=evidence)
            event_args["evidence"] = evidence
            if a=="edit" and patch!=s["patch"]:
                event_args["new_lines"] = count_lines(patch)
                changes.update(patch=patch,monitor=s["monitor"].changed())
            if a=="test":
                event_args["tested"] = True
                status = outcome(result)
                failed = status != "pass"
                trace.add("测试判定",版本=s["monitor"].revision,结果=status)
                if status == "error":
                    trace.fallback("TEST_UNAVAILABLE", "KEEP_DRAFT")
                changes["monitor"] = s["monitor"].tested(s["monitor"].revision,status)
                if failed:
                    result += "\n未确认当前版本通过有效测试。"
        except (ValueError,KeyError,TypeError,SyntaxError,AttributeError) as exc:
            failed = True
            result = "请修正工具调用 "+str(exc)
        steps.append(a+" "+str(obj.get("path",obj.get("query",""))))
        event = trace.add("工具 · "+a,指令=obj,回传结果=result[:9000],已截断=len(result)>9000)
        event.update(ms=round((time.perf_counter()-start)*1000),warning=failed)
        if a == "test" and "monitor" in changes and status == "error" and result.startswith(("未安装", "测试超时", "退出码 125", "测试环境异常")):
            trace.stop("TEST_UNAVAILABLE")
            return dict(changes,route=END,answer="未获得有效测试结果，任务未完成。请检查测试环境和用例。\n"+result[:600])
        return resume(s,dict(messages=feedback(s,result),**changes),**event_args)

    def next_node(s):
        return s["route"]

    graph = StateGraph(State)
    graph.add_node("plan",plan)
    graph.add_node("guard",guard)
    graph.add_edge(START,"plan")
    tools = TOOLS
    graph.add_conditional_edges("plan",next_node,["plan","guard",END])
    graph.add_conditional_edges("guard",next_node,["plan",*tools,END])
    for name in tools:
        graph.add_node(name,execute)
        graph.add_conditional_edges(name,next_node,["plan",END])
    final = graph.compile().invoke(dict(messages=messages,calls=0,errors=0,
        chars=0,progress=initial,patch={},monitor=monitor),
        {"recursion_limit":3*INPUT_CHARS+4})
    if session:
        session["monitor"] = final["monitor"]
    answer = final["answer"]
    if any(n.endswith(".py") for n in final["patch"]) and final["monitor"].passed!=final["monitor"].revision:
        answer += "\n当前 Python 草稿尚未通过测试。"
    return answer,final["patch"]
