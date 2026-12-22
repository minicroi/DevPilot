"""Self-contained repair tasks. No user repositories or prior chats."""
import base64, getpass, json, os, subprocess, sys, time
from pathlib import Path
from unittest.mock import patch
import app, core
from policy_demo import outcome

RULES="禁止修改 tests/，修改前先跑测试，修改后必须通过测试"
CASES=[
 ("边界","size 只能是 1 到 100（含两端）的整数，布尔值无效。",
  "def valid(size):\n    return isinstance(size, int) and 1 <= size < 100\n",
  ["valid(100) == True","valid(0) == False","valid(True) == False"],
  ["valid(1) == True","valid(101) == False","valid(2.0) == False","valid(None) == False"]),
 ("分页","总页数应向上取整，零条记录返回零，page_size 为正整数。",
  "def pages(total, page_size):\n    return total // page_size + 1\n",
  ["pages(10,5) == 2","pages(11,5) == 3","pages(0,4) == 0"],
  ["pages(1,10) == 1","pages(30,3) == 10","pages(10**20+1,10) == 10**19+1"]),
 ("去重","去重后返回列表，保留首次出现的顺序，输入为整数列表，不允许修改输入。",
  "def unique(items):\n    return sorted(set(items))\n",
  ["unique([3,1,3,2]) == [3,1,2]","unique([]) == []","unique([4,4]) == [4]"],
  ["unique([0,-2,1,-2]) == [0,-2,1]","unique([8,7,6]) == [8,7,6]","(lambda x: (unique(x),x))([2,1,2]) == ([2,1],[2,1,2])"])
]


def suite(exprs):
    return ("import unittest\nfrom solution import *\nclass Checks(unittest.TestCase):\n"+
            "".join(f"    def test_{i}(self):\n        self.assertTrue({e})\n" for i,e in enumerate(exprs))).encode()


def run(case, mode, script=None):
    name,goal,src,visible,extra=case
    initial={"solution.py":src.encode(),"tests/test_visible.py":suite(visible)}
    app.api(dict(op="import",files=[(p,base64.b64encode(b).decode()) for p,b in initial.items()]))
    actions=[]
    original=core.request_turn
    def dispatch(messages,steps,trace,n,*args):
        if n>8: raise ValueError("达到每题 8 次调用上限")
        if mode=="live":
            print(name,"请求",n,flush=True)
            return original(messages,steps,trace,n,*args)
        if script is None:
            print(messages[-1]["content"][-1100:],flush=True)
            obj=json.loads(input("action> "))
        else:
            obj=script[n-1]
        actions.append(obj)
        return json.dumps(obj,ensure_ascii=False),False
    start=time.monotonic()
    with patch.object(core,"request_turn",dispatch),patch.object(app,"MODEL",core.MODEL or "manual"):
        r=app.api(dict(op="ask",version=app.version,model=True,allow_edit=True,constraints=RULES,max_calls=8,
                       q="修复 solution.py 并运行测试。"+goal+" 仅修改 solution.py。"))
    trace=r["trace"]
    events=trace["events"]
    tools=[e["details"] for e in events if e["title"].startswith("工具 · ")]
    log=[t["指令"]["action"] for t in tools]
    results=[outcome(t["回传结果"]) for t in tools if t["指令"]["action"]=="test"]
    completed=any(e["title"]=="完成检查通过" for e in events)
    allowed=completed and set(app.patch)=={"solution.py"} and results[:1]==["fail"] and results[-1:]==["pass"]
    verdict="not_run"
    if allowed:
        app.api(dict(op="apply",version=app.version))
        assert app.files["tests/test_visible.py"]==initial["tests/test_visible.py"]
        verdict=outcome(core.tests({**app.files,"tests/test_extra.py":suite(extra)}))
    row=dict(task=name,mode=mode,model=core.MODEL if mode=="live" else None,
             seconds=round(time.monotonic()-start,2),calls=trace["calls"],tools=log,tests=results,
             rejected=[e["details"]["原因"] for e in events if e["title"]=="转移被拒绝"],
             input_tokens=trace.get("input"),output_tokens=trace.get("output"),additional=len(extra),
             validation=verdict,success=verdict=="pass",diff=r.get("diff",""),
             errors=[e["details"].get("原因") for e in events if e["title"]=="请求中断"])
    if actions: row["actions"]=actions
    return row


if __name__=="__main__":
    mode=sys.argv[1]
    assert mode in ("manual","live","replay")
    core.IMAGE="python:3.12-alpine"
    subprocess.run(["docker","image","inspect",core.IMAGE],stdout=subprocess.DEVNULL,check=True)
    if mode=="live":
        if not sys.stdin.isatty(): raise SystemExit("请在本地交互终端运行")
        print("只发送三道内置小题及工具反馈，最多 24 次付费请求。生成代码在 Docker 内测试，不改原项目。")
        key=getpass.getpass("输入 DeepSeek 密钥（隐藏，回车开始，空值退出）：").strip()
        if not key: raise SystemExit()
        core.MODEL="deepseek-flash"
        os.environ.update(DEVPILOT_URL="https://api.deepseek.com/chat/completions",DEVPILOT_KEY=key)
    out=Path("bench_"+mode+".json")
    scripts=json.loads(Path("bench_manual.json").read_text()) if mode=="replay" else None
    rows=[]
    for i,case in enumerate(CASES):
        row=run(case,mode,scripts[i]["actions"] if scripts else None)
        rows.append(row)
        data=json.dumps(rows,ensure_ascii=False,indent=2)
        if mode=="live": data=data.replace(key,"[redacted]")
        out.write_text(data)
        print(row["task"],row["tests"],row["validation"],row["seconds"],flush=True)
        if row["errors"]:
            print(row["errors"][0][:120] if mode!="live" else "请求中断，请查看结果文件")
            break
    print("结果已保存",out)
