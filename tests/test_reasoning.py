from __future__ import annotations

import unittest

from neuro_code.domain.conversation.reasoning import ReasoningEffort, reasoning_guidance


class ReasoningEffortTests(unittest.TestCase):
    def test_levels_have_stable_order_glyphs_and_default_fallback(self) -> None:
        self.assertEqual(
            tuple(ReasoningEffort),
            (
                ReasoningEffort.LOW,
                ReasoningEffort.MEDIUM,
                ReasoningEffort.HIGH,
                ReasoningEffort.XHIGH,
                ReasoningEffort.MAX,
            ),
        )
        self.assertEqual(
            tuple(effort.glyph for effort in ReasoningEffort),
            ("○", "◐", "●", "⬤", "◆"),
        )
        self.assertIs(ReasoningEffort.MAX.effective, ReasoningEffort.MAX)
        self.assertIs(ReasoningEffort.HIGH.effective, ReasoningEffort.HIGH)

    def test_max_guidance_is_deep_but_remains_single_agent(self) -> None:
        guidance = reasoning_guidance(ReasoningEffort.MAX)

        self.assertIn("trace all relevant dependencies", guidance)
        self.assertIn("broad but bounded verification", guidance)
        self.assertIn("maximum single-agent review depth", guidance)


if __name__ == "__main__":
    unittest.main()
