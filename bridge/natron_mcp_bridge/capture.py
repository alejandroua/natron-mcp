"""Framebuffer capture for Natron's GL panes (3D viewport, 2D viewer).

The bridge runs every op on Natron's Qt main thread, so the panes' framebuffers
can be read with ``QOpenGLWidget::grabFramebuffer()`` directly - no OS screen
capture, no window focus, and it works while the pane is overlapped or the
window is in the background.

Two entry points:

* ``viewport_screenshot`` - the 3D viewport (``Natron::Viewport3D``; the VR
  viewer ``Natron::ViewportVR`` when ``kind="vr"``).
* ``viewer_capture`` - a 2D viewer pane (``Natron::ViewerGL``).

Both save a PNG and return its path plus the geometry of the widget, so an
agent can grab and then click it (``gui_click``) without seeing the screen.

GUI sessions only: NatronRenderer has no QApplication and no GL panes.
"""
from __future__ import annotations

import base64
import os
import tempfile
import time
from typing import Any

from .gui_input import _app, _class_name, _qt, _widget_info

VIEWPORT_CLASSES = ("Natron::Viewport3D",)
VR_VIEWPORT_CLASSES = ("Natron::ViewportVR",)
VIEWER_CLASSES = ("Natron::ViewerGL",)


def _gl_class():
    """QOpenGLWidget, importing its module so PySide uses the right wrapper.

    In Qt 6 QOpenGLWidget lives in QtOpenGLWidgets; without importing it,
    PySide hands back a plain QWidget wrapper for Natron's GL widgets and
    ``grabFramebuffer`` is missing. Importing it is enough - the wrappers come
    back typed, which is why this must never re-wrap the C++ pointer
    (``shiboken.wrapInstance`` would take ownership and delete the widget on GC).
    """
    try:
        from PySide6 import QtOpenGLWidgets  # noqa: F401
        return QtOpenGLWidgets.QOpenGLWidget
    except ImportError:
        from PySide2 import QtOpenGLWidgets  # noqa: F401
        return QtOpenGLWidgets.QOpenGLWidget


def _visible_gl_widgets(class_names: tuple[str, ...]) -> list[Any]:
    """Visible, non-degenerate widgets of the given classes, in on-screen order."""
    _QtCore, _QtGui, _QtWidgets = _qt()
    gl_cls = _gl_class()  # ensure the QOpenGLWidget binding is registered first
    app = _app()
    try:
        import shiboken6 as shiboken
    except ImportError:
        import shiboken2 as shiboken

    found = []
    seen: set[int] = set()
    for w in app.allWidgets():
        try:
            if w.metaObject().className() not in class_names:
                continue
            if not w.isVisible() or w.width() < 2 or w.height() < 2:
                continue
        except RuntimeError:  # C++ side already destroyed
            continue
        if not isinstance(w, gl_cls):
            continue  # binding not registered for this widget, cannot grab
        ptr = int(shiboken.getCppPointer(w)[0])
        if ptr in seen:  # the same C++ widget can surface twice
            continue
        seen.add(ptr)
        found.append(w)

    def order(widget: Any) -> tuple[int, int]:
        try:
            point = widget.mapToGlobal(widget.rect().topLeft())
            return (int(point.y()), int(point.x()))
        except Exception:
            return (0, 0)

    found.sort(key=order)
    return found


def _default_path(label: str) -> str:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    return os.path.join(tempfile.gettempdir(), "natron-mcp-%s-%s.png" % (label, stamp))


def _capture(widget: Any, label: str, index: int, path: str | None,
             embed: bool, out_dir: str | None) -> dict[str, Any]:
    _QtCore, _QtGui, _QtWidgets = _qt()
    try:
        image = widget.grabFramebuffer()
    except Exception as exc:  # noqa: BLE001 - surface the Qt message verbatim
        raise RuntimeError("grabFramebuffer failed: %s" % exc) from exc
    if image is None or image.isNull():
        raise RuntimeError("grabFramebuffer returned an empty image")

    if path is None:
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
            path = os.path.join(out_dir, "natron-mcp-%s-%s.png" % (label, time.strftime("%Y%m%d-%H%M%S")))
        else:
            path = _default_path(label)
    path = os.path.abspath(path)
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)

    fmt = "JPG" if path.lower().endswith((".jpg", ".jpeg")) else "PNG"
    if not image.save(path, fmt):
        raise RuntimeError("could not write %s" % path)

    info = _widget_info(widget)
    info["widget_size"] = [int(widget.width()), int(widget.height())]
    info["device_pixel_ratio"] = float(widget.devicePixelRatioF())
    result: dict[str, Any] = {
        "class": _class_name(widget),
        "index": index,
        "path": path,
        "format": fmt,
        "bytes": os.path.getsize(path),
        "image_size": [int(image.width()), int(image.height())],
        "widget": info,
    }
    if embed:
        with open(path, "rb") as fh:
            result["base64"] = base64.b64encode(fh.read()).decode("ascii")
    return result


def _capture_from(class_names: tuple[str, ...], label: str, index: int,
                  path: str | None, embed: bool, out_dir: str | None,
                  hint: str) -> dict[str, Any]:
    if index < 0:
        raise ValueError("index must be >= 0")
    widgets = _visible_gl_widgets(class_names)
    if not widgets:
        raise RuntimeError(
            "no visible %s widget - open the pane first (%s)" % ("/".join(class_names), hint))
    if index >= len(widgets):
        raise IndexError(
            "index %d out of range: %d visible %s pane(s) (%s)"
            % (index, len(widgets), label, "/".join(class_names)))
    return _capture(widgets[index], label, index, path, embed, out_dir)


def viewport_screenshot(index: int = 0, path: str | None = None, kind: str = "3d",
                        embed: bool = False, out_dir: str | None = None) -> dict[str, Any]:
    """PNG of a 3D viewport (``kind="3d"``) or the VR viewer (``kind="vr"``)."""
    classes = VR_VIEWPORT_CLASSES if str(kind).lower() == "vr" else VIEWPORT_CLASSES
    hint = ('gui_click(action="New 3D viewport") after opening the pane menu'
            if classes is VIEWPORT_CLASSES else 'gui_click(action="New VR viewer")')
    return _capture_from(classes, "viewport", index, path, embed, out_dir, hint)


def viewer_capture(viewer: int = 1, path: str | None = None, embed: bool = False,
                   out_dir: str | None = None) -> dict[str, Any]:
    """PNG of a 2D viewer pane; ``viewer`` is 1-based, in on-screen order."""
    if viewer < 1:
        raise ValueError("viewer must be >= 1")
    return _capture_from(VIEWER_CLASSES, "viewer", viewer - 1, path, embed, out_dir,
                         "open a viewer pane (pane menu -> New viewer)")
