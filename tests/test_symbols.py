import json
import unittest
from unittest.mock import patch

import app
import core
from context_window import compact
from tracing import Trace


class AgentV3Tests(unittest.TestCase):
    def test_last_round_cannot_invoke_another_tool(self):
        trace = Trace()
        read = json.dumps(dict(action="read", path="a.py"))
        with patch("core.request_turn", return_value=(read, False)) as model:
            answer, _ = core.model_agent({"a.py":b"pass"}, "read", [], [], trace, max_calls=2)
        self.assertIn("未完成", answer)
        self.assertIn("最后一次", model.call_args.args[0][0]["content"])
        self.assertEqual(sum(e["title"] == "工具 · read" for e in trace.events), 1)

    def test_repeated_lines(self):
        block = "line of repeated evidence\n" * 10
        first = dict(role="user", content="工具结果\n" + block)
        second = dict(role="user", content="工具结果\n" + block + "unique line")
        result = compact([first, second])
        self.assertEqual(result[0], first)
        self.assertIn("重复内容", result[1]["content"])
        self.assertTrue(result[1]["content"].endswith("unique line"))
        self.assertIn(block, second["content"])

    @unittest.skipUnless(app.Path(".models/bge-small-en-v1.5/model_quantized.onnx").exists(), "BGE assets missing")
    def test_symbol_tool_and_ui(self):
        app.api(dict(op="demo"))
        reply = app.api(dict(op="ask", version=app.version, rag=True, symbols=True, q="city"))
        self.assertIn(".py:L", reply["answer"])
        self.assertEqual(reply["trace"]["events"][0]["details"]["通道"], ["BGE"])
        self.assertEqual(reply["trace"]["calls"], 0)
        files = {"f.py": b"class Foo:\n    async def run(self):\n        return 1\n"}
        evidence = set()
        result, _ = core.run_tool(files, {}, dict(action="retrieve", method="symbols", query="run"),
                                  Trace(), evidence=evidence)
        self.assertIn("async def run", result)
        self.assertIn(("f.py", 2), evidence)
        draft = {"f.py": "def updated(): return 3"}
        result, _ = core.run_tool(files, draft, dict(action="retrieve", method="symbols", query="updated"),
                                  Trace())
        self.assertIn("updated", result)
        self.assertNotIn("async def run", result)
