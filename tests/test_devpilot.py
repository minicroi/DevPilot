import unittest
from unittest.mock import patch
import app, core, json, io

class PilotTests(unittest.TestCase):
    def simulate(self,question,replies):
        requests=[]
        def mock(req,timeout):
            requests.append(json.loads(req.data))
            data={"choices":[{"message":{"content":replies.pop(0)}}]}
            return io.BytesIO(json.dumps(data).encode())
        with patch.dict(core.os.environ,DEVPILOT_URL="https://api.deepseek.com/chat/completions"),patch("core.urlopen",mock):
            answer,changes=core.model_agent(app.files,question,[],[])
        return answer,changes,requests

    def test_greeting(self):
        answer,_,requests=self.simulate("你好",["你好，我可以分析代码。"])
        self.assertIn("分析代码",answer)
        self.assertEqual(len(requests),1)
        self.assertNotIn("response_format",requests[0])
        self.assertNotIn("agent.py",str(requests))

    def test_extra_data(self):
        final='{"action":"finish","answer":"入口在 main.py"}'
        with patch("core.tests") as test:
            answer,_,requests=self.simulate("入口在哪",['{"action":"test"}'+final,final+final])
            test.assert_not_called()
        self.assertEqual(answer,"入口在 main.py")
        self.assertNotIn('{"action":"test"}'+final,str(requests[1]))

    def test_invalid_finish(self):
        answer,changes,requests=self.simulate("分析代码",['{"action":"edit","files":{"x.py":"pass"}}尾注',
            '{"action":"finish","answer":"我会重新尝试。"}'])
        self.assertEqual(len(requests),2)
        self.assertFalse(changes)
        self.assertIn("停止重试",answer)

    def setUp(self):
        app.api({"op":"demo"})

    def call(self,op,**kw):
        return app.api(dict(op=op,version=app.version,**kw))

    def test_discard(self):
        self.assertIn("DEV_GUIDE",self.call("ask",q="生成文档")["diff"])
        self.call("discard")
        self.assertNotIn("DEV_GUIDE.md",core.unpack(self.call("download")))

    def test_paths(self):
        for bad in ("../escape.py","/tmp/foo","x/../a","x/.env"):
            with self.assertRaises(ValueError):
                core.safe(bad)

    def test_loop(self):
        replies=[dict(action="search",query="choose"),dict(action="read",path="agent.py"),
                 dict(action="edit",files={"notes.md":"see agent.py"}),
                 dict(action="finish",answer="草稿已生成")]
        def mock(req,timeout):
            return io.BytesIO(json.dumps({"choices":[{"message":{"content":json.dumps(replies.pop(0))}}]}).encode())
        with patch.dict(core.os.environ,DEVPILOT_URL="http://localhost/"),patch("core.urlopen",mock):
            steps=[]
            answer,patches=core.model_agent(app.files,"生成笔记",[],steps,readonly=False)
            self.assertEqual(len(steps),3)
            self.assertEqual(patches["notes.md"],"see agent.py")
            self.assertNotIn("notes.md",app.files)

    def test_trace_retry(self):
        replies=iter(['{"action":"read","path":"README.md"}','bad-output',
                      '{"action":"finish","answer":"测试助手"}'])
        def mock(req,timeout):
            return io.BytesIO(json.dumps(dict(usage=dict(prompt_tokens=40,completion_tokens=5),
                choices=[dict(message=dict(content=next(replies)))])).encode())
        with patch.dict(core.os.environ,DEVPILOT_URL="https://api.deepseek.com/chat/completions",
                        DEVPILOT_KEY="fake-private-key"),patch("app.MODEL","deepseek-flash"),patch("core.MODEL","deepseek-flash"),patch("core.urlopen",mock):
            trace=self.call("ask",model=True,q="介绍一下这个项目是做什么的")["trace"]
        self.assertEqual((trace["calls"],trace["input"],trace["output"]),(3,120,15))
        self.assertAlmostEqual(trace["estimate"],0.00036)
        self.assertNotIn("fake-private-key",json.dumps(trace))
        events=trace["events"]
        calls=[e["details"] for e in events if e.get("model_call")]
        self.assertEqual(len(calls[0]["请求体"]["messages"]),2)
        self.assertIn("TaskLens",calls[1]["请求体"]["messages"][-1]["content"])
        self.assertNotIn("上次输出无效",calls[1]["请求体"]["messages"][-1]["content"])
        self.assertIn("上次输出无效",calls[2]["请求体"]["messages"][-1]["content"])
        self.assertEqual(calls[1]["模型原文"],"bad-output")
        self.assertTrue(any(e.get("warning") for e in events))

    def test_trace_failure(self):
        with patch.dict(core.os.environ,DEVPILOT_URL="http://localhost/"),patch("app.MODEL","fake"),patch("core.urlopen",side_effect=TimeoutError("timeout")):
            result=self.call("ask",model=True,q="你好")
        self.assertIn("error",result)
        self.assertEqual(result["trace"]["calls"],1)
        self.assertNotIn("input",result["trace"])
