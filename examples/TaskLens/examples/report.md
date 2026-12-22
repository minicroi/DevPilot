# TaskLens · swallowed

检查正常任务、参数边界、重复提交和失败状态，遇到异常时收集证据。

策略 adaptive ｜ finished ｜ 基础步骤覆盖 11/11 ｜ 模型调用 0 次

- swallowed · 见步骤 8, 10。排查建议为检查异常到失败状态的映射。

| 步骤 | 动作 | 预期 | 实际 | 异常 |
|---|---|---|---|---|
| 1 | contract | — | 200 已读取契约 |  |
| 2 | submit:normal | {'status': 202} | 202 {'id': 1} |  |
| 3 | poll:normal | {'status': 200, 'state': 'RUNNING'} | 200 {'state': 'RUNNING'} |  |
| 4 | poll:normal | {'status': 200, 'state': 'SUCCEEDED'} | 200 {'state': 'SUCCEEDED'} |  |
| 5 | submit:zero | {'status': 422} | 422 {'error': 'invalid size'} |  |
| 6 | submit:failure | {'status': 202} | 202 {'id': 2} |  |
| 7 | poll:failure | {'status': 200, 'state': 'RUNNING'} | 200 {'state': 'RUNNING'} |  |
| 8 | poll:failure | {'status': 200, 'state': 'FAILED'} | 200 {'state': 'SUCCEEDED'} | swallowed |
| 9 | logs:failure | {'status': 200} | 200 {'events': ['accepted', 'started', 'worker_error']} |  |
| 10 | poll:failure | {'status': 200, 'state': 'FAILED'} | 200 {'state': 'SUCCEEDED'} | swallowed |
| 11 | retry:normal | {'status': 202, 'id': 1} | 202 {'id': 1} |  |
| 12 | submit:min | {'status': 202} | 202 {'id': 3} |  |
| 13 | submit:max | {'status': 202} | 202 {'id': 4} |  |
| 14 | submit:large | {'status': 422} | 422 {'error': 'invalid size'} |  |
