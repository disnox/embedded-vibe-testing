# 从 C 源码找出值得补测的操作顺序

当两个用例的最后一拍输入相同，但前几拍写过不同的值时，输出是否应该相同？先查状态在哪儿写入、在哪儿判断，再按独立需求回答。这里的扫描只读普通 C，不执行工程代码。它不能证明缺陷存在，也不能证明某条路径一定能跑到。

## 复现一个被旧测试放过的错误

只在这个入口需要可选依赖 `pycparser` 3，已用 3.00 验证。缺少解析器时，按项目依赖管理方式准备环境，或人工沿写入和读取位置走查。脚本不自动下载工具，不调用编译器。

在本 Skill 根目录运行。将 `NEW_DIRECTORY` 换成仓外不存在的目录。

```sh
python -B -X utf8 examples/source-review/demo.py NEW_DIRECTORY
```

[示例源码](../examples/source-review/limit.c)中，`set_limit` 写入阈值，`evaluate` 比较采样值和阈值，且仅在使能时返回 1。示例另行约定：使能后，采样值大于或等于最后请求的阈值时应返回 1。这里以请求历史为准，不读被测模块的内部阈值来计算正确答案。

```text
前拍设置阈值 → 次拍保持或重写 × 采样低于、等于或高于请求值 × 禁用或使能
                                      ↓
                     12 种候选，对照现有规则只找到 10 种
                                      ↓
              补测保持且恰等：禁用应返回 0，使能应返回 1
```

[演示程序](../examples/source-review/demo.py)用独立的 Python 模型模拟一处错误：仅在次拍没有重写阈值时，把 `>=` 写成 `>`。它不会编译或执行示例 C 文件。

| 主机合成输入 | 旧判据 | 按 12 种窗口复核 | 查看位置 |
| --- | --- | --- | --- |
| 只跑原来的 10 种，模型有错 | 通过 | 触达 10 种，证据不足 | `old-result.json` |
| 补齐两项，模型正常 | 通过 | 12 种都通过 | `control-result.json` |
| 补齐两项，模型有错 | 通过 | 使能、保持且恰等时输出错误 | `fault-result.json` |

先看 `review.json` 的 `missing`，再到 `fault-result.json` 的 `expanded.rows` 找 `counterexample`。按记录段和拍号回到 `fault-trace.json` 比较 `sample`、`expected` 和 `observed`。这三组仅验证选例方法，不是产品实测。

## 在工程里只读排查

```sh
python -B -X utf8 scripts/source_risks.py ROOT src/control.c --out OUTSIDE/discovery.json
```

指定工程根和 1 至 32 个相对路径，用正斜杠。仅接受每个不超过 1 MiB 的 UTF-8 `.c` 或 `.i`。超过 256 对读写位置时缩小范围。省略 `--out` 直接输出 JSON。报告只能新建在工程外，含项目符号、条件与分支表达式，按项目私有资料保管。退出 0 表示生成了候选，1 表示没有候选，2 表示输入、解析或写出失败。三个值都不是验收结论。

1. 核实 `files` 的摘要、忽略的指令及不支持的行。只在单文件内关联声明和直接读写。文件级变量、函数内静态变量、直接结构体成员按作用域区分。不会自动跨文件连接同名对象。
2. 对照 `write.guards`、`check.guards` 与 `check.expression` 检查真实入口、调度次序和采样点。`contrast` 给出不同历史、门控变化和重写顺序的建议。`check.effects` 仅列直接动作，包括简单提前返回之后的相邻返回。另查多级调用、提前退出、限幅和重置，不能把源码行号顺序当作运行时顺序。
3. 对每条高风险候选写出两段历史、末拍共同输入、独立的应有结果和能区分差异的观测。若一个动作每拍必写，或无符号量不可能小于零，记录不可达依据，另行制定适用规则。不要将默认枚举当作工程分母。

仅识别简单 `#if 0`、`#if 1` 和对应的 `#else`。不会读取头文件，遇到未解析的宏定义或未知条件编译会拒绝。可提供项目已核对的预处理文本，位置按输入文件物理行号计算。指针别名、数组元素、`switch` 分支、短路副作用、复杂控制流和中断并发需人工核实。未报告不代表不存在。

## 对照项目已有用例

先在示例输出上复现，`OUTSIDE` 换成已存在的可写目录。再次运行时使用新的报告名。

```sh
python -B -X utf8 scripts/source_risks.py NEW_DIRECTORY/project limit.c --binding binding.json --library library.json --out OUTSIDE/checked.json
python -B -X utf8 scripts/temporal.py NEW_DIRECTORY/draft.json
```

工程接入时，`--binding` 和 `--library` 都相对工程根。每次明确评审一个候选和一条 v2 用例。仿照示例生成的 `project/binding.json` 填写：

| 字段 | 由项目确认的内容 |
| --- | --- |
| `candidate` | 当前扫描的候选 ID。源文件有变化时重新核对。 |
| `case_id`、`requirement`、`clock` | 同一条用例、已有需求和时钟。跨任务调用须先确认怎样划分一拍。 |
| `write` | 写入事件的布尔字段名。按项目输入记录，写零不是未写。 |
| `predicate` | 简单比较按左、右操作数的关系记录 `lt`、`eq`、`gt`，否则用布尔值。应从独立输入或参考模型得到。 |
| `gate` | 仅在候选列出此轴时填写另一条件的布尔字段名，注意取反。 |
| `basis`、`expect` | 写清需求及独立参考的来源，填入末拍预期。各组合预期不同时分开设计，不能从被测分支抄写参考值。 |

`review.declared` 只统计同一用例内轨迹路径、时钟、预期、完整两拍输入和类型均相同的窗口。重复声明只算一次。不同别名、不同长度或附加条件不会自动推断等价。`missing` 是缺少同形声明，不意味着其他用例从未执行。检查 `unbound_observations` 和 `pending_bindings` 后再决定是否采纳 `draft_rule`。多拍计数和历史对照需另写规则，默认两拍不能替代。实际触达与反例按[跨周期核验](temporal.md)读取本轮证据。

确认初始状态、允许的操作和周期定义后，按[定向补测](stimuli.md)把 `review` 的缺项转成输入序列。原始轨迹也可以单独复算，不要把未声明和未触达混在一起。
