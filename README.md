# Embedded Vibe Testing

`embedded-vibe-testing` 是通用嵌入式测试用例管理 Skill。它支持选择和维护 Host、仿真与实板用例，按环境能力生成测试计划，并按用例记录结果和证据。项目提供实际的测试入口、设备配置、输入和通过判据。

## 快速上手

已有修改前后的波形比较结果时，按[复测判据](references/regression.md)运行 `python -B scripts/regress.py TRIAL`，逐项检查改善目标和不得退化的指标。

将仓库克隆到客户端的个人 Skill 目录下，保留 `embedded-vibe-testing` 目录名和仓库中的相对路径。启用后，可以在对话中按编号、标题或 ID 选择一个用例、多个用例或整套。

> 用 $embedded-vibe-testing 列出默认用例。为 `host-smoke` 和实板的 `boot-status` 分别生成测试计划。

也可以在仓库根目录用 Python 查看用例和生成计划。

```sh
python scripts/test_library.py list
python scripts/test_library.py plan --suite board-smoke
python scripts/test_library.py plan --case build-id-readback --case boot-status --profile bench-status
```

## 默认套件

| 测试层次 | 套件 ID | 内容 |
| --- | --- | --- |
| Host | `host-smoke` | 用项目现有运行器执行所选核心模块的单元测试。 |
| 仿真 | `simulation-smoke` | 验证指定仿真输入下的状态或输出响应。 |
| 实板 | `board-smoke` | 回读固件版本并检查启动状态。 |
| 实板 | `board-regression` | 包含板级冒烟、遥测更新和重启后参数保持检查。受控重启排在最后。 |

## 项目用例库

已有测试流程的项目可以沿用现有用例格式和运行器。使用内置脚本时，可以将 [预置用例库](assets/test-library.json) 复制到项目中，保留所需模板，再填写三个部分。

- `profiles` 声明环境的测试层次和实际具备的能力。
- `cases` 记录用例所需能力、前置条件、步骤、通过判据、证据及恢复方式。
- `suites` 绑定一个环境配置，并按执行顺序引用用例 ID。

将命令中的 JSON 路径替换成实际项目路径，套件 ID 使用项目库中的值。

```sh
python scripts/test_library.py validate /path/to/project/test-library.json
python scripts/test_library.py plan /path/to/project/test-library.json --suite board-smoke
```

`eligible` 表示用例和环境的测试层次一致，且环境具备所需能力。`blocked` 会指出层次或能力的差异。实际执行使用项目测试入口，按用例判据记录结果和对应的原始证据。

## 测试产物与归档

使用项目约定的产物根目录，默认在工程根目录使用 `.test-artifacts/`，并在工程的 `.gitignore` 中加入 `/.test-artifacts/`。本轮计划、逐项结果、原始数据、波形和完整报告放在同一个实验目录。用例库可随项目版本管理，正式验收或发布摘要可按需放在 `docs/test-reports/`。详见[目录结构与三项 Skill 的交接约定](references/library-format.md#产物目录与交接)。

完整流程见 [Skill 入口](SKILL.md)。字段、命令参数和记录格式见 [用例库和运行记录格式](references/library-format.md)。
