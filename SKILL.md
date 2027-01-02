---
name: embedded-vibe-testing
description: 通用嵌入式测试与发布验收。梳理应用功能、创建或扩展用例库、排查漏测、将缺陷转为回归、核实版本能否发布时使用。按需组合通用、电机、电源、物联网和通信协议用例包，按 Host、仿真、实板组织验证，联动 Debug 与 Signal Analysis 留存证据。
---

# 通用嵌入式测试工程与质量验证（v2）

本 Skill 管理需求到用例的映射、测试库维护、环境能力匹配、受控执行生命周期、泛化判定、异常复测链、断点续跑与多版本回归矩阵。各项目提供受控适配器命令、板卡配置、激励和物理判据。

跨 Skill 交接读取[统一交接约定](references/interop.md)，扩展测试方法与运行器读取[测试扩展边界](references/extensions.md)，多轮波形回归判据见[复测判据](references/regression.md)，库格式与目录树见[用例库格式](references/library-format.md)。

## 先选验证范围

**默认跑完再报。** 常规测试、重建、工具切换和检查清单不逐步发消息。长测只报告改变判断的结果、必须用户处理的阻塞和异常，或按用户约定汇报。正常结束先说目标是否达到、决定性数据和没覆盖的范围。失败给出首个反例；不要逐项复述未执行的无关操作。

默认按用户本轮目标走[定向复测](references/continuous.md)。单次下载校验不自动升级为启动、运动或整机验收。用户要快速实测时，先做能决定是否下板的必要检查，再跑授权范围内的最小有效工况；复用 Debug 已核实的同轮事实，不再索要停核、断电或授权回执。失联、输出未知或清理失败立即停止受影响的派发。

## 选择和积累用例

继续建设本 Skill 仓库时，先查看[建设方案与进度](ROADMAP.md)，按未完成的验收项接续。日常项目测试不需要加载建设记录。

- 新项目先从实际接口和功能清单确定测试范围，再读[用例包指南](references/case-packs.md)。先用 `python -B -X utf8 scripts/case_packs.py audit --pack common` 盘点，再用 `list --area 低功耗` 等选取适用主题。按功能叠加 `motor`、`power`、`iot`、`protocol` 等包。只展开命中的条目，逐项核实 `applies_to`。未找到模板的功能仍保留在范围清单。
- 用户要求完善 Skill 仓库时，将跨产品复现方法写入通用包，依赖特定业务语义的用例写入对应领域包。提炼时去除私有工程名、命令、实测数据和设备身份。项目专属限值、适配器和验收证据留在项目内。
- 导入产生待评审草案。保留 `template_source`，逐项落实 `pending_bindings` 后再绑定项目需求、判据、证据和环境。导入成功或环境匹配均不能计入验证通过数。

## 从功能清单到发布

接入旧能力时先测[当前请求的结果去向](references/result-origin.md)：从真实入口到本轮产生、提交和实际使用，另测失败或取消后旧值冒充成功。最小修复也要回归受影响的同类分支和对应端到端路径，不默认加入重新上电、复位对照等独立用例。涉及实时路径就单列功能、时限与采集覆盖；检查首末拍、切换、恢复和单次超期。短快照不能证明连续条件，大记录按[跨周期核验](references/temporal.md)分块复算。

连续改版复测先查上一轮结果、操作终态和剩余预算。相同会话、任务、目标和工况内已有连续授权时，不逐轮询问；按项目入口核验当轮条件。已通过且输入未变的检查只引用证据，验证新候选不能沿用旧结论。缺采样交 Debug 定点补采，判据失败先定位并修复，再用新目录复验。未知终态、清理失败或条件冲突时停止受影响的测试，不能换目录重跑。见[连续复测](references/continuous.md)。

1. 用户问“还有没有别的问题”“功能都正常吗”时，先读[用例演进与发布检查](references/release.md)。从实际入口、协议、配置、状态机和缺陷记录建立独立的功能清单。列出证据来源、适用机型、排除理由和待确认行为，保留没有用例的功能。
2. 每次现场或评审问题先固定最小复现，再补镜像方向、边界相邻值、事件先后、连续重入、保护与恢复、正常对照。将具体激励、可观察结果和旧版失败证据纳入项目库。没有明确判据时保留缺口。
3. 分开说明本次修复验证、应用回归和发布验收。给出候选版本、必测组合通过数、未跑/阻塞项、首轮失败与下一步。编译、烧录回读和 Host 通过分别说明各自事实。仅凭回归数量不能确认实板功能。
4. 涉及偶发故障、连续更新、前后拍或“全过但仍出错”时，先按[跨周期核验](references/temporal.md)冻结交叉条件。逐项报告必测、触达、通过和首个反例。没有触达先补激励，缺少观测先补采，不从通过用例反推范围。
5. 还不知道该测哪些组合时，从指定的普通 C 文件[查持久状态和漏测线索](references/source-review.md)。优先比较末拍输入相同、写入历史不同的路径，核对正反输出。明确区分源码候选、用例已声明和实际已触达。未解析文件、未绑定观测与不可达组合单列，不能靠删除候选提高比例。
6. 已知缺口但不知道怎样触发时，先确认初态、可控输入、调度和每拍状态转移，再[生成最短补测序列](references/stimuli.md)。保留准备拍，分别报告模型内不可达、模型不全和步数不足。用独立参考重放，不能把规划路径当成采集证据。

## 核心入口速查

| 工程目标 | 脚本与命令 | 关键保障 |
| --- | --- | --- |
| [已有工程推荐用例](references/design-tools.md) | `python -B scripts/suggest.py ROOT app.c board.conf --feature adc` | 仅查指定文件；按行号确认实际入口，不能以关键词代替功能清单 |
| [从 C 源码找补测组合](references/source-review.md) | `python -B -X utf8 scripts/source_risks.py ROOT app.c` | 可选 pycparser 3；只读查找状态写入和条件读取，项目确认后再与用例库比对 |
| [按明确规格展开测试输入](references/design-tools.md) | `python -B scripts/vectors.py SPEC.json --out vectors.json` | 边界、决策表、可行取值对和状态路径；只输出草案 |
| [跨周期覆盖与反例](references/temporal.md) | `python -B scripts/temporal.py examples/temporal/rule.json` | 先展开必测窗口；在项目用例内用同一判据核对连续轨迹 |
| [按缺口安排输入](references/stimuli.md) | `python -B scripts/stimuli.py MODEL TARGET --out NEW.json` | 从初态准备到目标窗口，逐拍列出具体输入；只在确认的有限模型中求最短路径 |
| [验证用例有效性](references/design-tools.md) | `python -B scripts/effectiveness.py RUNS.json` | 正常对照先通过，再统计变体检出与漏检，不能代替发布验收 |
| 从需求生成测试方案、复用既有库并标出未决参数 | `python -B scripts/design.py REQ.json --out design.json` | 缺少阈值、单位或工况时输出 `unresolved_parameters` 并阻断直跑，绝不编造判据 |
| 校验、检索、维护库与跨层拆计划 | `python -B scripts/test_library.py` 后接 `validate`、`list`、`plan`、`split-plan`、`match-profile`、`add-case` 或 `remove-case` | 删除仍被套件引用的用例默认拒绝；支持 Host/Sim/Board 一键按层拆分与能力匹配 |
| 受控执行用例、留存回执与自动交接 Debug/Analysis | `python -B scripts/runner.py EXP_DIR --adapters adapters.json` | 仅执行 `adapters` 显式注册命令；失败/超时必跑 `cleanup` 并记录回执；写出 `handoff/*_request.json` 与 v2 `results.json` |
| 评估多轮波形回归或泛化判据 | `python -B scripts/regress.py EXP_DIR` / `evaluate.py` | 覆盖标量、JSON 字段（丢帧/抖动）、覆盖门禁、日志正则/退出码；消费 `findings.json` 输出补采建议 |
| 断点续跑与异常复测链 | `python -B scripts/session.py` 后接 `resume`、`retest` 或 `chain` | 基线漂移或存在未知终态硬件操作时拒绝续跑；复测新建 `retest_of` 目录并永久保留首轮失败/证据不足记录 |
| 多版本趋势 | `python -B scripts/matrix.py EXP1 EXP2 --requirements REQ.json --md matrix.md` | 按输入顺序比较构建，分层、分工况统计，保留同构建失败。趋势不能替代发布验收 |
| 用例缺口与发布检查 | `python -B scripts/release.py SCOPE.json LIBRARY.json EXP1 EXP2 --md gaps.md` | 省略实验可先盘点。锁定基线、层次、工况、当前用例及证据，任一缺口均不放行 |

## 测试目录约定

| 路径（相对工程根） | 存放内容 | Git 管理 |
| --- | --- | --- |
| `tests/vibe/test-library.json` | 项目 v2 用例、设备配置和套件 | 随项目版本管理 |
| `.test-artifacts/experiments/<实验ID>/` | `experiment.json`、`plan.json`、`checkpoint.json`、`raw/`、`analysis/`、`results.json`、`report.md` | 默认忽略 |
| `docs/test-reports/` | 正式验收或发布摘要 | 按需提交 |

## 红线

- 不将覆盖不全、采集断流、工况变化或指标缺失判为 `pass`，一律判为 `inconclusive` 并按预算复测或交 Debug 补采。
- 复测绝不覆盖首轮失败目录；多版本统计绝不混用不同验证层次或不同工况。
- 不执行未在项目适配器中显式授权的命令，未知终态硬件操作必须人工核实后再续跑。
