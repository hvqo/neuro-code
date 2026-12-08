"""Conservative Bash command decomposition for permission decisions.

提供用于权限决策的保守 Bash 命令分解."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from enum import StrEnum
from pathlib import PureWindowsPath

_ENV_ASSIGNMENT = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)=(.*)", re.DOTALL)
_SENSITIVE_ENV = frozenset(
    {
        "BASH_ENV",
        "CDPATH",
        "COMSPEC",
        "ENV",
        "GCONV_PATH",
        "GIT_ASKPASS",
        "GIT_CONFIG_COUNT",
        "GIT_CONFIG_PARAMETERS",
        "GIT_EXEC_PATH",
        "GIT_SSH",
        "GIT_SSH_COMMAND",
        "GLOBIGNORE",
        "HOSTALIASES",
        "IFS",
        "JAVA_TOOL_OPTIONS",
        "JDK_JAVA_OPTIONS",
        "LD_AUDIT",
        "LD_DEBUG",
        "LD_DEBUG_OUTPUT",
        "LD_LIBRARY_PATH",
        "LD_PRELOAD",
        "NODE_OPTIONS",
        "PATH",
        "PATHEXT",
        "PERL5LIB",
        "PERL5OPT",
        "PROMPT_COMMAND",
        "PS4",
        "PYTHONHOME",
        "PYTHONINSPECT",
        "PYTHONPATH",
        "PYTHONSTARTUP",
        "PYTHONUSERBASE",
        "RUBYLIB",
        "RUBYOPT",
        "SHELLOPTS",
        "SSLKEYLOGFILE",
        "ZDOTDIR",
        "_JAVA_OPTIONS",
    }
)
_SENSITIVE_ENV_PREFIXES = ("DYLD_", "BASH_FUNC_")
_SEPARATORS = frozenset({"&&", "||", ";", "|"})
_WRAPPERS = frozenset(
    {
        "chrt",
        "command",
        "env",
        "exec",
        "ionice",
        "ltrace",
        "nice",
        "nohup",
        "setsid",
        "stdbuf",
        "strace",
        "sudo",
        "time",
        "timeout",
        "xargs",
    }
)
MAX_VERIFICATION_COMMAND_BYTES = 4 * 1024

__all__ = [
    "MAX_VERIFICATION_COMMAND_BYTES",
    "BashCommandAnalysis",
    "BashCommandFamily",
    "BashCommandSegment",
    "analyze_bash_command",
    "classify_bash_command_family",
    "classify_bash_read_only_inspection",
    "default_command_shell",
    "is_pure_read_only_bash_command",
    "validate_verification_command",
]


def default_command_shell() -> str:
    """Return the active platform shell dialect used by BashTool."""

    return "cmd" if os.name == "nt" else "posix"


def _is_sensitive_env_name(name: str) -> bool:
    upper = name.upper()
    return upper in _SENSITIVE_ENV or any(
        upper.startswith(prefix) for prefix in _SENSITIVE_ENV_PREFIXES
    )


class BashCommandFamily(StrEnum):
    """Conservative command families eligible for a scoped grant."""

    TEST = "test"
    STATIC_CHECK = "static_check"
    GIT_READ = "git_read"


@dataclass(frozen=True, slots=True)
class BashCommandSegment:
    """Equivalent command forms that belong to one shell segment.

    表示属于同一个 Shell 片段的等价命令形式."""

    forms: tuple[str, ...]
    words: tuple[str, ...] = ()
    contains_assignment: bool = False
    raw_form: str = ""


@dataclass(frozen=True, slots=True)
class BashCommandAnalysis:
    segments: tuple[BashCommandSegment, ...]
    complete: bool


def _tokenize(script: str) -> list[str] | None:
    if "\n" in script or "\r" in script:
        return None
    tokens: list[str] = []
    current: list[str] = []
    quote: str | None = None
    word_started = False
    index = 0

    def flush() -> None:
        nonlocal current, word_started
        if word_started:
            tokens.append("".join(current))
            current = []
            word_started = False

    while index < len(script):
        char = script[index]
        if quote == "'":
            if char == "'":
                quote = None
            else:
                current.append(char)
            word_started = True
            index += 1
            continue
        if quote == '"':
            if char == '"':
                quote = None
            elif char == "\\":
                index += 1
                if index >= len(script):
                    return None
                current.append(script[index])
            elif char in {"$", "`"}:
                return None
            else:
                current.append(char)
            word_started = True
            index += 1
            continue

        if char.isspace():
            flush()
            index += 1
            continue
        if char == "#" and not word_started:
            break
        if char in {"'", '"'}:
            quote = char
            word_started = True
            index += 1
            continue
        if char == "\\":
            index += 1
            if index >= len(script):
                return None
            current.append(script[index])
            word_started = True
            index += 1
            continue
        if char in {"$", "`", "(", ")", "<", ">"}:
            return None
        if char in {"&", "|", ";"}:
            flush()
            pair = script[index : index + 2]
            if pair in {"&&", "||"}:
                tokens.append(pair)
                index += 2
                continue
            if char in {"|", ";"}:
                tokens.append(char)
                index += 1
                continue
            return None
        current.append(char)
        word_started = True
        index += 1

    if quote is not None:
        return None
    flush()
    return tokens


def _tokenize_cmd(script: str) -> list[str] | None:
    """Conservative Windows cmd.exe tokenizer.

    Unlike POSIX sh, single quotes do NOT quote metacharacters in cmd.exe;
    only double quotes do.  Variable expansion (%VAR%, !VAR!), caret escapes
    (^), redirection, subshells, and single '&' command chaining fail closed.
    """

    if "\n" in script or "\r" in script:
        return None
    tokens: list[str] = []
    current: list[str] = []
    in_double = False
    word_started = False
    index = 0

    def flush() -> None:
        nonlocal current, word_started
        if word_started:
            tokens.append("".join(current))
            current = []
            word_started = False

    while index < len(script):
        char = script[index]
        if char in {"%", "!"}:
            return None
        if in_double:
            if char == '"':
                in_double = False
            elif char in {"$", "`"}:
                return None
            else:
                current.append(char)
            word_started = True
            index += 1
            continue
        if char.isspace():
            flush()
            index += 1
            continue
        if char == '"':
            in_double = True
            word_started = True
            index += 1
            continue
        if char in {"^", "$", "`", "(", ")", "<", ">"}:
            return None
        if char in {"&", "|"}:
            flush()
            pair = script[index : index + 2]
            if pair in {"&&", "||"}:
                tokens.append(pair)
                index += 2
                continue
            if char == "|":
                tokens.append(char)
                index += 1
                continue
            # Single '&' is an unconditional command separator in cmd.exe; fail closed.
            return None
        current.append(char)
        word_started = True
        index += 1

    if in_double:
        return None
    flush()
    return tokens


def _split_segments(tokens: list[str]) -> list[list[str]] | None:
    segments: list[list[str]] = []
    current: list[str] = []
    last_separator: str | None = None
    for token in tokens:
        if token in _SEPARATORS:
            if not current:
                return None
            segments.append(current)
            current = []
            last_separator = token
        else:
            current.append(token)
            last_separator = None
    if current:
        segments.append(current)
    elif last_separator != ";":
        return None
    return segments or None


def _strip_assignments(words: list[str]) -> list[str] | None:
    index = 0
    while index < len(words):
        matched = _ENV_ASSIGNMENT.fullmatch(words[index])
        if matched is None:
            break
        if _is_sensitive_env_name(matched.group(1)):
            return None
        index += 1
    stripped = words[index:]
    return stripped or None


def _basename(command: str) -> str:
    return command.replace("\\", "/").rsplit("/", 1)[-1]


def _env_inner_index(words: list[str]) -> int | None:
    index = 1
    options_ended = False
    while index < len(words):
        token = words[index]
        if token == "--":
            index += 1
            options_ended = True
            break
        if token != "-" and token.startswith("-"):
            # -S / --split-string re-parses an arbitrary command/option string.
            if token in {"-S", "--split-string"} or token.startswith(("-S", "--split-string=")):
                return None
            if token in {"-C", "--chdir", "-u", "--unset"}:
                index += 2
            else:
                index += 1
            continue
        if _ENV_ASSIGNMENT.fullmatch(token):
            matched = _ENV_ASSIGNMENT.fullmatch(token)
            assert matched is not None
            if _is_sensitive_env_name(matched.group(1)):
                return None
            index += 1
            continue
        break
    if options_ended:
        while index < len(words):
            matched = _ENV_ASSIGNMENT.fullmatch(words[index])
            if matched is None:
                break
            if _is_sensitive_env_name(matched.group(1)):
                return None
            index += 1
    return index if index < len(words) else None


def _unwrap_once(words: list[str]) -> tuple[bool, list[str] | None]:
    if not words or _basename(words[0]) not in _WRAPPERS:
        return False, None
    wrapper = _basename(words[0])
    index = 1
    if wrapper in {"strace", "ltrace", "xargs"}:
        return True, None
    if wrapper == "env":
        inner_index = _env_inner_index(words)
        return True, words[inner_index:] if inner_index is not None else None
    if wrapper == "timeout":
        while index < len(words) and words[index].startswith("-"):
            index += 2 if words[index] in {"-k", "-s", "--kill-after", "--signal"} else 1
        if index >= len(words):
            return True, None
        index += 1
    elif wrapper == "nice":
        while index < len(words) and words[index].startswith("-"):
            index += 2 if words[index] in {"-n", "--adjustment"} else 1
    elif wrapper == "ionice":
        options_with_values = {
            "-c",
            "-n",
            "-p",
            "-P",
            "-u",
            "--class",
            "--classdata",
            "--pid",
            "--pgid",
            "--uid",
        }
        while index < len(words) and words[index].startswith("-"):
            index += 2 if words[index] in options_with_values else 1
    elif wrapper == "chrt":
        while index < len(words) and words[index].startswith("-"):
            index += 1
        if index >= len(words):
            return True, None
        index += 1
    elif wrapper == "stdbuf":
        while index < len(words) and words[index].startswith("-"):
            index += 2 if words[index] in {"-i", "-o", "-e"} else 1
    elif wrapper == "command":
        while index < len(words) and words[index].startswith("-"):
            if words[index] == "--":
                index += 1
                break
            if words[index] in {"-v", "-V"}:
                return False, None
            index += 1
    elif wrapper == "exec":
        while index < len(words) and words[index].startswith("-"):
            if words[index] == "--":
                index += 1
                break
            index += 2 if words[index] == "-a" else 1
    elif wrapper in {"nohup", "setsid"}:
        while index < len(words) and words[index].startswith("-"):
            if words[index] == "--":
                index += 1
                break
            index += 1
    elif wrapper == "time":
        while index < len(words) and words[index].startswith("-"):
            if words[index] == "--":
                index += 1
                break
            if words[index] in {"-o", "--output"} or words[index].startswith("--output="):
                return True, None
            index += 2 if words[index] in {"-f", "--format"} else 1
    elif wrapper == "sudo":
        sudo_value_flags = {
            "-C",
            "-D",
            "-g",
            "-h",
            "-p",
            "-r",
            "-t",
            "-u",
            "--chdir",
            "--close-from",
            "--group",
            "--host",
            "--prompt",
            "--role",
            "--type",
            "--user",
        }
        while index < len(words) and words[index].startswith("-"):
            if words[index] == "--":
                index += 1
                break
            index += 2 if words[index] in sudo_value_flags else 1
    return True, words[index:] or None


def _unwrap_wrappers(words: list[str]) -> list[str] | None:
    current = words
    for _ in range(8):
        is_wrapper, inner = _unwrap_once(current)
        if not is_wrapper:
            break
        if inner is None:
            return None
        current = inner
    return current


def _shell_script(words: list[str]) -> str | None:
    if not words or _basename(words[0]) not in {"bash", "sh", "dash", "zsh", "ksh"}:
        return None
    command_flag: int | None = None
    for index, word in enumerate(words[1:], start=1):
        if word.startswith("-") and not word.startswith("--") and "c" in word:
            command_flag = index
            break
    if command_flag is None:
        return None
    for word in words[command_flag + 1 :]:
        if word in {"--", "-"}:
            continue
        if not word.startswith("-"):
            return word
    return None


def _analyze(script: str, depth: int, *, shell: str = "posix") -> BashCommandAnalysis:
    if depth >= 8:
        return BashCommandAnalysis((), False)
    tokens = _tokenize_cmd(script) if shell == "cmd" else _tokenize(script)
    if tokens is None:
        return BashCommandAnalysis((), False)
    split = _split_segments(tokens)
    if split is None:
        return BashCommandAnalysis((), False)

    analyzed: list[BashCommandSegment] = []
    complete = True
    for raw_words in split:
        words = _strip_assignments(raw_words)
        if words is None:
            complete = False
            continue
        unwrapped = _unwrap_wrappers(words)
        if unwrapped is None:
            complete = False
            continue
        forms = [" ".join(words)]
        if unwrapped != words:
            forms.append(" ".join(unwrapped))
        analyzed.append(
            BashCommandSegment(
                tuple(forms),
                tuple(words),
                len(words) != len(raw_words),
                raw_form=" ".join(raw_words),
            )
        )
        nested = _shell_script(unwrapped)
        if nested is not None:
            nested_analysis = _analyze(nested, depth + 1, shell="posix")
            analyzed.extend(nested_analysis.segments)
            if not nested_analysis.complete:
                complete = False
    return BashCommandAnalysis(tuple(analyzed), complete)


def analyze_bash_command(script: str, *, shell: str = "posix") -> BashCommandAnalysis:
    """Conservatively split a Bash/cmd script for permission evaluation.

    以保守方式拆分 Bash/cmd 脚本,供权限评估使用."""

    if shell not in {"posix", "cmd"}:
        raise ValueError("shell must be 'posix' or 'cmd'")
    return _analyze(script, 0, shell=shell)


_PYTHON_EXECUTABLE = re.compile(r"python(?:3(?:\.\d+)?)?\Z")
_UNSAFE_ARGUMENT_CHARS = frozenset("$`<>|;&(){}[]*?")
_GIT_READ_SUBCOMMANDS = frozenset({"status", "diff", "log", "show", "rev-parse", "branch"})
_GIT_UNSAFE_OPTIONS = frozenset(
    {
        "-C",
        "-c",
        "--config-env",
        "--exec-path",
        "--ext-diff",
        "--git-dir",
        "--no-index",
        "--output",
        "--textconv",
        "--upload-pack",
        "--work-tree",
    }
)


def _is_absolute_or_parent_path(value: str) -> bool:
    if value.startswith(("/", "\\", "~")):
        return True
    win = PureWindowsPath(value)
    if win.is_absolute() or bool(win.drive):
        return True
    path_like = value.replace("\\", "/")
    return any(part == ".." for part in path_like.split("/"))


def _safe_family_argument(value: str) -> bool:
    if not value or "\x00" in value or any(char in value for char in _UNSAFE_ARGUMENT_CHARS):
        return False
    if _is_absolute_or_parent_path(value):
        return False
    if "=" in value:
        _option, option_value = value.split("=", 1)
        if _is_absolute_or_parent_path(option_value):
            return False
    return True


def _single_plain_command(script: str) -> tuple[str, ...] | None:
    analysis = analyze_bash_command(script)
    if not analysis.complete or len(analysis.segments) != 1:
        return None
    segment = analysis.segments[0]
    # A second form means a wrapper was removed.  Nested shell commands add
    # additional segments.  Neither can be safely represented by one family.
    if len(segment.forms) != 1 or segment.contains_assignment or not segment.words:
        return None
    if not all(_safe_family_argument(word) for word in segment.words):
        return None
    return segment.words


def _python_module_command(words: tuple[str, ...]) -> tuple[str, ...] | None:
    if len(words) >= 3 and _PYTHON_EXECUTABLE.fullmatch(words[0]) and words[1] == "-m":
        return words[2:]
    return None


def _uv_run_command(words: tuple[str, ...]) -> tuple[str, ...] | None:
    if len(words) >= 3 and words[:2] == ("uv", "run"):
        return words[2:]
    return None


_PYTEST_UNSAFE_FLAGS = frozenset(
    {
        "-c",
        "-o",
        "-p",
        "--addopts",
        "--basetemp",
        "--confcutdir",
        "--config-file",
        "--cov-config",
        "--html",
        "--html-report",
        "--import-mode",
        "--junit-xml",
        "--junitxml",
        "--log-file",
        "--override-ini",
        "--plugins",
        "--result-log",
        "--rootdir",
    }
)
_PYTEST_UNSAFE_SHORT_PREFIXES = ("-p", "-c", "-o")
_MYPY_UNSAFE_FLAGS = frozenset(
    {
        "-c",
        "--any-exprs-report",
        "--cache-dir",
        "--cobertura-xml-report",
        "--command",
        "--config-file",
        "--custom-typeshed-dir",
        "--custom-typing-module",
        "--dump-graph",
        "--html-report",
        "--install-types",
        "--junit-xml",
        "--linecount-report",
        "--linecoverage-report",
        "--lineprecision-report",
        "--plugins",
        "--python-executable",
        "--shadow-file",
        "--txt-report",
        "--xml-report",
        "--xslt-html-report",
        "--xslt-txt-report",
    }
)
_RUFF_UNSAFE_FLAGS = frozenset(
    {
        "-c",
        "-o",
        "--add-noqa",
        "--cache-dir",
        "--config",
        "--fix",
        "--fix-only",
        "--output-file",
        "--unsafe-fixes",
    }
)


def _has_unsafe_option(
    arguments: tuple[str, ...],
    unsafe_flags: frozenset[str],
    *,
    short_prefixes: tuple[str, ...] = (),
) -> bool:
    for value in arguments:
        option_name = value.split("=", 1)[0]
        if option_name in unsafe_flags:
            return True
        if any(
            value.startswith(prefix) and len(value) > len(prefix) and not value.startswith("--")
            for prefix in short_prefixes
        ):
            return True
    return False


def _classify_test(words: tuple[str, ...]) -> bool:
    pytest_args: tuple[str, ...] | None = None
    if words[0:1] == ("pytest",):
        pytest_args = words[1:]
    else:
        module = _python_module_command(words)
        if module is not None and module[0:1] == ("pytest",):
            pytest_args = module[1:]
        else:
            uv = _uv_run_command(words)
            if uv is not None:
                if uv[0:1] == ("pytest",):
                    pytest_args = uv[1:]
                else:
                    module = _python_module_command(uv)
                    if module is not None and module[0:1] == ("pytest",):
                        pytest_args = module[1:]
    if pytest_args is None:
        return False
    return not _has_unsafe_option(
        pytest_args,
        _PYTEST_UNSAFE_FLAGS,
        short_prefixes=_PYTEST_UNSAFE_SHORT_PREFIXES,
    )


def _classify_static_check(words: tuple[str, ...]) -> bool:
    candidates = [words]
    uv = _uv_run_command(words)
    if uv is not None:
        candidates.append(uv)
    for candidate in tuple(candidates):
        module = _python_module_command(candidate)
        if module is not None:
            candidates.append(module)
    for candidate in candidates:
        if not candidate:
            continue
        if candidate[0] == "mypy":
            return not _has_unsafe_option(
                candidate[1:],
                _MYPY_UNSAFE_FLAGS,
                short_prefixes=("-c",),
            )
        if candidate[0] != "ruff" or len(candidate) < 2:
            continue
        if candidate[1] == "check":
            return not _has_unsafe_option(
                candidate[2:],
                _RUFF_UNSAFE_FLAGS,
                short_prefixes=("-c", "-o"),
            )
        if candidate[1] == "format":
            return "--check" in candidate[2:] and not _has_unsafe_option(
                candidate[2:],
                _RUFF_UNSAFE_FLAGS,
                short_prefixes=("-c", "-o"),
            )
    return False


def _classify_git_read(words: tuple[str, ...]) -> bool:
    if len(words) < 2 or words[0] != "git" or words[1] not in _GIT_READ_SUBCOMMANDS:
        return False
    subcommand = words[1]
    arguments = words[2:]
    if any(
        value in _GIT_UNSAFE_OPTIONS
        or value.startswith(
            (
                "--config-env=",
                "--exec-path=",
                "--git-dir=",
                "--output=",
                "--upload-pack=",
                "--work-tree=",
            )
        )
        for value in arguments
    ):
        return False
    if subcommand == "branch":
        return arguments == ("--show-current",)
    return True


def classify_bash_command_family(script: str) -> BashCommandFamily | None:
    """Return a family only for one plain, bounded, read-only command shape.

    The classifier intentionally rejects wrappers, shell composition, nested
    interpreters, assignments, absolute/parent paths, and unsafe options.  A
    caller can still grant the exact action when this returns ``None``.
    """

    words = _single_plain_command(script)
    if words is None:
        return None
    if _classify_test(words):
        return BashCommandFamily.TEST
    if _classify_static_check(words):
        return BashCommandFamily.STATIC_CHECK
    if _classify_git_read(words):
        return BashCommandFamily.GIT_READ
    return None


_READ_ONLY_INSPECTION_PROGRAMS = frozenset({"grep", "rg", "cat", "head", "tail", "wc"})
_PURE_READ_ONLY_BASH_PROGRAMS = frozenset(
    {
        "cat",
        "dir",
        "echo",
        "env",
        "file",
        "grep",
        "head",
        "id",
        "ls",
        "printenv",
        "printf",
        "pwd",
        "rg",
        "stat",
        "tail",
        "type",
        "uname",
        "wc",
        "which",
        "whoami",
    }
)
_COMPOSITION_SEPARATORS = frozenset({"&&", "||", ";"})


def _safe_inspection_argument(value: str) -> bool:
    """Reject shell metacharacters while still allowing inspection paths.

    拒绝 Shell 元字符,但仍允许只读检查命令使用路径参数."""

    if not value or "\x00" in value:
        return False
    return not any(char in value for char in _UNSAFE_ARGUMENT_CHARS)


def classify_bash_read_only_inspection(script: str) -> bool:
    """Return True only for trusted read-only repository inspection commands.

    Every analyzed segment must be a recognized read-only inspection program, a
    canonical git-read subcommand, or an already-recognized test/static-check
    family.  This fails closed for redirection, unknown programs, nested
    interpreters, ambiguous shell composition, assignments, and incomplete
    parsing, so non-empty output from a mutating or unknown shell shape never
    looks like progress.

    仅当脚本是可信的只读仓库检查命令时返回 True.每个片段都必须是已识别的只读检查程序、
    规范的 git 读子命令,或已识别的测试/静态检查族;对重定向、未知程序、嵌套解释器、
    有歧义的 Shell 组合、赋值与不完整解析一律失败关闭,因此变更型或未知 Shell 形状的
    非空输出永远不会看起来像进展.
    """

    # Only pipelines of provably read-only segments are trusted; sequencing with
    # `&&`, `||`, or `;` stays ambiguous and must fail closed.
    tokens = _tokenize(script)
    if tokens is None or any(token in _COMPOSITION_SEPARATORS for token in tokens):
        return False
    analysis = analyze_bash_command(script)
    if not analysis.complete or not analysis.segments:
        return False
    for segment in analysis.segments:
        if segment.contains_assignment:
            return False
        words = segment.words
        if not words:
            return False
        program = _basename(words[0])
        if program == "git":
            if not _classify_git_read(("git", *words[1:])):
                return False
            continue
        if program in _READ_ONLY_INSPECTION_PROGRAMS:
            if not all(_safe_inspection_argument(argument) for argument in words[1:]):
                return False
            continue
        if classify_bash_command_family(" ".join(words)) in (
            BashCommandFamily.TEST,
            BashCommandFamily.STATIC_CHECK,
        ):
            continue
        return False
    return True


def is_pure_read_only_bash_command(script: str) -> bool:
    """Return True only when a shell command cannot mutate workspace files.

    Unlike :func:`classify_bash_read_only_inspection`, this intentionally
    excludes test runners and linters that may execute arbitrary project code
    or write cache files, so workspace ``/undo`` protection stays sound while
    benign read-only inspection commands (``git status``, ``git diff``, ``ls``,
    ``rg``, ``cat``, etc.) do not invalidate the active checkpoint.

    仅当 Shell 命令不会修改工作区文件时返回 True.与只读检查分类不同,这里
    刻意排除可能执行项目代码或写缓存的测试/检查工具,以确保 `/undo` 保护
    安全的同时,常规只读命令不会误销毁当前检查点.
    """

    tokens = _tokenize(script)
    if tokens is None or any(token in _COMPOSITION_SEPARATORS for token in tokens):
        return False
    analysis = analyze_bash_command(script)
    if not analysis.complete or not analysis.segments:
        return False
    for segment in analysis.segments:
        if segment.contains_assignment or len(segment.forms) != 1 or not segment.words:
            return False
        words = segment.words
        program = _basename(words[0])
        if program == "git":
            if not _classify_git_read(("git", *words[1:])):
                return False
            continue
        if program in _PURE_READ_ONLY_BASH_PROGRAMS:
            if not all(_safe_inspection_argument(argument) for argument in words[1:]):
                return False
            continue
        return False
    return True


def validate_verification_command(value: object) -> str:
    """Validate one explicit command against the trusted verification shapes.

    This domain contract deliberately accepts only the already-recognized
    ``pytest`` and static-check command families.  It does not normalize the
    command, inspect a workspace, or execute anything.
    """

    if not isinstance(value, str):
        raise TypeError("verification command must be a string")
    if not value.strip():
        raise ValueError("verification command must not be empty")
    try:
        command_bytes = len(value.encode("utf-8"))
    except UnicodeEncodeError as error:
        raise ValueError("verification command must be valid UTF-8") from error
    if command_bytes > MAX_VERIFICATION_COMMAND_BYTES:
        raise ValueError(
            f"verification command must be at most {MAX_VERIFICATION_COMMAND_BYTES} bytes"
        )
    if any(ord(character) < 32 or ord(character) == 127 for character in value):
        raise ValueError("verification command must not contain control characters")
    family = classify_bash_command_family(value)
    if family not in {BashCommandFamily.TEST, BashCommandFamily.STATIC_CHECK}:
        raise ValueError("verification command must be a recognized pytest or static-check command")
    return value
