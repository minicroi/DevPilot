import argparse
import json
import os
import sys
import time
import uuid
from pathlib import Path
from collections import Counter

from agent import BASE, HINTS, choose, execute
from service import FAULTS, server

GOAL = "检查正常任务、参数边界、重复提交和失败状态，遇到异常时收集证据。"


def save(path, obj):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf8")
    tmp.replace(path)


def report(folder, state):
    trace = state["trace"]
    issues = sorted({r["issue"] for r in trace if "issue" in r})
    covered = sum((Counter(r["action"] for r in trace) & Counter(BASE)).values())
    usage = state["usage"]
    summary = dict(issues=issues, steps=len(trace), covered=covered,
                   calls=len(usage), tokens=sum(u.get("total_tokens", 0) for u in usage)
                   if all("total_tokens" in u for u in usage) else None,
                   seconds=round(state["seconds"], 3), status=state["status"])
    title = "、".join(issues) or "已执行步骤未发现异常"
    lines = ["# TaskLens · " + title, "", state["goal"], "",
             f"策略 {state['mode']} ｜ {state['status']} ｜ 基础步骤覆盖 {covered}/{len(BASE)} ｜ 模型调用 {len(usage)} 次", ""]
    for issue in issues:
        refs = [str(i) for i, r in enumerate(trace, 1) if r.get("issue") == issue]
        lines.append(f"- {issue} · 见步骤 {', '.join(refs)}。排查建议为{HINTS[issue]}。")
    lines += ["", "| 步骤 | 动作 | 预期 | 实际 | 异常 |", "|---|---|---|---|---|"]
    for i, row in enumerate(trace, 1):
        body = row["body"] if i > 1 else "已读取契约"
        lines.append(f"| {i} | {row['action']} | {row.get('expected','—')} | {row['status']} {body} | {row.get('issue','')} |")
    (folder / "report.md").write_text("\n".join(lines)+"\n", encoding="utf8")
    save(folder / "summary.json", summary)
    return summary


def run(folder, fault="clean", mode="adaptive", budget=20, pause=None, goal=GOAL, model="", resume=False):
    path = folder / "state.json"
    if resume:
        state = json.loads(path.read_text(encoding="utf8"))
    else:
        folder.mkdir(parents=True, exist_ok=False)
        state = dict(fault=fault, mode=mode, budget=budget, goal=goal, model=model,
                     trace=[], pending=None, usage=[], seconds=0, status="running")
        save(path, state)
    trace = state["trace"]
    with server(folder / "service.sqlite", state["fault"]) as url:
        while state["status"] in ("running", "paused"):
            start = time.monotonic()
            state["status"] = "running"
            if len(trace) >= state["budget"]:
                state["status"] = "budget"
                break
            if not state["pending"]:
                action, usage = choose(trace, state["mode"], state["goal"], state["model"])
                if state["mode"] == "model" and trace:
                    state["usage"].append(usage)
                if action == "finish":
                    state["status"] = "finished"
                    state["seconds"] += time.monotonic() - start
                    break
                state["pending"] = action
                save(path, state)
            row = execute(url, state["pending"], trace, str(len(trace)+1))
            trace.append(row)
            state["pending"] = None
            state["seconds"] += time.monotonic() - start
            if pause and len(trace) >= pause:
                state["status"] = "paused"
            save(path, state)
            if state["status"] == "paused":
                break
    save(path, state)
    return report(folder, state)


def evaluate(root, modes, repeats, model):
    rows = []
    for mode in modes:
        for n in range(repeats):
            for fault in FAULTS:
                folder = root / f"{mode}-{n+1}-{fault}"
                result = run(folder, fault, mode, model=model)
                trace = json.loads((folder / "state.json").read_text())["trace"]
                evidence = any(r["action"].startswith("logs:") for r in trace)
                rows.append(dict(mode=mode, fault=fault, logs=evidence, **result))
                save(root / "results.json", rows)
        group = [r for r in rows if r["mode"] == mode]
        hits = sum(r["fault"] in r["issues"] for r in group)
        false = sum(bool(r["issues"]) for r in group if r["fault"] == "clean")
        logs = sum(r["logs"] for r in group if r["fault"] in ("stuck", "swallowed"))
        print(f"{mode}  命中 {hits}/{4*repeats}  正常误报 {false}/{repeats}  状态异常取日志 {logs}/{2*repeats}  平均步骤 {sum(r['steps'] for r in group)/len(group):.1f}")
    return rows


def main():
    p = argparse.ArgumentParser(description="TaskLens 本地接口测试")
    p.add_argument("command", choices=["run", "resume", "eval"])
    p.add_argument("--dir", type=Path)
    p.add_argument("--fault", choices=FAULTS, default="swallowed")
    p.add_argument("--mode", choices=["fixed", "adaptive", "model"], default="adaptive")
    p.add_argument("--model", default=os.getenv("TASKLENS_MODEL", ""))
    p.add_argument("--goal", default=GOAL)
    p.add_argument("--budget", type=int, default=20)
    p.add_argument("--pause", type=int)
    p.add_argument("--repeat", type=int, default=1)
    args = p.parse_args()
    if args.command == "resume" and not args.dir:
        p.error("请指定 --dir")
    if args.mode == "model" and not args.model:
        p.error("请指定 --model 或 TASKLENS_MODEL")
    if args.repeat < 1 or args.budget < 1:
        p.error("repeat 和 budget 必须为正数")
    root = args.dir or Path("runs") / uuid.uuid4().hex[:10]
    print(root.resolve(), flush=True)
    if args.command == "eval":
        modes = ["fixed", "adaptive"] + (["model"] if args.mode == "model" else [])
        evaluate(root, modes, args.repeat, args.model)
    else:
        print(run(root, args.fault, args.mode, args.budget, args.pause, args.goal,
                  args.model, args.command == "resume"))
        print(root / "report.md")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
        sys.exit(f"运行中断，检查目录、模型配置及响应格式。已有进度可用 resume 恢复。{exc}")
