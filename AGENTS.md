# 智能体开发规则 / Agent instructions

- [Full instructions in English](docs/en/agent-instructions.md)

## 必须遵守 / Mandatory

- 不得机械移植外部项目的模块或目录结构；应按可测试的用户能力完成纵向切片。
- Do not mechanically port external modules or directory structures; deliver testable vertical user capabilities.
- 开发新能力时，可按需参考只读的 `/home/amber/Projects/codex` 中相关源码与测试，借鉴可观察
  行为、安全边界和跨平台处理；不得修改该检出，也不得机械移植实现。
- When developing a new capability, consult relevant code and tests in the read-only
  `/home/amber/Projects/codex` checkout as needed for observable behavior, safety boundaries,
  and cross-platform handling; do not modify it or mechanically port its implementation.
- 所有副作用必须经过权限、工作区或平台适配器，且不得泄露凭据或弱化显式沙箱要求。
- Route side effects through permissions and workspace/platform adapters; never expose credentials or weaken an explicit sandbox.
- 仅 `README.md` 与 `docs/zh-CN/README.md` 保持对外双语；内部工程文档与 ADR 统一使用英文维护在
  `docs/en/` 下，不再要求中英双语 1:1 同步。
- Only `README.md` and `docs/zh-CN/README.md` remain bilingual; maintain internal engineering docs
  and ADRs in English under `docs/en/` without bilingual mirroring.
- 日常改动无需新增 ADR；仅在变更架构边界、持久化 Schema 或外部协议契约时，在 `docs/en/adr/` 下新增单语英文 ADR。
- Do not add an ADR for routine changes; add a single-language English ADR under `docs/en/adr/`
  only when changing an architectural boundary, persistence schema, or external protocol contract.

## 完成检查 / Completion checks

```bash
uv run python scripts/check_all.py
```

`scripts/check_all.py` 是完成检查的唯一清单（锁文件、文档一致性、Ruff、format、
mypy、pytest 覆盖率、构建）；新增一项门禁只需修改该脚本，不必同步多份手写清单。
`scripts/check_all.py` is the single source of truth for the completion checks;
adding a gate means editing that script rather than several hand-written copies.
