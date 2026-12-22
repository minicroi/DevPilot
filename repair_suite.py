"""Small, self-contained fault injections for the existing Docker repair harness."""
import getpass
import json
import os
import sys
import subprocess
from pathlib import Path

import bench_agent
import core
from policy_demo import outcome

# title, specification, signature, buggy body, reference body, visible inputs, held-out inputs
TASKS = [
    ("租约", "仅当轮次一致且 now 严格早于 deadline 时才允许写入。", "valid(epoch,current,now,deadline)",
     "now <= deadline", "epoch == current and now < deadline",
     [(1,2,3,5),(1,1,5,5)], [(2,2,1,2),(0,0,8,7),(2,1,0,10)]),
    ("退避", "第 n 次重试从 1 开始，初始 2 秒，之后每次翻倍，最大 60 秒。", "delay(n)",
     "2*n", "min(60,2**n)", [(1,),(4,)], [(2,),(6,),(12,)]),
    ("过滤", "保留首次出现顺序去掉重复任务，返回新列表，元素为字符串。", "unique(ids)",
     "sorted(set(ids))", "list(dict.fromkeys(ids))",
     [(['b','a','b'],),([],)], [(['a','a'],),(['c','b','a'],),(['','x',''],)]),
    ("分页", "按升序从 ids 取严格大于 cursor 的前 size 项，输入已排序。", "page(ids,cursor,size)",
     "[i for i in ids if i>=cursor][:size]", "[i for i in ids if i>cursor][:size]",
     [([1,3,5],3,1),([],1,1)], [([2,4],1,2),([2,4],4,2),([1,5],1,0)]),
    ("分位数", "非空延迟列表求最近秩 P95，秩为 ceil(0.95*N)，从 1 开始。", "p95(xs)",
     "sorted(xs)[int(.95*len(xs))]", "sorted(xs)[(95*len(xs)+99)//100-1]",
     [(list(range(20)),),([3],)], [(list(range(40,0,-1)),),([2,7],),([4]*20,)]),
    ("配额", "剩余配额为上限减去未过期的租约数，最少为 0。到期时刻等于 now 视为过期。", "free(limit,ends,now)",
     "limit-len(ends)", "max(0,limit-sum(e>now for e in ends))",
     [(2,[1,2,3],2),(2,[],0)], [(1,[4,5],1),(3,[2,2],2),(0,[],1)]),
    ("批处理", "把列表分成连续批次，保留不足一批的尾部，n 为正整数。", "batches(xs,n)",
     "[xs[i:i+n] for i in range(0,len(xs)-n+1,n)]","[xs[i:i+n] for i in range(0,len(xs),n)]",
     [([1,2,3],2),([],3)], [([1],5),([1,2],2),([0,1,2],1)]),
    ("优先级", "每项为(优先级,提交时间,编号)，优先级高的先，同级时间早的先，完全相同保持原顺序。", "order(rows)",
     "sorted(rows,reverse=True)", "sorted(rows,key=lambda r:(-r[0],r[1]))",
     [([(2,3,1),(2,1,2)],),([],)], [([(1,1,2),(2,5,1)],),([(2,3,1),(2,3,5)],),([(1,2,3)],)]),
    ("路径", "保护根目录下 tests 目录及所有后代，路径均为已规范化的相对 POSIX 路径。", "protected(path)",
     "path.startswith('tests')", "path=='tests' or path.startswith('tests/')",
     [('tests2/a',),('tests/a',)], [('tests',),('a/tests',),('tests/sub/x',)]),
    ("时间窗", "半开区间 [start,end) 内事件的数量，输入可能无序且重复。", "count(times,start,end)",
     "sum(start<t<=end for t in times)", "sum(start<=t<end for t in times)",
     [([2,2,1,4],2,4),([],0,3)], [([1],1,1),([5,3,3],2,5),([3],3,4)]),
    ("合并", "后一个字典覆盖前一个字典，值为 None 的更新忽略，0 和空串是有效更新。", "merge(old,new)",
     "{**old,**{k:v for k,v in new.items() if v}}","{**old,**{k:v for k,v in new.items() if v is not None}}",
     [({'x':4},{'x':0}),({},{'y':None})], [({'x':3},{'x':None}),({},{'x':''}),({'a':1},{'b':2})]),
    ("告警", "最近 n 项全部为 False 且已有至少 n 项时告警，n 为正整数。", "alert(history,n)",
     "not any(history[-n:])", "len(history)>=n and not any(history[-n:])",
     [([False],2),([True,False,False],2)], [([],1),([False,True],2),([False],1)]),
]


def build(task):
    title, goal, signature, bug, fix, visible, hidden = task
    name = signature.split("(")[0]
    prefix = f"def {signature}:\n    return "
    reference = prefix + fix + "\n"
    # Only the fixed, bundled references above are evaluated in this process.
    namespace = {}
    exec(reference, namespace)

    def assertions(inputs):
        return [f"{name}{args!r} == {namespace[name](*args)!r}" for args in inputs]

    return (title, goal, prefix+bug+"\n", assertions(visible), assertions(hidden)), reference


def main():
    subprocess.run(["docker","image","inspect",core.IMAGE], stdout=subprocess.DEVNULL, check=True)
    live = "--live" in sys.argv
    if live:
        print("DeepSeek Flash · 12 道内置模拟题，每题最多 8 次计费请求。仅发送题目、可见测试和工具反馈。")
        key = getpass.getpass("在此粘贴密钥，输入隐藏。回车开始，留空退出：").strip()
        if not key or not key.isascii() or not key.isprintable():
            return
        os.environ.update(DEVPILOT_KEY=key, DEVPILOT_URL="https://api.deepseek.com/chat/completions")
        core.MODEL = "deepseek-flash"
    folder = Path(__file__).parent / "results"
    folder.mkdir(exist_ok=True)
    target = folder / ("live12.json" if live else "fixtures.json")
    rows = json.loads(target.read_text()) if live and target.exists() else []
    for task in TASKS[len(rows):]:
        case, reference = build(task)
        if live:
            row = bench_agent.run(case, "live")
            if row["errors"]:
                raise SystemExit("模型连接中断，请重新运行续测。")
            row.pop("diff", None)
        else:
            tests = {"tests/test_visible.py": bench_agent.suite(case[3])}
            baseline = outcome(core.tests(dict(tests, **{"solution.py":case[2].encode()})))
            tests["tests/test_extra.py"] = bench_agent.suite(case[4])
            fixed = outcome(core.tests(dict(tests, **{"solution.py":reference.encode()})))
            assert (baseline, fixed) == ("fail", "pass"), (case[0], baseline, fixed)
            row = dict(task=case[0], baseline=baseline, reference=fixed)
        rows.append(row)
        data = json.dumps(rows, ensure_ascii=False, indent=2)
        temp = target.with_suffix(".tmp")
        temp.write_text(data.replace(key, "[redacted]") if live else data)
        temp.replace(target)
        print(row["task"], row.get("success", row.get("reference")), flush=True)
        if live and row["calls"] == 0:
            raise SystemExit("未发出模型请求，请检查运行环境。")
    if live:
        print("通过隐藏回归", sum(r["success"] for r in rows), "/", len(rows))
    print(target)


if __name__ == "__main__":
    main()
