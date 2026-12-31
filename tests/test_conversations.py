import unittest
from unittest.mock import patch
import app


class ConversationTests(unittest.TestCase):
    def setUp(self):
        override=patch.object(app,"store",app.Conversations())
        override.start()
        self.addCleanup(override.stop)
        app.chat_api(dict(op="demo"))

    def new(self,mode):
        x=app.chat_api(dict(op="new",mode=mode))
        return x["current"]["id"]

    def send(self,cid,q="",op="ask",**extra):
        chat=app.store.chats[cid]
        return app.chat_api(dict(op=op,chat=cid,version=chat.version,
                                 revision=chat.workspace.revision,q=q,**extra))

    def test_rag_defaults_to_bge_and_respects_explicit_method(self):
        cid = self.new("rag")
        with patch("rag.ask", return_value="ok") as ask, patch("key_store.load", return_value="example"):
            self.send(cid, "Where is the budget calculated?")
            self.assertEqual(ask.call_args.kwargs["semantic"], "symbols")
            self.send(cid, "city", tfidf=True)
            self.assertIs(ask.call_args.kwargs["semantic"], False)
            self.send(cid, "README", semantic=True)
            self.assertIs(ask.call_args.kwargs["semantic"], True)
            app.store.current.files = {"notes.md": b"budget"}
            self.send(cid, "budget")
            self.assertIs(ask.call_args.kwargs["semantic"], True)

    def test_isolation_and_fixed_mode(self):
        app.store.current.config=app.RunConfig("main.py")
        one=self.new("edit")
        two=self.new("edit")
        sent=[]
        def fake(files,q,history,*args,**kwargs):
            sent.append((list(history),kwargs["readonly"]))
            return "ok",{}
        with patch("app.model_agent",fake),patch("key_store.load",return_value="example"):
            self.send(one,"first",allow_edit=False,model=False,rag=True)
            self.send(two,"second")
            self.send(one,"third")
        self.assertEqual(sent,[([],False),([],False),([["first","ok"]],False)])
        self.assertEqual(len(app.chat_api(dict(op="state",chat=one))["messages"]),2)
        self.send(one,op="rename",title="first conversation")
        self.assertEqual(app.store.chats[one].title,"first conversation")
        self.send(one,op="delete")
        self.assertNotIn(one,app.store.chats)
        self.assertEqual(app.store.chats[two].history,[["second","ok"]])

    def test_workspace_and_drafts(self):
        a,b=self.new("offline"),self.new("offline")
        self.send(a,"生成文档")
        self.assertFalse(app.store.chats[b].patch)
        self.send(b,"生成测试")
        self.send(a,op="apply")
        self.assertIn("DEV_GUIDE.md",app.store.chats[b].workspace.files)
        with self.assertRaisesRegex(ValueError,"另一条对话"):
            self.send(b,op="apply")
        self.send(b,op="discard")
        app.chat_api(dict(op="demo"))
        self.assertNotIn("DEV_GUIDE.md",app.store.current.files)
        self.assertIn("DEV_GUIDE.md",app.store.chats[a].workspace.files)

    def test_triplab_demo(self):
        demo=app.chat_api(dict(op="demo",sample="TripLab"))
        self.assertEqual(set(demo["files"]),{"README.md","main.py"})
        self.assertEqual(demo["run_config"]["entry"],"main.py")
        self.assertEqual(demo["run_config"]["arguments"],"")
        self.assertEqual(app.chat_api(dict(op="demo"))["project"],"TripLab")

    def test_reject_unknown_sample(self):
        old=app.store.current
        with self.assertRaises(ValueError):
            app.chat_api(dict(op="demo",sample="other"))
        self.assertIs(old,app.store.current)

    def test_retrieve_cannot_become_agent(self):
        c=self.new("retrieve")
        with patch("app.model_agent") as agent,patch("rag.urlopen") as model:
            state=self.send(c,"city",model=True,allow_edit=True,rag=False)
            agent.assert_not_called()
            model.assert_not_called()
            self.assertIn("本地检索结果",state["messages"][0]["answer"])
