"""Pause at a real graph boundary and continue in a new spawned worker."""
import io
import json
import socket
import unittest
from unittest.mock import Mock, patch

import app
import core
import live_agent
from runner import RunConfig
from tracing import Trace

ASK=dict(action="ask",question="需要哪种模式？",options=["单次","评估"])
DONE=dict(action="finish",answer="完成")


def scripted(pipe,*args):
    def turn(messages,steps,trace,n):
        trace.last_usage={"total_tokens":10}
        trace.add("模拟请求",轮次=n,消息=messages)
        actions=[dict(action="edit",files={"main.py":"print(2)"}),ASK,
                 dict(action="edit",files={"protected.py":"pass"}),
                 dict(action="run",args=["eval","--dir","/tmp/exp"]),DONE]
        return json.dumps(dict(confidence=.75,missing_information="",**actions[n-1])),False
    def run(files,config):
        assert files["main.py"]==b"print(2)"
        return dict(exit_code=0,timeout=False,duration_ms=1,entry=config.entry,args=list(config.args))
    with patch("core.request_turn",turn),patch("workflow.run_program",run):
        live_agent.worker(pipe,*args)


class PauseTests(unittest.TestCase):
    def setUp(self):
        ws=app.Workspace({"main.py":b"print(1)"},config=RunConfig("main.py"))
        replace=patch.object(app,"store",app.Conversations(ws))
        replace.start()
        self.addCleanup(replace.stop)
        self.chat=app.store.create("edit",ws)
        self.data=dict(op="edit_stream",task="f"*32,q="先修改再运行",chat=self.chat.id,
                       version=0,revision=0,deepseek_key="fake",config_id=ws.config_id,
                       constraints="禁止修改 protected.py",token_budget=200)

    def stream(self,**params):
        original=live_agent.run
        def run(*args):
            return original(*args,target=scripted)
        server,client=socket.socketpair()
        handler=Mock(connection=server,wfile=io.BytesIO())
        with server,client,patch("live_agent.run",run):
            app.Handler.stream_agent(handler,self.data|params)
        return json.loads(handler.wfile.getvalue().splitlines()[-1])["result"]

    def test_resume_across_workers(self):
        paused=self.stream()
        self.assertEqual(paused["waiting"]["options"],ASK["options"])
        self.assertIn("+print(2)",paused["waiting"]["draft"])
        self.assertFalse(paused["diff"] or self.chat.patch or self.chat.history)
        self.assertEqual(app.chat_api(dict(op="state",chat=self.chat.id))["waiting"],paused["waiting"])
        self.assertFalse(app.jobs)
        with self.assertRaises(ValueError):
            self.stream(q="新任务",version=1)
        result=self.stream(resume=True,q="评估",version=1,constraints="",token_budget=999)
        self.assertFalse(result["waiting"])
        self.assertEqual(len(result["messages"]),1)
        self.assertIn("+print(2)",result["diff"])
        self.assertEqual(self.chat.workspace.files["main.py"],b"print(1)")
        self.assertTrue(self.chat.active_policy.reject("edit",["protected.py"]))
        events=result["messages"][0]["trace"]["events"]
        def get(title):
            return [e["details"] for e in events if e["title"]==title]
        self.assertEqual([e["轮次"] for e in get("模拟请求")],[1,2,3,4,5])
        resumed=get("模拟请求")[2]["消息"]
        system=get("模拟请求")[0]["消息"][0]["content"]
        self.assertIn("先用 ask 列出真实候选",system)
        self.assertIn("已知缺少必填参数时不要用空参数试跑",system)
        examples=[json.JSONDecoder().raw_decode(line)[0] for line in system.splitlines() if line.startswith("{")]
        actions={a["action"]:a for a in examples if "action" in a}
        self.assertIn(actions["run"]["args"][0],actions["ask"]["options"])
        self.assertEqual(resumed[0]["content"],system)
        self.assertIn("先修改再运行",resumed[1]["content"])
        self.assertEqual(json.loads(resumed[-2]["content"])["action"],"ask")
        self.assertIn("评估",resumed[-1]["content"])
        self.assertEqual(get("置信度记录")[-1]["累计已知Token"],50)
        self.assertEqual(get("置信度记录")[-1]["Token预算"],200)
        self.assertEqual(get("程序运行")[0]["args"],["eval","--dir","/tmp/exp"])
        self.assertIn("禁止修改",get("转移被拒绝")[0]["原因"])
        self.assertIn("评估",self.chat.history[0][0])
        with self.assertRaises(ValueError):
            self.stream(resume=True,q="重复",version=1)

    def test_stale_and_cancel(self):
        self.stream()
        self.chat.workspace.revision+=1
        with self.assertRaisesRegex(ValueError,"项目已变更"):
            self.stream(resume=True,q="评估",version=1,revision=1)
        app.chat_api(dict(op="cancel_wait",chat=self.chat.id,version=1,revision=1))
        self.assertFalse(self.chat.pending or self.chat.patch or self.chat.history)

    def test_readonly_limit(self):
        cp={}
        trace=Trace()
        actions=[ASK]*4+[DONE]
        with patch("core.request_turn",side_effect=[(json.dumps(a),False) for a in actions]):
            for i in range(3):
                core.model_agent({},"任务",[],[],trace,interaction=cp,max_calls=8)
                self.assertEqual(cp["state"]["progress"].asks_left,2-i)
                cp["reply"]="继续"
            answer,_=core.model_agent({},"继续",[],[],trace,interaction=cp,max_calls=8)
            self.assertEqual(answer,"完成")
            self.assertTrue(any(e["title"]=="转移被拒绝" for e in trace.events))

    def test_invalid_arguments(self):
        cfg=RunConfig("main.py",("old",))
        self.assertEqual(cfg.with_args([]).args,())
        self.assertEqual(cfg.with_args(["a b"]).args,("a b",))
        for args in ("run",[None],["x"*2001],["\x00"],["a"]*129):
            with self.assertRaises(ValueError):
                cfg.with_args(args)
