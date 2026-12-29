# 从规格到测试输入

## 从工程线索推荐模板

```sh
python -B -X utf8 scripts/suggest.py examples/fixture app.c board.conf --feature adc --feature positioning
python -B -X utf8 scripts/case_packs.py compose --case common-tick-wrap --case protocol-field-endpoints --out selected.json
```

第一条是只读示例。`root` 后传入 1 至 64 个项目相对路径，使用正斜杠。仅接受 UTF-8 的 `.c .h .cpp .hpp .ini .conf .cfg`，每个不超过 1 MiB。可在工程外用 `--out` 写新报告。只记录各已知标识首次命中的文件、行号和推荐 ID，不回传源码片段。可重复 `--feature` 声明要核对的标签；例中 `positioning` 未被识别，保留在 `unmatched_features`，退出 1。没有推荐也退出 1；输入错误退出 2。

首版按标识词段匹配，识别 ADC、DMA、I2C、UART、SPI、PWM、GPIO、sleep、watchdog、queue、tick、motor、UVLO、MQTT、OTA、CAN、Modbus。排除常见注释、字符串和简单禁用配置，不解析条件编译、别名、链接结果或调用可达性。出现 `motor` 不代表产品支持所有模式。缺少标识不证明没有功能。先回查构建、入口和规格，再人工选取 ID 导入，保留不适用理由及无模板功能。第二条仅演示人工确认后的选择，不执行项目动作。

## 先确认来源，再展开输入

复制[合成规格](../examples/vectors.json)，每条规则填唯一 `id`、`source`（实际规格章节）、`template`（仓内 ID）和 `method`。不要把示例数值当作产品指标。

```sh
python -B -X utf8 scripts/vectors.py examples/vectors.json --out vectors.json
```

- `boundary`：`min`、`max`、`step` 为对齐的闭区间整数刻度，`field` 指定输入名，`unit` 明确单位。小数先换算成无损整数刻度。输出两端及各自相邻值和一个内部参考点，退化区间去重。`outside` 不代表一定拒绝，饱和或错误码由项目确认。硬件不允许施加的越界点仅在隔离模型使用。
- `decision`：`factors` 为有限字符串取值集。`rules` 的 `when` 是相等条件的合取，省略的字段不限。每个合法输入必须恰好命中一条有 `expected` 的规则。重叠、空洞和不可达规则报错。
- `pairwise`：按字段名排序，保留能增加新取值对的首个可行行。与决策表共用 `exclude`，每条表示禁止同时出现的值。覆盖所有可行二元对，不保证最小行数、高阶组合或业务结果。例中 24 组去掉 4 组禁配后，14 行覆盖 29 个取值对。
- `sequence`：`transitions` 逐行给出起点、事件、终点。按 `start` 到 `depth` 枚举所有非空路径前缀，包含重入和显式拒绝自环。未声明的事件不推断行为；同状态同事件重复定义、不可达边或深度不足直接报错。例中深度 3 有 10 条路径、6 条边。

限制：最多 64 项设计、每项不超过 12 个因素，候选笛卡尔积、路径条数及总输出各不超过 4096，序列深度上限 12。超限分拆规格，不静默抽样。退出 2 表示输入或文件错误。

## 进入项目库

输出是 `draft`。按 `template_source` 和 `row_id` 追溯来源，将有独立证据要求的行绑定到项目用例 ID，确认预期、授权与清理后，使用 [v2 规划与执行入口](../SKILL.md)。保存输入规格和结果，变更规则时重新评审行 ID 与对应关系。不要拿向量数量代替项目执行或发布证据。

## 检查用例能否发现错误

```sh
python -B -X utf8 examples/faults.py full.json
python -B -X utf8 scripts/effectiveness.py full.json
python -B -X utf8 examples/faults.py reduced.json --omit-upper
python -B -X utf8 scripts/effectiveness.py reduced.json
```

示例只对有独立预期的 21 行做对照，不把 14 行纯组合输入计入。三种合成故障分别为上限少一格、故障信号丢失、故障中错误使能。完整输入预期检出 3/3，去掉上端点后仅 2/3，最后一条命令预期退出 1。

项目可提供独立离线记录 `source`、`expected`（行号到期望值）、`reference`（正确版本）及 `mutants`（错误变体名称到记录）。每份记录含 `outputs`（相同行号到实测值）或 `error`。按 JSON 值严格比较；浮点容差、单位转换应先按项目规则化为离散判定。`null` 视为缺失。正确版本不符时整组无效，不能用错误版之间的差异证明检出。工具仅对给定记录评分，不能独立证明模型、预期或输入来源真实。退出 0 表示全部已列变体都被检出，1 表示有遗漏、缺失或错误，2 表示输入无效。
