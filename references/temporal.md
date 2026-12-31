# 核对相邻几拍是否真的测过

“更新过配置”和“高负载下运行过”不能证明“更新后的下一拍，在高负载下保持配置”测过。先按需求写出必测窗口，再读轨迹。测试条件与被检查的输出分开，不能用“输出正确”筛选输入。

## 离线复现

在本 Skill 根目录运行，输出放到仓外的新目录：

```sh
python -B -X utf8 scripts/temporal.py examples/temporal/rule.json
python -B -X utf8 examples/temporal/demo.py NEW_DIRECTORY
```

[示例规则](../examples/temporal/rule.json)要求首拍更新，次拍保持或重写，次拍负载为普通或高，共 4 种。第一条命令只展开草案。[第二条命令](../examples/temporal/demo.py)运行合成适配器，逐组调用原运行器与发布检查。只验证主机模型，不连接设备。

| 组别 | 观察 | 结论与下一步 |
| --- | --- | --- |
| normal | 4 种都出现，每次序号增量为 1 | 仅此组的主机范围通过 |
| dropped | 高负载保持时，连续槽 100、101 对应序号 10、12 | 触达 4 种，通过 3 种。回看第 101 拍与设备丢弃计数 |
| gap | 槽号从 100 到 102，序号也跳变 | 证据不足。补采连续记录，不归因到设备 |
| backlog | 序号连续，主机接收间隔过长 | 证据不足。检查主机排队和时钟，不能仅凭间隔确定根因 |
| unreached | 其余 3 种均通过，但没跑高负载保持 | 证据不足。补这组激励，不重复跑已测组合充数 |

## 给项目绑定判据

1. Development 固定需求、层次、源码或固件身份、工况和时钟。按接口区别“没有写”“重写原值”“写入零”。把反馈先到、恰等和滞后与事件先后交叉；同拍用一个对象，前后拍用连续对象。输出被限幅时，增加能识别错误的内部观测。无法观测就保留缺口。
2. Testing 将同一规则放入用例 `criteria`。`steps` 为 1 到 8 拍，每拍逐字段列候选值，取完整笛卡尔积，每条规则最多 256 种。每轴只用同类型整数、布尔或非空字符串，不支持浮点近似。`expect` 检查末拍全部指定字段，不能同时用作输入筛选。若部分组合不可达或期望不同，事先分成多条规则并记录依据。不能根据跑出的结果删除未测项。窗口序号只在冻结的规则内有效。
3. 用例的 `clock` 与规则一致。`source` 固定为 `raw/<用例ID>/trace.json`。把涉及的字段登记在用例 `observations` 和该文件的 `artifacts[].observations`。按实际采集权限收窄范围。项目适配器可使用 `{experiment_id}`、`{case_id}`、`{case_dir}`。适配器由项目另行授权，不执行轨迹里的命令。
4. Debug 核对 `handoff/debug_request.json` 的深度、字段与时钟。Signal Analysis 对照 `handoff/analysis_request.json` 复查原始数据、同步和派生值。适配器只从本轮记录生成轨迹，原始记录也要作为证据封存。`seq_delta` 是观测推导值，不是从规则抄来的 1；计数回绕、重启与时基转换须先核实。本工具不自动证明派生算法或数字来源可靠。

下例只含一种输入，不能满足示例的全部 4 种：

```json
{
  "experiment_id": "E1", "case_id": "stream", "clock": "sample-slot",
  "coverage_status": "covered",
  "segments": {"run-1": [
    {"tick": 100, "action": "update", "load": "high", "seq": 10},
    {"tick": 101, "action": "hold", "load": "high", "seq": 12, "seq_delta": 2}
  ]}
}
```

上面的单文件格式合计最多 100000 拍。`tick` 是同一基准下的非负连续整数，不是报文序号或文件行号。不同轮次、设备或基线分实验。独立激励分段，段间不拼接。记录中断必须标 `partial`，不明标 `unverified`，不得拆段伪装成完整。覆盖未核实、段内断拍、错轮或缺少条件时，此规则不出通过结论。需要物理时长时，仍要单独核实 `window_s` 和覆盖文件。

## 长记录：分块落盘，不切断同一段

超过 10 万拍时，判据、用例和 `source` 不变。让适配器把**同一轮的原始帧**依次写到 `raw/<用例ID>/chunks/0000.json`、`0001.json` 等，从 0 开始连续四位编号。每块沿用上面的单文件结构，只放一个非空段；保留 `experiment_id`、`case_id`、`clock` 和 `coverage_status`，与清单一致。不要复制上一块最后几拍。

最后写 `raw/<用例ID>/trace.json` 清单。下面把两拍分成两块演示；摘要占位符要换成对应文件原始字节的 SHA-256 小写十六进制值，例如用 `contract_v2.save_json` 的返回值。路径从实验目录起算。

```json
{
  "experiment_id": "E1", "case_id": "stream", "clock": "sample-slot",
  "coverage_status": "covered", "format": "trace-chunks-v1", "total_ticks": 2,
  "chunks": [
    {"path": "raw/stream/chunks/0000.json", "segment": "run-1", "ticks": 1, "sha256": "<第一个文件的摘要>"},
    {"path": "raw/stream/chunks/0001.json", "segment": "run-1", "ticks": 1, "sha256": "<第二个文件的摘要>"}
  ]
}
```

- 每块最多 10000 拍、4 MiB；每份清单最多 1024 块、1000000 拍。`total_ticks` 按预定采集量核实，不要用残留文件反推完整性。缺块、摘要或拍数不符、混用 `segments` 与 `chunks` 都不能通过。
- 连续同名段跨块保留窗口，仍逐拍检查 `tick`。每个末拍只计一次。独立激励或复位后换新段名，旧段名不能再用。换段会清空窗口，即使拍号相邻也不会拼接。
- 运行器把读到的块逐个登记在 `cases[].evidence` 中，观测仍由清单对应的 `artifacts` 声明。覆盖文件用 `raw_sha256` 关联这份轨迹时，填写 `trace.json` 清单的文件摘要，不能用单块代表整窗。发布时核对登记和摘要，重新读取原块并对照原报告。摘要用于检查文件是否改变，不证明采集源或派生算法可信。

只读复查一个实验中的一条规则（单文件与清单均可）：

```sh
python -B -X utf8 scripts/temporal.py RULE.json --experiment EXP_DIR --case-id stream
```

工具按实验身份与规则读取轨迹，不执行适配器。退出码 0 表示这一条通过，1 表示失败或证据不足，2 表示参数或规则等错误。省略这两个选项仍只展开草案。此命令不核对发布范围、原始登记和历史结果，不能代替 `release.py`。

## 根据结果安排下一步

`results.json` 的 `cases[].criteria[].temporal.rows` 按窗口保留触达次数 `hits`、输出齐全次数 `checked`、不符次数 `failures` 和首个反例 `counterexample`。重复命中不增加必测分母；同一窗口某次失败后再成功仍失败。没有有效统计时先读 `reason`，不要填成零次。`missing` 表示已触发但缺输出，需要补采。未触达按该行 `steps` 补激励。新实验关联旧轮，保留首轮失败。

发布复核重新读取已登记轨迹，按项目库判据复算通过项。Docs 读取实验目录生成报告。这里的触达率只针对已声明时序，不能替代需求覆盖、故障检出率或实板验证。
