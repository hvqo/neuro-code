"""Tests for multi-tier matching and diagnostics in search_replace and apply_patch."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from neuro_code.application.ports.tools import ToolContext
from neuro_code.infrastructure.tools.filesystem_mutation import (
    ApplyPatchTool,
    SearchReplaceTool,
)
from neuro_code.shared.errors import ToolError


def _canonical_path(directory: str) -> Path:
    return Path(directory).resolve()


class EditMatchingTests(unittest.IsolatedAsyncioTestCase):
    async def test_search_replace_tier1_exact_and_crlf_preservation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = _canonical_path(directory)
            target = root / "crlf.py"
            target.write_bytes(b"def alpha():\r\n    return 1\r\n")

            result = await SearchReplaceTool().execute(
                {"path": "crlf.py", "old": "return 1", "new": "x = 1\n    return x"},
                ToolContext(root),
            )
            self.assertFalse(result.is_error)
            self.assertIn("match_mode=exact", result.content)
            assert result.metadata is not None
            self.assertEqual(result.metadata["match_mode"], "exact")
            self.assertEqual(
                target.read_bytes(),
                b"def alpha():\r\n    x = 1\r\n    return x\r\n",
            )

    async def test_search_replace_tier2_trimmed_eol_preserves_crlf_and_handles_delete(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = _canonical_path(directory)
            target = root / "sample.py"
            target.write_bytes(b"first = 1   \r\nsecond = 2\t \r\nthird = 3\r\n")

            result = await SearchReplaceTool().execute(
                {
                    "path": "sample.py",
                    "old": "first = 1\nsecond = 2",
                    "new": "first = 10\nsecond = 20",
                },
                ToolContext(root),
            )
            self.assertFalse(result.is_error)
            assert result.metadata is not None
            self.assertEqual(result.metadata["match_mode"], "trimmed_eol")
            self.assertIn("match_mode=trimmed_eol", result.content)
            self.assertEqual(
                target.read_bytes(),
                b"first = 10\r\nsecond = 20\r\nthird = 3\r\n",
            )

            # Deleting a trailing-whitespace line with trailing newline in old and empty new.
            target.write_bytes(b"keep = 1\r\ndrop = 2  \r\nend = 3\r\n")
            delete_res = await SearchReplaceTool().execute(
                {"path": "sample.py", "old": "drop = 2\n", "new": ""},
                ToolContext(root),
            )
            assert delete_res.metadata is not None
            self.assertEqual(delete_res.metadata["match_mode"], "trimmed_eol")
            self.assertEqual(target.read_bytes(), b"keep = 1\r\nend = 3\r\n")

    async def test_search_replace_tier3_indented_realigns_relative_indent_and_blank_lines(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = _canonical_path(directory)
            target = root / "nested.py"
            target.write_bytes(
                b"class Box:\r\n"
                b"    def compute(self):\r\n"
                b"        total = 1\r\n"
                b"\r\n"
                b"        if total > 0:\r\n"
                b"            return total\r\n"
            )

            result = await SearchReplaceTool().execute(
                {
                    "path": "nested.py",
                    "old": "total = 1\n\nif total > 0:\n    return total",
                    "new": "total = 2\n\nif total > 0:\n    return total * 2",
                },
                ToolContext(root),
            )
            self.assertFalse(result.is_error)
            assert result.metadata is not None
            self.assertEqual(result.metadata["match_mode"], "indented")
            self.assertIn("match_mode=indented", result.content)
            self.assertEqual(
                target.read_bytes(),
                b"class Box:\r\n"
                b"    def compute(self):\r\n"
                b"        total = 2\r\n"
                b"\r\n"
                b"        if total > 0:\r\n"
                b"            return total * 2\r\n",
            )

            # Relative indent offset preserved when new is deeper than old.
            target2 = root / "offset.py"
            target2.write_text(
                "    def run():\n        x = 1\n        y = 2\n",
                encoding="utf-8",
            )
            res2 = await SearchReplaceTool().execute(
                {
                    "path": "offset.py",
                    "old": "  x = 1\n  y = 2",
                    "new": "    x = 2\n    y = 3",
                },
                ToolContext(root),
            )
            assert res2.metadata is not None
            self.assertEqual(res2.metadata["match_mode"], "indented")
            self.assertEqual(
                target2.read_text(encoding="utf-8"),
                "    def run():\n          x = 2\n          y = 3\n",
            )

    async def test_search_replace_ambiguity_rejects_across_all_tiers_and_lists_first_5_lines(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = _canonical_path(directory)
            # Tier 1 exact ambiguity with 7 matches -> lists first 5 + "(and 2 more)".
            many = root / "many.txt"
            many.write_text(
                "\n".join("item = 1  # row" if i % 2 == 0 else "other" for i in range(14)) + "\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(
                ToolError,
                r"ambiguous.*found 7 occurrences at lines 1, 3, 5, 7, 9 \(and 2 more\)",
            ):
                await SearchReplaceTool().execute(
                    {"path": "many.txt", "old": "item = 1", "new": "item = 2"},
                    ToolContext(root),
                )

            # Tier 2 ambiguity: two lines differing only by trailing whitespace.
            t2 = root / "t2.txt"
            t2_before = "alpha  \nmiddle\nalpha\t\n"
            t2.write_text(t2_before, encoding="utf-8")
            with self.assertRaisesRegex(
                ToolError,
                r"ambiguous.*trimming trailing whitespace at lines 1, 3",
            ):
                await SearchReplaceTool().execute(
                    {"path": "t2.txt", "old": "alpha   ", "new": "beta"},
                    ToolContext(root),
                )
            self.assertEqual(t2.read_text(encoding="utf-8"), t2_before)

            # Tier 3 ambiguity: two identical blocks at different indent levels.
            t3 = root / "t3.py"
            t3_before = (
                "def a():\n"
                "    x = 1\n"
                "    return x\n"
                "def b():\n"
                "    if True:\n"
                "        x = 1\n"
                "        return x\n"
            )
            t3.write_text(t3_before, encoding="utf-8")
            with self.assertRaisesRegex(
                ToolError,
                r"ambiguous.*indentation normalization at lines 2, 6",
            ):
                await SearchReplaceTool().execute(
                    {"path": "t3.py", "old": "x = 1\nreturn x", "new": "x = 2\nreturn x"},
                    ToolContext(root),
                )
            self.assertEqual(t3.read_text(encoding="utf-8"), t3_before)

            # All-whitespace old does not fuzzy-match unrelated blank lines.
            blank = root / "blank.txt"
            blank.write_text("a\n\nb\n", encoding="utf-8")
            with self.assertRaisesRegex(ToolError, "was not found"):
                await SearchReplaceTool().execute(
                    {"path": "blank.txt", "old": "   ", "new": "x"},
                    ToolContext(root),
                )

    async def test_apply_patch_tier1_tier2_tier3_and_ambiguity_rejection(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = _canonical_path(directory)
            # Tier 2 (trimmed_eol) + CRLF preservation.
            f_t2 = root / "eol.py"
            f_t2.write_bytes(b"a = 1  \r\nb = 2\t\r\nc = 3\r\n")
            patch_t2 = (
                "*** Begin Patch\n"
                "*** Update File: eol.py\n"
                "@@\n"
                " a = 1\n"
                "-b = 2\n"
                "+b = 20\n"
                " c = 3\n"
                "*** End Patch\n"
            )
            res_t2 = await ApplyPatchTool().execute({"patch": patch_t2}, ToolContext(root))
            self.assertFalse(res_t2.is_error)
            assert res_t2.metadata is not None
            self.assertEqual(res_t2.metadata["match_mode"], "trimmed_eol")
            self.assertIn("match_mode=trimmed_eol", res_t2.content)
            self.assertEqual(f_t2.read_bytes(), b"a = 1\r\nb = 20\r\nc = 3\r\n")

            # Tier 3 (indented) + multi-hunk mode promotion (exact + indented -> indented).
            f_t3 = root / "indent.py"
            f_t3.write_text(
                "HEADER = 1\n"
                "\n"
                "class Worker:\n"
                "    def run(self):\n"
                "        step = 1\n"
                "        return step\n",
                encoding="utf-8",
            )
            patch_t3 = (
                "*** Begin Patch\n"
                "*** Update File: indent.py\n"
                "@@\n"
                "-HEADER = 1\n"
                "+HEADER = 2\n"
                "@@\n"
                "   step = 1\n"
                "-  return step\n"
                "+  return step + 1\n"
                "*** End Patch\n"
            )
            res_t3 = await ApplyPatchTool().execute({"patch": patch_t3}, ToolContext(root))
            self.assertFalse(res_t3.is_error)
            assert res_t3.metadata is not None
            self.assertEqual(res_t3.metadata["match_mode"], "indented")
            self.assertEqual(
                f_t3.read_text(encoding="utf-8"),
                "HEADER = 2\n"
                "\n"
                "class Worker:\n"
                "    def run(self):\n"
                "        step = 1\n"
                "        return step + 1\n",
            )

            # Ambiguous Tier 3 patch rejected with line numbers and no mutation.
            f_amb = root / "amb.py"
            f_amb_before = "def f():\n    return 1\ndef g():\n        return 1\n"
            f_amb.write_text(f_amb_before, encoding="utf-8")
            patch_amb = (
                "*** Begin Patch\n"
                "*** Update File: amb.py\n"
                "@@\n"
                "-return 1\n"
                "+return 2\n"
                "*** End Patch\n"
            )
            with self.assertRaisesRegex(
                ToolError,
                r"does not match.*ambiguous.*indentation normalization at lines 2, 4",
            ):
                await ApplyPatchTool().execute({"patch": patch_amb}, ToolContext(root))
            self.assertEqual(f_amb.read_text(encoding="utf-8"), f_amb_before)

    async def test_no_match_diagnostics_include_closest_window_redaction_and_empty_file(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = _canonical_path(directory)
            # Anchor-based closest candidate +-5 lines + secret redaction.
            lines = [f"line_{i} = {i}" for i in range(1, 31)]
            lines[18] = "def target_helper(token):"
            lines[19] = "    secret = 'SUPER_SECRET_VALUE_12345'"
            lines[20] = "    return token + 1"
            target = root / "diag.py"
            target.write_text("\n".join(lines) + "\n", encoding="utf-8")

            with self.assertRaises(ToolError) as sr_err:
                await SearchReplaceTool().execute(
                    {
                        "path": "diag.py",
                        "old": "def target_helper(token):\n    return token + 999",
                        "new": "def target_helper(token):\n    return token + 2",
                    },
                    ToolContext(root, redaction_values=("SUPER_SECRET_VALUE_12345",)),
                )
            sr_message = str(sr_err.exception)
            self.assertIn("old text was not found", sr_message)
            self.assertIn("Closest candidate near line 19:", sr_message)
            self.assertIn("19 | def target_helper(token):", sr_message)
            self.assertIn("14 | line_14 = 14", sr_message)
            self.assertNotIn("SUPER_SECRET_VALUE_12345", sr_message)

            # Fuzzy SequenceMatcher fallback when no exact stripped line matches.
            with self.assertRaises(ToolError) as patch_err:
                await ApplyPatchTool().execute(
                    {
                        "patch": (
                            "*** Begin Patch\n"
                            "*** Update File: diag.py\n"
                            "@@\n"
                            "-def target_helpr(tokn):\n"
                            "+def target_helper(token):\n"
                            "*** End Patch\n"
                        )
                    },
                    ToolContext(root, redaction_values=("SUPER_SECRET_VALUE_12345",)),
                )
            patch_message = str(patch_err.exception)
            self.assertIn("patch hunk does not match", patch_message)
            self.assertIn("Closest candidate near line 19:", patch_message)
            self.assertNotIn("SUPER_SECRET_VALUE_12345", patch_message)

            # Empty file diagnostic.
            empty = root / "empty.py"
            empty.write_text("", encoding="utf-8")
            with self.assertRaisesRegex(ToolError, r"(?s)was not found.*target file is empty"):
                await SearchReplaceTool().execute(
                    {"path": "empty.py", "old": "x = 1", "new": "x = 2"},
                    ToolContext(root),
                )


if __name__ == "__main__":
    unittest.main()
