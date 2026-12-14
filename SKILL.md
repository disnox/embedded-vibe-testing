---
name: embedded-vibe-testing
description: 从嵌入式需求自动设计测试方案与追溯矩阵，维护 v2 用例库，按环境能力跨层规划，组织受控执行并留存证据与清理回执，联动 Debug 与 Signal Analysis 完成泛化判定、异常复测链、断点续跑及多版本回归验收。
---

# 通用嵌入式测试工程与质量验证（v2）

本 Skill 管理需求到用例的映射、测试库维护、环境能力匹配、受控执行生命周期、泛化判定、异常复测链、断点续跑与多版本回归矩阵。各项目提供受控适配器命令、板卡配置、激励和物理判据。

跨 Skill 交接读取[统一交接约定](references/interop.md)，扩展测试方法与运行器读取[测试扩展边界](references/extensions.md)，多轮波形回归判据见[复测判据](references/regression.md)，库格式与目录树见[用例库格式](references/library-format.md)。

## 核心入口速查

| 工程目标 | 脚本与命令 | 关键保障 |
| --- | --- | --- |
| 从需求生成测试方案、复用既有库并标出未决参数 | `python -B scripts/design.py REQ.json --out design.json` | 缺少阈值、单位或工况时输出 `unresolved_parameters` 并阻断直跑，绝不编造判据 |
| 校验、检索、维护库与跨层拆计划 | `python -B scripts/test_library.py validate\|list\|plan\|split-plan\|match-profile\|add-case\|remove-case` | 删除仍被套件引用的用例默认拒绝；支持 Host/Sim/Board 一键按层拆分与能力匹配 |
| 受控执行用例、留存回执与自动交接 Debug/Analysis | `python -B scripts/runner.py EXP_DIR --adapters adapters.json` | 仅执行 `adapters` 显式注册命令；失败/超时必跑 `cleanup` 并记录回执；写出 `handoff/*_request.json` 与 v2 `results.json` |
| 评估多轮波形回归或泛化判据 | `python -B scripts/regress.py EXP_DIR` / `evaluate.py` | 覆盖标量、JSON 字段（丢帧/抖动）、覆盖门禁、日志正则/退出码；消费 `findings.json` 输出补采建议 |
| 断点续跑与异常复测链 | `python -B scripts/session.py resume\|retest\|chain` | 基线漂移或存在未知终态硬件操作时拒绝续跑；复测新建 `retest_of` 目录并永久保留首轮失败/证据不足记录 |
| 多版本回归矩阵与验收门禁 | `python -B scripts/matrix.py EXP1 EXP2 ... --md matrix.md` | 按 `(level, conditions)` 严格分组禁止混比；识别退化、Flaky 用例与需求覆盖率；先验签再汇总 |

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
