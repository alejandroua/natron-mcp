"""Semantic 3D viewport navigation for the MCP bridge.

The viewport is a ``Natron::Viewport3D`` QOpenGLWidget with C++ mouse/key
handlers. It is not exposed to Python, so navigation is done with synthetic
Qt input (the same events a user generates):

* orbit/pan/dolly: press, move, release with the binding for the active
  navigation preset (Maya/Nuke, Blender, or Legacy);
* wheel: dolly/zoom;
* frame: ``F`` (frame selection / reset, handled by Viewport3D);
* reset: the viewport toolbar's Reset button.

``gui_drag``/``gui_scroll``/``gui_key`` are the generic primitives; this module
just picks the right binding and targets the visible viewport.
"""
from __future__ import annotations

from typing import Any

from .capture import _visible_gl_widgets
from .gui_input import _widget_info, gui_drag, gui_key, gui_scroll

VIEWPORT_CLASSES = ("Natron::Viewport3D",)

# (button, modifiers) for each action, per preset. Matches
# Gui/Viewport3D.cpp::classifyNav().
_BINDINGS = {
    "maya": {
        "orbit": ("left", ["alt"]),
        "pan": ("middle", ["alt"]),
        "dolly": ("right", ["alt"]),
    },
    "blender": {
        "orbit": ("middle", []),
        "pan": ("middle", ["shift"]),
        "dolly": ("middle", ["ctrl"]),
    },
    "legacy": {
        "orbit": ("middle", []),
        "pan": ("middle", ["shift"]),
        "dolly": ("right", ["alt"]),
    },
}


def _viewports() -> list[Any]:
    return _visible_gl_widgets(VIEWPORT_CLASSES)


def _reset_button(viewport: Any) -> Any:
    _QtCore, _QtGui, QtWidgets = _qt()
    parent = viewport
    for _ in range(12):
        if parent is None:
            break
        try:
            if parent.metaObject().className() == "Natron::Viewport3DTab":
                break
        except Exception:
            break
        parent = parent.parentWidget()
    if parent is None:
        return None
    for button in parent.findChildren(QtWidgets.QToolButton):
        try:
            if not button.isVisible():
                continue
            text = (button.text() or "").strip().lower()
            tip = (button.toolTip() or "").lower()
            if "reset" in text or "reset camera" in tip:
                button.rect()  # validate the C++ object is still alive
                return button
        except Exception:
            continue
    return None


def _qt():
    try:
        from PySide6 import QtCore, QtGui, QtWidgets
        return QtCore, QtGui, QtWidgets
    except ImportError:
        from PySide2 import QtCore, QtGui, QtWidgets  # type: ignore
        return QtCore, QtGui, QtWidgets


def viewport_navigate(action: str = "orbit", dx: int = 80, dy: int = 0,
                      index: int = 0, preset: str = "maya",
                      steps: int = 8, duration_ms: int = 120,
                      wheel: int = 1,
                      dry_run: bool = False) -> dict[str, Any]:
    """Orbit/pan/dolly/frame/reset/wheel a visible 3D viewport pane."""
    key = (action or "orbit").strip().lower()
    if key not in ("orbit", "pan", "dolly", "frame", "reset", "wheel"):
        raise ValueError("action must be one of: orbit, pan, dolly, frame, reset, wheel")
    viewports = _viewports()
    if not viewports:
        raise RuntimeError(
            "no visible Natron::Viewport3D - create one first "
            '(gui_click(action="New 3D viewport") after opening a pane menu)')
    idx = max(0, int(index))
    if idx >= len(viewports):
        raise IndexError("viewport index %d out of range: %d visible viewport(s)"
                         % (idx, len(viewports)))
    viewport = viewports[idx]
    info = _widget_info(viewport)
    center = info.get("center") or [0, 0]
    cx, cy = int(center[0]), int(center[1])

    result: dict[str, Any] = {
        "action": key,
        "preset": (preset or "maya").strip().lower(),
        "viewport": info,
        "dry_run": bool(dry_run),
    }

    if key == "frame":
        result["dispatch"] = gui_key("F", class_name="Natron::Viewport3D",
                                     index=idx, dry_run=dry_run)
        return result
    if key == "reset":
        button = _reset_button(viewport)
        if button is None:
            # Fallback: F frames the selection or resets when nothing is selected.
            result["fallback"] = "frame"
            result["dispatch"] = gui_key("F", class_name="Natron::Viewport3D",
                                         index=idx, dry_run=dry_run)
            return result
        if dry_run:
            result["dispatch"] = {"dispatched": False, "dry_run": True,
                                  "method": "QToolButton.click",
                                  "button": (button.text() or "")}
            return result
        try:
            button.click()
            result["dispatch"] = {"dispatched": True, "method": "QToolButton.click",
                                  "button": (button.text() or "")}
        except Exception as exc:
            result["fallback"] = "frame"
            result["dispatch"] = gui_key("F", class_name="Natron::Viewport3D",
                                         index=idx, dry_run=False)
            result["dispatch"]["reset_error"] = str(exc)
        return result
    if key == "wheel":
        result["dispatch"] = gui_scroll(x=cx, y=cy, delta=int(wheel),
                                        dry_run=dry_run)
        return result

    name = (preset or "maya").strip().lower()
    if name not in _BINDINGS:
        raise ValueError("preset must be one of: maya, blender, legacy")
    button, modifiers = _BINDINGS[name][key]
    result["binding"] = {"button": button, "modifiers": modifiers}
    result["dispatch"] = gui_drag(x=cx, y=cy, dx=int(dx), dy=int(dy),
                                  button=button, modifiers=modifiers,
                                  steps=steps, duration_ms=duration_ms,
                                  dry_run=dry_run)
    return result
