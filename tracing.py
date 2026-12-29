"""Per-task snapshots. No headers, credentials, or automatic disk logging."""
import start_deepseek
import copy
import json
import os
import time
from contextlib import contextmanager


class Trace:
    def __init__(self, browser_key=None):
        self.browser_key = browser_key
        self.start = time.perf_counter()
        self.events = []
        self.last_usage = None

    @property
    def url(self):
        return start_deepseek.URL if self.browser_key else os.getenv("DEVPILOT_URL")

    @property
    def key(self):
        return self.browser_key or os.getenv("DEVPILOT_KEY")

    def model(self, default):
        return start_deepseek.MODEL if self.browser_key else default

    publish = None

    def add(self, title, **fields):
        if self.publish:
            if title == "AST 结构解析":
                self.publish(f"已分析 {fields['Python文件数']} 个 Python 文件")
            elif title == "关键词检索":
                self.publish(f"关键词检索 · 共 {fields['片段总数']} 个候选片段")
            elif title == "上下文预算":
                self.publish(f"第 {fields['轮次']} 轮 · 准备发送 {fields['发送字符']} 字符")
            elif title.startswith("工具 · "):
                self.publish(title + " 已返回")
            elif title in ("格式校验失败","转移被拒绝","完成检查通过"):
                self.publish(title + " " + fields.get("原因",""))

        event = dict(title=title, details=copy.deepcopy(fields))
        self.events.append(event)
        return event

    @contextmanager
    def request(self, payload, number):
        if self.publish:
            self.publish(f"第 {number} 轮 · 等待 {payload['model']} 回复")
        event = self.add(f"模型请求 #{number}", 请求体=payload)
        event["model_call"] = True
        start = time.perf_counter()
        try:
            yield event["details"]
        except Exception as exc:
            event["details"]["异常"] = str(exc)[:500]
            event["warning"] = True
            raise
        finally:
            self.last_usage = event["details"].get("用量")
            event["ms"] = round(1000*(time.perf_counter()-start))
            if self.publish and not event.get("warning"):
                usage = event["details"].get("用量") or {}
                self.publish(f"第 {number} 轮返回 · {event['ms']/1000:.1f} 秒 · 输入 {usage.get('prompt_tokens','?')} / 输出 {usage.get('completion_tokens','?')} tokens")

    def export(self):
        calls = [e["details"] for e in self.events if e.get("model_call")]
        info = dict(events=self.events, calls=len(calls), ms=round(1000*(time.perf_counter()-self.start)))
        usage = [c.get("用量", {}) for c in calls]
        if all(isinstance(u.get(k),int) for u in usage for k in ("prompt_tokens","completion_tokens")):
            p = sum(u["prompt_tokens"] for u in usage)
            c = sum(u["completion_tokens"] for u in usage)
            info.update(input=p,output=c)
            if (calls and self.url==start_deepseek.URL
                    and calls[0]["请求体"]["model"]=="deepseek-flash"):
                info["estimate"] = (2*p+8*c)/1_000_000
        key=self.key
        if key:
            def clean(x):
                if isinstance(x,str): return x.replace(key,"[已隐藏]")
                if isinstance(x,list): return [clean(v) for v in x]
                if isinstance(x,dict): return {clean(k):clean(v) for k,v in x.items()}
                return x
            return clean(info)
        return info
