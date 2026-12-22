import unittest
from policy_demo import Monitor, parse_rules


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.m = Monitor(parse_rules("禁止修改 tests/，修改前先跑测试，修改后必须通过测试"))

    def test_batch(self):
        m = self.m.tested(0, "fail")
        self.assertTrue(m.reject("edit", ["src/a.py", "tests/sub/b.py"]))
        self.assertIsNone(m.reject("edit", ["tests_extra/b.py"]))

    def test_baseline(self):
        for result in ("timeout", "empty"):
            self.assertTrue(self.m.tested(0,result).reject("edit", ["a.py"]))
        self.assertIsNone(self.m.tested(0,"fail").reject("edit", ["a.py"]))

    def test_stale(self):
        m = self.m.tested(0,"fail").changed().tested(1,"pass").changed().tested(1,"pass")
        for action in ("finish", "apply"):
            self.assertTrue(m.reject(action))
            self.assertIsNone(m.tested(2,"pass").reject(action))

    def test_unknown(self):
        with self.assertRaises(ValueError):
            parse_rules("不要改 tests/，保持所有接口兼容")
