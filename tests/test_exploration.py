"""Scripted model actions exercise the real graph and transport accounting."""
import io
import json
import unittest
from unittest.mock import patch

import core
from exploration import ExplorationConfig, Exploration, LEVELS, PROTOCOL
from tracing import Trace

READ = dict(action="read", path="a.py", line=1)
DONE = dict(action="finish", answer="已核对")
EDIT = dict(action="edit", files={"a.py":"x=2"})
PREFIX = "探索建议"
REPORT = dict(exit_code=0,timeout=False,duration_ms=1)


class ExplorationTests(unittest.TestCase):
    def run_task(self, actions, mode="observe", budget=100, *, usage=None,
                 readonly=True, max_calls=None, limited=False):
        self.sent=[]
        self.trace=Trace("test-key")
        def fake(req,timeout):
            i=len(self.sent)
            self.sent.append(json.loads(req.data)["messages"])
            value=actions[i]
            raw=value if isinstance(value,str) else json.dumps(value,ensure_ascii=False)
            choice=dict(message=dict(content=raw),finish_reason="length" if limited else "stop")
            used=usage[i] if usage is not None else dict(prompt_tokens=8,completion_tokens=2)
            return io.BytesIO(json.dumps(dict(choices=[choice],usage=used)).encode())
        with patch("core.urlopen",side_effect=fake):
            result=core.model_agent({"a.py":b"x=1"}, "分析 a.py",[],[],self.trace,
                                    readonly=readonly,max_calls=max_calls,
                                    exploration=ExplorationConfig(mode,budget))
        self.rows=self.events("置信度记录")
        self.systems=[m[0]["content"] for m in self.sent]
        return result

    def events(self,title):
        return [e["details"] for e in self.trace.events if e["title"]==title]

    def test_levels_and_clamp(self):
        for score,label in zip([0,.1,.25,.5,.75],LEVELS):
            guide=Exploration(ExplorationConfig("observe"))
            trace=Trace()
            guide.record(trace,1,dict(confidence=1-score),dict(total_tokens=0))
            d=trace.events[0]["details"]
            self.assertEqual(d["映射等级"],label)
            self.assertAlmostEqual(d["探索鼓励度"],score)
        for budget in (0,True,-1,2.5):
            with self.assertRaises(ValueError):
                ExplorationConfig("observe",budget)
        with self.assertRaises(ValueError):
            ExplorationConfig(thresholds=(.4,.2,.3,.6))

    def test_no_hint_and_actual_usage(self):
        self.run_task([dict(READ,confidence=.1,missing_information="入口"),
                       dict(READ,confidence=.95),dict(DONE,confidence=1)])
        self.assertEqual([d["累计已知Token"] for d in self.rows],[10,20,30])
        self.assertAlmostEqual(self.rows[0]["探索鼓励度"],.81)
        self.assertEqual(self.rows[0]["信息缺口"],"入口")
        for i,level in enumerate([3,4,0]):
            self.assertEqual(self.systems[i],self.systems[0])
            self.assertNotIn("本轮提示",self.rows[i])
            self.assertEqual(self.events("上下文预算")[i]["发送字符"],
                             sum(len(m["content"]) for m in self.sent[i]))
        self.assertNotIn(LEVELS[4],self.systems[2])
        self.assertEqual(self.trace.export()["input"],24)

    def test_soft_budget_and_focus(self):
        result=self.run_task([dict(READ,confidence=.2),dict(READ,confidence=.95),dict(DONE,confidence=.8)],
                             budget=10)
        self.assertEqual(result,("已核对",{}))
        self.assertEqual(len(self.events("工具 · read")),2)
        self.assertTrue(self.rows[0]["聚焦关键证据"])
        self.assertNotIn(PREFIX,self.systems[1])
        self.assertEqual(self.rows[1]["预算比例"],1)
        self.assertEqual(self.rows[1]["探索鼓励度"],0)
        self.assertEqual(self.systems[2],self.systems[0])
        self.assertEqual(self.rows[-1]["累计已知Token"],30)

    def test_observe_only(self):
        for old in ("off","adaptive"):
            self.assertEqual(ExplorationConfig.from_request({"exploration":old}).mode,"observe")
            with self.assertRaises(ValueError):
                ExplorationConfig(old)
        self.run_task([dict(READ,confidence=1),dict(DONE,confidence=1)],mode="observe")
        self.assertIn(PROTOCOL,self.systems[0])
        self.assertEqual(len(self.rows),2)
        self.assertTrue(all("本轮提示" not in d for d in self.rows))
        self.assertNotIn(PREFIX,self.systems[1])

    def test_invalid_telemetry_does_not_change_control(self):
        for value in [None,True,"0.9",float("nan"),-1,2]:
            self.run_task([dict(READ,confidence=value),dict(DONE,confidence=.9)])
            self.assertIsNone(self.rows[0]["置信度"])
            self.assertIsNone(self.rows[0]["探索鼓励度"])
            self.assertNotIn(PREFIX,self.systems[1])
            self.assertNotIn("NaN",self.sent[1][2]["content"])
        self.run_task([dict(READ,confidence=.1),dict(DONE,confidence=.8)],
                      usage=[{},dict(total_tokens=9)])
        self.assertEqual(self.rows[1]["累计已知Token"],9)
        self.assertIsNone(self.rows[1]["预算比例"])
        self.assertTrue(self.rows[1]["提示说明"])

    def test_retry_is_counted_and_final_prompt_wins(self):
        self.run_task(["bad",dict(READ,confidence=0),dict(DONE,confidence=.9)],max_calls=3)
        self.assertEqual(self.rows[-1]["累计已知Token"],30)
        self.assertIn("仅返回 finish",self.systems[-1])
        self.assertNotIn(PREFIX,self.systems[-1])
        self.assertNotIn("本轮提示",self.rows[-1])
        self.run_task([dict(READ,confidence=.5)],limited=True)
        self.assertEqual(self.rows[0]["本轮Token"],10)
        self.assertFalse(self.events("工具 · read"))

    def test_unchanged_guards_and_rank(self):
        answer,changes=self.run_task([dict(EDIT,confidence=1)]*3,budget=1)
        self.assertIn("没有新进展",answer)
        self.assertFalse(changes)
        self.assertEqual(len(self.events("转移被拒绝")),3)
        self.assertEqual([d["新排名"] for d in self.events("终止性检查")],
                         [(0,0,1,1),(0,0,1,0),None])
        answer,changes=self.run_task([dict(EDIT,confidence=.6),dict(DONE,confidence=1)],readonly=False)
        self.assertEqual(changes,EDIT["files"])
        self.assertEqual(len(self.events("完成检查通过")),1)
        with patch("workflow.INPUT_CHARS",1):
            answer,_=self.run_task([])
            self.assertFalse(self.sent)
            self.assertIn("字符",answer)

    def test_one_round_budget_and_greeting(self):
        answer,_=self.run_task([dict(READ,confidence=.01)],max_calls=1)
        self.assertIn("最后一轮",answer)
        self.assertNotIn(PREFIX,self.systems[0])
        self.assertFalse(self.events("工具 · read"))
        trace=Trace()
        with patch("core.request_turn",return_value=("你好",False)) as turn:
            core.model_agent({},"你好",[],[],trace,exploration=ExplorationConfig("observe"))
            self.assertNotIn(PROTOCOL,turn.call_args.args[0][0]["content"])
        self.assertFalse(any(e["title"]=="置信度记录" for e in trace.events))

    def test_custom_thresholds_and_untrusted_gap(self):
        guide=Exploration(ExplorationConfig("observe",thresholds=(.2,.3,.4,.5)))
        trace=Trace()
        guide.record(trace,1,dict(confidence=.45),dict(total_tokens=0))
        self.assertEqual(trace.events[0]["details"]["映射等级"],LEVELS[4])
        self.run_task([dict(READ,confidence=.01,missing_information="UNTRUSTED_NOTE"*100),
                       dict(DONE,confidence=.8)],budget=10)
        self.assertEqual(len(self.rows[0]["信息缺口"]),200)
        self.assertNotIn("UNTRUSTED_NOTE",self.systems[1])
        self.assertEqual(self.events("统一任务图")[0]["探索配置"]["budget"],10)

    def test_request_examples_match_mode_and_permissions(self):
        for readonly in (True, False):
            self.run_task([dict(DONE,confidence=.9)],readonly=readonly)
            prompt = self.systems[0]
            examples = [json.JSONDecoder().raw_decode(line)[0]
                        for line in prompt.splitlines() if line.startswith("{")]
            names = ["search","read","retrieve"]
            if not readonly:
                names.extend(["edit","run"])
            self.assertEqual([a["action"] for a in examples],names+["finish"])
            for example in examples:
                self.assertEqual(list(example)[:3],["confidence","missing_information","action"])
                self.assertTrue(0 <= example["confidence"] <= 1)
                self.assertIsInstance(example["missing_information"],str)
            self.assertEqual(examples[-1]["missing_information"],"")
            self.assertEqual(len({e["confidence"] for e in examples}),1)
            self.assertIn(PROTOCOL,prompt)
            self.assertNotIn("test",prompt)

    def test_wire_messages_preserve_metadata_separately_from_tool(self):
        first = dict(READ,confidence=0,missing_information="尚缺调用处")
        second = dict(action="search",query="x",confidence=.7)
        with patch("core.run_tool",wraps=core.run_tool) as tool:
            self.run_task([dict(first,extra="原文保留"),second,dict(DONE,confidence=1)])
            self.assertEqual([c.args[2] for c in tool.call_args_list],
                             [READ,dict(action="search",query="x")])
            self.assertEqual(self.events("工具 · read")[0]["指令"],READ)
            self.assertIn("原文保留",self.events("模型请求 #1")[0]["模型原文"])
            self.assertEqual(self.rows[0]["置信度"],0)
            context = dict(question="分析 a.py",history=[],tree=["a.py"],
                           outline="a.py · 模块级代码")
            def message(role,value):
                return dict(role=role,content=json.dumps(value,ensure_ascii=False))
            ordered_first = dict(confidence=0,missing_information="尚缺调用处",**READ)
            ordered_second = dict(confidence=.7,missing_information="",action="search",query="x")
            history = [message("user",context), message("assistant",ordered_first),
                       dict(role="user",content="工具结果\n1 x=1"),message("assistant",ordered_second),
                       dict(role="user",content="工具结果\na.py:L1\nx=1\n本轮没有新进展。请换用其他证据或给出结论，再连续 2 轮无进展将停止。")]
            base = self.systems[0].split("\n"+PREFIX)[0]
            for i in range(3):
                expected = [dict(role="system",content=base),*history[:1+2*i]]
                self.assertEqual(self.sent[i],expected)
                self.assertEqual(self.events(f"模型请求 #{i+1}")[0]["请求体"]["messages"],expected)


    def test_history_validates_fields_independently(self):
        for fields,kept in [
            (dict(confidence=True,missing_information="缺入口"),dict(missing_information="缺入口")),
            (dict(confidence=1,missing_information=["无效"]),dict(confidence=1,missing_information="")),
            (dict(missing_information="长"*201),dict(missing_information="长"*200)),
            ({},dict(missing_information=""))]:
            self.run_task([dict(READ,**fields),dict(DONE,confidence=.95)])
            self.assertEqual(json.loads(self.sent[1][2]["content"]),dict(READ,**kept))
            self.assertTrue(self.rows[0]["提示说明"])
            self.assertEqual(self.events("工具 · read")[0]["指令"],READ)

    def test_edit_and_run_history_with_reserved_final_turn(self):
        actions = [dict(EDIT,confidence=.5,missing_information="待验证"),
                   dict(action="run",confidence=.8,missing_information=""),dict(DONE,confidence=.95,missing_information="")]
        with patch("workflow.run_program",return_value=REPORT.copy()):
            self.run_task(actions,readonly=False,max_calls=3)
        final = self.sent[-1]
        self.assertEqual([json.loads(m["content"]) for m in final if m["role"]=="assistant"],
                         actions[:2])
        for msg in final:
            if msg["role"]=="assistant":
                self.assertEqual(list(json.loads(msg["content"]))[:3],
                                 ["confidence","missing_information","action"])
        self.assertIn(PROTOCOL,final[0]["content"])
        self.assertNotIn(PREFIX,final[0]["content"])
        self.assertEqual(self.events("工具 · edit")[0]["指令"],EDIT)
        self.assertEqual(self.events("工具 · run")[0]["指令"],{"action":"run"})

    def test_assessment_first_with_scrambled_model_fields(self):
        raw = '{"query":"x","action":"retrieve","confidence":0.42,"method":"tfidf","missing_information":"缺少定义"}'
        with patch("core.run_tool",return_value=("证据",{})) as tool:
            self.run_task([raw,dict(DONE,confidence=.9,missing_information="")])
        self.assertEqual(self.events("模型请求 #1")[0]["模型原文"],raw)
        self.assertEqual(self.sent[1][2]["content"],
                         '{"confidence": 0.42, "missing_information": "缺少定义", "action": "retrieve", "method": "tfidf", "query": "x"}')
        self.assertEqual(tool.call_args.args[2],dict(action="retrieve",method="tfidf",query="x"))
        self.assertFalse(self.rows[1]["提示说明"])

    def test_search_only_after_agent_requests_it(self):
        for readonly in (True, False):
            with self.subTest(readonly=readonly), patch("core.search",wraps=core.search) as search:
                self.run_task([DONE],readonly=readonly)
                search.assert_not_called()
                self.assertFalse(self.events("关键词检索"))
                self.assertEqual(set(json.loads(self.sent[0][1]["content"])),
                                 {"question","history","tree","outline"})
                self.run_task([dict(action="search",query="x"),DONE],readonly=readonly)
                search.assert_called_once()
                self.assertEqual(search.call_args.args[1],"x")
                self.assertIn("a.py:L1",self.sent[1][-1]["content"])
