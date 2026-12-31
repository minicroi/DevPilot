from conversations import Conversation, Conversations, Workspace
import key_store
import live_agent
from runner import RunConfig, run_program
from exploration import ExplorationConfig
import start_deepseek
import secrets, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from core import *
from policy import Monitor, parse_rules, outcome
active_policy=None

ROOT=Path(__file__).resolve().parent
TOKEN=secrets.token_hex(24)
lock=threading.Lock()
files,patch,history={}, {}, []
version=0
jobs={}
active_chats=set()
jobs_lock=threading.Lock()

def api(d):
    """Keep the original single-session interface for regression tests."""
    global files,patch,history,version,active_policy
    chat=Conversation(Workspace(files), "legacy", history=history, patch=patch,
                      version=version, active_policy=active_policy)
    result=operate(d,chat)
    files,patch,history=chat.workspace.files,chat.patch,chat.history
    version,active_policy=chat.version,chat.active_policy
    return result


def operate(d,chat):
    workspace=chat.workspace
    files,patch,history=workspace.files,chat.patch,chat.history
    version,active_policy=chat.version,chat.active_policy
    op=d["op"]
    if op=="forget":
        key_store.forget()
        return dict(saved=False)
    key=d.get("deepseek_key")
    if key is not None: key_store.validate(key)
    if op=="verify":
        start_deepseek.verify_access(key_store.validate(key or key_store.load()))
        return dict(verified=True)
    if op=="save_key":
        key_store.save(key)
        return dict(saved=True)
    if op=="connect":
        if not key: raise ValueError("请先粘贴 API Key。")
        tokens=start_deepseek.check(key)
        if d.get("remember") is True:
            key_store.save(key)
            return dict(tokens=tokens,saved=True)
        return dict(tokens=tokens)
    if op=="ask" and d.get("model") and not key and chat.mode!="legacy":
        key=key_store.load()
    trace=Trace(key if op=="ask" and d.get("model") else None)
    model=trace.model(MODEL)
    steps=[]
    answer=""
    if op in ("import","demo"):
        import sys
        if "rag" in sys.modules:
            sys.modules["rag"].build_index.cache_clear()
        if op == "demo":
            name=d.get("sample","TripLab")
            if name != "TripLab":
                raise ValueError("未知示例项目。")
            workspace.name=name
            sample = ROOT / "examples" / name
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
        if patch and op in ("test","apply") and chat.base!=workspace.revision:
            raise ValueError("另一条对话已修改工作区，旧草稿无法应用。请放弃草稿后重新生成。")
        if op=="apply":
            if not patch: raise ValueError("当前对话没有草稿。")
            if active_policy:
                reason=active_policy.reject("apply")
                if reason: raise ValueError(reason)
            active_policy=None
            files=merged(files,patch)
            workspace.revision+=1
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
            if chat.mode!="legacy" and d.get("model") and not model:
                raise ValueError("请先配置 DeepSeek。")
            session=None
            if text:
                if not (d.get("model") and model and d.get("allow_edit") is True and not d.get("rag")):
                    raise ValueError("约束仅支持模型修改模式")
                session=dict(text=text,monitor=Monitor(parse_rules(text)))
            try:
                if d.get("rag"):
                    from rag import ask
                    sources = source(files)
                    methods = (("symbols", "symbols"), ("python_only", "python"),
                               ("hybrid", "hybrid"), ("semantic", True), ("tfidf", False))
                    default = False
                    if chat.mode == "rag":
                        default = "symbols" if any(p.lower().endswith(".py") for p in sources) else True
                    method = next((value for key, value in methods if d.get(key)), default)
                    answer = ask(sources, q, model if d.get("model") else "", trace,
                                 semantic=method, history=history if chat.mode == "rag" else ())
                    changes={}
                elif d.get("model") and model:
                    answer,changes=model_agent(files,q,history,steps,trace,readonly=d.get("allow_edit") is not True,policy=session,
                                                 max_calls=limit,exploration=ExplorationConfig.from_request(d),
                                                 run_config=workspace.config,legacy_tests=chat.mode=="legacy")
                else: answer,changes=offline(files,q,trace)
            except Exception as exc:
                trace.add("请求中断",原因=str(exc)[:500])["warning"]=True
                return dict(error="请使用 DevPilot 目录中的 .venv/bin/python app.py 启动 LangChain。" if isinstance(exc,ImportError) else "任务中断，请展开执行追踪查看原因。",trace=trace.export())
            patch=propose(files,changes)
            active_policy=session["monitor"] if session and patch else None
            chat.base=workspace.revision
            if chat.mode=="legacy" and not d.get("rag"):
                history.append([q,answer[:2000]])
        else: raise ValueError("未知操作")
        version+=1
    workspace.files=files
    chat.patch,chat.active_policy=patch,active_policy
    if chat.mode=="legacy":
        chat.history,chat.version=history,version
    return dict(trace=trace.export() if trace.events else None,files=list(files),answer=answer,steps=steps,diff=diff(files,patch),model=MODEL,version=version)

store=Conversations()


def view(chat=None, workspace=None):
    ws=chat.workspace if chat else workspace or store.current
    waiting=None
    if chat and chat.pending:
        cp=chat.pending["checkpoint"]
        waiting=dict(question=cp["question"],options=cp["options"],
                     left=cp["state"]["progress"].asks_left,budget=cp["guide"].config.budget,
                     draft=diff(ws.files,cp["state"]["patch"]),stale=ws.revision!=chat.pending["revision"])
    return dict(waiting=waiting,chats=store.listing(),current=chat.summary() if chat else None,
                messages=chat.messages if chat else [],files=list(ws.files),project=ws.name,
                version=chat.version if chat else 0,revision=ws.revision,
                diff=diff(ws.files,chat.patch) if chat else "",
                run_config=ws.config.public() if ws.config else None,config_id=ws.config_id,
                saved=key_store.KEY_FILE.is_file(),model=MODEL,stream_edit=True,exploration_budget=ExplorationConfig.budget)


def chat_api(data):
    op=data["op"]
    if op=="state":
        return view(store.chats.get(data.get("chat")))
    if op in ("demo","import"):
        ws=Workspace()
        operate(data,Conversation(ws,"offline"))
        if op=="import": ws.name=str(data.get("name") or "本地项目")[:100]
        if op=="demo":
            ws.config=RunConfig("main.py")
        store.current=ws
        for c in store.chats.values():
            if not c.workspace.files: c.workspace=ws
        return view(store.chats.get(data.get("chat")) if data.get("empty") else None)
    if op=="new":
        ws=store.get(data).workspace if data.get("chat") else store.current
        return view(store.create(data["mode"],ws))
    if op=="download":
        ws=store.get(data).workspace if data.get("chat") else store.current
        return operate(dict(op="download",version=0),Conversation(ws,"offline"))
    chat=store.get(data)
    if op=="rename":
        name=data["title"].strip()
        if not 1<=len(name)<=64: raise ValueError("请输入 1 到 64 个字符。")
        chat.title=name
        return view(store.chats.get(data.get("active",chat.id)))
    if op=="delete":
        del store.chats[chat.id]
        return view(store.chats.get(data.get("active")))
    if op=="cancel_wait":
        store.check(data)
        if not chat.pending or chat.id in active_chats:
            raise ValueError("当前任务未在等待回答。")
        chat.messages[-1]["answer"]="已取消等待，本次任务的临时草稿已放弃。"
        chat.pending={}
        chat.version+=1
        return view(chat)
    if chat.pending:
        raise ValueError("请先回答 Agent 的问题或取消等待。")
    if op not in ("ask","apply","discard"):
        raise ValueError("未知操作")
    store.check(data)
    if op=="ask":
        if chat.mode=="edit":
            if not chat.workspace.config: raise ValueError("请先在工作区选择运行入口。")
            check_run_rules(data.get("constraints","").strip())
        if chat.mode=="model": raise ValueError("请使用只读流式接口。")
        data=dict(data,model=chat.mode in ("edit","rag"),rag=chat.mode in ("retrieve","rag"),
                  allow_edit=chat.mode=="edit")
    result=operate(data,chat)
    chat.record(data["q"].strip()[:5000] if op=="ask" else "",result)
    return view(chat)


def check_run_rules(text):
    if not text:
        return None
    rules=parse_rules(text)
    if rules.baseline or rules.require_pass:
        raise ValueError("运行模式仅支持文件保护约束，例如禁止修改 benchmark.py。")
    return dict(text=text,monitor=Monitor(rules))


def run_settings(data):
    """Snapshot under lock, release it during Docker and model calls."""
    def target():
        chat=store.check(data) if data.get("chat") else None
        ws=chat.workspace if chat else store.current
        if chat and chat.pending: raise ValueError("等待回答时不能更改运行配置或手动运行。")
        if data.get("config_id")!=ws.config_id or data.get("revision")!=ws.revision:
            raise ValueError("工作区或运行配置已变化，请刷新。")
        return chat,ws
    with lock:
        chat,ws=target()
        files=ws.files
        if data["op"]=="configure":
            ws.config=RunConfig.parse(files,data.get("entry"),data.get("arguments",""),data.get("timeout",45))
            ws.config_id=secrets.token_hex(16)
            return view(chat,ws)
        if data["op"]=="run":
            config=ws.config
            if not config: raise ValueError("请先保存运行入口。")
            if chat and chat.patch:
                if chat.base!=ws.revision: raise ValueError("草稿已过期，请重新生成。")
                files=merged(files,chat.patch)
    if data["op"]=="recommend":
        key=data.get("deepseek_key") or key_store.load()
        if key: key_store.validate(key)
        if not (key or MODEL): raise ValueError("请先配置 DeepSeek。")
        trace=Trace(key)
        try:
            path=recommend_entry(files,trace)
        except Exception:
            raise ValueError("未能推荐有效入口，请重试或手动选择。") from None
        with lock:
            target()
        return dict(entry=path,calls=trace.export()["calls"])
    report=run_program(files,config)
    with lock:
        target()
        report.update(workspace_revision=ws.revision,draft=bool(chat and chat.patch))
        if chat:
            trace=Trace()
            trace.start-=report.get("duration_ms",0)/1000
            trace.add("程序运行",**report)["warning"]=report["exit_code"]!=0
            chat.record("",dict(trace=trace.export()))
        return dict(report=report,state=view(chat,ws))


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path not in ("/","/ui.js","/ui.css") or self.headers.get("Host")!=self.server.addr: return self.send_error(404)
        name,mime={"/":("index.html","text/html"),"/ui.css":("ui.css","text/css"),
                   "/ui.js":("ui.js","text/javascript")}[self.path]
        page=(ROOT/name).read_text().replace("TOKEN_HERE",TOKEN).encode()
        self.send_response(200)
        self.send_header("Content-Type",mime+"; charset=utf-8")
        self.send_header("X-Frame-Options","DENY")
        self.send_header("Cache-Control","no-store")
        self.end_headers()
        self.wfile.write(page)

    def stream_agent(self, data):
        task=data["task"]
        if not re.fullmatch("[0-9a-f]{32}",task):
            raise ValueError("任务编号无效")
        q=data["q"].strip()[:5000]
        key=data.get("deepseek_key") or key_store.load()
        if key: key_store.validate(key)
        if not q or not (key or MODEL):
            raise ValueError("请先连接模型并输入问题。")
        with lock:
            chat=store.check(data)
            editing=data["op"]=="edit_stream"
            if chat.mode!=("edit" if editing else "model"):
                raise ValueError("当前对话模式与任务不匹配。")
            if chat.patch: raise ValueError("请先处理当前草稿")
            if not chat.workspace.files: raise ValueError("请先导入项目。")
            pending=chat.pending
            if bool(pending)!=(data.get("resume") is True):
                raise ValueError("等待状态已变化，请重新打开对话。")
            checkpoint={}
            prior_trace=None
            if pending:
                if pending["revision"]!=chat.workspace.revision:
                    raise ValueError("项目已变更，无法在新版本上继续原任务。")
                checkpoint=dict(pending["checkpoint"],reply=q)
                prior_trace=chat.messages[-1]["trace"]
                session=pending["session"]
                config=pending["config"]
                exploration=checkpoint["guide"].config
            else:
                session=check_run_rules(data.get("constraints","").strip()) if editing else None
                config=chat.workspace.config if editing else None
                if editing and not config: raise ValueError("请先在工作区选择运行入口。")
                if editing and data.get("config_id")!=chat.workspace.config_id:
                    raise ValueError("运行配置已变化，请刷新。")
                exploration=ExplorationConfig.from_request(data)
            args=(chat.workspace.files,chat.history[-4:],q,key,None if editing else 8,
                  exploration,editing,session,config,chat.recent_runs() if editing and not pending else [],
                  checkpoint,prior_trace)
            stop=threading.Event()
            with jobs_lock:
                if task in jobs or chat.id in active_chats: raise ValueError("任务正在运行。")
                jobs[task]=stop
                active_chats.add(chat.id)

        def send(item):
            self.wfile.write((json.dumps(item)+"\n").encode())
            self.wfile.flush()

        try:
            self.send_response(200)
            self.send_header("Content-Type","application/x-ndjson")
            self.send_header("Cache-Control","no-store")
            self.end_headers()
            send(dict(stage="正在恢复原任务" if pending else "修改与运行任务已启动 · 等待确认后才应用" if editing else "只读任务已启动 · 最多 8 轮"))
            try:
                result=live_agent.run(send,self.connection,stop,args)
            except Exception:
                result=dict(error="无法完成 Agent 任务，请检查本地服务。")
            with lock:
                with jobs_lock:
                    jobs.pop(task,None)
                    if stop.is_set() and not result.get("cancelled"):
                        result=dict(cancelled=True,trace=result.get("trace"))
                try:
                    store.check(data)
                    if editing and not pending and data["config_id"]!=chat.workspace.config_id:
                        raise ValueError("运行配置已变化，本次草稿未保存。")
                    if pending and result.get("error"):
                        raise ValueError(result["error"]+" 原任务仍在等待，可重新发送回答。")
                    if result.get("cancelled"):
                        if not result.get("events"):
                            result["events"]=[dict(title="任务已停止",details={"开始时间（秒）":0})]
                    elif result.get("checkpoint"):
                        propose(chat.workspace.files,result["checkpoint"]["state"]["patch"])
                    elif editing and not result.get("error"):
                        draft=propose(chat.workspace.files,result["changes"])
                        chat.patch=draft
                        chat.active_policy=result.get("monitor") if draft else None
                        chat.base=chat.workspace.revision
                    chat.record_agent(q,result,config,session)
                    result=view(chat)
                except ValueError as exc:
                    result=dict(error=str(exc))
            send(dict(result=result))
        except OSError:
            pass
        finally:
            with lock:
                active_chats.discard(chat.id)
            with jobs_lock:
                if jobs.get(task) is stop: jobs.pop(task)

    def do_POST(self):
        if self.headers.get("X-Token")!=TOKEN or self.headers.get("Host")!=self.server.addr:
            return self.send_error(403)
        try:
            size=int(self.headers["Content-Length"])
            if not 0<size<32000000: raise ValueError("请求过大")
            data=json.loads(self.rfile.read(size))
            if data.get("op") in ("readonly","edit_stream"):
                return self.stream_agent(data)
            if data.get("op") in ("verify","save_key","forget","connect"):
                result=operate(data,Conversation(Workspace(),"offline"))
            elif data.get("op") in ("configure","recommend","run"):
                result=run_settings(data)
            elif data.get("op")=="stop":
                with jobs_lock:
                    stop=jobs.get(data["task"])
                    if stop: stop.set()
                    result=dict(stopping=bool(stop))
            else:
                with lock: result=chat_api(data)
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
