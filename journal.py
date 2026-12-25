"""Local execution metrics. Persist only selected metadata, never raw trace details."""
import argparse
from collections import Counter
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
from policy_demo import completion_error

DEFAULT = Path(__file__).resolve().parent / ".devpilot" / "runs.sqlite3"
database = None


def enable():
    global database
    path = os.environ.get("DEVPILOT_DB", str(DEFAULT))
    database = Path(path) if path else None


def summarize(info, session, mode, parent, monitor, patch):
    spans = []
    for e in info["events"]:
        title, fields = e["title"], e["details"]
        span = dict(id=e["span_id"], at=e["at_ms"], ms=e.get("ms"), warning=bool(e.get("warning")))
        if e.get("model_call"):
            span["kind"] = "model"
            usage = fields.get("用量")
            if isinstance(usage,dict):
                for k in ("prompt_tokens","completion_tokens"):
                    if type(usage.get(k)) is int:
                        span[k] = usage[k]
        elif title.startswith("工具 · "):
            span["kind"] = title.split()[-1]
        elif title == "运行降级":
            span.update(kind="fallback", reason=fields["代码"], strategy=fields["策略"])
        elif title == "测试判定":
            span.update(kind="test_result", revision=fields["版本"], result=fields["结果"])
        elif "命中" in fields and isinstance(fields["命中"], list):
            span.update(kind="retrieval", hits=len(fields["命中"]))
        elif title in ("转移被拒绝","格式校验失败","完成检查通过","应用草稿","上下文预算"):
            span["kind"] = title
            if title == "上下文预算":
                span.update(chars=fields["发送字符"], final=fields["保留总结轮"])
            if "版本" in fields:
                span["revision"] = fields["版本"]
        else:
            continue
        spans.append(span)
    reason = info["reason"]
    blocked = bool(patch and completion_error(monitor, patch, "apply"))
    status = ("stopped" if reason else "pending" if blocked else
              "degraded" if any(s["kind"]=="fallback" for s in spans) else "completed")
    return dict(run=info["run_id"], session=session, mode=mode, parent=parent,
                status=status, reason=reason, ms=info["ms"], calls=info["calls"],
                input=info.get("input"), output=info.get("output"), spans=spans,
                revision=monitor.revision if monitor else None,
                passed=monitor.passed if monitor else None, blocked=blocked)


def save(info, session, mode, parent, monitor, patch):
    row = summarize(info, session, mode, parent, monitor, patch)
    info["status"] = row["status"]
    info["stored"] = False
    if database is None:
        return
    try:
        database.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(sqlite3.connect(database, timeout=1)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS runs
                       (id TEXT PRIMARY KEY, created TEXT DEFAULT CURRENT_TIMESTAMP, data TEXT NOT NULL)""")
            db.execute("INSERT INTO runs(id,data) VALUES (?,?)", (row["run"], json.dumps(row)))
        info["stored"] = True
    except (sqlite3.Error, OSError) as exc:
        info["events"].append(dict(title="本次追踪未保存",warning=True,details={"类型":type(exc).__name__}))


def load(path):
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)) as db:
        return [dict(json.loads(data), created=stamp) for stamp,data in
                db.execute("SELECT created,data FROM runs ORDER BY rowid")]


def report(rows):
    issues, modes, cases, tools = Counter(), Counter(), [], Counter()
    for row in rows:
        modes[row["mode"]] += 1
        flags = set()
        if row["reason"]:
            flags.add(row["reason"])
        if row["blocked"]:
            flags.add("UNVERIFIED")
        for span in row["spans"]:
            kind = span["kind"]
            if kind in ("read","retrieve","edit","search","test"):
                tools[kind] += 1
                if span["warning"] and kind != "test":
                    flags.add("TOOL_ERROR")
            if kind == "fallback":
                flags.add(span["reason"])
            elif kind == "转移被拒绝":
                flags.add("GUARD_REJECTED")
            elif kind == "格式校验失败":
                flags.add("INVALID_ACTION")
            elif kind == "test_result" and span["result"] == "error":
                flags.add("TEST_UNAVAILABLE")
        if flags:
            issues.update(sorted(flags))
            cases.append(dict(run=row["run"],mode=row["mode"],status=row["status"],flags=sorted(flags)))
    return dict(runs=len(rows), tools=tools, modes=modes, status=Counter(r["status"] for r in rows),
                calls=sum(r["calls"] for r in rows), ms=sum(r["ms"] for r in rows),
                known_input=sum(r["input"] or 0 for r in rows),
                known_output=sum(r["output"] or 0 for r in rows),
                missing_usage=sum(r["input"] is None for r in rows),
                flags=issues, cases=cases)


if __name__ == "__main__":
    enable()
    parser = argparse.ArgumentParser()
    parser.add_argument("--db",type=Path,default=database)
    parser.add_argument("--run")
    parser.add_argument("--mode")
    parser.add_argument("--compare",type=Path)
    args = parser.parse_args()
    def selected(path):
        if not path or not path.is_file():
            parser.error("未找到记录库，请先运行任务或指定 --db")
        return [r for r in load(path) if not args.mode or r["mode"] == args.mode]
    rows = selected(args.db)
    if args.run:
        result = [r for r in rows if r["run"] == args.run or r["parent"] == args.run]
    elif args.compare:
        result = dict(before=report(selected(args.compare)),after=report(rows))
    else:
        result = report(rows)
    print(json.dumps(result,ensure_ascii=False,indent=2))
