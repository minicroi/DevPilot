import io
import json
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

import app
import key_store
import live_agent


def slow(pipe):
    pipe.send(dict(stage="waiting"))
    time.sleep(25)


class LiveTests(unittest.TestCase):
    def test_stop(self):
        server, client = socket.socketpair()
        stop = threading.Event()
        with server, client:
            start = time.monotonic()
            result = live_agent.run(lambda item: stop.set(), server, stop, (), target=slow)
            self.assertTrue(result["cancelled"])
            self.assertEqual(result["events"][0]["title"], "waiting")
            self.assertLess(time.monotonic()-start, 10)

    def test_saved_key(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(key_store, "KEY_FILE", Path(folder)/"devpilot"/".key"):
            self.assertIsNone(key_store.load())
            with patch("start_deepseek.check", return_value=5):
                result=app.api(dict(op="connect",deepseek_key="test-only",remember=True))
            self.assertTrue(result["saved"])
            self.assertNotIn("test-only",json.dumps(result))
            self.assertEqual(key_store.KEY_FILE.stat().st_mode & 0o777,0o600)
            self.assertEqual(key_store.load(),"test-only")
            with patch("start_deepseek.check", side_effect=ValueError("failed")):
                with self.assertRaises(ValueError):
                    app.api(dict(op="connect",deepseek_key="new-test",remember=True))
            self.assertEqual(key_store.load(),"test-only")
            app.api(dict(op="forget"))
            self.assertIsNone(key_store.load())

    def test_save_without_network_and_verify_saved(self):
        import io
        with tempfile.TemporaryDirectory() as folder, patch.object(key_store, "KEY_FILE", Path(folder)/".key"):
            with patch("start_deepseek.urlopen") as send:
                self.assertEqual(app.api(dict(op="save_key",deepseek_key="local-example")),dict(saved=True))
                send.assert_not_called()
                send.return_value=io.BytesIO(b'{"data":[{"id":"test"}]}')
                self.assertEqual(app.api(dict(op="verify")),dict(verified=True))
                req=send.call_args.args[0]
                self.assertEqual(req.full_url,"https://api.deepseek.com/models")
                self.assertEqual(req.get_method(),"GET")
                self.assertEqual(req.get_header("Authorization"),"Bearer local-example")
                self.assertIsNone(req.data)
                send.side_effect=TimeoutError()
                with self.assertRaisesRegex(ValueError,"模型列表"):
                    app.api(dict(op="verify",deepseek_key="another-example"))
                self.assertEqual(key_store.load(),"local-example")

def scripted_edit(pipe,*args):
    def run_program(files,config):
        if args[2]=="stop":
            time.sleep(20)
        return dict(exit_code=0,timeout=False,duration_ms=1)
    actions=[dict(action="edit",files={"a.py":"x=2"}),dict(action="run"),
             dict(action="finish",answer="完成")]
    with patch("core.request_turn",side_effect=[(json.dumps(a),False) for a in actions]), patch("workflow.run_program",run_program):
        live_agent.worker(pipe,*args)


class EditStreamTests(unittest.TestCase):
    def setUp(self):
        ws=app.Workspace({"a.py":b"x=1"})
        ws.config=app.RunConfig("a.py")
        store=app.Conversations(ws)
        replacement=patch.object(app,"store",store)
        replacement.start()
        self.addCleanup(replacement.stop)
        self.chat=store.create("edit",ws)
        self.data=dict(op="edit_stream",task="a"*32,q="edit",chat=self.chat.id,
                       version=0,revision=0,deepseek_key="example",config_id=ws.config_id,constraints="禁止修改 benchmark.py")
        self.handler=Mock(wfile=io.BytesIO())

    def stream(self):
        run=live_agent.run
        def simulate(send,conn,stop,args):
            def progress(item):
                send(item)
                if self.data["q"]=="stop" and "正在 Docker" in item["stage"]:
                    app.jobs[self.data["task"]].set()
            return run(progress,conn,stop,args,target=scripted_edit)
        server,client=socket.socketpair()
        with server,client,patch("live_agent.run",simulate):
            self.handler.connection=server
            app.Handler.stream_agent(self.handler,self.data)
        items=[json.loads(line) for line in self.handler.wfile.getvalue().splitlines()]
        self.assertNotIn(self.data["task"],app.jobs)
        self.assertEqual(self.chat.workspace.files,{"a.py":b"x=1"})
        self.assertIn("正在暂存修改 · a.py",[i.get("stage") for i in items])
        return items[-1]["result"]

    def test_edit_preserves_policy_and_draft(self):
        result=self.stream()
        self.assertIn("+x=2",result["diff"])
        self.assertTrue(self.chat.active_policy.reject("edit",["benchmark.py"]))
        self.assertEqual(self.chat.history,[["edit","完成"]])

    def test_cancel_during_run_discards_partial_edit(self):
        self.data["q"]="stop"
        start=time.monotonic()
        result=self.stream()
        self.assertLess(time.monotonic()-start,10)
        self.assertTrue(result["messages"][-1]["stopped"])
        self.assertFalse(self.chat.patch or self.chat.history or self.chat.active_policy)

    def test_reject_mode_mismatch_and_pending_draft(self):
        self.chat.mode="model"
        with self.assertRaisesRegex(ValueError,"不匹配"):
            app.Handler.stream_agent(self.handler,self.data)
        self.chat.mode="edit"
        self.chat.patch={"a.py":"x=3"}
        with self.assertRaisesRegex(ValueError,"草稿"):
            app.Handler.stream_agent(self.handler,self.data)
        self.assertEqual(self.chat.patch,{"a.py":"x=3"})

    def test_late_stop_or_workspace_change_never_commits(self):
        for change in ("stop","revision"):
            def finish(send,conn,stop,args):
                if change=="stop":
                    stop.set()
                else:
                    self.chat.workspace.revision+=1
                return dict(answer="done",changes={"a.py":"x=3"})
            self.data["version"]=self.chat.version
            with patch("live_agent.run",finish):
                app.Handler.stream_agent(self.handler,self.data)
            self.assertFalse(self.chat.patch or self.chat.history)
