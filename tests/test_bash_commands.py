from __future__ import annotations

import unittest

from neuro_code.domain.permissions.bash_commands import (
    BashCommandFamily,
    analyze_bash_command,
    classify_bash_command_family,
)


class BashCommandAnalysisTests(unittest.TestCase):
    def test_splits_chained_commands_without_splitting_quoted_operators(self) -> None:
        analysis = analyze_bash_command("git status && echo 'a && b' | sed 's/a/b/'")

        self.assertTrue(analysis.complete)
        self.assertEqual(
            [segment.forms for segment in analysis.segments],
            [("git status",), ("echo a && b",), ("sed s/a/b/",)],
        )

    def test_strips_assignments_and_recursively_checks_wrappers_and_shell_c(self) -> None:
        analysis = analyze_bash_command(
            "FOO=value timeout 30 env BAR=x bash -c 'git status && rm -rf generated'"
        )

        self.assertTrue(analysis.complete)
        self.assertEqual(
            analysis.segments[0].forms,
            (
                "timeout 30 env BAR=x bash -c git status && rm -rf generated",
                "bash -c git status && rm -rf generated",
            ),
        )
        self.assertEqual(analysis.segments[1].forms, ("git status",))
        self.assertEqual(analysis.segments[2].forms, ("rm -rf generated",))

    def test_rejects_constructs_that_cannot_be_safely_classified(self) -> None:
        commands = (
            "echo $(dangerous-command)",
            "echo `dangerous-command`",
            "echo $EXPANSION",
            "echo hi > output.txt",
            "(echo subshell)",
            "echo first\necho second",
            "echo 'unterminated",
            "PATH=/untrusted git status",
            "env LD_PRELOAD=payload.so git status",
            "git status &&",
            "&& git status",
        )
        for command in commands:
            with self.subTest(command=command):
                self.assertFalse(analyze_bash_command(command).complete)

    def test_accepts_comments_escapes_and_trailing_semicolon(self) -> None:
        analysis = analyze_bash_command(r"echo one\ two; git status; # ignored")

        self.assertTrue(analysis.complete)
        self.assertEqual(
            [segment.forms for segment in analysis.segments],
            [("echo one two",), ("git status",)],
        )

    def test_supported_wrapper_options_expose_the_inner_command(self) -> None:
        cases = (
            ("/usr/bin/nice --adjustment=5 git status", "git status"),
            ("ionice --class 2 --classdata 7 git status", "git status"),
            ("chrt --fifo 10 git status", "git status"),
            ("stdbuf -o L -eL git status", "git status"),
            ("env --chdir=/tmp -u FOO BAR=x git status", "git status"),
            ("env -- BAR=x git status", "git status"),
        )
        for command, inner in cases:
            with self.subTest(command=command):
                analysis = analyze_bash_command(command)
                self.assertTrue(analysis.complete)
                self.assertEqual(analysis.segments[0].forms[-1], inner)

    def test_quote_and_escape_lexing_preserves_literal_shell_characters(self) -> None:
        commands = {
            r'''echo "a\"b"''': 'echo a"b',
            "echo '$HOME && literal'": "echo $HOME && literal",
            r"echo \$HOME": "echo $HOME",
            "echo foo#bar": "echo foo#bar",
            "true&&false||true": "true",
        }
        for command, first_form in commands.items():
            with self.subTest(command=command):
                analysis = analyze_bash_command(command)
                self.assertTrue(analysis.complete)
                self.assertEqual(analysis.segments[0].forms[0], first_form)

    def test_invalid_wrapper_shapes_and_background_execution_fail_closed(self) -> None:
        for command in (
            "timeout",
            "timeout 5",
            "env",
            "env -- PATH=/untrusted git status",
            "nice -n",
            "chrt --fifo",
            "sleep 1 &",
            "echo trailing\\",
        ):
            with self.subTest(command=command):
                self.assertFalse(analyze_bash_command(command).complete)

    def test_classifies_only_the_bounded_command_family_shapes(self) -> None:
        cases = (
            ("pytest -q tests", BashCommandFamily.TEST),
            ("python -m pytest tests/unit", BashCommandFamily.TEST),
            ("uv run pytest -q", BashCommandFamily.TEST),
            ("uv run python -m pytest -q", BashCommandFamily.TEST),
            ("ruff check src", BashCommandFamily.STATIC_CHECK),
            ("uv run ruff format --check src", BashCommandFamily.STATIC_CHECK),
            ("python -m mypy", BashCommandFamily.STATIC_CHECK),
            ("git status --short", BashCommandFamily.GIT_READ),
            ("git diff -- src/main.py", BashCommandFamily.GIT_READ),
            ("git branch --show-current", BashCommandFamily.GIT_READ),
        )
        for command, family in cases:
            with self.subTest(command=command):
                self.assertEqual(classify_bash_command_family(command), family)

    def test_command_family_classifier_rejects_composition_escape_and_high_risk_options(
        self,
    ) -> None:
        commands = (
            "pytest -q && echo done",
            "timeout 30 pytest -q",
            "FOO=value pytest -q",
            "pytest --rootdir /tmp/outside",
            "pytest --basetemp=../outside",
            "ruff format src",
            "ruff check --fix src",
            "git push",
            "git -C ../outside status",
            "git diff --output=artifact.txt",
            "git status > status.txt",
            "python -c 'pytest'",
            "uv run python -m pytest --rootdir=/tmp/outside",
            "set -o pipefail; pytest -q",
            "pytest -p evil_plugin",
            "pytest -pevil_plugin",
            "pytest -c evil.ini",
            "pytest -o addopts=--capture=no",
            "pytest --junit-xml=report.xml",
            "pytest C:\\Windows\\System32",
            "pytest \\\\server\\share\\tests",
            "mypy --config-file evil.ini src",
            "mypy --html-report out src",
            "mypy --plugins evil.py src",
            "ruff check --add-noqa src",
            "ruff check -c evil.toml src",
            "ruff check -o out.txt src",
        )
        for command in commands:
            with self.subTest(command=command):
                self.assertIsNone(classify_bash_command_family(command))

    def test_cmd_shell_tokenizer_handles_single_quotes_and_expansions_conservatively(self) -> None:
        self.assertFalse(analyze_bash_command("echo 'a & evil'", shell="cmd").complete)
        self.assertFalse(analyze_bash_command("echo %SECRET%", shell="cmd").complete)
        self.assertFalse(analyze_bash_command("echo !SECRET!", shell="cmd").complete)
        self.assertFalse(analyze_bash_command("echo a^&evil", shell="cmd").complete)
        split = analyze_bash_command("echo 'a && evil'", shell="cmd")
        self.assertTrue(split.complete)
        self.assertEqual(len(split.segments), 2)
        self.assertEqual(split.segments[1].forms, ("evil'",))

    def test_sensitive_env_and_new_wrappers_fail_closed_or_unwrap_for_deny(self) -> None:
        for blocked in (
            "env -S 'evil' pytest",
            "env --split-string='evil' pytest",
            "env PYTHONSTARTUP=evil.py pytest",
            "env GIT_SSH_COMMAND=evil git status",
            "env PROMPT_COMMAND=evil git status",
            "BASH_FUNC_foo=evil git status",
            "xargs rm -rf",
            "strace rm -rf",
            "time -o out.txt pytest",
        ):
            with self.subTest(blocked=blocked):
                self.assertFalse(analyze_bash_command(blocked).complete)

        for wrapped in (
            "sudo rm -rf generated",
            "nohup rm -rf generated",
            "exec rm -rf generated",
            "command rm -rf generated",
            "time rm -rf generated",
        ):
            with self.subTest(wrapped=wrapped):
                analysis = analyze_bash_command(wrapped)
                self.assertTrue(analysis.complete)
                self.assertEqual(analysis.segments[0].forms[-1], "rm -rf generated")


if __name__ == "__main__":
    unittest.main()
