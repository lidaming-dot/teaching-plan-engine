# 多智能体教学系统 · 任务图与复核预算

一个教学计划里，出题、评分、诊断、反馈可能同时依赖同一份材料。评分还没收到作答时，哪些任务可以先做？评分出了错，有限的复核预算应该用在评分本身，还是留给下游的报告？

这里保留了多角色教学系统的**能力目录、依赖图修复、编译、图校验、就绪调度和两代风险分配算法**。输入是已经提出的候选计划。离线入口负责重放依赖与估算风险，所有样例都是合成数据。运行过程不调用模型，不读取真实作答，也不产生真实成绩。

## 一分钟运行

在仓库根目录使用 Python 3.11 或更高版本，只需标准库。

```sh
python -m teaching_plan
python -m teaching_plan --arrive student_submission --compare --trials 20000
python -m teaching_plan --budget 7 --compare
python -m teaching_plan examples/consensus.json --json
python -m unittest discover -s tests -v
```

默认读取 [workshop.json](examples/workshop.json)。第一条命令只允许 `quiz` 就绪，`grade` 和 `diagnosis` 直接等待作答，其余三个任务间接受阻。第二条命令在调度停滞后注入一次材料到达事件，得到以下顺序。

```text
可并行  quiz
已到达  student_submission
可并行  grade
可并行  summary / feedback / diagnosis
可并行  report
```

“可并行”表示这一批任务的依赖已满足。重放器假设它们全部成功，再计算下一批。程序没有启动实际的教学角色或工作线程。

## 依赖从哪里来

```mermaid
flowchart LR
    P[候选计划] --> B[按种类、作用域、版本核对绑定]
    B --> R[修复唯一可确定的依赖]
    R --> S[筛掉无效图后按一致性选择]
    S --> C[能力目录编译正式任务]
    C --> V{图校验与调用上限}
    V -->|通过| Q[重放就绪任务与等待]
    V -->|通过| A[假设输入到齐，估算交付风险]
    V -->|未通过| X[返回错误代码]
    A --> G[按单位增益选择复核动作]
    A --> E[小图穷举与随机仿真]
```

默认样例给出了两个有问题的方案。第一个方案误把测验直接接到反馈，又重复提交了一条依赖。算法根据明确声明的输入，移除不兼容与重复边，补齐唯一来源，并标记两个等待项。第二个方案的评分任务需要 `v2` 测验，已有来源只有 `v1`，因此没有入选。

下图只画第一个方案修复后的七条内部依赖。课程配置、量规与作答由外部提供。

```mermaid
flowchart LR
    Q[quiz 出题] --> G[grade 评分]
    Q --> D[diagnosis 诊断]
    G --> D
    G --> F[feedback 反馈]
    G --> S[summary 达成度]
    S --> R[report 报告]
    G --> R
```

第三批中 `summary` 先列出，因为它还有下游报告。结构波宽为 3，表示拓扑分层里最宽的一层有三个节点。材料尚未到达时，实际能启动的任务可能远少于此。

[consensus.json](examples/consensus.json) 给出三个都能执行的候选。它们只在可选输入上有差别，局部编号也不同。节点、边、输入绑定和等待项分别计算多重集合 F1，取与其他候选的平均相似度。第二个候选在三个方案中最居中。相似度反映候选间的一致性，无法证明教学目标或绑定本身正确。

## 看懂两份预算

**调用上限**取自能力目录。示例为规划预留 1 次，出题 1 次，评分按两条量规预留 `2 × 6` 次，反馈 1 次，诊断 2 次，达成度 10 次，报告 1 次，合计 28 次逻辑调用。按原预算门的约定，每次对应至多 2 次物理尝试和 8192 个令牌，得到 56 次尝试、229376 个令牌。这是计划容量，程序实际模型调用数为零。

**复核预算**通过 `--budget` 指定，默认 3。规则门、模型复核、多角色复议的计划成本分别是 0、1、3，检出率假设分别为 0.30、0.70、0.85。这些是风险模型里的动作参数。每个节点先计一次计划成本，重试和因上游暂缓而跳过的复核另计入期望成本。

下表来自默认样例。所有指标都以材料最终齐备为条件，按反馈、诊断和报告的权重 2、2、3 加权。损失等于错误交付率加上暂缓率的 0.5 倍。

| 复核策略 | 预算 | 计划成本 | 期望成本 | 正确 | 错误 | 暂缓 | 预测损失 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 全部规则门 | 0 | 0 | 0.256 | 77.64% | 15.32% | 7.04% | 0.188434 |
| 三态贪心 | 3 | 3 | 3.617 | 83.37% | 6.74% | 9.89% | 0.116824 |
| 三态贪心 | 7 | 6 | 6.899 | 87.06% | 4.41% | 8.54% | 0.086767 |
| 三态穷举 | 7 | 7 | 8.182 | 87.67% | 4.31% | 8.02% | 0.083159 |

预算 3 时，贪心把额外复核放在评分、诊断和报告上。预算 7 时，贪心给六个节点各选一次模型复核，余下 1 个单位不足以升级任一节点。穷举则将达成度退回规则门，把评分提升为多角色复议，损失降低约 0.00361。这个例子解释了为什么贪心策略需要一个可以对照的基准。

风险是假设参数下的预测。报告里的“暂缓”包括验收拦截和上游未交付导致的阻塞，与当前调度中“等待作答”有不同含义。

## 在代码中使用

```python
from teaching_plan import analyze, load_plan

plan = load_plan("examples/workshop.json")
report = analyze(plan, arrive=("student_submission",), budget=7, compare=True)
print(report["schedule"]["status"])
print(report["risk_if_inputs_arrive"]["comparison"]["greedy_loss_gap"])
```

输出 `complete` 和约 `0.00360786`。若材料不齐，`status` 为 `waiting`，此时仍会给出材料最终齐备条件下的风险估算。不可执行的计划会抛出 `PlanError`。

## 源码和边界

| 文件 | 来源与用途 |
| --- | --- |
| [catalog.py](teaching_plan/catalog.py)、[enums.py](teaching_plan/enums.py) | 原系统能力目录和相关枚举节选，保留六类任务、角色、输出和预算规则 |
| [graph.py](teaching_plan/graph.py)、[scheduler.py](teaching_plan/scheduler.py) | 原系统图校验与调度，包括通道、授权用途、预算、依赖就绪与优先级 |
| [compiler.py](teaching_plan/compiler.py)、[typed_planning_scoped.py](teaching_plan/typed_planning_scoped.py) | 后续研究修订版的确定性编译、三元绑定修复与候选一致性选择 |
| [risk.py](teaching_plan/risk.py)、[risk_v2.py](teaching_plan/risk_v2.py) | 后续研究修订版的影响度近似、随机模拟、对数收缩、三态精确推断与分配 |
| [contracts.py](teaching_plan/contracts.py)、[ids.py](teaching_plan/ids.py)、[schema.py](teaching_plan/schema.py) | 公开整理时新增的标准库数据结构、单次重放编号和输入检查 |
| [planning.py](teaching_plan/planning.py)、[analysis.py](teaching_plan/analysis.py)、[公开入口](teaching_plan/__init__.py)、[命令行](teaching_plan/__main__.py) | 公开整理时新增的版本衔接、候选预筛选、事件重放和同口径比较 |
| [examples](examples)、[tests](tests) | 公开整理时新建的合成输入、独立事件树和回归测试 |

基础实现和研究修订版来自不同开发阶段。整理时统一了导入、注释和排版，保留原算法主体。离线入口只接受同一作用域、同一版本下的计划，且同一种产物最多只有一个来源，以免压缩为调度器使用的“种类”时丢失歧义。低层模块假设输入已经过检查，处理外部文件时应使用 `load_plan` 与 `analyze`。

本仓库不包含模型网关、实际教学执行器、持久化服务或原始数据集。测试覆盖原算法和新增衔接代码。准确率、模型质量以及真实项目的运行成本均不能从合成样例推断。

继续阅读 [输入与返回值](docs/format.md) 和 [模型假设与可复核推导](docs/method.md)。
