"""Scripted, offline negative controls through the app and compiled graph."""
import json
import unittest
from unittest.mock import patch
import app

RULES="禁止修改 tests/，修改前先跑测试，修改后必须通过测试"

PASS="退出码 0\nRan 1 test in 0.01s\nOK"
FAIL="退出码 1\nRan 1 test in 0.01s\nFAILED (failures=1)"
TEST={"action":"test"}
DONE={"action":"finish","answer":"完成"}
EDIT={"action":"edit","files":{"x.py":"x=1"}}


class GuardIntegration(unittest.TestCase):
    def setUp(self):
        app.api({"op":"demo"})

    def ask(self,actions,results=(),rules=RULES):
        with patch.object(app,"MODEL","script"),patch("core.tests",side_effect=results),patch(
                "core.request_turn",side_effect=[(json.dumps(a),False) for a in actions]):
            response=app.api(dict(op="ask",version=app.version,q="修复",allow_edit=True,
                                  model=True,constraints=rules))
        self.assertNotIn("error",response)
        return [e["details"]["原因"] for e in response["trace"]["events"] if e["title"]=="转移被拒绝"]

    def test_mixed_batch(self):
        bad=dict(action="edit",files={"x.py":"x=1","tests/b.py":"pass"})
        self.assertIn("禁止修改",self.ask([TEST,bad,DONE],[FAIL])[0])
        self.assertFalse(app.patch)

    def test_skip_baseline(self):
        self.assertIn("先运行",self.ask([EDIT,DONE])[0])
        self.assertFalse(app.patch)

    def test_zero_baseline(self):
        self.assertIn("先运行",self.ask([TEST,EDIT,DONE],["退出码 0\nRan 0 tests in 0s\nOK"])[0])

    def test_stale_finish(self):
        edit2=dict(action="edit",files={"x.py":"x=2"})
        self.assertEqual(len(self.ask([TEST,EDIT,TEST,edit2,DONE,TEST,DONE],[FAIL,PASS,PASS])),1)
        app.api(dict(op="apply",version=app.version))
        self.assertEqual(app.files["x.py"],b"x=2")

    def test_manual_apply_after_failure(self):
        self.ask([TEST,EDIT,TEST,DONE,DONE,DONE],[FAIL,FAIL])
        self.assertTrue(app.patch)
        with self.assertRaisesRegex(ValueError,"尚未通过"):
            app.api(dict(op="apply",version=app.version))
        with patch("app.tests",return_value=PASS):
            app.api(dict(op="test",version=app.version))
        app.api(dict(op="apply",version=app.version))
        self.assertIn("x.py",app.files)

    def test_manual_retest_invalidates(self):
        self.ask([TEST,EDIT,TEST,DONE],[FAIL,PASS])
        with patch("app.tests",return_value=FAIL):
            app.api(dict(op="test",version=app.version))
        with self.assertRaisesRegex(ValueError,"尚未通过"):
            app.api(dict(op="apply",version=app.version))

    def test_unsupported(self):
        with self.assertRaisesRegex(ValueError,"无法解析"):
            self.ask([],rules="不要修改 tests/，保持接口兼容")
