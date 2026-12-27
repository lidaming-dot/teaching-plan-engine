# 计划文件与结果字段

从 [六节点样例](../examples/workshop.json) 修改计划，或用 [两节点样例](../examples/consensus.json) 比较候选。文件为单个 UTF-8 JSON 对象，最大 128 KiB。字段名区分大小写，重复字段、未定义字段和非有限数值均被拒绝。

## 六个顶层字段

| 字段 | 约束 |
| --- | --- |
| `scope` | 任务对象标识，所有绑定均须一致。示例为 `workshop` |
| `goals` | 要交付的产物种类，至少一项，不能重复 |
| `resources` | 外部资源列表。每种输入最多一个，包含 `artifact`、`state` 和可省略的 `count` |
| `candidates` | 一至八个候选。每个含 `nodes` 和 `edges`，一至六个节点，至多 64 条提案边 |
| `limits` | 三个非负整数 `max_logical_calls`、`max_physical_attempts`、`max_tokens`，各自上限十亿 |
| `risk` | 风险参数，包括 `propagation`、`hold_penalty`、`nodes` |

所有标识由英文字母开头，只允许字母、数字、下划线与连字符，最多 48 个字符。这里只需虚构的对象编号，不要在文件中填写姓名、真实课程材料或原始作答。

### 资源和绑定

```json
{
  "artifact": ["student_submission", "workshop", "v1"],
  "state": "waiting",
  "count": 1
}
```

绑定是按顺序给出的三元组，分别表示产物种类、作用域与版本。离线格式固定为 `v1`。资源状态仅允许 `available` 或 `waiting`，数量默认 1，取值为 1 至 1000 的整数。目前只有评分依赖 `rubric` 的数量来计算调用上限。

### 候选节点

```json
{
  "id": "grade",
  "task": "grade_submission",
  "inputs": [
    ["diagnostic_item", "workshop", "v1"],
    ["student_submission", "workshop", "v1"],
    ["rubric", "workshop", "v1"]
  ],
  "output": ["grade_result", "workshop", "v1"],
  "awaits": [["student_submission", "workshop", "v1"]]
}
```

`id` 是候选内部编号。`awaits` 可省略，修复器会为已声明且确实等待的外部输入补标。边使用 `["quiz", "grade"]` 形式，方向从生产者到消费者。只有产物完整匹配输入，且补边不会引入环时，才能自动恢复唯一来源的依赖。

| `task` | 必需输入 | 可选输入 | 输出 |
| --- | --- | --- | --- |
| `generate_diagnostic_quiz` | `course_configuration` | `learner_state`、`user_preference` | `diagnostic_item` |
| `grade_submission` | `diagnostic_item`、`student_submission`、`rubric` | `course_knowledge`、`scoring_exemplar` | `grade_result` |
| `compose_feedback` | `grade_result` | `learner_state`、`user_preference` | `feedback_report` |
| `diagnose_learning_state` | `grade_result`、`student_submission`、`diagnostic_item` | `learner_state` | `diagnostic_result` |
| `analyze_attainment` | `course_configuration` | `grade_result` | `attainment_conclusion` |
| `compose_teacher_report` | `attainment_conclusion` | `grade_result`、`learner_state` | `teacher_report` |

未声明的可选输入不会被强行加入。候选一旦显式依赖可选输入，重放就要求该输入就绪。用户不能借输入文件修改正式编号、角色、权限、通道或执行状态。

### 风险参数

`risk.propagation` 是所有边共用的传播概率，范围为 0 到 1。`hold_penalty` 是暂缓相对于错误交付的单位代价，范围为 0 到 10。

`risk.nodes` 使用产物种类作为键，每个入选节点都需要对应项。`error` 为 0 到 1 的固有缺陷率。`weight` 为交付权重，目标必须在 0.000001 到 1000 之间，其他节点为 0。`retry_cost` 可省略，默认 0，最大 1000，表示一次重试的额外执行成本。单次复核成本另由动作定义。

## 运行参数

| 参数 | 作用 |
| --- | --- |
| `--budget 7` | 复核计划成本上限，范围 0 到 18，默认 3 |
| `--arrive student_submission` | 停滞后一次性释放指定等待资源。可多次指定不同资源，必须是入选图已绑定的等待项 |
| `--compare` | 额外计算小图穷举和旧版影响度策略。统一用三态模型评估所选动作 |
| `--trials 20000` | 使用种子 42 对贪心方案做随机仿真，0 表示关闭，最大 100000 |
| `--json` | 将完整结果写至标准输出。文件错误和计划错误以 `{"error":"…"}` 写至标准错误 |

成功重放和正常等待均返回退出码 0。文件错误、计划不可执行或选项超出允许范围返回 2。参数拼写或命令行类型错误由标准库参数解析器输出用法提示。

## 结果判读

- `selected` 是从 1 开始的候选编号。`candidates` 给出各候选修复前后问题、原边与修复后边、等待项。合法候选还有 `agreement_with_selected`，它比较的是候选与入选图，不能当作有标准答案的质量指标。
- `tasks` 同时保留提案局部编号与编译后的正式编号。正式编号仅在这次重放内有效。`edges` 给出局部起点、终点和产物种类。
- `schedule.events` 记录各批就绪任务和到达事件。`remaining_upper` 是本批开始时所有未完成任务的逻辑调用上限，已扣除规划预留。`pending` 含全部未执行任务，`blocked_by` 仅列出缺外部资源的直接等待者。
- `risk_if_inputs_arrive` 描述材料最终齐备条件下的预测。`baseline` 为全规则门，`greedy` 为按预测损失下降量分配的方案。`metrics.cost` 已计入预期重试和阻塞。`comparison.influence_strategy.independent_wrong_estimate` 单列旧近似对自身方案的预测，其余策略的 `metrics` 均来自同一三态模型。
- `simulation` 使用同一组假设参数，只检验数学计算与随机模拟在统计上是否相符。

## 常见拒绝原因

| 代码 | 应检查的内容 |
| --- | --- |
| `out_of_scope_or_version` | 输入、输出、等待项是否与顶层作用域及 `v1` 一致 |
| `signature` | 任务是否声明了所有必需输入，是否引用目录以外的输入 |
| `unsatisfied_input` | 是否有唯一的匹配生产者或已登记的外部资源 |
| `ambiguous_producer`、`ambiguous_output_kind` | 是否出现了多个可能来源，或内外部重复供给 |
| `missing_goal`、`unused_task` | 是否缺少指定交付物，或包含不服务于任一目标的任务 |
| `STATIC_BUDGET_EXCEEDED` | 检查三项调用上限和量规条数。调整 `--budget` 无法改变这里的容量 |
