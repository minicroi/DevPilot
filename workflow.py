"""One graph per Agent task, with explicit permission and completion gates."""
import json
from context_window import compact
from exploration import Exploration, ExplorationConfig, PROTOCOL
from runner import run_program
from policy import Rules, Monitor, outcome
import time
from typing import TypedDict

from langgraph.graph import StateGraph, START, END
import core

from progress_rank import MAX_ASKS, MAX_REVISIONS, Progress

READ_TOOLS = ["search", "retrieve", "read"]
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
    waiting: bool


def run_graph(files, messages, steps, trace, readonly, session=None, *, max_calls=None, exploration=None,
              run_config=None, recommend=False, legacy_tests=False, interaction=None):
    interactive = interaction is not None and not recommend and not legacy_tests
    guide = Exploration(exploration or ExplorationConfig())
    terminal = "select_entry" if recommend else "finish"
    tools = READ_TOOLS if readonly else READ_TOOLS + ["edit","test" if legacy_tests else "run"]
    policy = "只读分析，仅允许 search、retrieve、read、"+terminal+"。"
    if not readonly:
        policy = ("允许修改草稿。每次修改 Python 后需用 test 验证当前版本，再 finish。" if legacy_tests else
                  "允许修改草稿和按需运行。入口固定，run_config.arguments 是参考参数。根据原始需求、用户补充、README、参数解析逻辑及运行反馈自行选择 run.args。"
                  "Docker 禁网、项目只读，每次运行 /tmp 独立且可写。不要提供解释器、入口文件或 Shell 命令。遇到缺少参数或路径错误先自行排查。"
                  "优化任务先运行基线，在相同条件下比较。参数、输入或评价条件变化时须说明差异，不能把变化直接归因于算法。"
                  "recent_runs 仅为历史输出节选，先核对运行条件。仅依据实际输出报告指标，不改变评价标准或伪造输出。耗时含 Docker 启动开销。"
                  "退出码为零只表示正常退出。出错时根据 stderr 定位，未运行或无法比较时说明局限。")
    if interactive:
        if readonly:
            policy = "只读问答，仅允许 search、retrieve、read、ask、finish。"
        elif not legacy_tests:
            policy += ("用户要求运行入口时，默认目标是取得有效业务输出。运行前先核对必填参数、子命令和输入文件。"
                       "有明确示例或唯一合理输入时自行补齐；有多个不同的运行目标且用户未指定、也未授权任选时，先用 ask 列出真实候选供选择，再按回答组装完整 args。"
                       "已知缺少必填参数时不要用空参数试跑，除非用户明确要求这样做。帮助输出不等于完成业务运行。"
                       "依赖或环境阻塞时先核对相关配置，区分实际报错与推测，不要用询问参数代替环境诊断。")
        policy += (f"最多主动询问 {MAX_ASKS} 次。能从文档、源码或已有反馈确定的事实请自行查明。"
                   "仅当缺少用户才能决定的目标、偏好或必要输入时使用 ask，简洁提问，可给选项，勿重复询问或索取密钥。"
                   "用户补充用于澄清原始 question，按同一任务继续，不改变权限。")
    def count_lines(patch):
        return sum(len(text.splitlines()) for text in core.source(core.merged(files,patch)).values())

    if interactive and "state" in interaction:
        start_state=interaction.pop("state")
        guide=interaction.pop("guide")
        reply=interaction.pop("reply")
        start_state["messages"]=start_state["messages"]+[dict(role="user",content="用户补充（继续原任务）\n"+reply)]
        trace.add("用户补充",回答=reply)
    else:
        monitor = session["monitor"] if session else Monitor(Rules((),False,False))
        if session:
            policy += " 用户约束：" + session["text"]
            trace.add("任务约束",规则=session["text"])
        initial = Progress(0 if readonly else MAX_REVISIONS, count_lines({}), tested=readonly, asks_left=MAX_ASKS if interactive else 0)
        if not readonly:
            policy += f"最多产生 {initial.edits_left} 次有效改稿。"
        policy += f"连续三轮没有新进展会停止，请及时 {terminal}。"
        system = "\n".join([messages[0]["content"],policy,PROTOCOL.replace("finish",terminal),
                           core.action_examples(readonly,recommend=recommend,legacy_tests=legacy_tests,interactive=interactive)])
        messages = [dict(messages[0],content=system), *messages[1:]]
        graph_info = trace.add("统一任务图",规则=policy,初始排名=initial.rank,累计输入字符上限=INPUT_CHARS)
        graph_info["details"]["探索配置"] = dict(vars(guide.config))

        start_state=dict(messages=messages,calls=0,errors=0,chars=0,progress=initial,patch={},monitor=monitor)

    def resume(s, updates, **event):
        old = s["progress"]
        new = old.advance(**event)
        trace.add("终止性检查",原排名=old.rank,新排名=new.rank if new else None,
                  动作=updates.get("action",s.get("action",{})).get("action","格式错误"))
        if new is None:
            return dict(updates,route=END,answer="连续三轮没有新进展，已停止。任务未确认完成。")
        if new.rank[:-1] == old.rank[:-1]:
            msgs = updates["messages"]
            note = f"\n本轮没有新进展。请换用其他证据或给出结论，再连续 {new.recovery+1} 轮无进展将停止。"
            updates["messages"] = msgs[:-1]+[dict(msgs[-1],content=msgs[-1]["content"]+note)]
        return dict(updates,progress=new,route="plan")

    def plan(s):
        n = s["calls"] + 1
        messages = compact(s["messages"]) if readonly else s["messages"]
        final_turn = max_calls is not None and n == max_calls
        if final_turn:
            instruction = ("这是最后一次请求。仅返回 select_entry，无法确定时 path 为空字符串。" if recommend else
                           "这是最后一次请求。仅返回 finish，证据不足请说明局限，不再调用工具。")
            first = dict(messages[0], content=messages[0]["content"]+"\n"+instruction)
            messages = [first, *messages[1:]]
        size = sum(len(m["content"]) for m in messages)
        chars = s["chars"] + size
        trace.add("上下文预算",轮次=n,发送字符=size,原始字符=sum(len(m["content"]) for m in s["messages"]),
                  保留总结轮=final_turn)
        if chars > INPUT_CHARS:
            trace.add("输入资源保护",预计累计字符=chars)["warning"] = True
            return dict(route=END,answer="已达到累计输入字符保护阈值，任务未确认完成。")
        if max_calls is not None and n > max_calls:
            trace.add("评测预算耗尽",上限=max_calls)["warning"] = True
            return dict(route=END,answer="模型请求预算已用尽，任务未完成。")
        response, metadata, parse_error = {}, {}, None
        trace.last_usage = None
        try:
            raw, limited = core.request_turn(messages,steps,trace,n)
            if limited:
                return dict(calls=n,route=END,answer="输出达到长度限制，任务未完成。")
            try:
                response = core.parse_action(raw)
            except ValueError as exc:
                parse_error = str(exc)
        finally:
            metadata = guide.record(trace,n,response,trace.last_usage)
        if parse_error is not None:
            stop = s["errors"] >= 1
            feedback = f"上次输出无效（{parse_error[:100]}）。只返回一个符合协议的 JSON 动作，最终输出请用 {terminal}。"
            trace.add("格式校验失败",反馈=feedback,停止=stop)["warning"] = True
            if stop:
                return dict(calls=n,route=END,answer="模型未返回可用动作，已停止重试。")
            last = s["messages"][-1]
            revised = dict(last,content=last["content"]+"\n"+feedback)
            return resume(s,dict(calls=n,chars=chars,errors=1,action={},messages=s["messages"][:-1]+[revised]))
        obj = core.action_parameters(response)
        if final_turn and obj["action"] != terminal:
            trace.add("评测预算耗尽",上限=max_calls)["warning"] = True
            return dict(route=END,answer="模型未在最后一轮给出结论，任务未完成。")
        # Raw output stays in Trace. Only assistant history carries validated metadata.
        msg = dict(role="assistant",content=json.dumps({**metadata, **obj},ensure_ascii=False))
        return dict(calls=n,chars=chars,errors=0,action=obj,route="guard",messages=s["messages"]+[msg])

    def feedback(s, result):
        return s["messages"]+[dict(role="user",content="工具结果\n"+result[:9000])]

    def guard(s):
        obj = s["action"]
        a = obj["action"]
        try:
            reason = s["monitor"].reject(a, obj.get("files") or ())
        except (ValueError,TypeError,AttributeError):
            reason = "修改路径无效"
        if reason:
            pass
        elif recommend and a=="select_entry":
            path=obj.get("path")
            if path=="" or (isinstance(path,str) and path.endswith(".py") and path in files):
                return dict(route=END,answer=path)
            reason="请选择目录中的已有 Python 文件。"
        elif not recommend and a=="finish":
            if legacy_tests and any(n.endswith(".py") for n in s["patch"]) and s["monitor"].passed!=s["monitor"].revision:
                reason = "当前 Python 草稿尚无通过的测试，请先调用 test。"
            else:
                trace.add("完成检查通过",草稿版本=s["monitor"].revision)
                return dict(route=END,answer=obj["answer"])
        elif interactive and a=="ask":
            question=obj.get("question")
            options=obj.get("options",[])
            if not s["progress"].asks_left:
                reason="询问次数已用完，请根据已有信息继续或说明局限。"
            elif not isinstance(question,str) or not question.strip() or len(question)>600:
                reason="ask.question 需要 1 到 600 字的具体问题。"
            elif (not isinstance(options,list) or len(options)>6 or
                  any(not isinstance(o,str) or not o.strip() or len(o)>150 for o in options)):
                reason="options 可省略，或提供最多 6 个非空短字符串。"
            else:
                updated=resume(s,dict(messages=s["messages"]),asked=True)
                trace.add("询问用户",问题=question,选项=options,剩余次数=updated["progress"].asks_left)
                return dict(updated,route=END,waiting=True)
        elif a not in tools:
            reason = "当前模式不允许此动作，仅可使用 "+", ".join(tools+[terminal])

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
        if trace.publish:
            if a == "read":
                trace.publish(f"读取 {obj.get('path')} · 从第 {obj.get('line',1)} 行开始")
            elif a == "edit" and isinstance(obj.get("files"),dict):
                trace.publish("正在暂存修改 · " + "、".join(obj["files"]))
            elif a == "test":
                trace.publish("正在隔离环境中运行测试")
            elif a in ("search","retrieve"):
                trace.publish(f"检索 {obj.get('method', '关键词')} · {obj.get('query')}")
        start = time.perf_counter()
        changes = {}
        failed = False
        event_args = {}
        evidence = set()
        try:
            if a=="run":
                current=core.merged(files,s["patch"])
                config=run_config
                if "args" in obj:
                    if not config:
                        raise ValueError("请先选择 Python 入口。")
                    config=config.with_args(obj["args"])
                if trace.publish and config:
                    trace.publish("正在 Docker 中运行 · "+config.entry+" "+config.public()["arguments"])
                report=run_program(current,config)
                report.update(revision=s["monitor"].revision,modified=list(s["patch"]))
                failed=report["exit_code"]!=0
                event_args["tested"]=True  # First execution per version consumes the same rank slot.
                result=json.dumps(report,ensure_ascii=False)
                if len(result)>9000:
                    # Keep JSON well-formed and retain both streams even with escaped output.
                    compact_report=dict(report,stdout=report["stdout"][-400:],stderr=report["stderr"][-400:],
                                        modified=list(s["patch"])[:2],args_truncated=True,output_truncated=True)
                    compact_report.pop("args",None)
                    result=json.dumps(compact_report,ensure_ascii=False)
                trace.add("程序运行",**report)["warning"]=failed
                if trace.publish:
                    status="超时" if report["timeout"] else f"退出码 {report['exit_code']}"
                    trace.publish(f"运行结束 · {status} · {report['duration_ms']} ms")
                patch=s["patch"]
            else:
                result, patch = core.run_tool(files,s["patch"],obj,trace,evidence=evidence)
            event_args["evidence"] = evidence
            if a=="edit" and patch!=s["patch"]:
                event_args["new_lines"] = count_lines(patch)
                changes.update(patch=patch,monitor=s["monitor"].changed())
            if a=="test":
                event_args["tested"] = True
                status = outcome(result)
                failed = status != "pass"
                if trace.publish:
                    trace.publish("测试通过" if not failed else "测试未通过或未能完成")
                changes["monitor"] = s["monitor"].tested(s["monitor"].revision,status)
                if failed:
                    result += "\n未确认当前版本通过有效测试。"
        except (ValueError,KeyError,TypeError,SyntaxError,AttributeError) as exc:
            failed = True
            result = "请修正工具调用 "+str(exc)
        steps.append(a+" "+str(obj.get("path",obj.get("query",""))))
        event = trace.add("工具 · "+a,指令=obj,回传结果=result[:9000],已截断=len(result)>9000)
        event.update(ms=round((time.perf_counter()-start)*1000),warning=failed)
        return resume(s,dict(messages=feedback(s,result),**changes),**event_args)

    def next_node(s):
        return s["route"]

    graph = StateGraph(State)
    graph.add_node("plan",plan)
    graph.add_node("guard",guard)
    graph.add_edge(START,"plan")
    graph.add_conditional_edges("plan",next_node,["plan","guard",END])
    graph.add_conditional_edges("guard",next_node,["plan",*tools,END])
    for name in tools:
        graph.add_node(name,execute)
        graph.add_conditional_edges(name,next_node,["plan",END])
    final = graph.compile().invoke(start_state,
        {"recursion_limit":3*INPUT_CHARS+4})
    if session:
        session["monitor"] = final["monitor"]
    if final.get("waiting"):
        # Preserve only the next plan input. Never checkpoint a client, key or live process.
        interaction.update(state={k:final[k] for k in ("messages","calls","errors","chars","progress","patch","monitor")},
                           guide=guide,question=final["action"]["question"],options=final["action"].get("options",[]))
        return "", final["patch"]
    answer = final["answer"]
    if legacy_tests and any(n.endswith(".py") for n in final["patch"]) and final["monitor"].passed!=final["monitor"].revision:
        answer += "\n当前 Python 草稿尚未通过测试。"
    return (answer if not recommend or final.get("action",{}).get("action")=="select_entry" else ""),final["patch"]
