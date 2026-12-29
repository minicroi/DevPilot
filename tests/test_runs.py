import json
import unittest
from unittest.mock import patch
import app, core
from runner import RunConfig
from tracing import Trace

FILES={"src/main.py":b"print(1)", "README.md":b"python src/main.py", "lib.py":b"x=1"}
CFG=RunConfig("src/main.py")
DONE=dict(action="finish",answer="已完成")


def replies(*actions):
    return [(json.dumps(dict(confidence=.5,missing_information="",**a)),False) for a in actions]


class RunTests(unittest.TestCase):
    def setUp(self):
        self.ws=app.Workspace(FILES)
        store=patch.object(app,"store",app.Conversations(self.ws))
        store.start()
        self.addCleanup(store.stop)
        self.trace=Trace()

    def test_recommend_is_readonly_and_replaces_finish(self):
        actions=[dict(action="read",path="README.md"),dict(action="run"),dict(action="edit",files={"x.py":"pass"}),
                 dict(action="select_entry",path="src/main.py")]
        with patch("core.request_turn",side_effect=replies(*actions)) as call,patch("workflow.run_program") as run:
            self.assertEqual(core.recommend_entry(FILES,self.trace),CFG.entry)
            run.assert_not_called()
        messages=call.call_args_list[0].args[0]
        system=messages[0]["content"]
        context=json.loads(messages[1]["content"])
        self.assertIn("select_entry",system)
        self.assertNotIn("finish",system)
        self.assertEqual(context["docs"],{"README.md":"python src/main.py"})
        self.assertEqual(context["tree"],list(FILES))
        self.assertEqual(sum(e["title"]=="转移被拒绝" for e in self.trace.events),2)

    def test_no_invalid_selection(self):
        for path in ("","unknown.py","README.md","../src/main.py"):
            with patch("core.request_turn",side_effect=replies(*[dict(action="select_entry",path=path)]*3)):
                with self.assertRaises(ValueError):
                    core.recommend_entry(FILES,self.trace)
        with patch("core.request_turn",side_effect=replies(DONE,DONE,DONE)):
            with self.assertRaises(ValueError):
                core.recommend_entry(FILES,self.trace)

    def test_settings_and_draft(self):
        def call(op,**fields):
            return app.run_settings(dict(op=op,config_id=self.ws.config_id,revision=0) | fields)
        with self.assertRaises(ValueError):
            call("run")
        for bad in ["README.md","missing.py",None]:
            with self.assertRaises(ValueError):
                call("configure",entry=bad)
        with self.assertRaises(ValueError):
            call("configure",entry=CFG.entry,timeout=46)
        original=self.ws.config_id
        call("configure",entry=CFG.entry,arguments='--name "two words"')
        self.assertEqual(self.ws.config.args,("--name","two words"))
        with self.assertRaises(ValueError):
            call("run",config_id=original)
        chat=app.store.create("edit",self.ws)
        chat.patch={CFG.entry:"print(2)"}
        with patch("app.run_program",return_value={"exit_code":0}) as run:
            call("run",chat=chat.id,version=0)
            self.assertEqual(run.call_args.args[0][CFG.entry],b"print(2)")
            self.assertEqual(chat.workspace.files[CFG.entry],b"print(1)")
        self.assertFalse(chat.history)
        self.assertIsNone(app.Workspace(FILES).config)

    def test_fixed_entry_variable_args_and_run_feedback(self):
        actions=[dict(action="run",entry="lib.py",args=["eval","--repeat","2"]),
                 dict(action="edit",files={CFG.entry:"print(2)"}),dict(action="run"),DONE]
        reports=[dict(exit_code=1,stderr="Traceback line 3",stdout="",timeout=False,duration_ms=10),
                 dict(exit_code=0,stderr="",stdout="2",timeout=False,duration_ms=15)]
        with patch("workflow.run_program",side_effect=reports) as run, patch("core.request_turn",side_effect=replies(*actions)) as model:
            answer,draft=core.model_agent(FILES,"优化",[],[],self.trace,readonly=False,run_config=CFG)
        self.assertEqual(answer,"已完成")
        self.assertEqual(draft,{CFG.entry:"print(2)"})
        self.assertEqual([c.args[1] for c in run.call_args_list],[CFG.with_args(["eval","--repeat","2"]),CFG])
        self.assertIn("Traceback line 3",model.call_args_list[1].args[0][-1]["content"])
        self.assertEqual(run.call_args.args[0][CFG.entry],b"print(2)")
        self.assertEqual([r["revision"] for r in reports],[0,1])
        self.assertEqual([r["modified"] for r in reports],[[],[CFG.entry]])

    def test_repeat_and_readonly(self):
        with patch("workflow.run_program",return_value=dict(exit_code=0,timeout=False,duration_ms=1)) as run:
            with patch("core.request_turn",side_effect=replies(*[dict(action="run")]*4)):
                answer,_=core.model_agent(FILES,"运行",[],[],readonly=False,run_config=CFG)
                self.assertIn("没有新进展",answer)
                self.assertEqual(run.call_count,4)
            with patch("core.request_turn",side_effect=replies(dict(action="run"),dict(action="test"),DONE)):
                core.model_agent(FILES,"查看",[],[],readonly=True)
                self.assertEqual(run.call_count,4)

    def test_recent_reports_are_chat_local_and_bounded(self):
        chat=app.store.create("edit",self.ws)
        for n in range(4):
            t=Trace()
            t.add("程序运行",run_id=n,stdout="x"*2000,stderr="")
            chat.record("",dict(trace=t.export()))
        recent=chat.recent_runs()
        self.assertEqual([r["run_id"] for r in recent],[1,2,3])
        self.assertEqual(len(recent[0]["stdout"]),800)
        self.assertFalse(app.store.create("edit",self.ws).recent_runs())
        with patch("core.request_turn",side_effect=replies(DONE)) as model:
            core.model_agent(FILES,"分析结果",[],[],readonly=False,run_config=CFG,recent_runs=recent)
            self.assertEqual(json.loads(model.call_args.args[0][1]["content"])["recent_runs"],recent)
