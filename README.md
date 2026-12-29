# embedded-vibe-testing (v2)

通用嵌入式测试工程与质量验证 Skill（遵循 `embedded-skill-specs 2.0.0` / `embedded-exp-v2`）。

持续开发请读[建设方案、验收标准与交接记录](ROADMAP.md)。

已知某个组合没测到，怎样让它发生？运行 `python -B -X utf8 examples/stimuli/demo.py NEW_DIRECTORY`，对照队满拒写、截断后重新挂载两组主机示例。按[定向补测指南](references/stimuli.md)把设计缺口或未触达窗口转换成具体输入。

不知道哪些相邻操作值得测？用[源码补测指南](references/source-review.md)从普通 C 文件里找状态的写入和读取。安装有可选依赖 pycparser 3 时，运行 `python -B -X utf8 examples/source-review/demo.py NEW_DIRECTORY`，看一个保持时误用严格大于的模拟错误如何逃过旧判据。

很多用例通过，仍怀疑某个事件组合没跑到？运行 `python -B -X utf8 examples/temporal/demo.py NEW_DIRECTORY`。用[跨周期核验](references/temporal.md)对照序号连续、设备跳号、断采、接收延迟和未触达五组主机合成输入。

初次使用先读[从工程线索到测试设计与有效性对照](references/design-tools.md)。[中文场景目录](references/catalog.md)包含 100 条通用模板和四领域各 5 条模板，列出适用条件、要发现的错误和待确认参数。模板不是项目通过记录。下列命令只运行离线示例，不执行硬件操作。报告请指定新文件名。

```sh
python -B -X utf8 scripts/case_packs.py audit --md catalog.md
python -B -X utf8 scripts/suggest.py examples/fixture app.c board.conf --feature adc
python -B -X utf8 scripts/vectors.py examples/vectors.json --out inputs.json
python -B -X utf8 examples/faults.py runs.json
python -B -X utf8 scripts/effectiveness.py runs.json
```

## 仓内用例包

按项目实际功能从下表选取，可组合多个包。原有 [基础冒烟与回归库](assets/test-library.json) 的套件和命令保持可用。扩充方法和完整示例见[用例包指南](references/case-packs.md)。

| 包 | 场景示例 |
|---|---|
| [common](assets/case-packs/common.json) | 数值边界、状态迁移、计数器回绕、资源回收、持久化中断、多故障恢复 |
| [motor](assets/case-packs/motor.json) | 目标分区、连续换向、限速更新 |
| [power](assets/case-packs/power.json) | 软启动、负载阶跃、欠压迟滞 |
| [iot](assets/case-packs/iot.json) | 断网重连、离线缓存、升级中断 |
| [protocol](assets/case-packs/protocol.json) | 分段与合帧、字段端点、乱序应答 |

```sh
python -B -X utf8 scripts/case_packs.py list --pack common
python -B -X utf8 scripts/case_packs.py compose --pack common --pack power --pack protocol --out draft.json
```

## 能力总览

- **需求派生与库维护**（`scripts/design.py`、`scripts/test_library.py`）：需求到用例自动复用与草案生成、未决阈值/工况拦截、用例库 CRUD 孤儿引用保护、跨层（Host/Simulation/Board）自动拆计划与环境能力匹配。
- **受控执行与跨 Skill 联动**（`scripts/runner.py`）：`setup → execute → collect → evaluate → cleanup` 生命周期、失败/超时必跑清理与回执记录、自动生成 Debug/Analysis 交接请求并落盘 v2 `results.json`。
- **泛化判定与回归**（`scripts/evaluate.py`、`scripts/regress.py`）：支持成对波形指标、通用 JSON 字段（如丢帧计数/抖动）、覆盖门禁与日志/退出码判据，并消费 Debug `findings.json` 生成补采建议。
- **无人值守续跑与异常复测链**（`scripts/session.py`）：`checkpoint.json` 基线与未知终态守卫、`retest_of` 复测预算与首轮失败永久保留。
- **多版本回归与覆盖矩阵**（`scripts/matrix.py`）：按 `(level, conditions)` 严格隔离、退化与 Flaky 用例识别、需求覆盖率统计。

## 从漏测反例到发布检查

按[用例演进与发布检查](references/release.md)维护独立的功能范围和用例库。先列缺口，再传入本轮全部实验。以下为合成协议示例，首条预期退出 1，后两条预期退出 0。重复演示时换一个新目录。

```sh
python -B -X utf8 scripts/release.py examples/release/scope.json examples/release/library.json
python -B -X utf8 examples/release/demo.py demo-01
python -B -X utf8 scripts/release.py examples/release/scope.json examples/release/library.json demo-01 --md gaps.md
```

从旧版升级时，草案、仅观测名相似的模板和缺判据的复用项都需重新核对。日志默认只证明 `stdout-log`，原始文件用 `artifacts` 绑定观测，必需的清理步骤要配置适配器。矩阵改为保留同一构建下最差结果，提交了需求清单却缺覆盖时将返回非零。

## 运行测试

```sh
python -B -X utf8 -m unittest discover -s tests -v
```
