# 五个嵌入式 Skill 的统一交接约定（v2.0.0）

五个 Skill 均可独立安装与使用。跨 Skill 协作时，统一通过 `embedded-exp-v2` 实验目录和 `v2.0.0` JSON 文件契约交接，禁止跨仓库直接导入内部 Python 模块。

## 角色与产物归属

| Skill | 角色 (`role`) | 写入产物 (`writes`) | 主要读取 (`reads`) |
| --- | --- | --- | --- |
| `embedded-development` | `development` | `task` | `experiment`, `plan`, `results`, `findings`, `matrix`, `report` |
| `embedded-vibe-testing` | `testing` | `experiment`, `plan`, `checkpoint`, `results`, `matrix` | `coverage`, `analysis`, `findings` |
| `embedded-probe-debug` | `debug` | `coverage`, `findings` | `experiment`, `plan`, `analysis` |
| `embedded-signal-analysis` | `analysis` | `analysis` | `experiment`, `plan`, `coverage` |
| `embedded-engineering-docs` | `docs` | `claims`, `report` | `experiment`, `plan`, `coverage`, `analysis`, `findings`, `results`, `matrix` |

## 统一实验目录与验证层次

- 元数据文件统一为严格 JSON：`experiment.json`（`format = "embedded-exp-v2"`, `version = 2`），支持 `kind = "verification"`（用例验证）与 `kind = "regression"`（多轮对比回归）。
- 验证层次（`level`）严格限定为 `host`、`simulation`、`board` 三档。`board` 必须提供经核实的 `board_id`、`firmware_commit` 以及 `firmware_sha256` 或 `elf_sha256`；如需限制板内观测范围，在 `allowed_observations` 中显式声明。离线层次不得在结果或报告中宣称实板通过。
- 统一判定枚举（`verdict`）为五态：`pass`、`fail`、`inconclusive`、`blocked`、`not_run`，聚合优先级为 `fail > inconclusive > blocked > not_run > pass`。
  - `fail`：观测有效且判据未通过（真实缺陷或性能退化）。
  - `inconclusive`：证据不足、覆盖缺口、采集断流、工况不一致或单位不符，可按预算触发复测。
  - `blocked`：执行前前置条件或环境能力不满足。
  - `not_run`：未执行或已暂停。

## 证据链、复测与断点续跑

- 每个阶段文件须在 `evidence` 中绑定上游关键文件的 SHA-256，防止篡改或跨实验混用；本地路径禁止越出实验目录。
- 复测必须新建实验目录，在 `experiment.json` 中以 `retest_of` 指向原实验 ID，永久保留首轮失败或证据不足记录。
- 断点续跑（`checkpoint.json` / `task.json`）须核对 `baseline`、`owner`、`revision` 且所有前置 `operations` 均为 `state = "confirmed"` 并附非空 `receipt`；终态未知的硬件操作必须挂起等待人工核实，禁止自动重发。
- 五个 Skill 内各保留一份与 `embedded-skill-specs/scripts/contract_v2.py` 逐字节一致的 `scripts/contract_v2.py` 副本，由规范仓 `scripts/verify.py peers` 守护零漂移。

## 连续研发的交接

- 由当前任务负责人统一对外提问。先从用户原话区分单次、连续和仅离线，记清会话、任务、板卡与探针、允许动作、写入区域、工况上限、停止条件和期限。没有明确覆盖的动作不推定获准。只在同会话、同任务、同目标、同边界且仍有效时沿用明确的连续授权。用户收窄、暂停或撤销立即生效。换会话只带走证据，交接文件不是授权。
- 复用范围，不复用现场状态。按项目规程自动核对当前目标、占用、镜像、工况和前次终态。换构建重新核对镜像及其影响，不因换构建就重问整套权限。超出范围、全擦或降低保护另行处理。授权、操作已发出、终态已核实、实测通过是四件事。
- 缺口按“目标 + 缺失事实 + 判断条件”归并。先查能自行取得的证据，再一次列出必须由现场补充的差异和解除条件。无变化不换说法重问、不重发、不用无关回归填时间。条件解除后复核动态项，从确认未发出的下一步接续。异常、未知终态、证据冲突时保留现场并停下受影响的动作。

## 工程目标与系统级验证

- 进度和收尾共用已提问记录。先确定用户要的产品行为，再选能区分对错的最小观测；不把新建通信链路作为算法测试的默认前置。需求落在对端时必须验对端。
- 接回旧能力时，分清入口执行、本轮产生和提交、下游实际消费。记录默认、缓存或本轮来源。对同值、失败、取消、恢复做对照。改动尽量小，验证沿关联路径覆盖交接和异常出口。
- 分开报告功能、实时性和覆盖。原始拍连续才可跨块；设备汇总只核实其窗口内的计数和峰值。切换按同拍入口与出口定位，均值和有限样本最大值不能证明最坏上界。
- 单仓沿用现有身份。显式启用 Development 的 `build_spec` 时，验证基线或回归候选另带 `build_sha256`，绑定声明的源码、真实链接输入、构建条件和最终镜像。不自动扫描依赖或改动他人库。组件或镜像变化保留旧证据，重新链接并定向复测；权限变化本身不证明代码已变。
