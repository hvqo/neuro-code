"""Architecture layer-boundary, acyclic-graph, and dynamic-import tests.

Guards real modular-monolith boundaries (layer direction, runtime import cycles,
pure configuration port, and statically resolvable dynamic imports) without
pinning private helper filenames or internal mixin structure.
"""

from __future__ import annotations

import ast
import importlib.util
from dataclasses import dataclass
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_SOURCE_ROOT = _PROJECT_ROOT / "src"
_PACKAGE_ROOT = _SOURCE_ROOT / "neuro_code"

_DOMAIN = "domain"
_APPLICATION = "application"
_PORTS = "ports"
_INFRASTRUCTURE = "infrastructure"
_INTERFACES = "interfaces"
_BOOTSTRAP = "bootstrap"
_SHARED = "shared"

_ALL_LAYERS = frozenset(
    {
        _DOMAIN,
        _APPLICATION,
        _PORTS,
        _INFRASTRUCTURE,
        _INTERFACES,
        _BOOTSTRAP,
        _SHARED,
    }
)

_ALLOWED_TARGET_LAYERS = {
    _DOMAIN: frozenset({_DOMAIN, _SHARED}),
    _APPLICATION: frozenset({_APPLICATION, _PORTS, _DOMAIN, _SHARED}),
    _PORTS: frozenset({_PORTS, _DOMAIN, _SHARED}),
    _INFRASTRUCTURE: frozenset({_INFRASTRUCTURE, _PORTS, _DOMAIN, _SHARED}),
    _INTERFACES: frozenset({_INTERFACES, _APPLICATION, _PORTS, _DOMAIN, _SHARED}),
    _BOOTSTRAP: _ALL_LAYERS,
    _SHARED: frozenset({_SHARED}),
}

_EXACT_LAYERS = {
    "neuro_code": _SHARED,
    "neuro_code._version": _SHARED,
    "neuro_code.__main__": _INTERFACES,
    "neuro_code.application.permissions.broker": _APPLICATION,
    "neuro_code.application.permissions.service": _APPLICATION,
    "neuro_code.application.permissions.policy": _APPLICATION,
    "neuro_code.bootstrap.configuration": _BOOTSTRAP,
    "neuro_code.domain.permissions.bash_commands": _DOMAIN,
    "neuro_code.domain.sessions.search": _DOMAIN,
}

# More-specific canonical prefixes must precede their parents.
_PREFIX_LAYERS = (
    ("neuro_code.application.ports", _PORTS),
    ("neuro_code.application.permissions", _PORTS),
    ("neuro_code.application", _APPLICATION),
    ("neuro_code.infrastructure", _INFRASTRUCTURE),
    ("neuro_code.interfaces", _INTERFACES),
    ("neuro_code.bootstrap", _BOOTSTRAP),
    ("neuro_code.shared", _SHARED),
    ("neuro_code.domain", _DOMAIN),
)


@dataclass(frozen=True, order=True, slots=True)
class Dependency:
    source: str
    target: str


@dataclass(frozen=True, slots=True)
class DynamicImportIssue:
    path: Path
    source: str
    line: int
    detail: str


@dataclass(frozen=True, slots=True)
class DynamicImportScan:
    targets: frozenset[str]
    issues: tuple[DynamicImportIssue, ...]


_ALLOWED_BOOTSTRAP_EDGES: frozenset[Dependency] = frozenset(
    {
        Dependency("neuro_code.__main__", "neuro_code.bootstrap.entrypoints"),
    }
)


def _module_name(path: Path) -> str:
    parts = list(path.relative_to(_SOURCE_ROOT).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _layer(module: str) -> str | None:
    exact = _EXACT_LAYERS.get(module)
    if exact is not None:
        return exact
    for prefix, assigned in _PREFIX_LAYERS:
        if module == prefix or module.startswith(f"{prefix}."):
            return assigned
    return None


def _source_modules() -> dict[str, Path]:
    return {_module_name(path): path for path in _PACKAGE_ROOT.rglob("*.py")}


def _resolve_import_base(node: ast.ImportFrom, *, package: str) -> str | None:
    if node.level == 0:
        return node.module
    relative_name = f"{'.' * node.level}{node.module or ''}"
    return importlib.util.resolve_name(relative_name, package)


class _DynamicImportVisitor(ast.NodeVisitor):
    def __init__(
        self,
        *,
        path: Path,
        source: str,
        package: str,
        known_modules: frozenset[str],
    ) -> None:
        self._path = path
        self._source = source
        self._package = package
        self._known_modules = known_modules
        self._scopes: list[dict[str, str | None]] = [{}]
        self.targets: set[str] = set()
        self.issues: list[DynamicImportIssue] = []

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            local_name = alias.asname or alias.name.split(".", maxsplit=1)[0]
            if alias.name == "pkgutil" or (
                alias.name.startswith("importlib.") and alias.asname is not None
            ):
                resolved = alias.name
            elif alias.name == "importlib" or alias.name.startswith("importlib."):
                resolved = "importlib"
            else:
                resolved = None
            self._bind(local_name, resolved)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.level != 0 or node.module not in {
            "importlib",
            "importlib.util",
            "importlib.metadata",
            "pkgutil",
        }:
            for alias in node.names:
                self._bind(alias.asname or alias.name, None)
            return

        assert node.module is not None
        for alias in node.names:
            local_name = alias.asname or alias.name
            self._bind(local_name, f"{node.module}.{alias.name}")

    def visit_Assign(self, node: ast.Assign) -> None:
        self.visit(node.value)
        for target in node.targets:
            self._shadow(target)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if node.value is not None:
            self.visit(node.value)
        self._shadow(node.target)

    def visit_AugAssign(self, node: ast.AugAssign) -> None:
        self.visit(node.target)
        self.visit(node.value)
        self._shadow(node.target)

    def visit_NamedExpr(self, node: ast.NamedExpr) -> None:
        self.visit(node.value)
        self._shadow(node.target)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_function(node)

    def visit_Lambda(self, node: ast.Lambda) -> None:
        self._scopes.append({argument.arg: None for argument in node.args.args})
        self.visit(node.body)
        self._scopes.pop()

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        for decorator in node.decorator_list:
            self.visit(decorator)
        for base in node.bases:
            self.visit(base)
        self._scopes.append({})
        for statement in node.body:
            self.visit(statement)
        self._scopes.pop()

    def visit_Call(self, node: ast.Call) -> None:
        resolved = self._resolve(node.func)
        if resolved in {"importlib.import_module", "__import__"}:
            self._record_module_load(node, operation=resolved)
        elif resolved == "importlib.util.find_spec":
            self._record_find_spec(node)
        elif resolved in {
            "importlib.util.spec_from_file_location",
            "importlib.util.module_from_spec",
            "importlib.util.LazyLoader",
            "importlib.metadata.entry_points",
            "pkgutil.iter_modules",
            "pkgutil.walk_packages",
        }:
            self._issue(node, f"unsupported dynamic module-loading API: {resolved}")
        elif isinstance(node.func, ast.Attribute) and node.func.attr in {
            "load_module",
            "exec_module",
        }:
            self._issue(
                node,
                f"unsupported dynamic module-loading API: {ast.unparse(node.func)}",
            )
        elif self._is_importlib_getattr_loader(node.func):
            self._issue(node, "unsupported dynamic module-loading API via getattr(importlib, ...)")
        self.generic_visit(node)

    def _visit_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        for decorator in node.decorator_list:
            self.visit(decorator)
        for default in (*node.args.defaults, *node.args.kw_defaults):
            if default is not None:
                self.visit(default)
        arguments = (
            *node.args.posonlyargs,
            *node.args.args,
            *node.args.kwonlyargs,
        )
        scope = {argument.arg: None for argument in arguments}
        if node.args.vararg is not None:
            scope[node.args.vararg.arg] = None
        if node.args.kwarg is not None:
            scope[node.args.kwarg.arg] = None
        self._scopes.append(scope)
        for statement in node.body:
            self.visit(statement)
        self._scopes.pop()

    def _record_module_load(self, node: ast.Call, *, operation: str) -> None:
        target = self._constant_argument(node, names={"name"})
        if target is None:
            expression = self._target_expression(node, names={"name"})
            self._issue(
                node,
                f"{operation} requires a statically resolvable module target expression: "
                f"{expression}",
            )
            return
        resolved = self._resolve_dynamic_target(node, target, operation=operation)
        if resolved is None:
            return
        if resolved == "neuro_code" or resolved.startswith("neuro_code."):
            if resolved not in self._known_modules:
                self._issue(node, f"{operation} references unknown internal module {resolved!r}")
                return
            self.targets.add(resolved)

    def _record_find_spec(self, node: ast.Call) -> None:
        operation = "importlib.util.find_spec"
        target = self._constant_argument(node, names={"name"})
        if target is None:
            expression = self._target_expression(node, names={"name"})
            self._issue(
                node,
                f"{operation} requires a statically resolvable module target expression: "
                f"{expression}",
            )
            return
        resolved = self._resolve_dynamic_target(node, target, operation=operation)
        if resolved is None:
            return
        if resolved == "neuro_code" or resolved.startswith("neuro_code."):
            self._issue(node, f"{operation} does not allow internal module probing: {resolved!r}")

    def _resolve_dynamic_target(
        self,
        node: ast.Call,
        target: str,
        *,
        operation: str,
    ) -> str | None:
        if not target.startswith("."):
            return target
        package = self._package_argument(node)
        if package is None:
            self._issue(
                node,
                f"{operation} cannot resolve relative target {target!r}: "
                "package must be a static string or __package__",
            )
            return None
        try:
            return importlib.util.resolve_name(target, package)
        except (ImportError, ValueError):
            self._issue(
                node,
                f"{operation} cannot resolve relative target {target!r} from package {package!r}",
            )
            return None

    def _package_argument(self, node: ast.Call) -> str | None:
        candidate: ast.AST | None = node.args[1] if len(node.args) > 1 else None
        if candidate is None:
            candidate = next(
                (keyword.value for keyword in node.keywords if keyword.arg == "package"),
                None,
            )
        if isinstance(candidate, ast.Constant) and isinstance(candidate.value, str):
            return candidate.value
        if isinstance(candidate, ast.Name) and candidate.id == "__package__":
            return self._package
        return None

    def _constant_argument(self, node: ast.Call, *, names: set[str]) -> str | None:
        candidate = self._target_argument(node, names=names)
        if isinstance(candidate, ast.Constant) and isinstance(candidate.value, str):
            return candidate.value
        return None

    def _target_expression(self, node: ast.Call, *, names: set[str]) -> str:
        candidate = self._target_argument(node, names=names)
        return ast.unparse(candidate) if candidate is not None else "<missing>"

    @staticmethod
    def _target_argument(node: ast.Call, *, names: set[str]) -> ast.AST | None:
        candidate: ast.AST | None = node.args[0] if node.args else None
        if candidate is None:
            candidate = next(
                (keyword.value for keyword in node.keywords if keyword.arg in names),
                None,
            )
        return candidate

    def _is_importlib_getattr_loader(self, node: ast.AST) -> bool:
        if not isinstance(node, ast.Call) or self._resolve(node.func) != "getattr":
            return False
        if len(node.args) < 2:
            return False
        base = self._resolve(node.args[0])
        return base is not None and base.startswith("importlib")

    def _resolve(self, node: ast.AST) -> str | None:
        if isinstance(node, ast.Name):
            binding = self._lookup(node.id)
            if binding is not None:
                return binding
            if node.id == "__import__" and self._is_unbound(node.id):
                return "__import__"
            if node.id == "getattr" and self._is_unbound(node.id):
                return "getattr"
            return None
        if isinstance(node, ast.Attribute):
            base = self._resolve(node.value)
            return f"{base}.{node.attr}" if base is not None else None
        return None

    def _bind(self, name: str, value: str | None) -> None:
        self._scopes[-1][name] = value

    def _shadow(self, target: ast.AST) -> None:
        if isinstance(target, ast.Name):
            self._bind(target.id, None)
        elif isinstance(target, (ast.Tuple, ast.List)):
            for element in target.elts:
                self._shadow(element)

    def _lookup(self, name: str) -> str | None:
        for scope in reversed(self._scopes):
            if name in scope:
                return scope[name]
        return None

    def _is_unbound(self, name: str) -> bool:
        return not any(name in scope for scope in self._scopes)

    def _issue(self, node: ast.AST, detail: str) -> None:
        self.issues.append(
            DynamicImportIssue(
                path=self._path,
                source=self._source,
                line=node.lineno,
                detail=detail,
            )
        )


def _dynamic_import_scan(
    tree: ast.AST,
    *,
    path: Path,
    source: str,
    package: str,
    known_modules: frozenset[str],
) -> DynamicImportScan:
    visitor = _DynamicImportVisitor(
        path=path,
        source=source,
        package=package,
        known_modules=known_modules,
    )
    visitor.visit(tree)
    return DynamicImportScan(frozenset(visitor.targets), tuple(visitor.issues))


def _render_dynamic_import_issues(issues: tuple[DynamicImportIssue, ...]) -> str:
    return "\n".join(
        f"  - {issue.path}:{issue.line} ({issue.source}): {issue.detail}" for issue in issues
    )


def _internal_imports(
    path: Path,
    *,
    source: str,
    known_modules: frozenset[str],
) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    package = source if path.name == "__init__.py" else source.rpartition(".")[0]
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(
                alias.name for alias in node.names if alias.name.startswith("neuro_code")
            )
            continue
        if not isinstance(node, ast.ImportFrom):
            continue
        base = _resolve_import_base(node, package=package)
        if base is None or not base.startswith("neuro_code"):
            continue
        imported.add(base)
        for alias in node.names:
            candidate = f"{base}.{alias.name}"
            if candidate in known_modules:
                imported.add(candidate)
    dynamic = _dynamic_import_scan(
        tree,
        path=path,
        source=source,
        package=package,
        known_modules=known_modules,
    )
    imported.update(dynamic.targets)
    return imported


class _RuntimeImportVisitor(ast.NodeVisitor):
    """Collect runtime internal imports while ignoring TYPE_CHECKING-only edges."""

    def __init__(self, *, source: str, path: Path, known_modules: frozenset[str]) -> None:
        self._source = source
        self._path = path
        self._known_modules = known_modules
        self.imports: set[str] = set()

    def visit_If(self, node: ast.If) -> None:
        if self._is_type_checking_test(node.test):
            for statement in node.orelse:
                self.visit(statement)
            return
        self.generic_visit(node)

    def visit_Import(self, node: ast.Import) -> None:
        self.imports.update(
            alias.name
            for alias in node.names
            if alias.name.startswith("neuro_code") and alias.name in self._known_modules
        )

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        package = (
            self._source if self._path.name == "__init__.py" else self._source.rpartition(".")[0]
        )
        base = _resolve_import_base(node, package=package)
        if base is None or not base.startswith("neuro_code"):
            return
        if base in self._known_modules:
            self.imports.add(base)
        self.imports.update(
            candidate
            for alias in node.names
            if (candidate := f"{base}.{alias.name}") in self._known_modules
        )

    @staticmethod
    def _is_type_checking_test(node: ast.AST) -> bool:
        return (isinstance(node, ast.Name) and node.id == "TYPE_CHECKING") or (
            isinstance(node, ast.Attribute) and node.attr == "TYPE_CHECKING"
        )


def _runtime_internal_imports(
    path: Path,
    *,
    source: str,
    known_modules: frozenset[str],
) -> set[str]:
    visitor = _RuntimeImportVisitor(source=source, path=path, known_modules=known_modules)
    visitor.visit(ast.parse(path.read_text(encoding="utf-8"), filename=str(path)))
    return visitor.imports


def _render_dependencies(dependencies: set[Dependency]) -> str:
    return "\n".join(
        f"  - {dependency.source} -> {dependency.target}" for dependency in sorted(dependencies)
    )


def test_all_owned_modules_have_an_architecture_layer() -> None:
    unknown = sorted(module for module in _source_modules() if _layer(module) is None)
    assert not unknown, "unclassified Neuro Code modules:\n" + "\n".join(
        f"  - {module}" for module in unknown
    )


def test_source_package_top_level_is_architecture_only() -> None:
    source_files = {
        path.name for path in _PACKAGE_ROOT.iterdir() if path.is_file() and path.suffix == ".py"
    }
    source_packages = {
        path.name
        for path in _PACKAGE_ROOT.iterdir()
        if path.is_dir() and path.name != "__pycache__" and any(path.rglob("*.py"))
    }
    assert source_files == {"__init__.py", "__main__.py", "_version.py"}
    assert source_packages == {
        "application",
        "bootstrap",
        "domain",
        "infrastructure",
        "interfaces",
        "shared",
    }


def test_runtime_production_import_graph_is_acyclic() -> None:
    modules = _source_modules()
    known_modules = frozenset(modules)
    graph = {
        source: _runtime_internal_imports(path, source=source, known_modules=known_modules)
        for source, path in modules.items()
    }
    state: dict[str, int] = {}
    stack: list[str] = []
    cycles: list[tuple[str, ...]] = []

    def visit(source: str) -> None:
        state[source] = 1
        stack.append(source)
        for target in graph[source]:
            target_state = state.get(target, 0)
            if target_state == 0:
                visit(target)
            elif target_state == 1:
                start = stack.index(target)
                cycles.append((*stack[start:], target))
        stack.pop()
        state[source] = 2

    for source in sorted(graph):
        if state.get(source, 0) == 0:
            visit(source)

    assert not cycles, "runtime import cycles detected:\n" + "\n".join(
        f"  - {' -> '.join(cycle)}" for cycle in cycles
    )


def test_layer_dependencies_follow_architecture_rules() -> None:
    modules = _source_modules()
    known_modules = frozenset(modules)
    violations: set[Dependency] = set()
    for source, path in modules.items():
        source_layer = _layer(source)
        assert source_layer is not None, f"unclassified source module: {source}"
        for target in _internal_imports(path, source=source, known_modules=known_modules):
            target_layer = _layer(target)
            assert target_layer is not None, f"unclassified imported module: {target}"
            if target_layer not in _ALLOWED_TARGET_LAYERS[source_layer]:
                violations.add(Dependency(source, target))

    unexpected = violations - _ALLOWED_BOOTSTRAP_EDGES
    assert not unexpected, "forbidden layer dependencies detected:\n" + _render_dependencies(
        unexpected
    )


def test_application_configuration_port_has_no_concrete_input_loading() -> None:
    """Configuration ports must remain explicit-input contracts, not adapters."""

    path = _PACKAGE_ROOT / "application" / "ports" / "configuration.py"
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    imported_modules = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    imported_from = {
        node.module
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module is not None
    }
    assert imported_modules.isdisjoint({"os", "tomllib"})
    assert "importlib.util" not in imported_from

    concrete_calls = {
        ast.unparse(node.func)
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and (
            ast.unparse(node.func) in {"find_spec", "importlib.util.find_spec"}
            or (
                isinstance(node.func, ast.Attribute)
                and node.func.attr in {"cwd", "home", "expanduser", "resolve"}
            )
        )
    }
    assert not concrete_calls, "configuration port performs concrete input loading: " + ", ".join(
        sorted(concrete_calls)
    )


def test_current_production_tree_has_no_dynamic_import_violations() -> None:
    modules = _source_modules()
    known_modules = frozenset(modules)
    issues: list[DynamicImportIssue] = []
    for source, path in sorted(modules.items()):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        package = source if path.name == "__init__.py" else source.rpartition(".")[0]
        scan = _dynamic_import_scan(
            tree,
            path=path,
            source=source,
            package=package,
            known_modules=known_modules,
        )
        issues.extend(scan.issues)

    assert not issues, "dynamic import violations detected:\n" + _render_dynamic_import_issues(
        tuple(issues)
    )


def test_dynamic_import_scanner_flags_unresolvable_and_forbidden_loaders() -> None:
    known = frozenset(
        {
            "neuro_code",
            "neuro_code.application",
            "neuro_code.application.sample",
            "neuro_code.application.sibling",
        }
    )

    def scan(snippet: str) -> DynamicImportScan:
        return _dynamic_import_scan(
            ast.parse(snippet, filename="sample.py"),
            path=Path("src/neuro_code/application/sample.py"),
            source="neuro_code.application.sample",
            package="neuro_code.application",
            known_modules=known,
        )

    ok = scan(
        "import importlib\n"
        "importlib.import_module('.sibling', package=__package__)\n"
        "__import__('neuro_code.application.sibling')\n"
    )
    assert not ok.issues
    assert ok.targets == frozenset({"neuro_code.application.sibling"})

    bad = scan(
        "import importlib, importlib.util\n"
        "def f(name: str):\n"
        "    importlib.import_module(name)\n"
        "    importlib.util.find_spec('neuro_code.application.sibling')\n"
        "    importlib.util.spec_from_file_location('x', 'x.py')\n"
    )
    assert len(bad.issues) == 3
