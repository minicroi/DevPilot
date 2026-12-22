# TaskLens · 异步任务接口测试 Agent

给定测试目标，规划器从一组受控动作中选择下一步。执行器向本地服务发请求，断言模块核对预期和实际响应。规划器读到新结果后可以继续轮询、调日志或结束。每次运行留下可复查的报告和可恢复的状态。

## 立即运行

在此目录打开终端。Python 3.9 及以上，无第三方依赖。演示会在 127.0.0.1 的随机端口临时启动服务，结束时自动关闭。

```sh
python3 main.py run
python3 main.py run --fault clean
python3 main.py eval --repeat 3
python3 -m unittest discover -s tests -v
```

命令打印输出目录。打开其中的 report.md 看报告，state.json 看输入、响应、步骤和模型用量，summary.json 看覆盖与耗时。每次新运行使用独立目录。评测目录下的 results.json 汇总所有场景。

也可以直接读[样例报告](examples/report.md)和[完整执行记录](examples/state.json)。第 8 步预期失败却收到成功，第 9 步日志出现 worker_error，第 10 步再次查询仍为成功。这里能确认对外状态与工作日志矛盾，具体是哪一行代码导致还需查看实现。

## 三种规划方式

- fixed 按预先编写的回归用例执行，作为对照组。
- adaptive 是默认的离线规则策略。遇到状态停滞或错误被吞时，追加日志与再次轮询。自然语言目标在离线模式仅用于报告。
- model 将目标、契约、执行历史和当前可用动作传给大模型。模型以 JSON 选择下一步，程序校验动作并判断结果。模型只能在预设场景中组合动作，不能生成任意请求。首步固定读取契约。

模型模式使用兼容 Chat Completions 的非流式接口。将 TASKLENS_URL 设为提供方的完整请求地址，TASKLENS_MODEL 设为实际模型名，TASKLENS_KEY 通过环境变量提供。默认地址为 https://api.openai.com/v1/chat/completions 。使用其他提供方时务必先配置对应地址。以下命令在配置后运行。

```sh
python3 main.py run --mode model --fault swallowed --goal '复现执行失败后状态却显示成功的问题，检查日志并复测'
python3 main.py eval --mode model --repeat 1
```

模型需返回形如 `{"action":"submit:failure"}` 的 JSON 文本。模型评测还会运行两个对照组。默认每场最多执行 20 步。用量来自接口返回的 usage，未提供时 token 数为 null。模型调用可能产生费用。测试使用模拟响应，未验证在线提供方。

## 恢复实验

```sh
python3 main.py run --fault duplicate --pause 3 --dir runs/pause-demo
python3 main.py resume --dir runs/pause-demo
```

新实验需换一个未使用的目录。恢复会沿用原来的策略、模型和预算。每个目录同时只运行一个进程。服务将步骤编号与执行结果写入同一个 SQLite 事务，客户端在请求前保存待执行动作。如果服务执行成功而客户端还没记下响应，恢复时用原步骤编号取回结果。业务层重复提交则使用新步骤编号和相同幂等键，仍能测出重复创建。该机制依赖本地服务支持，不能直接推断外部系统也能保证相同效果。模型请求本身不参与该事务。

## 场景与评测

服务按查询次数推进状态，方便重现时序。它模拟异步接口，不涉及真实后台队列或并发竞态。每次只注入一种故障。模型输入不含故障标签。契约断言由人工编写，工具集和样例都针对该服务。

| --fault | 行为 |
|---|---|
| clean | 正常对照 |
| validation | 接受越界大小 |
| duplicate | 相同幂等键重复创建任务 |
| stuck | 第二次查询仍在运行 |
| swallowed | 工作日志记录失败，接口却返回成功 |

[本机三轮结果](examples/results.json)共 30 场。命中以报告包含注入标签为准，正常误报按 clean 场景出现任意异常计数。状态异常取日志仅统计 stuck 和 swallowed 场景中是否调用日志工具。基础步骤覆盖按固定计划的 11 个操作计数，不含契约读取。finished 只代表策略已结束，需结合覆盖数判断漏测。

| 策略 | 故障命中 | 正常误报 | 状态异常取日志 | 平均步数 |
|---|---|---|---|---|
| fixed | 12/12 | 0/3 | 0/6 | 12.0 |
| adaptive | 12/12 | 0/3 | 6/6 | 13.2 |

三轮重复的是同一组确定性样例。结果支持动态策略能够补充排查证据，无法证明其缺陷发现率更高，也无法说明真实模型的表现。

## 从一次失败反向读代码

1. 对照样例报告的第 8 步，在 agent.py 的 check 中找到预期状态的来源。试着解释为什么 HTTP 200 仍然会失败。
2. 读 choose 和 options，找出第 9 步为什么先查日志，第 10 步为什么不会一直重试。对比 ask_model 如何替换规则决策。
3. 读 execute 和 service.py 的 handle，跟踪一次提交的参数、幂等键、任务编号和数据库写入。
4. 读 main.py 的 run，画出 pending 和 trace 在一次请求前后的值。对照 tests/test_tasklens.py 的中断重放测试。
5. 最后读 evaluate。练习增加一个“终态回退”的场景，先写失败测试，再调整规划器和断言，观察额外请求的代价。
