# 选择、落地和扩充测试用例包

一个 Skill 共享设计、执行、证据校验和发布检查。用例按能复用的范围分别保存。仓内包只描述测试方法和待绑定条件，项目库保存实际规格、设备、运行入口和历史缺陷。

## 按功能选择

| 包 | 什么时候选 | 现有场景 |
|---|---|---|
| [通用 common](../assets/case-packs/common.json) | 跨产品的嵌入式行为 | 下表按功能展开 |
| [电机 motor](../assets/case-packs/motor.json) | 位置或速度控制与轨迹跟踪 | 目标分区、连续换向、换向同步限速、编码器跨零、限矩解除积分恢复 |
| [电源 power](../assets/case-packs/power.json) | 稳压、稳流或变换器保护 | 软启动、负载阶跃、欠压锁定、纹波采样相位、打嗝重试（仅仿真） |
| [物联网 iot](../assets/case-packs/iot.json) | 联网、离线消息或远程升级 | 重连、缓存补发、升级回退、历史保留指令、设备影子冲突 |
| [协议 protocol](../assets/case-packs/protocol.json) | 通信接口和协议栈 | 分段合帧、字段端点、响应乱序、广播寻址、版本与长度交叉 |

| 通用功能面 | 代表用例 ID，均加 `common-` 前缀。完整清单用 `list --area` 查询 |
|---|---|
| 输入与数值 | `range` 上下限相邻值、`signed` 符号缩放、`invalid` 非法输入 |
| 状态与事件 | `state-guard` 状态许可、`duplicate` 重复请求、`reentry` 连续更新、[本轮结果与中止回退](result-origin.md) |
| 时间与调度 | `timeout` 同拍超时、`tick-wrap` 计数回绕、`deadline` 截止时间 |
| 并发与资源 | `queue-full` 满队列、`snapshot` 快照一致性、`resource-cycle` 资源回收 |
| 启动与恢复 | `partial-init` 初始化失败回滚、`reset-safe` 复位输出安全 |
| 配置与存储 | `config-migrate` 配置迁移、`write-interrupt` 写入中断、`batch-atomic` 批量提交 |
| 故障与恢复 | `stale-data` 数据冻结、`fault-latch` 故障锁存、`fault-priority` 多故障优先级 |
| 通信与数据流 | `stream-loss` 序号分类、`backpressure` 反压、`channel-fairness` 服务饥饿 |
| 固件升级 | `image-progress` 断点、`trial-boot` 试用确认、`upgrade-data` 配置回退 |
| 可靠性与耐久 | `slow-drift` 漂移、`soak-burst` 积压、`wear-balance` 磨损分布 |
| 版本回归 | `golden-replay` 差分、`feature-off` 功能裁剪、`layout-budget` 内存布局 |
| 外设与采集、低功耗 | 用下面的分类命令按具体外设与睡眠能力选取，不假定所有目标都有同类硬件 |

先核对项目功能、支持的模式和安全约束。按 `applies_to` 判断每一项是否适用。例如，只有帧边界明确的报文接口时，不默认要求流式分段测试。协议字段的外部字节向量与内部数值运算可以分别验证，两个用例不能重复认领同一份未经区分的证据。

## 检索和组合

在技能目录执行下列命令。`list` 不加参数展示所有包。`compose` 不指定包或用例时只导入通用包。多个 `--pack` 取并集，`--level` 和 `--case` 进一步筛选。显式点名但被过滤掉的用例会报错。

```sh
python -B -X utf8 scripts/case_packs.py audit --pack common --md common-review.md
python -B -X utf8 scripts/case_packs.py list --pack common --area 外设与采集 --area 低功耗
python -B -X utf8 scripts/case_packs.py list --pack common --level host
python -B -X utf8 scripts/case_packs.py list --case common-tick-wrap --full
python -B -X utf8 scripts/case_packs.py compose --pack common --pack motor --pack protocol --out motor-draft.json
python -B -X utf8 scripts/case_packs.py compose --pack common --pack power --pack iot --pack protocol --out gateway-draft.json
python -B -X utf8 scripts/case_packs.py compose --base examples/release/library.json --case common-timeout --case protocol-reply-order --out review.json
python -B -X utf8 scripts/test_library.py validate review.json
```

`audit` 统计选中模板的主题及验证层，检查 `failure_mode`、必需信息、非 Host 清理、板级能力和重复标题、反例或步骤与预期的组合。退出 0 仅表示通过编辑检查，1 表示有问题，2 表示格式或选择错误。它不能识别所有语义重复，更不能证明设备功能。先按主题缩小范围再展开 `--full`，无需读入整包。

`compose` 输出为新的 v2 用例库，保留原有项目、套件和配置。`--base` 只读。已存在的输出文件、名称不明、同 ID 内容不同都会退出 2。重复导入完全相同的定义不会增加条目。处理冲突时先比较来源版本与项目改动，按 ID 选择尚未导入的模板，不能用原包覆盖项目判据。

## 从草案到可运行用例

1. `template_source` 记录包名、版本和原 ID。需要多个独立工况时为项目变体分配稳定 ID，保留来源。把需求 ID 填入 `requirements` 并在独立的发布范围清单中登记。保留无模板的需求及不适用判断依据。
2. 对照 `pending_bindings` 逐项查规格，把实际参数、输入行、单位、触发时刻和预期写入用例及适配器数据。未决项留在列表。全部核实后设为 `[]`。模板本身不提供默认物理限值。
3. 指定项目 `adapter`、机器可判定的 `criteria`、原始观测文件 `artifacts` 或明确的日志观测、必要的覆盖窗口和清理命令。真实硬件操作需项目独立授权。将条目加入具有实际能力的项目套件，移出已完成评审的草案套件。`draft-*` 环境没有能力，不可作为台架配置。
4. 校验、规划、受控执行、归档证据，并依照[发布检查](release.md)判断本轮候选。清空待填项不能替代需求、适配器、判据和实际执行。

[计数器示例](../examples/tick_wrap.py) 将 `common-tick-wrap` 绑定到离线 8 位计时器，分别从 100 和 253 起计，要求相对第 5 拍触发一次。第二条命令刻意省略模运算，普通输入应通过，跨零输入应失败。每次使用新目录。

```sh
python -B -X utf8 examples/tick_wrap.py timer-good
python -B -X utf8 examples/tick_wrap.py timer-broken --broken
```

预期退出码分别为 0 和 1。输出目录包含项目库、发布范围、实验和检查结果。示例参数只用于这个模拟计时器。

## 给仓库新增场景

- 跨领域机理放入 `common`。要求特定业务语义时放入领域包。例如，任意状态机连续接收事件可用 `common-reentry`，而规划速度与反馈速度异号需要 `motor-reverse-reentry`。
- 新领域在 `assets/case-packs/` 增加同名 JSON 文件，沿用现有包结构。顶层有 `id`、`title`、正整数 `revision`、`cases`。用例 ID 以包 ID 加连字符开头。改动已发布模板时递增包版本，语义不兼容时另建 ID。目录自动发现，无需修改运行器。
- 每条用例遵循 [v2 用例字段](library-format.md)，另写 `area`、`applies_to`、`failure_mode` 和非空 `pending_bindings`。至少两项待确认量、两项观测和两步不同的操作，写清前提、期望和证据。非 Host 用例必须说明恢复方法，实板必须声明 `controlled-bench` 和实际所需能力。通用仓不保存客户名、私有日志、设备标识、项目需求 ID 或可执行命令。
- 新增后运行 `python -B -X utf8 scripts/case_packs.py list` 和 `python -B -X utf8 -m unittest discover -s tests`，核对目录和适用条件。用已知正常与已知故障输入分别验证项目判据。
