# DevPilot

A Python coding agent for repository search, test-driven repair and patch review.

导入 Python 仓库，按自然语言查找函数、查看源码引用，或让 Agent 在工作副本中复现故障、生成补丁并运行测试。网页展示每轮工具调用、测试输出和代码差异，用户确认后可导出修改后的副本。

**Python · LangGraph · LangChain · MiniLM · Docker**

## 快速体验

使用 Python 3.9，在项目根目录执行以下命令。

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python app.py
```

打开 [本地工作台](http://127.0.0.1:8765/)，点击「打开 TaskLens 示例」，选择「仅检索」和 TF-IDF，输入「pending 和 X-Step 有什么关系？」。展开追踪，查看命中的文件与行号。[示例源码](examples/TaskLens)

| 功能 | 准备 |
|---|---|
| 本地关键词检索、查看结构 | 直接启动 app.py |
| 函数定位与语义检索 | 执行 `python download_model.py`，校验并保存约 135 MB 的量化模型 |
| 运行测试 | 启动 Docker，执行 `docker pull python:3.12-alpine` |
| 模型问答与补丁生成 | 执行 `python start_deepseek.py`，在终端输入密钥，打开 [模型工作台](http://127.0.0.1:8766/) |

模型模式会将问题、相关源码与工具反馈发送到配置的接口，并产生计费请求。仅导入允许发送的项目。本地服务由所有标签页共享同一个工作区，退出前请导出补丁。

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

- [执行控制](workflow.py) 使用 LangGraph 编排模型决策与工具调用。[运行时监视器](policy_demo.py) 支持「禁止修改 tests/，修改前先跑测试，修改后必须通过测试」。修改会使旧测试结果失效。
- [函数检索](symbols.py) 按 AST 边界切分 Python 函数和方法。BM25 与 MiniLM 分别召回最多 20 个候选，按 RRF 合并名次，按文件和符号去重，返回前四条引用。缓存按路径和内容复用未修改文件的向量。
- [隔离执行](core.py) 在禁网、只读挂载、限制 CPU 和内存的容器中运行测试。默认镜像适合标准库项目。请仅运行可信代码。

## 评测

| 实验 | 条件 | 结果 |
|---|---|---|
| [函数定位](docs/results/summary.json) | 6 个 Python 包，205 个文档首行查询，索引移除文档字符串 | 原分块混合检索与函数检索的 Hit@4 分别为 93/205 和 109/205，MRR@4 为 0.3004 和 0.3618 |
| [增量更新](docs/results/index.json) | requests 的 18 个文件中改动 1 个文件的注释，模型预热后测 3 轮 | 全量重建与复用向量的更新加查询中位耗时分别为 9.21 s 和 1.34 s，前四条引用一致 |
| [模拟修复](docs/results/live12.json) | DeepSeek Flash，每题指定目标文件，2 个可见测试和 3 个隐藏测试 | 12 道单函数题全部验收通过，共 54 次模型请求 |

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

完整检索测试需要先下载 MiniLM。最后一条命令通过 Docker 检查故障样例和参考补丁。若要重新调用 DeepSeek 评测，执行 `python repair_suite.py --live`，每题上限 8 次请求。新结果写入本机 results 目录。

[测试用例](tests) · [评测题目](repair_suite.py) · [检索评测脚本](bench_symbols.py)
