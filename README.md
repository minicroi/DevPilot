# DevPilot

DevPilot 是一个在本机运行的 Python 代码助手。导入项目副本后，你可以检索源码、追踪跨文件调用，或让 Agent 修改草稿并在 Docker 中运行指定入口。所有改动都可以先看差异，再决定是否应用到副本。

**[快速开始](#快速开始) · [体验 TripLab](#体验-triplab) · [对话模式](#对话模式) · [运行原理](#运行原理) · [数据与安全](#数据与安全) · [开发与测试](#开发与测试)**

## 快速开始

建议使用 macOS 或 Linux、Python 3.11 和现代浏览器。前端由 Python 服务直接提供，无需构建。

```bash
git clone https://github.com/minicroi/DevPilot.git
cd DevPilot
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python app.py
```

打开 [http://127.0.0.1:8765](http://127.0.0.1:8765)，点击 **工作区**，导入文件夹、ZIP 或打开内置示例。端口被占用时可运行 `DEVPILOT_PORT=8766 python app.py`。

按需启用以下功能。

| 功能 | 准备工作 |
| --- | --- |
| 本地离线、TF-IDF 检索 | 完成上述安装即可 |
| 语义检索、混合检索、函数定位 | 安装 curl，在项目根目录执行 `python download_model.py`，下载并校验英文 [BGE-small-en-v1.5](https://huggingface.co/BAAI/bge-small-en-v1.5) 的 ONNX 模型和分词器 |
| RAG 问答、Agent、AI 推荐入口 | 在网页中连接 DeepSeek，模型请求可能产生费用 |
| 运行项目或草稿 | 启动 Docker，执行 `docker pull python:3.12-alpine` 准备默认镜像 |

## 体验 TripLab

[TripLab](examples/TripLab) 是一个只依赖 Python 标准库的旅行预算计算器。目的地和旅行天数都是必填参数。示例价格仅供演示。

1. 在 **工作区 → 打开 TripLab 示例（旅行预算）** 中加载项目。入口已设为 `main.py`。
2. 在手动运行参数中输入 `--city 成都 --days 3`，点击 **保存并运行**。这一步不需要 API Key。
3. 查看输出，确认 Docker 可以运行项目。

```text
成都 · 3 天 2 晚
住宿 520 元，餐饮 300 元，市内交通 120 元
单人合计 940 元（不含往返大交通）
```

### 让 Agent 补全参数

重新打开 TripLab，保持手动参数为空，连接 DeepSeek，新建 **Agent · 修改与运行** 对话。试着发送下面的请求。

> 把每天的餐饮费改成 150 元，再帮我计算去成都的旅行预算。

Agent 可以通过 `ask` 暂停并询问天数。在同一对话中回复「3 天」，它可以继续使用已有上下文和修改草稿。如果按上述条件运行，预算应为 **1090 元**。在执行追踪中核对实际参数、退出码和输出，再查看差异，选择应用或放弃草稿。

工具由模型按需选择，具体顺序可能不同。想比较信息充分时的表现，可以新建对话，直接给出目的地和天数。

## 对话模式

新建对话时选择模式。每条对话独立保留历史和草稿，同一工作区共享入口配置和已应用的文件变更。

| 模式 | 适用场景 | 调用大模型 |
| --- | --- | --- |
| 本地离线 | 查看项目结构，生成模块文档或语法测试 | 否 |
| 仅检索 | 比较检索方法，查看源码片段、行号和排名 | 否 |
| RAG 问答 | 先检索，再根据片段回答并标注来源 | 是 |
| Agent · 只读问答 | 由模型决定是否搜索、检索或阅读文件，可向用户提问 | 是 |
| Agent · 修改与运行 | 在只读能力上增加草稿编辑和 Docker 运行 | 是 |

一般问题可以直接回答。涉及代码时，Agent 根据问题和项目摘要决定如何收集证据。

### BGE 检索

升级后请重新运行 `python download_model.py` 并重启服务。量化 ONNX 权重和分词器保存在 `.models/bge-small-en-v1.5/`，旧模型文件不会被加载。

- 含 Python 源码的工作区新建 RAG 对话时，默认按 AST 切分函数和方法，用 BGE 向量相似度排序，按符号去重后返回最多四个片段。修改文件后复用未变文件的向量。
- 查 README 或跨文件类型提问时，选「BGE 语义 · 全项目」。没有 Python 文件时默认使用此模式。混合检索可用 RRF 合并 TF-IDF 和 BGE 排名。仅检索模式默认使用无需下载模型的 TF-IDF。
- BGE-small-en-v1.5 面向英文。建议保留代码标识符，并用英文描述目标行为。模型只给查询添加检索指令，按 128 token 分窗，按照有效 token 数加权合并各窗 CLS 向量并归一化。

在六个 Python 包的 205 条英文函数定位样本上，AST + BGE 单路 Hit@4 为 149/205（72.7%），BM25 与 BGE 等权 RRF 为 126/205（61.5%）。查询来自函数文档字符串首行，索引前移除文档字符串，返回片段覆盖目标定义行即算命中。该指标只衡量英文函数定位，未评测中文问答。

## 运行原理

```mermaid
flowchart TD
    A[问题与项目上下文] --> B[模型选择动作]
    B --> C{运行时检查}
    C -->|search / retrieve / read| D[收集证据]
    C -->|edit / run| E[更新草稿或运行入口]
    C -->|ask| F[保存状态并等待回答]
    D --> G[更新上下文与进度]
    E --> G
    F -->|用户补充| B
    G -->|允许继续| B
    G -->|达到限制| H[停止并报告原因]
    C -->|finish| I[展示回答和待确认的差异]
```

- **执行控制**　LangGraph 编排决策与工具调用。运行时检查权限、输入字符预算和执行进度，使用字典序排名限制重复探索。每个交互任务最多主动询问 3 次。
- **暂停与恢复**　等待回答时保留消息、工具结果、预算和草稿。若其他对话已修改工作区，旧任务不能直接恢复到新版本。
- **执行追踪**　页面实时展示进度，支持手动停止和导出 JSON。Trace 记录模型请求、工具结果、耗时、Token 用量及模型自报的置信度和信息缺口。置信度仅供观察，不控制终止，也不代表实测准确率。

### Docker 运行边界

在工作区选择 Python 入口，或使用 **由 AI 推荐** 后确认。模型可以调整入口后的参数数组，入口和超时由工作区固定。运行器直接传递参数，不通过 Shell 执行模型生成的命令。

| 项目 | 默认行为 |
| --- | --- |
| 镜像 | `python:3.12-alpine`，可用环境变量 `DEVPILOT_IMAGE` 指向自备 Python 镜像 |
| 文件与网络 | 项目只读挂载至 `/src`，禁用网络，临时文件写入 `/tmp`，各次运行相互独立 |
| 资源 | 1 CPU、256 MB 内存、64 个进程，超时可设为 1–45 秒 |
| 反馈 | 退出码、超时状态、标准输出与错误各自末尾 4000 字节、含容器启动的耗时 |

默认镜像不会安装导入项目的依赖。遇到 `ModuleNotFoundError` 时，请预先构建包含所需依赖的镜像。需要写入项目目录的程序应改用临时目录。仅运行可信代码，退出码为零不保证结果正确。

## 数据与安全

- 服务监听本机回环地址。导入上限为 1500 个文件、单文件 2 MB、总计 20 MB。操作仅影响内存中的副本，原目录保持不变。
- **关闭服务前请导出副本。** 重启会清空工作区、对话、待回答任务和草稿。导出的 ZIP 仅包含已应用的内容。
- 选择保存密钥时，后端将其写入当前用户的 `~/.config/devpilot/.deepseek-key`。该文件使用本地文件权限保护，未加密，请勿提交或分享。
- 使用模型功能时，问题、对话历史、项目目录、相关源码或运行输出可能发送给 DeepSeek。导入前请移除敏感数据，分享 Trace 前请检查其中的请求和工具结果。

## 开发与测试

| 位置 | 职责 |
| --- | --- |
| [app.py](app.py) · [conversations.py](conversations.py) | HTTP 服务、工作区、会话与草稿 |
| [workflow.py](workflow.py) · [core.py](core.py) · [live_agent.py](live_agent.py) | 任务图、动作协议、工具调用与流式执行 |
| [rag.py](rag.py) · [semantic.py](semantic.py) · [symbols.py](symbols.py) | 文本、向量和函数级检索 |
| [policy.py](policy.py) · [progress_rank.py](progress_rank.py) · [runner.py](runner.py) | 权限规则、进度检查与容器运行 |
| [tracing.py](tracing.py) · [exploration.py](exploration.py) | 事件追踪、置信度与 Token 统计 |
| [index.html](index.html) · [ui.js](ui.js) · [ui.css](ui.css) | 浏览器界面 |

```bash
python -m unittest discover -s tests
python check_rank.py
```

测试使用模拟模型响应，无需真实 API Key。未下载 BGE 时，依赖本地模型的测试会跳过。`check_rank.py` 在有界状态空间中检查执行进度的递减性质。

欢迎提交 Issue 或 Pull Request。报告问题时请附上复现步骤、预期结果和实际表现，必要时提供脱敏后的 Trace。
