import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from io import BytesIO

from main import run
from agent import execute, ask_model
from service import FAULTS, server


class TaskLensTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_contract_and_faults(self):
        for fault in FAULTS:
            with self.subTest(fault=fault):
                result = run(self.root / fault, fault)
                self.assertEqual(result["issues"], [] if fault == "clean" else [fault])
                self.assertEqual(result["covered"], 11)
                self.assertEqual(result["steps"], {"stuck": 16, "swallowed": 14}.get(fault, 12))

    def test_resume(self):
        folder = self.root / "paused"
        self.assertEqual(run(folder, "duplicate", pause=3)["status"], "paused")
        resumed = run(folder, resume=True)
        self.assertEqual(resumed["issues"], ["duplicate"])
        self.assertEqual(resumed["steps"], 12)

    def test_replay_after_interrupted_write(self):
        db = self.root / "test.db"
        with server(db, "duplicate") as url:
            row = execute(url, "submit:normal", [], "1")
        with server(db, "duplicate") as url:
            self.assertEqual(row, execute(url, "submit:normal", [], "1"))
            self.assertEqual(execute(url, "retry:normal", [row], "2")["issue"], "duplicate")

    def test_budget(self):
        self.assertEqual(run(self.root / "short", budget=2)["status"], "budget")

    def test_model_loop(self):
        def reply(action):
            obj = {"choices": [{"message": {"content": json.dumps({"action": action})}}],
                   "usage": {"total_tokens": 12}}
            return BytesIO(json.dumps(obj).encode())
        with patch("agent.request.urlopen", side_effect=[reply("submit:zero"), reply("finish")]):
            result = run(self.root / "model", "validation", "model", model="fake")
            self.assertEqual(result["issues"], ["validation"])
            self.assertEqual(result["tokens"], 24)
        with patch("agent.request.urlopen", return_value=reply("poll:missing")):
            with self.assertRaises(ValueError):
                ask_model([], ["submit:normal"], "test", "fake")
