# 从漏测窗口生成最短输入

目标是从已确认的初态出发，找到能连续触发指定条件的操作。模型描述允许发出的输入，独立判据决定读回的值是否正确。规划工具只写草案，不执行工程命令，不接设备，不改原始轨迹或发布判据。

## 先复跑两个主机示例

在技能仓库根目录执行。`RUN`、`SRC`、`COMBINED` 各换成一个不同的新目录，已有结果不覆盖。第一组只需 Python 3.10 或更高版本。

```sh
python -B -X utf8 examples/stimuli/demo.py RUN
python -B -X utf8 scripts/stimuli.py RUN/storage/model.json RUN/storage/rule.json --depth 4 --out RUN/short.json
python -B -X utf8 scripts/stimuli.py RUN/storage/model.json RUN/storage/rule.json --depth 5 --out RUN/long.json
```

第二条预期返回 1，第三条返回 0。对比两个报告的 `rows`。模型内部每次操作算一拍，准备阶段也占步数。

| 主机场景 | 从复位开始的最短输入 | 正常对照和模拟反例 |
| --- | --- | --- |
| 两格队列 | 写 1、写 2、试写 9、读、读 | 满时应拒写，读回 1、2。模拟错误会把第二个值覆盖成 9。拒写后第一读之前占用为 1 的另一窗口在此模型内不可达，正常组仍为证据不足，不能改成全过。 |
| 记录截断 | 写 5 字节、截到 3/4/5 字节、卸载、挂载、请求读 6 字节 | 核对长度和内容，正常组 3/3。模拟错误仅在 4 字节边界丢最后一个字节。只搜 4 拍时三个目标均未知。 |

每条路径从相同初态单独重放。示例只把 `inputs` 交给主机夹具，重新计算条件并与 `labels` 核对。队列的末拍判据累计检查之前各拍，避免最后一次读对了就掩盖前面的错误。查看每组的 `control-trace.json` 和 `fault-trace.json` 可对照预期与实际值。

## 复用已有源码评审与旧轨迹

第一条命令需要可选依赖 pycparser 3。若已有[源码评审示例](source-review.md)的输出，直接从第二条开始。

```sh
python -B -X utf8 examples/source-review/demo.py SRC
python -B -X utf8 examples/stimuli/demo.py COMBINED --source SRC
python -B -X utf8 scripts/stimuli.py examples/stimuli/threshold.json SRC/review.json --out COMBINED/design.json
python -B -X utf8 scripts/stimuli.py examples/stimuli/threshold.json SRC/draft.json --trace SRC/old-trace.json --experiment-id synthetic --case-id threshold --out COMBINED/replay.json
```

这里分别检查两种缺口。设计中有 10/12 项，旧轨迹也触达 10/12 项。两种入口都得到先写 5，再保持阈值并采样 5，分别关闭和开启使能。这是示例特意安排的巧合，两类缺口一般不相同。第二条命令提取旧刺激并加入两条新序列，分别重跑两个主机版本。正常组通过 12 项，错误组只有使能开启的保持等值窗口失败。

## 建立项目模型

仿照[阈值小模型](../examples/stimuli/threshold.json)填写。先核实调度、复位、允许操作、取值范围、前置等待和对照依据。不要以被测输出是否正确决定能否走一条边。

| 字段 | 填写方法 |
| --- | --- |
| `basis`、`complete` | 说明需求版本、操作集合和约束依据。只有项目确认该范围内所有合法状态转移均已建模才能填 `true`。漏项、未确认的调度和仅挑选代表值时填 `false`。 |
| `source`、`clock` | 与规则中的轨迹相对路径、时钟一致。重算时要求路径为 `raw/用例ID/trace.json`。 |
| `states`、`start` | 1 至 256 个状态名和一个复位态。未来允许操作或条件取决于历史时，把必要历史列入状态。 |
| `transitions` | 1 至 512 条单拍边。每条列 `from`、`to`、`inputs`、`labels`。同一状态和输入不能出现两次。等待也要有明确操作，不能跳拍。 |
| `inputs` | 具体可控参数，例如写入字节或采样请求。每拍 1 至 32 项。允许布尔、整数和非空字符串，不接受表达式求值或命令执行。 |
| `labels` | 给出该拍全部条件轴的值，来自输入或独立状态推演。与规则类型严格一致，布尔不等于整数。若某拍没有采样，可在字符串轴使用独立的未采样标记。不要填入判据输出。 |

输入目标可以是完整时序规则、设计评审或带 `review` 的扫描报告。只有原规则能搭配 `--trace`。此时按实验、用例、时钟和连续记录[重算触达](temporal.md)，只为零命中项补测。`failures` 保留已失败项，`missing_outputs` 要求补采。工具不验证项目身份或归档签名，使用前仍需确认来源。原始记录要另存，不拼接不同实验段。

## 解读路径与限制

每个目标单独按拍数广度优先搜索。搜索节点同时记录模型状态和已经连续匹配的拍数。准备阶段可以在任何一拍选择开始匹配，匹配阶段不能插入无关操作。同长路径按输入的规范 JSON 顺序取一条。这里的最短只指给定模型内到达目标所需的拍数，不是最短物理时间、最小失败复现或整套用例最少总步数。

| 结果 | 如何处理 |
| --- | --- |
| `planned` | `path` 从初态开始，前 `setup` 拍用于准备。核对每拍输入和预期条件，重新采集证据，不把预测记录当作实际轨迹。 |
| `unknown`，`depth_limit` | 搜索仍有可能继续。`--depth` 默认 32，可选 1 至 128。增加预算或拆分场景。 |
| `unknown`，`incomplete_model` | 已穷尽现有路径，但模型不完整。补充未建模的操作与约束，不能排除风险。 |
| `unreachable_in_model` | 仅限声明完整且穷尽的模型。核实初态、输入域和调度，保留原必测分母，任何豁免均需另行评审。 |

返回 0 表示所选项都有路径或没有待规划项，1 表示存在未知或模型内不可达项，2 表示输入或保存失败。退出码不代表产品通过。`ready_to_execute` 始终为 `false`。项目需要单独绑定适配器、观测和独立判据。工具不从 C 自动推断状态转移，不能处理未显式展开的中断交错、随机设备响应和连续时间。

## 公开方法与测试用例来源

- [NIST 事件序列测试](https://csrc.nist.gov/projects/automated-combinatorial-testing-for-software/combinatorial-methods-in-testing/event-sequence-testing)区分输入取值和事件顺序。本工具检查相邻拍，不声称实现任意有序组合覆盖。
- [Hypothesis 状态测试](https://hypothesis.readthedocs.io/en/latest/stateful.html)展示动作前提及模型对照。[GraphWalker 路径生成](https://graphwalker.github.io/graphwalker-rs/generators)区分目标路径和停止条件。这里采用显式状态表，没有引入对应引擎。
- [Zephyr v4.2.0 环形缓冲区用例](https://github.com/zephyrproject-rtos/zephyr/blob/v4.2.0/tests/lib/ringbuffer/src/main.c)启发了满时错误与后续读回检查。[littlefs v2.9.3 截断用例](https://github.com/littlefs-project/littlefs/blob/v2.9.3/tests/test_truncate.toml)启发了边界相邻值、重挂载和内容检查。仓内两例是独立编写的缩小模型，没有执行上游实现，模拟错误不指向上游产品。
