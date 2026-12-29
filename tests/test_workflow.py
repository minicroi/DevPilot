import json
import unittest
from unittest.mock import patch
import core

EDIT = {"action":"edit","files":{"a.py":"x=1"}}
TEST = {"action":"test"}
DONE = {"action":"finish","answer":"完成"}
PASS = "退出码 0\nRan 1 test in 0.003s\n\nOK"


class WorkflowTests(unittest.TestCase):
    def scenario(self, actions, readonly=False, files=None):
        self.trace=core.Trace()
        replies=[(json.dumps(a),False) for a in actions]
        with patch("core.request_turn",side_effect=replies) as call:
            answer,changes=core.model_agent(files or {}, "处理任务",[],[],self.trace,readonly=readonly,legacy_tests=True)
            self.assertEqual(call.call_count,len(actions))
            return answer,changes

    def test_permissions(self):
        with patch("core.run_tool") as tool:
            self.assertEqual(self.scenario([EDIT,TEST,DONE],True),("完成",{}))
            tool.assert_not_called()

    def test_invalidate_and_retest(self):
        edit2=dict(action="edit",files={"a.py":"x=2"})
        with patch("core.tests",return_value=PASS) as tests:
            answer,changes=self.scenario([EDIT,TEST,edit2,DONE,TEST,DONE])
            self.assertEqual(tests.call_count,2)
            self.assertEqual((answer,changes),("完成",edit2["files"]))

    def test_no_tests_or_failure(self):
        with patch("core.tests",side_effect=["退出码 0\nRan 0 tests in 0s","退出码 1\nRan 1 test in 0s"]):
            answer,_=self.scenario([EDIT,TEST,DONE,TEST,DONE])
            self.assertIn("尚未通过测试",answer)

    def ranks(self):
        return [e["details"]["新排名"] and e["details"]["新排名"][-3:] for e in self.trace.events if e["title"]=="终止性检查"]

    def test_new_queries_same_lines(self):
        actions = [dict(action="search",query=str(i)) for i in range(4)]
        answer,_ = self.scenario(actions,True,{"a.py":b"x=1"})
        self.assertIn("没有新进展",answer)
        self.assertEqual(self.ranks(),[(0,0,2),(0,0,1),(0,0,0),None])

    def test_cross_tool_overlap(self):
        actions = [dict(action="read",path="a.py"),dict(action="search",query="alpha"),
                   dict(action="retrieve",method="tfidf",query="alpha"),DONE]
        self.scenario(actions,True,{"a.py":b"alpha = 1"})
        self.assertEqual(self.ranks(),[(0,0,2),(0,0,1),(0,0,0)])

    def test_long_productive_run(self):
        files = {f"file{i}.txt":b"hello" for i in range(10)}
        actions = [dict(action="read",path=name) for name in files] + [DONE]
        answer,_ = self.scenario(actions,True,files)
        self.assertEqual(answer,"完成")
        self.assertEqual(self.ranks(),[(0,i,2) for i in reversed(range(10))])

    def test_reject_loop(self):
        answer,_ = self.scenario([EDIT,TEST,dict(action="random")], True)
        self.assertIn("没有新进展",answer)

    def test_identical_patch_and_retests(self):
        with patch("core.tests",return_value=PASS):
            answer,_ = self.scenario([EDIT,EDIT,TEST,TEST,TEST,DONE])
        self.assertEqual(answer,"完成")
        self.assertEqual(self.ranks(),[(1,2,2),(1,2,1),(1,1,2),(1,1,1),(1,1,0)])

    def test_cost_stop_before_request(self):
        with patch("workflow.INPUT_CHARS",1):
            answer,_ = self.scenario([])
        self.assertIn("输入字符",answer)

    def test_replay_shortest_counterexample(self):
        from tests.check_finish import check
        self.assertIsNone(check()[2])
        path = check(stale=True)[2]
        self.assertEqual(path, ("test:pass", "edit:python", "finish"))
        actions = {"test:pass": TEST, "edit:python": EDIT, "finish": DONE}
        with patch("core.tests", return_value=PASS):
            answer, _ = self.scenario([actions[a] for a in path] + [TEST, DONE])
        self.assertEqual(answer, "完成")
        rejected = [e["details"]["动作"] for e in self.trace.events
                    if e["title"] == "转移被拒绝"]
        self.assertEqual(rejected, ["finish"])
