# embedded-vibe-testing (v2)

通用嵌入式测试工程与质量验证 Skill（遵循 `embedded-skill-specs 2.0.0` / `embedded-exp-v2`）。

## 能力总览

- **需求派生与库维护**（`scripts/design.py`、`scripts/test_library.py`）：需求到用例自动复用与草案生成、未决阈值/工况拦截、用例库 CRUD 孤儿引用保护、跨层（Host/Simulation/Board）自动拆计划与环境能力匹配。
- **受控执行与跨 Skill 联动**（`scripts/runner.py`）：`setup → execute → collect → evaluate → cleanup` 生命周期、失败/超时必跑清理与回执记录、自动生成 Debug/Analysis 交接请求并落盘 v2 `results.json`。
- **泛化判定与回归**（`scripts/evaluate.py`、`scripts/regress.py`）：支持成对波形指标、通用 JSON 字段（如丢帧计数/抖动）、覆盖门禁与日志/退出码判据，并消费 Debug `findings.json` 生成补采建议。
- **无人值守续跑与异常复测链**（`scripts/session.py`）：`checkpoint.json` 基线与未知终态守卫、`retest_of` 复测预算与首轮失败永久保留。
- **多版本回归与覆盖矩阵**（`scripts/matrix.py`）：按 `(level, conditions)` 严格隔离、退化与 Flaky 用例识别、需求覆盖率统计。

## 运行测试

```sh
python -B -X utf8 -m unittest discover -s tests -v
```
