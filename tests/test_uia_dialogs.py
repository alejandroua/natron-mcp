"""Unit tests for the Windows UI Automation dialog layer (no COM required)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "server"))

from natron_mcp.uia_dialogs import _pick_button  # noqa: E402


def _button(name, cls="QPushButton", enabled=True, offscreen=False):
    return {"name": name, "class_name": cls, "automation_id": "",
            "enabled": enabled, "offscreen": offscreen}


def test_pick_by_semantic_action():
    buttons = [_button("Save"), _button("Discard"), _button("Cancel")]
    assert _pick_button(buttons, "save", None)["name"] == "Save"
    assert _pick_button(buttons, "discard", None)["name"] == "Discard"
    assert _pick_button(buttons, "cancel", None)["name"] == "Cancel"


def test_pick_yes_no_by_semantic_action():
    buttons = [_button("Yes"), _button("No"), _button("Cancel")]
    assert _pick_button(buttons, "accept", None)["name"] == "Yes"
    assert _pick_button(buttons, "reject", None)["name"] == "No"


def test_pick_by_explicit_label():
    buttons = [_button("Allow"), _button("Deny")]
    assert _pick_button(buttons, "accept", "Allow")["name"] == "Allow"
    assert _pick_button(buttons, "reject", "Deny")["name"] == "Deny"


def test_pick_ignores_titlebar_close_and_disabled_buttons():
    buttons = [
        _button("Close", cls=""),  # title-bar chrome, not a dialog action
        _button("Cancel"),
        _button("Discard", enabled=False),
    ]
    assert _pick_button(buttons, "cancel", None)["name"] == "Cancel"
    assert _pick_button(buttons, "discard", None) is None


def test_save_never_picks_discard():
    buttons = [_button("Discard"), _button("Save")]
    assert _pick_button(buttons, "save", None)["name"] == "Save"
