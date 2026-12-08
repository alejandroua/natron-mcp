"""Unit tests for the GUI mouse-input layer (no live Natron required)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bridge"))

from natron_mcp_bridge import dispatcher  # noqa: E402
from natron_mcp_bridge.dialogs import _button_score  # noqa: E402
from natron_mcp_bridge.gui_input import _clean, _score  # noqa: E402


def test_gui_ops_are_registered():
    assert "gui.widgets" in dispatcher.OPS
    assert "gui.click" in dispatcher.OPS
    assert "gui.drag" in dispatcher.OPS
    assert "gui.scroll" in dispatcher.OPS
    assert "gui.key" in dispatcher.OPS
    assert "viewport.navigate" in dispatcher.OPS
    assert "gui.widgets" in dispatcher.READONLY_OPS
    assert "gui.click" not in dispatcher.READONLY_OPS
    assert "dialogs.list" in dispatcher.OPS
    assert "dialogs.answer" in dispatcher.OPS
    assert "dialogs.list" in dispatcher.READONLY_OPS
    assert "dialogs.answer" not in dispatcher.READONLY_OPS


def test_dialog_button_semantics():
    yes = {"text": "Yes", "standard_button": "Yes", "role": "YesRole", "default": True}
    no = {"text": "No", "standard_button": "No", "role": "NoRole", "default": False}
    discard = {"text": "Discard", "standard_button": "Discard",
               "role": "DestructiveRole", "default": False}
    cancel = {"text": "Cancel", "standard_button": "Cancel",
              "role": "RejectRole", "default": False}
    assert _button_score(yes, "accept", None) > _button_score(no, "accept", None)
    assert _button_score(no, "reject", None) > _button_score(yes, "reject", None)
    assert _button_score(discard, "discard", None) > _button_score(cancel, "discard", None)
    assert _button_score(yes, "save", None) > _button_score(discard, "save", None)
    assert _button_score(yes, "button", "yes") > 0
    assert _button_score(no, "button", "yes") == 0


def test_gui_click_is_readonly_denied():
    import pytest

    with pytest.raises(PermissionError):
        dispatcher.dispatch("gui.click", {"x": 1, "y": 1}, readonly_mode=True)


def test_tooltip_html_is_cleaned():
    raw = '<font size="4"><b>pane1</font></b><br/><p>Manage the layouts for this pane</p>'
    assert _clean(raw) == "pane1 Manage the layouts for this pane"


def test_score_prefers_exact_then_prefix_then_substring():
    assert _score("New 3D viewport", "new 3d viewport") == 3
    assert _score("New 3D viewport", "new 3d") == 2
    assert _score("New 3D viewport", "3d") == 1
    assert _score("New 3D viewport", "camera") == 0
