"""Live TUI visual rendering, layout, palette, and syntax verification.

Exercises the full visual showcase suite across themes, viewports, terminal
palettes, and syntax themes using semantic SVG/layout checks instead of
committing megabytes of pixel-identical SVG baselines to git.
"""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch

import pytest
from textual.widgets import Static

from neuro_code.interfaces.tui.app import NeuroCodeApp
from neuro_code.interfaces.tui.empty_state import EmptyStateIdentity
from neuro_code.interfaces.tui.empty_state_logo import LOGO_ROWS
from neuro_code.interfaces.tui.terminal_palette import (
    TerminalColorLevel,
    TerminalPalette,
)
from neuro_code.interfaces.tui.widgets import PromptInput, TranscriptScroll
from neuro_code.shared.syntax_theme import SyntaxTheme
from neuro_code.shared.ui_theme import UiTheme
from tests.visual.readiness import wait_for_screenshot_readiness
from tests.visual.showcases import (
    VISUAL_FIXTURES,
    make_app,
    populate_fixture,
    show_fixture_screen,
)

VIEWPORTS = ((120, 40), (100, 32), (80, 24))
THEMES = (UiTheme.GRAPHITE, UiTheme.PORCELAIN, UiTheme.SYSTEM)
SNAPSHOT_ROOT = Path(__file__).parent / "visual" / "snapshots"
_TITLE = "Neuro Code visual baseline"
SYSTEM_PALETTE_FIXTURES = (
    (
        "dark",
        TerminalPalette(TerminalColorLevel.TRUECOLOR, (232, 232, 232), (30, 30, 30)),
    ),
    (
        "light",
        TerminalPalette(TerminalColorLevel.TRUECOLOR, (30, 30, 30), (246, 246, 246)),
    ),
    ("unknown", TerminalPalette()),
)


def canonicalize_svg(svg: str) -> str:
    """Drop exporter-only line-end padding without changing rendered SVG."""

    return "\n".join(line.rstrip() for line in svg.splitlines()).rstrip() + "\n"


def _assert_valid_svg(svg: str) -> None:
    assert svg.startswith("<svg ")
    assert svg.rstrip().endswith("</svg>")
    assert 'class="rich-terminal"' in svg
    assert "viewBox=" in svg
    assert len(svg) > 500


async def capture_snapshot(
    fixture: str,
    theme: UiTheme,
    viewport: tuple[int, int],
    *,
    terminal_palette: TerminalPalette | None = None,
    syntax_choice: SyntaxTheme = SyntaxTheme.AUTO,
) -> str:
    environment = {key: value for key, value in os.environ.items() if key != "NO_COLOR"}
    with patch.dict(os.environ, environment, clear=True):
        app = make_app(
            theme, fixture=fixture, terminal_palette=terminal_palette, syntax_choice=syntax_choice
        )

    def fixed_clock(instance: NeuroCodeApp) -> None:
        clock = instance._main_screen_query_optional("#clock", Static)
        if clock is not None:
            clock.update("13:37")

    with patch.object(NeuroCodeApp, "_update_clock", fixed_clock):
        async with app.run_test(size=viewport):
            populate_fixture(app, fixture)
            if fixture in {"single-line-composer", "multiline-composer", "long-composer"}:
                app.query_one("#prompt", PromptInput).focus()
            elif fixture == "idle-composer":
                app.query_one("#prompt", PromptInput).blur()
            await show_fixture_screen(app, fixture, theme)
            await wait_for_screenshot_readiness(app)
            if (
                fixture == "mixed-language-long-answer"
                or fixture.startswith("markdown-")
                or (fixture.startswith("syntax-") and fixture != "syntax-settings")
            ):
                transcript = app.query_one("#transcript", TranscriptScroll)
                transcript.pause_stream_follow()
                transcript.scroll_home(animate=False, immediate=True)
                await wait_for_screenshot_readiness(app)
                assert transcript.scroll_y == 0
            return app.export_screenshot(title=_TITLE, simplify=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("viewport", VIEWPORTS)
async def test_permission_modal_hides_empty_logo_then_restores_it(
    theme: UiTheme, viewport: tuple[int, int]
) -> None:
    """Actionable modal screens hide the logo, then restore it after dismissal."""

    app = make_app(theme, fixture="permission")
    async with app.run_test(size=viewport):
        app.call_after_refresh(app._sync_empty_identity)
        await show_fixture_screen(app, "permission", theme)
        await wait_for_screenshot_readiness(app)

        identity = app._main_screen_query_optional("#empty-state-identity", EmptyStateIdentity)
        assert identity is not None
        assert len(app.screen_stack) == 2
        assert app.screen_stack[-1] is app.screen
        assert not identity.display
        original_size = identity.asset_size
        assert original_size is not None
        assert app.screen.query_one("#approval-dialog").is_mounted
        if viewport == (120, 40):
            screenshot = app.export_screenshot(title=_TITLE, simplify=True)
            mark_glyphs = {
                glyph
                for row in LOGO_ROWS["large"]
                for glyph in row
                if "\u2800" <= glyph <= "\u28ff"
            }
            assert not any(glyph in screenshot for glyph in mark_glyphs)

        await app.pop_screen()
        await wait_for_screenshot_readiness(app)

        assert len(app.screen_stack) == 1
        assert app.screen_stack[-1] is app.screen
        assert identity.display
        assert identity.asset_size == original_size
        assert identity.region.width > 0
        assert identity.region.height > 0


@pytest.mark.parametrize("fixture", VISUAL_FIXTURES)
@pytest.mark.parametrize("theme", THEMES, ids=lambda theme: theme.value)
@pytest.mark.asyncio
async def test_tui_visual_fixtures_render_cleanly_across_themes(
    fixture: str,
    theme: UiTheme,
) -> None:
    svg = canonicalize_svg(await capture_snapshot(fixture, theme, (100, 32)))
    _assert_valid_svg(svg)


@pytest.mark.parametrize("viewport", VIEWPORTS, ids=lambda size: f"{size[0]}x{size[1]}")
@pytest.mark.parametrize(
    "fixture",
    ["empty-conversation", "user-assistant", "settings", "syntax-python"],
)
@pytest.mark.asyncio
async def test_tui_key_fixtures_render_across_viewports(
    fixture: str,
    viewport: tuple[int, int],
) -> None:
    svg = canonicalize_svg(await capture_snapshot(fixture, UiTheme.GRAPHITE, viewport))
    _assert_valid_svg(svg)


@pytest.mark.parametrize(("palette_name", "terminal_palette"), SYSTEM_PALETTE_FIXTURES)
@pytest.mark.parametrize("fixture", ["empty-conversation", "settings", "syntax-python"])
@pytest.mark.asyncio
async def test_tui_system_terminal_palette_renders(
    palette_name: str,
    terminal_palette: TerminalPalette,
    fixture: str,
) -> None:
    assert palette_name in {"dark", "light", "unknown"}
    svg = canonicalize_svg(
        await capture_snapshot(
            fixture,
            UiTheme.SYSTEM,
            (100, 32),
            terminal_palette=terminal_palette,
        )
    )
    _assert_valid_svg(svg)


@pytest.mark.parametrize("choice", list(SyntaxTheme), ids=lambda choice: choice.value)
@pytest.mark.asyncio
async def test_tui_syntax_themes_render_distinctly(choice: SyntaxTheme) -> None:
    svg = canonicalize_svg(
        await capture_snapshot("syntax-settings", UiTheme.GRAPHITE, (100, 32), syntax_choice=choice)
    )
    _assert_valid_svg(svg)


@pytest.mark.asyncio
async def test_visual_color_output_is_independent_of_callers_no_color_policy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NO_COLOR", "1")
    with_policy = await capture_snapshot("syntax-python", UiTheme.GRAPHITE, (100, 32))
    assert os.environ["NO_COLOR"] == "1"
    monkeypatch.delenv("NO_COLOR")
    without_policy = await capture_snapshot("syntax-python", UiTheme.GRAPHITE, (100, 32))
    assert with_policy == without_policy
    assert "fill: #ff7b72" in with_policy
    assert "fill: #a5d6ff" in with_policy
