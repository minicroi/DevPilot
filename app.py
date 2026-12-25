import secrets, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from core import *
from runtime import Run, record_test
from policy_demo import completion_error
from resilience import failure
import journal
session_id=uuid.uuid4().hex
draft_id=None
active_policy=None

ROOT=Path(__file__).resolve().parent
TOKEN=secrets.token_hex(24)
lock=threading.Lock()
files,patch,history={}, {}, []
version=0

def api(d):
    global session_id, draft_id
    op = d["op"]
    if op not in ("ask", "test", "apply", "discard"):
        result = handle(d, Trace())
        if op in ("import", "demo"):
            session_id, draft_id = uuid.uuid4().hex, None
        return result
    trace = Trace()
    run = None
    if not files or d["version"] != version:
        raise ValueError("项目已更新，请刷新页面")
    if op == "ask":
        if patch:
            raise ValueError("请先处理当前草稿")
        run = Run.prepare(d, MODEL)
    parent = draft_id
    try:
        result = handle(d, trace, run)
    except Exception:
        if not trace.reason:
            trace.stop("REQUEST_ERROR")
        raise
    finally:
        info = trace.export()
        journal.save(info, session_id, run.mode if run else op, parent, active_policy, patch)
    if op == "ask" and patch:
        draft_id = trace.run_id
    if op in ("apply", "discard"):
        draft_id = None
    result["trace"] = info
    return result


def handle(d, trace, run=None):
    global files,patch,history,version,active_policy
    op=d["op"]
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
            reason=completion_error(active_policy,patch,"apply")
            if reason or not patch:
                trace.stop("APPLY_BLOCKED")
                raise ValueError(reason or "没有可应用的草稿")
            trace.add("应用草稿",版本=active_policy.revision)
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
            status=record_test(trace,active_policy.revision if active_policy else 0,answer)
            if active_policy:
                active_policy=active_policy.tested(active_policy.revision,status)
            trace.add("手动运行测试",结果=answer)
        elif op=="ask":
            try:
                answer,patch,active_policy=run.execute(files,history,steps,trace)
            except Exception as exc:
                code=failure(exc) if trace.events and trace.events[-1].get("model_call") else "RUNTIME_ERROR"
                trace.stop(code)
                trace.add("请求中断",原因=str(exc)[:500])["warning"]=True
                return dict(error="任务中断，请展开执行追踪查看原因。")
            if run.mode in ("read","edit","offline") and not trace.reason:
                history.append([run.question,answer[:2000]])
        else: raise ValueError("未知操作")
        version+=1
    return dict(trace=None,blocked=completion_error(active_policy,patch,"apply") if patch else None,files=list(files),answer=answer,steps=steps,diff=diff(files,patch),model=MODEL,version=version)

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
    journal.enable()
    srv=ThreadingHTTPServer(("127.0.0.1",int(os.getenv("DEVPILOT_PORT","8765"))),Handler)
    srv.addr="127.0.0.1:"+str(srv.server_port)
    print("http://"+srv.addr,flush=True)
    srv.serve_forever()
