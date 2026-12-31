import io
import json
import unittest
from unittest.mock import patch

import app
import rag
from tracing import Trace


class RetrievalTests(unittest.TestCase):
    def setUp(self):
        app.api({"op":"demo"})

    def test_retrieval_and_update(self):
        texts = {"one.py":"def resume_task():\n    return True"}
        question = "resume_task"
        result = rag.ask(texts, question, "", Trace())
        self.assertIn("one.py:L1-L2",result)
        texts["one.py"]="def finish(): pass"
        with patch("rag.urlopen") as api:
            self.assertIn("未匹配",rag.ask(texts,question,"fake",Trace()))
            api.assert_not_called()

    def test_rag(self):
        question="city 和 days 如何影响住宿费？"
        def ask(model):
            return app.api(dict(op="ask",version=app.version,rag=True,model=model,q=question))
        docs=ask(False)
        self.assertIn("main.py:L",docs["answer"])
        self.assertEqual(docs["trace"]["calls"],0)
        raw=json.dumps({"choices":[{"message":{"content":"依据 [1]"}}]}).encode()
        with patch.dict(rag.os.environ,DEVPILOT_URL="http://localhost/"),patch("app.MODEL","fake"),patch("rag.urlopen",return_value=io.BytesIO(raw)) as api:
            answer=ask(True)
            api.assert_called_once()
            messages=json.loads(api.call_args.args[0].data)["messages"]
        self.assertTrue(answer["trace"]["events"][0]["details"]["复用索引"])
        self.assertIn(docs["answer"].split("\n\n",1)[1],messages[1]["content"])
        self.assertIn("检索来源",answer["answer"])

    @unittest.skipUnless(app.Path('.models/bge-small-en-v1.5/model_quantized.onnx').exists(),'本地模型尚未下载')
    def test_local_bge(self):
        for i,q in enumerate(['city 和 days 如何影响住宿费？','旅行预算包含哪些费用？']):
            r=app.api(dict(op='ask',rag=True,semantic=True,version=app.version,q=q))
            t=r['trace']
            self.assertEqual(t['calls'],0)
            self.assertEqual(t['events'][0]['details']['复用索引'],bool(i))
            hits=t["events"][1]["details"]["命中"]
            self.assertEqual({d["ref"].split(":")[0] for d in hits},{"main.py","README.md"})

    def test_agent_retrieves_from_draft(self):
        import core
        actions = iter([
            {"action":"edit","files":{"notes.md":"replaycheckpoint 需要复用原步骤编号"}},
            {"action":"retrieve","method":"tfidf","query":"replaycheckpoint"},
            {"action":"finish","answer":"见 notes.md 第 1 行"},
        ])
        requests = []
        def mock(req, timeout):
            requests.append(json.loads(req.data))
            reply = {"choices":[{"message":{"content":json.dumps(next(actions))}}]}
            return io.BytesIO(json.dumps(reply).encode())
        with patch.dict(core.os.environ,DEVPILOT_URL="http://localhost/"),patch("core.urlopen",mock),patch("rag.urlopen") as nested:
            trace=Trace()
            core.model_agent(app.files,"写入笔记后检索",[],[],trace,readonly=False)
            nested.assert_not_called()
        self.assertIn("notes.md:L1-L1",requests[-1]["messages"][-1]["content"])
        self.assertNotIn("notes.md",app.files)
        self.assertEqual(trace.export()["calls"],3)

    def test_rrf_keeps_ranks_and_distinct_offsets(self):
        def doc(i):
            return rag.Document(page_content="x",metadata=dict(source="a.py",start_index=i))
        a,b,c=map(doc,range(3))
        out=rag.fuse({"tfidf":[a,b],"semantic":[b,c]})
        self.assertEqual(len(out),3)
        self.assertEqual(out[0].metadata["ranks"],{"tfidf":2,"semantic":1})
        self.assertNotIn("ranks",b.metadata)

    def test_python_scope(self):
        with patch("semantic.retrieve",return_value=[]) as dense:
            response=app.api(dict(op="ask",version=app.version,q="lodging",rag=True,python_only=True))
        self.assertTrue(all(n.endswith(".py") for n in dense.call_args.args[0]))
        self.assertIn("main.py:L",response["answer"])
        self.assertEqual(response["trace"]["calls"],0)
