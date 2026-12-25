"""Run the P0 repair suite in an isolated results directory, from a local TTY."""
import getpass
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import app
import bench_agent
import core
import journal
from repair_suite import TASKS, build


def main():
    if not sys.stdin.isatty():
        raise SystemExit("请在本机终端运行。")
    subprocess.run(["docker","image","inspect",core.IMAGE],stdout=subprocess.DEVNULL,check=True)
    print("DeepSeek Flash · P0 真实复测。仅发送内置题目、可见源码和工具反馈。")
    print("每题最多 8 次计费请求，含重试。先跑首题，通过后再选择是否继续其余 11 题。")
    key = getpass.getpass("输入 DeepSeek API Key（隐藏输入，回车开始，留空退出）：").strip()
    if not key or not key.isascii() or not key.isprintable():
        return
    core.MODEL = app.MODEL = "deepseek-flash"
    os.environ.update(DEVPILOT_KEY=key, DEVPILOT_URL="https://api.deepseek.com/chat/completions")
    (Path(__file__).resolve().parent/"results").mkdir(exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="P0-live-",dir=Path(__file__).resolve().parent/"results"))
    journal.database = folder/"runs.sqlite3"
    print("本次结果",folder)
    rows = []
    for task in TASKS:
        case,_ = build(task)
        row = bench_agent.run(case,"live")
        row.pop("diff",None)
        row.update(errors=["REQUEST_ERROR"] * len(row["errors"]),rejected=["BLOCKED"] * len(row["rejected"]))
        rows.append(row)
        temp = folder/"live12.tmp"
        temp.write_text(json.dumps(rows,ensure_ascii=False,indent=2).replace(key,"[redacted]"))
        temp.replace(folder/"live12.json")
        print(row["task"],"通过" if row["success"] else "未通过","请求",row["calls"],"耗时",row["seconds"],"秒")
        if not row["calls"] or (len(rows)==1 and not row["success"]):
            print("已停止，请检查模型、Docker 和运行摘要。")
            break
        if journal.database.exists():
            reason=next((r["reason"] for r in reversed(journal.load(journal.database)) if r["mode"]=="edit"),None)
            if reason and reason.startswith(("MODEL_", "TEST_UNAVAILABLE", "RUNTIME_ERROR")):
                print("已停止",reason)
                break
        if len(rows)==1 and input("继续剩余 11 题（最多再计费 88 次）？输入 y 继续：").strip().lower()!="y":
            break
    print("通过",sum(r["success"] for r in rows),"/ 已跑",len(rows),"，共请求",sum(r["calls"] for r in rows),"次。")


if __name__=="__main__":
    main()
