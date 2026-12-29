import io
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import app
import start_deepseek


class BrowserKeyTests(unittest.TestCase):
    def test_connect(self):
        data = dict(op="connect", deepseek_key="sk-browser")
        with patch("start_deepseek.urlopen", return_value=io.BytesIO(
                b'{"choices":[{"message":{"content":"OK"}}],"usage":{"total_tokens":9}}')) as send:
            self.assertEqual(app.api(data), {"tokens":9})
            self.assertEqual(json.loads(send.call_args.args[0].data)["messages"],
                             [{"role":"user","content":"Reply only OK"}])
        with patch("start_deepseek.urlopen", side_effect=HTTPError("",401,"",{},None)):
            with self.assertRaisesRegex(ValueError,"401"):
                app.api(data)
        with self.assertRaises(ValueError):
            app.api(dict(op="connect",deepseek_key="invalid\nkey"))

    def test_request_scope(self):
        app.api(dict(op="demo"))
        with patch.dict(app.os.environ,DEVPILOT_URL="http://localhost/",DEVPILOT_KEY="terminal"):
            for rag, target, question in [(False,"core.urlopen","你好"),(True,"rag.urlopen","city")]:
                with patch(target,return_value=io.BytesIO(b'{"choices":[{"message":{"content":"OK"}}]}')) as send:
                    result=app.api(dict(op="ask",model=True,rag=rag,q=question,
                                        version=app.version,deepseek_key="sk-browser"))
                    self.assertIn("OK",result["answer"])
                    req=send.call_args.args[0]
                    self.assertEqual(req.full_url,start_deepseek.URL)
                    self.assertEqual(req.get_header("Authorization"),"Bearer sk-browser")
                    self.assertEqual(json.loads(req.data)["model"],start_deepseek.MODEL)
                    self.assertNotIn("sk-browser",json.dumps(result))
                self.assertEqual(app.Trace().key,"terminal")
