# 开发与评测

[返回使用指南](../README.md)

## 一次修复怎么运行

```mermaid
flowchart LR
    A[问题与仓库摘要] --> P[plan 生成动作]
    P --> G{guard 校验}
    G -->|拒绝原因| P
    G -->|读操作| R[搜索 / 检索 / 阅读]
    G -->|编辑| E[更新内存补丁]
    G -->|验证| T[Docker unittest]
    R --> P
    E --> P
    T --> P
    G -->|满足结束条件| D[展示差异与测试结果]
```

- [执行控制](../workflow.py) 使用 LangGraph 编排模型决策与工具调用。[运行时监视器](../policy_demo.py) 支持「禁止修改 tests/，修改前先跑测试，修改后必须通过测试」。修改会使旧测试结果失效。
- [函数检索](../symbols.py) 按 AST 边界切分 Python 函数和方法。BM25 与 MiniLM 分别召回最多 20 个候选，按 RRF 合并名次，按文件和符号去重，返回前四条引用。缓存按路径和内容复用未修改文件的向量。
- [隔离执行](../core.py) 在禁网、只读挂载、限制 CPU 和内存的容器中运行测试。默认镜像适合标准库项目。请仅运行可信代码。

## 补丁验收与运行追踪

[Runtime](../runtime.py) 统一解析任务模式、工具权限与请求预算。普通 Python 草稿每次修改后都要重新测试，Agent 完成与用户手动应用使用[同一版本检查](../policy_demo.py)。可用 TaskLens 的「生成测试」验证，复测通过前应用按钮保持禁用。

- 模型暂时超时或服务繁忙时，项目 Agent 在预算内最多重试一次。测试环境不可用时保留草稿，禁止把未验证的 Python 修改应用到副本。
- MiniLM 不可用时，函数定位可单独运行 BM25，语义检索回退到 TF-IDF。单轮生成失败时可直接查看源码证据。
- 网页默认在 `.devpilot/runs.sqlite3` 保存运行摘要，使用任务 ID 关联修复、手动测试和应用。执行 `python journal.py --mode edit` 查看统计，用 `python journal.py --run 运行ID` 查看事件。设置 `DEVPILOT_DB` 为空字符串关闭存储。完整追踪含源码和对话，手动导出前请检查分享范围。

## 评测

| 实验 | 条件 | 结果 |
|---|---|---|
| [函数定位](results/summary.json) | 6 个 Python 包，205 个文档首行查询，索引移除文档字符串 | 原分块混合检索与函数检索的 Hit@4 分别为 93/205 和 109/205，MRR@4 为 0.3004 和 0.3618 |
| [增量更新](results/index.json) | requests 的 18 个文件中改动 1 个文件的注释，模型预热后测 3 轮 | 全量重建与复用向量的更新加查询中位耗时分别为 9.21 s 和 1.34 s，前四条引用一致 |
| [模拟修复](results/live12.json) | DeepSeek Flash，每题指定目标文件，2 个可见测试和 3 个隐藏测试 | 12 道单函数题全部验收通过，初测 54 次模型请求 |
| [升级后复测](repair-evaluation.md) | 同题同模型，每题上限 8 次请求 | 12 题均经一次编辑通过，56 次模型请求，平均每题 4.86 秒 |

函数定位看前四个片段是否覆盖目标文件的定义行。修复实验使用自建单函数题，复杂仓库的跨文件修复能力仍需另测。

## 测试与复现

```sh
python -m unittest discover -s tests -v
python check_finish.py
python check_rank.py
python -m pip install -r requirements-eval.txt
python bench_symbols.py
python bench_incremental.py
python repair_suite.py
```

完整检索测试需要先下载 MiniLM。最后一条命令通过 Docker 检查故障样例和参考补丁。若要重新调用 DeepSeek 评测，执行 `python p0_live.py`。首题通过后可选择是否继续，整组最多 96 次计费请求。新结果和运行摘要写入独立的 results/P0-live-* 目录。

两次运行 bench_symbols.py 后，执行 `python evaluate_p0.py 新目录 --base 旧目录` 逐题对比。默认同时复核[已归档的修复结果](results/p0-live12.json)，用 `--repairs 路径` 指定本地结果。

[测试用例](../tests) · [评测题目](../repair_suite.py) · [检索评测脚本](../bench_symbols.py)
