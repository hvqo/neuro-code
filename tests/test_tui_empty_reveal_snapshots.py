"""Production empty-state reveal motion invariants across themes and viewports."""

from __future__ import annotations

import pytest

from neuro_code.interfaces.tui.empty_state_reveal import VORTEX_FRAMES
from neuro_code.shared.ui_theme import UiTheme
from tests.test_tui_visual_snapshots import canonicalize_svg
from tests.visual.empty_reveal.preview import KEY_FRAMES, capture_frames


@pytest.mark.parametrize("theme", [UiTheme.GRAPHITE, UiTheme.PORCELAIN, UiTheme.SYSTEM])
@pytest.mark.parametrize("viewport", [(120, 40), (80, 24)])
async def test_production_reveal_key_frames_are_cyclic_and_distinct(
    theme: UiTheme, viewport: tuple[int, int]
) -> None:
    frames = await capture_frames(theme, viewport)
    assert set(KEY_FRAMES.values()).issubset(frames)
    resting = canonicalize_svg(frames[0])
    assert resting == canonicalize_svg(frames[len(VORTEX_FRAMES) - 1])
    assert resting.startswith("<svg ")

    rendered_keys = {state: canonicalize_svg(frames[index]) for state, index in KEY_FRAMES.items()}
    for svg in rendered_keys.values():
        assert svg.startswith("<svg ")
        assert svg.rstrip().endswith("</svg>")
    # Motion key frames must actually animate away from the resting state.
    assert any(svg != resting for svg in rendered_keys.values())
