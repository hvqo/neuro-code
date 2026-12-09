# 贡献指南 / Contributing

- [Contributing guide (English)](docs/en/CONTRIBUTING.md)

所有实现改动都必须通过以下检查。All implementation changes must pass:

```bash
uv run python scripts/check_all.py
```

`scripts/check_all.py` 集中执行锁文件校验、文档一致性、Ruff、format、mypy、
pytest 覆盖率与构建；`--quick` 跳过测试与构建。新增门禁只需修改该脚本。
`scripts/check_all.py` runs the lock check, documentation consistency,
Ruff, format, mypy, pytest with coverage, and the build; `--quick` skips the slow
steps. Adding a gate means editing that script.

仅 `README.md` 与 `docs/zh-CN/README.md` 维护双语；内部工程文档与 ADR 统一使用英文维护在 `docs/en/` 下。
仅在变更架构边界、持久化 Schema 或外部协议契约时，在 `docs/en/adr/` 新增单语英文 ADR。

Only `README.md` and `docs/zh-CN/README.md` are maintained bilingually; internal
engineering docs and ADRs live in English under `docs/en/`. Add a single-language
English ADR under `docs/en/adr/` only when changing an architectural boundary,
persistence schema, or external protocol contract.
