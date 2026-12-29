"""Run an Agent task in a disposable process. Only the parent commits drafts and history."""
import multiprocessing
import select
import socket
import signal
import sys
import time


def worker(pipe, files, history, question, key, limit, exploration=None, editing=False, session=None, run_config=None, recent_runs=None, checkpoint=None, prior_trace=None):
    from core import model_agent
    from tracing import Trace
    if editing:
        # Unwind the temporary test directory and Docker cleanup on cancellation.
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    trace = Trace(key)
    def publish(text):
        if trace.key:
            text = text.replace(trace.key, "[已隐藏]")
        pipe.send(dict(stage=text[:220]))
    trace.publish = publish
    try:
        interaction=checkpoint
        if checkpoint:
            trace.events=list(prior_trace["events"])
            trace.start-=prior_trace["ms"]/1000
            publish(f"已收到回答 · 从第 {interaction['state']['calls']+1} 轮继续")
        else:
            publish("正在分析项目结构")
        answer, changes = model_agent(files, question, history, [], trace,
                                readonly=not editing, policy=session, max_calls=limit, exploration=exploration, run_config=run_config,
                                recent_runs=recent_runs, interaction=interaction)
        result = dict(answer=answer, trace=trace.export())
        if interaction and "state" in interaction:
            result["checkpoint"]=interaction
        if editing:
            result.update(changes=changes, monitor=session["monitor"] if session else None)
        pipe.send(result)
    except Exception as exc:
        trace.add("请求中断", 原因=str(exc)[:500])["warning"] = True
        pipe.send(dict(error="任务中断，请展开执行追踪查看原因。", trace=trace.export()))
    finally:
        pipe.close()


def disconnected(conn):
    if not select.select([conn], [], [], 0)[0]:
        return False
    return not conn.recv(1, socket.MSG_PEEK)


def run(send, conn, stop, args, target=worker):
    ctx = multiprocessing.get_context("spawn")
    reader, writer = ctx.Pipe(duplex=False)
    proc = ctx.Process(target=target, args=(writer, *args))
    start = time.monotonic()
    events = []
    proc.start()
    writer.close()
    try:
        while not stop.is_set() and not disconnected(conn):
            if not reader.poll(.15):
                continue
            try:
                item = reader.recv()
            except EOFError:
                return dict(error="Agent 任务意外退出，请检查本地依赖。")
            if "stage" not in item:
                return item
            elapsed = round(time.monotonic()-start, 1)
            events.append(dict(title=item["stage"], details={"开始时间（秒）":elapsed}))
            send(item)
        return dict(cancelled=True, events=events)
    finally:
        if proc.is_alive():
            proc.terminate()
        proc.join(2)
        if proc.is_alive():
            proc.kill()
            proc.join()
        reader.close()
        proc.close()
