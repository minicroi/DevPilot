import secrets, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from core import *
from policy_demo import Monitor, parse_rules, outcome
active_policy=None

ROOT=Path(__file__).resolve().parent
TOKEN=secrets.token_hex(24)
lock=threading.Lock()
files,patch,history={}, {}, []
version=0

def api(d):
    global files,patch,history,version,active_policy
    op=d["op"]
    trace=Trace()
    steps=[]
    answer=""
    if op in ("import","demo"):
        import sys
        if "rag" in sys.modules:
            sys.modules["rag"].build_index.cache_clear()
        if op == "demo":
            sample = ROOT / "examples" / "TaskLens"
            d = {"files": [(path.relative_to(sample).as_posix(), base64.b64encode(path.read_bytes()))
                           for path in sorted(sample.rglob("*"))
                           if path.is_file() and path.suffix in {".py", ".md", ".json"}]}
        if "semantic" in sys.modules:
            sys.modules["semantic"].vector_index.cache_clear()
        if "symbols" in sys.modules:
            module = sys.modules["symbols"]
            for cached in (module.index, module.split, module.embed_file):
                cached.cache_clear()
        files=unpack(d)
        active_policy=None
        patch,history={},[]
        version+=1
        answer=f"已导入 {len(files)} 个文件。可以查看项目结构、搜索源码或安排任务。"
    elif op!="state":
        if not files or d["version"]!=version: raise ValueError("项目已更新，请刷新页面")
        if op=="download":
            buf=io.BytesIO()
            with zipfile.ZipFile(buf,"w",zipfile.ZIP_DEFLATED) as z:
                for n,b in files.items(): z.writestr(n,b)
            return dict(zip=base64.b64encode(buf.getvalue()).decode())
        if op=="apply":
            if active_policy:
                reason=active_policy.reject("apply")
                if reason: raise ValueError(reason)
            active_policy=None
            files=merged(files,patch)
            patch={}
            answer="已应用到工作副本，可导出 ZIP。"
        elif op=="discard":
            active_policy=None
            patch={}
            answer="已放弃草稿。"
        elif op=="test":
            answer=tests(merged(files,patch))
            if active_policy:
                active_policy=active_policy.tested(active_policy.revision,outcome(answer))
            trace.add("手动运行测试",结果=answer)
        elif op=="ask":
            if patch: raise ValueError("请先处理当前草稿")
            q=d["q"].strip()[:5000]
            if not q: raise ValueError("请输入问题")
            text=d.get("constraints","").strip()
            limit = d.get("max_calls")
            if limit is not None and (type(limit) is not int or not 1 <= limit <= 50):
                raise ValueError("请求上限需为 1 到 50 的整数")
            session=None
            if text:
                if not (d.get("model") and MODEL and d.get("allow_edit") is True and not d.get("rag")):
                    raise ValueError("约束仅支持模型修改模式")
                session=dict(text=text,monitor=Monitor(parse_rules(text)))
            try:
                if d.get("rag"):
                    from rag import ask
                    answer=ask(source(files),q,MODEL if d.get("model") else "",trace,semantic="symbols" if d.get("symbols") else "python" if d.get("python_only") else "hybrid" if d.get("hybrid") else bool(d.get("semantic")))
                    changes={}
                elif d.get("model") and MODEL:
                    answer,changes=model_agent(files,q,history,steps,trace,readonly=d.get("allow_edit") is not True,policy=session,
                                                 max_calls=limit)
                else: answer,changes=offline(files,q,trace)
            except Exception as exc:
                trace.add("请求中断",原因=str(exc)[:500])["warning"]=True
                return dict(error="请使用 DevPilot 目录中的 .venv/bin/python app.py 启动 LangChain。" if isinstance(exc,ImportError) else "任务中断，请展开执行追踪查看原因。",trace=trace.export())
            patch=propose(files,changes)
            active_policy=session["monitor"] if session and patch else None
            if not d.get("rag"):
                history.append([q,answer[:2000]])
        else: raise ValueError("未知操作")
        version+=1
    return dict(trace=trace.export() if trace.events else None,files=list(files),answer=answer,steps=steps,diff=diff(files,patch),model=MODEL,version=version)

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path!="/" or self.headers.get("Host")!=self.server.addr: return self.send_error(404)
        page=(ROOT/"index.html").read_text().replace("TOKEN_HERE",TOKEN).encode()
        self.send_response(200)
        self.send_header("Content-Type","text/html; charset=utf-8")
        self.send_header("X-Frame-Options","DENY")
        self.send_header("Cache-Control","no-store")
        self.end_headers()
        self.wfile.write(page)

    def do_POST(self):
        if self.headers.get("X-Token")!=TOKEN or self.headers.get("Host")!=self.server.addr:
            return self.send_error(403)
        try:
            size=int(self.headers["Content-Length"])
            if not 0<size<32000000: raise ValueError("请求过大")
            data=json.loads(self.rfile.read(size))
            with lock: result=api(data)
        except Exception as exc: result={"error":str(exc)[:500]}
        self.send_response(200)
        self.send_header("Content-Type","application/json")
        self.end_headers()
        self.wfile.write(json.dumps(result).encode())

if __name__=="__main__":
    srv=ThreadingHTTPServer(("127.0.0.1",int(os.getenv("DEVPILOT_PORT","8765"))),Handler)
    srv.addr="127.0.0.1:"+str(srv.server_port)
    print("http://"+srv.addr,flush=True)
    srv.serve_forever()
