# 用例库和运行记录格式

## 用例库

项目已有可维护的用例格式时，沿用现有格式和校验入口。以下 JSON 格式适用于新建的轻量用例库。各项用小写字母、数字和连字符组成的 ID 引用。

| 顶层字段 | 内容 |
| --- | --- |
| `profiles` | 设备或环境配置。每项包含 `title`、`level` 和 `capabilities`。配置描述该环境可提供的能力，实际连接和可用性由执行时核对。 |
| `cases` | 用例定义。每项包含标题、测试层次、必需能力、前置条件、步骤、判据、证据和恢复方式。 |
| `suites` | 套件。每项包含 `title`、`profile` 和按执行顺序排列的 `cases`。 |

`level` 取 `host`、`simulation` 或 `board`。用例与套件所选配置的层次一致，且所需能力均出现在该配置的 `capabilities` 中。一次覆盖多个层次时，为各层次建套件并合并运行结果。

| 用例字段 | 类型和用途 |
| --- | --- |
| `title`、`level` | 字符串，分别写目标和测试层次。 |
| `requires`、`preconditions` | 字符串数组，分别写能力 ID 和执行前必须核对的状态。 |
| `steps` | 非空字符串数组，按执行顺序写动作、激励、窗口和单位。可引用项目现有测试入口。 |
| `expected` | 非空字符串数组，按可观测的量写通过判据，注明边界、单位和必要的时间窗口。 |
| `evidence` | 非空字符串数组，指定判定所需的日志、回读、轨迹或指标。 |
| `cleanup` | 字符串数组，写正常和异常时的恢复步骤。无需恢复动作的用例可用空数组。 |

## 使用方式

省略用例库路径时使用 [预置库](../assets/test-library.json)。需要跨项目复用的场景见[用例包指南](case-packs.md)。从包导入的用例保留 `template_source`，未确认参数写在 `pending_bindings` 中。`plan` 产生的 `draft_cases` 非空时退出 1，项目完成绑定后重新规划。

| 测试层次 | 默认套件 | 内容 |
| --- | --- | --- |
| Host | `host-smoke` | 用项目现有运行器检查所选核心模块的单元测试。 |
| 仿真 | `simulation-smoke` | 验证指定仿真输入的响应。 |
| 实板 | `board-smoke` | 固件版本回读和启动状态检查。 |
| 实板 | `board-regression` | 加入遥测更新检查和参数保持检查，受控重启排在最后。 |

```text
python <skill目录>/scripts/test_library.py list
python <skill目录>/scripts/test_library.py plan --suite host-smoke
python <skill目录>/scripts/test_library.py plan --suite simulation-smoke
python <skill目录>/scripts/test_library.py plan --suite board-smoke
python <skill目录>/scripts/test_library.py plan --case boot-status --case build-id-readback --profile bench-status
python <skill目录>/scripts/test_library.py validate <项目用例库.json>
python <skill目录>/scripts/test_library.py plan <项目用例库.json> --suite <套件ID>
```

`--case` 可重复，须指定 `--profile`。`--suite` 使用套件内绑定的配置。`plan` 按选择或套件中的顺序输出用例定义、配置和能力匹配结果。静态匹配的条目状态为 `eligible`，仍需核对实际设备和前置条件。退出码 `0` 表示命令成功，`1` 表示至少有一个用例与配置不匹配，`2` 表示输入或用例库有误。命令只读取用例库并输出 JSON。

将所需模板复制到项目库后，按实际环境声明能力和执行入口。按用例补齐输入、观察窗口、阈值及单位。产品功能、接口和专用工况由项目用例定义。

## 产物目录与交接

项目已有明确目录约定时沿用。默认把用例库放在 `tests/vibe/`，把运行产物放在工程内的 `.test-artifacts/`。使用 Git 的工程在 `.gitignore` 加入 `/.test-artifacts/`。生成计划时明确工程根目录、用例库路径、本轮实验 ID 和实验目录绝对路径。执行前核对实际产物路径和适用的忽略规则。

```text
<工程根目录>/
├── tests/vibe/test-library.json
├── .test-artifacts/
│   ├── work/<任务ID>/
│   └── experiments/<实验ID>/
│       ├── experiment.json
│       ├── plan.json
│       ├── results.json
│       ├── raw/<用例ID>/
│       ├── waveforms/
│       ├── images/
│       └── report.md
└── docs/test-reports/
```

`work/` 存放临时脚本和转换文件。`raw/` 存放原始采集、日志和仪器导出文件。波形及示波器截图放在 `waveforms/`，照片与其他截图放在 `images/`。实验 ID 可用 `EXP-YYYYMMDD-NNN`，复测使用新 ID。按实际产物创建子目录，量化分析和故障分诊有结果时可分别保存为 `metrics.json` 和 `triage.json`。

1. `embedded-vibe-testing` 按项目用例库选用例、校验环境并保存 `plan.json`。在 `experiment.json` 记录 `experiment_id`、`baseline`、`conditions`、`level` 和 `remaining_validation`。实板记录对应的 `firmware_commit`、镜像摘要和板卡信息。候选版本的范围及证据绑定见[发布检查](release.md)。
2. 实板的探针操作和采集可交给 `embedded-probe-debug`，Host 和仿真由项目运行器执行。执行环节接收同一实验目录，只在获授权的范围内运行。按用例 ID 保存原始证据，注明采样条件、通道和单位。`embedded-vibe-testing` 按用例的通过判据汇总 `results.json`，证据路径相对于实验目录。
3. `embedded-engineering-docs` 读取该实验的元数据、结果和证据，输出 `report.md`。报告写明实验 ID、对应版本及验证层次，用相对路径引用本轮图片和数据。使用文档校验脚本的 `--evidence-dir` 参数指向同一实验目录。

可持续维护的用例和测试代码按项目规则纳入 Git。正式验收或发布需要版本记录时，可在 `docs/test-reports/` 留存摘要，记录结论、固件版本、实验 ID 和共享归档地址。日常采集的空间预算和保留周期由项目设定。需要长期追溯的轮次按项目约定归档整个实验目录，以保留相对引用。

## 运行记录

记录运行 ID、套件和设备配置 ID、测试层次、参与的用例库版本、实际软件基线和执行日期。实板记录关联板卡身份、固件摘要及使用的台架配置。每项结果记录用例 ID、状态、实际观察、判据及原始证据路径。使用 `pass`、`fail`、`inconclusive`、`blocked`、`not_run` 表示通过、失败、证据不足、前置条件阻塞和未运行。失败和阻塞注明原因及恢复结果。

按项目约定存放运行记录和证据。复测新增运行记录，保留其对应的配置、用例版本和证据。
