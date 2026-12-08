"""Unit tests for the framebuffer-capture layer (no live Natron required)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bridge"))

from natron_mcp_bridge import dispatcher  # noqa: E402
from natron_mcp_bridge import capture  # noqa: E402


def test_capture_ops_are_registered():
    assert "capture.viewport" in dispatcher.OPS
    assert "capture.viewer" in dispatcher.OPS


def test_capture_ops_are_readonly():
    # Grabbing a framebuffer changes nothing in the project.
    assert "capture.viewport" in dispatcher.READONLY_OPS
    assert "capture.viewer" in dispatcher.READONLY_OPS


def test_viewer_capture_rejects_zero_index():
    import pytest

    with pytest.raises(ValueError):
        capture.viewer_capture(viewer=0)


def test_viewport_screenshot_rejects_negative_index():
    import pytest

    with pytest.raises(ValueError):
        capture.viewport_screenshot(index=-1)


def test_default_path_is_a_png_in_tempdir():
    path = capture._default_path("viewport")
    assert path.endswith(".png")
    assert path.startswith(capture.tempfile.gettempdir())
    assert "viewport" in Path(path).name
