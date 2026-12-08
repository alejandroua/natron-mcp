"""In-process Qt mouse input for a live Natron GUI session.

The bridge already runs every op on Natron's Qt main thread, so GUI input can
be synthesized with Qt events instead of OS-level cursor automation. That keeps
the feature cross-platform, needs no accessibility permissions, does not steal
the physical mouse, and still goes through the widgets' normal event handlers
(so menu items, tab bars and buttons behave as if clicked).

Two halves:

* ``gui_widgets`` enumerates the visible widget tree (with actions of menu bars,
  menus and toolbars, and the tabs of tab bars) so an agent can choose a target
  without seeing the screen.
* ``gui_click`` resolves a target (global point, widget selector, tab label or
  open-menu action) and queues a realistic press/release sequence on the Qt
  event loop.

Delivery is deferred by one event-loop turn. Mouse events are asynchronous by
nature, and deferring keeps a click that opens a modal dialog (a file chooser,
``QMenu.exec``) from blocking the op and its response. Call ``gui_widgets``
again after the click to observe the result.

GUI sessions only: in NatronRenderer there is no QApplication, so both
functions raise a clear error.
"""
from __future__ import annotations

import html
import re
from typing import Any, Iterable

_pending: list[Any] = []
_TAG_RE = re.compile(r"<[^>]+>")


def _qt():
    try:
        from PySide6 import QtCore, QtGui, QtWidgets  # type: ignore
        return QtCore, QtGui, QtWidgets
    except ImportError:  # pragma: no cover - Natron 2.6 uses PySide6
        from PySide2 import QtCore, QtGui, QtWidgets  # type: ignore
        return QtCore, QtGui, QtWidgets


def _app():
    _QtCore, _QtGui, QtWidgets = _qt()
    app = QtWidgets.QApplication.instance()
    if app is None:
        raise RuntimeError("GUI session required: no QApplication in this Natron host")
    return app


def _clean(value: Any, limit: int = 240) -> str:
    try:
        text = str(value or "").strip()
    except Exception:
        return ""
    if "<" in text and ">" in text:
        text = html.unescape(_TAG_RE.sub(" ", text))
    text = text.replace("&", "")
    return " ".join(text.split())[:limit]


def _class_name(widget: Any) -> str:
    try:
        return str(widget.metaObject().className())
    except Exception:
        return type(widget).__name__


def _widget_text(widget: Any) -> str:
    for name in ("text", "currentText", "placeholderText"):
        fn = getattr(widget, name, None)
        if not callable(fn):
            continue
        try:
            text = _clean(fn())
        except Exception:
            continue
        if text:
            return text
    return ""


def _tooltip(widget: Any) -> str:
    try:
        return _clean(widget.toolTip())
    except Exception:
        return ""


def _window_title(widget: Any) -> str:
    try:
        return _clean(widget.windowTitle())
    except Exception:
        return ""


def _rect_info(widget: Any, rect: Any) -> dict[str, Any]:
    QtCore, _QtGui, _QtWidgets = _qt()
    point = widget.mapToGlobal(rect.topLeft())
    return {
        "rect": [int(point.x()), int(point.y()), int(rect.width()), int(rect.height())],
        "center": [int(point.x() + rect.width() // 2), int(point.y() + rect.height() // 2)],
    }


def _widget_info(widget: Any) -> dict[str, Any]:
    QtCore, _QtGui, _QtWidgets = _qt()
    rect = widget.rect()
    try:
        top = widget.window()
        top_title = _window_title(top) if top is not None and top is not widget else _window_title(widget)
        top_class = _class_name(top) if top is not None else ""
    except Exception:
        top_title, top_class = "", ""
    info: dict[str, Any] = {
        "kind": "widget",
        "class": _class_name(widget),
        "object_name": _clean(widget.objectName()),
        "text": _widget_text(widget),
        "tooltip": _tooltip(widget),
        "window": _window_title(widget),
        "top_window": top_title,
        "top_class": top_class,
        "enabled": bool(widget.isEnabled()),
        "visible": bool(widget.isVisible()),
        "is_window": bool(widget.isWindow()),
        "on_screen": None,
    }
    info.update(_rect_info(widget, rect))
    try:
        app = _app()
        point = QtCore.QPoint(int(info["center"][0]), int(info["center"][1]))
        info["on_screen"] = any(s.availableGeometry().contains(point)
                                for s in app.screens())
    except Exception:
        pass
    return info


def _actions_info(widget: Any) -> list[dict[str, Any]]:
    """Actions of a menu bar / menu / toolbar, with clickable geometry."""
    fn = getattr(widget, "actionGeometry", None)
    if not callable(fn):
        return []
    try:
        actions = list(widget.actions())
    except Exception:
        return []
    out: list[dict[str, Any]] = []
    for action in actions:
        try:
            if action.isSeparator():
                out.append({"kind": "action", "text": "", "separator": True,
                            "enabled": bool(action.isEnabled())})
                continue
            if not action.isVisible():
                continue
            rect = fn(action)
            if not rect.isValid() or rect.isEmpty():
                continue
            item = {
                "kind": "action",
                "text": _clean(action.text()),
                "enabled": bool(action.isEnabled()),
                "checkable": bool(action.isCheckable()),
                "checked": bool(action.isChecked()) if action.isCheckable() else False,
                "separator": False,
                "tooltip": _clean(action.toolTip()),
            }
            item.update(_rect_info(widget, rect))
            out.append(item)
        except Exception:
            continue
    return out


def _tabs_info(widget: Any) -> list[dict[str, Any]]:
    """Tabs of a QTabBar, with clickable geometry."""
    count_fn = getattr(widget, "count", None)
    tab_rect_fn = getattr(widget, "tabRect", None)
    tab_text_fn = getattr(widget, "tabText", None)
    if not (callable(count_fn) and callable(tab_rect_fn) and callable(tab_text_fn)):
        return []
    try:
        count = int(count_fn())
    except Exception:
        return []
    out: list[dict[str, Any]] = []
    for index in range(max(0, count)):
        try:
            rect = tab_rect_fn(index)
            if not rect.isValid() or rect.isEmpty():
                continue
            item = {
                "kind": "tab",
                "tab_index": index,
                "text": _clean(tab_text_fn(index)),
                "enabled": bool(widget.isTabEnabled(index)),
                "selected": index == widget.currentIndex(),
            }
            item.update(_rect_info(widget, rect))
            out.append(item)
        except Exception:
            continue
    return out


def _matches(needle: str, *haystacks: str) -> bool:
    if not needle:
        return True
    low = needle.lower()
    return any(low in (h or "").lower() for h in haystacks)


def gui_widgets(query: str | None = None, include_actions: bool = True,
                limit: int = 250) -> dict[str, Any]:
    """List visible GUI widgets and their global-screen geometry."""
    app = _app()
    QtCore, _QtGui, QtWidgets = _qt()
    needle = (query or "").strip()
    entries: list[dict[str, Any]] = []
    try:
        widgets = list(app.allWidgets())
    except Exception:
        widgets = []
    for widget in widgets:
        try:
            if not _alive(widget) or not widget.isVisible():
                continue
            rect = widget.rect()
            if rect.width() <= 0 or rect.height() <= 0:
                continue
            actions = _actions_info(widget) if include_actions else []
            tabs = _tabs_info(widget)
        except Exception:
            continue
        info = _widget_info(widget)
        if needle and not _matches(
            needle, info["class"], info["object_name"], info["text"],
            info["tooltip"], info["window"], info.get("top_window", ""),
            *[a.get("text", "") for a in actions],
            *[t.get("text", "") for t in tabs],
        ):
            continue
        if actions:
            info["actions"] = actions
        if tabs:
            info["tabs"] = tabs
        entries.append(info)

    entries.sort(key=lambda e: (e.get("on_screen") is not True,
                                e["rect"][1], e["rect"][0], e["class"], e["text"]))
    total = len(entries)
    limited = max(0, min(int(limit), 1000))
    return {
        "available": True,
        "count": min(total, limited),
        "total": total,
        "truncated": total > limited,
        "widgets": entries[:limited],
        "note": "rect/center are global screen pixels; pass center to gui_click(x=, y=).",
    }


def _score(candidate: str, wanted: str) -> int:
    candidate = _clean(candidate).lower()
    wanted = _clean(wanted).lower()
    if not wanted or not candidate:
        return 0
    if candidate == wanted:
        return 3
    if candidate.startswith(wanted):
        return 2
    if wanted in candidate:
        return 1
    return 0


def _interactive_priority(widget: Any) -> int:
    _QtCore, _QtGui, QtWidgets = _qt()
    clickable = (
        QtWidgets.QAbstractButton,
        QtWidgets.QMenuBar,
        QtWidgets.QTabBar,
        QtWidgets.QComboBox,
        QtWidgets.QLineEdit,
        QtWidgets.QAbstractItemView,
        QtWidgets.QAbstractSpinBox,
        QtWidgets.QSlider,
    )
    try:
        return 2 if isinstance(widget, clickable) else (1 if widget.actions() else 0)
    except Exception:
        return 1 if isinstance(widget, clickable) else 0


def _resolve_widget(text: str | None = None, object_name: str | None = None,
                    class_name: str | None = None,
                    index: int = 0) -> tuple[Any, dict[str, Any], Any, int]:
    """Resolve a visible widget, tab or action and its click point.

    Returns ``(widget, widget_info, global_point, match_count)``. For a tab or
    menu action the point is that item's center, not the container's.
    """
    app = _app()
    QtCore, _QtGui, _QtWidgets = _qt()
    try:
        screen_rects = [screen.availableGeometry() for screen in app.screens()]
    except Exception:
        screen_rects = []

    def _on_screen(point: Any) -> int:
        try:
            return 1 if any(r.contains(point) for r in screen_rects) else 0
        except Exception:
            return 1

    candidates: list[tuple[int, int, int, int, int, Any, dict[str, Any], Any, str]] = []
    for widget in app.allWidgets():
        try:
            if not _alive(widget) or not widget.isVisible():
                continue
            rect = widget.rect()
            if rect.width() <= 0 or rect.height() <= 0:
                continue
            info = _widget_info(widget)
            tabs = _tabs_info(widget)
            actions = _actions_info(widget)
        except Exception:
            continue
        if object_name and object_name.lower() not in info["object_name"].lower():
            continue
        if class_name and class_name.lower() not in info["class"].lower():
            continue
        class_exact = 1 if class_name and info["class"].lower() == class_name.lower() else 0
        priority = _interactive_priority(widget)
        base = (class_exact, priority, info["rect"][1], info["rect"][0], widget, info)
        if text:
            added = False
            for value, source in ((info["text"], "text"), (info["tooltip"], "tooltip")):
                score = _score(value, text)
                if score > 0:
                    point = QtCore.QPoint(int(info["center"][0]), int(info["center"][1]))
                    candidates.append((score, _on_screen(point), *base, point, source))
                    added = True
            for tab in tabs:
                score = _score(tab.get("text", ""), text)
                if score > 0:
                    point = QtCore.QPoint(int(tab["center"][0]), int(tab["center"][1]))
                    candidates.append((score, _on_screen(point), *base, point, "tab"))
                    added = True
            for action in actions:
                if action.get("separator"):
                    continue
                score = _score(action.get("text", ""), text)
                if score > 0:
                    point = QtCore.QPoint(int(action["center"][0]), int(action["center"][1]))
                    candidates.append((score, _on_screen(point), *base, point, "action"))
                    added = True
            if not added:
                continue
        else:
            point = QtCore.QPoint(int(info["center"][0]), int(info["center"][1]))
            candidates.append((1, _on_screen(point), *base, point, "widget"))

    if not candidates:
        raise KeyError(
            "no visible widget matched; call gui_widgets to list targets "
            f"(text={text!r}, object_name={object_name!r}, class_name={class_name!r})"
        )
    candidates.sort(key=lambda c: (-c[0], -c[1], -c[2], -c[3], c[4], c[5]))
    idx = max(0, int(index))
    if idx >= len(candidates):
        raise IndexError(f"only {len(candidates)} matching widget(s); index {idx} out of range")
    (_score_value, _onscreen, _class_exact, _priority, _y, _x, widget, info,
     point, _kind) = candidates[idx]
    return widget, info, point, len(candidates)


def _resolve_action(text: str, menu: str | None = None,
                    index: int = 0) -> tuple[Any, Any, dict[str, Any], int]:
    """Resolve an action of a currently visible QMenu/menu bar by label."""
    app = _app()
    QtCore, _QtGui, QtWidgets = _qt()
    try:
        active = app.activePopupWidget()
    except Exception:
        active = None
    menus = []
    for widget in app.allWidgets():
        try:
            if not isinstance(widget, (QtWidgets.QMenu, QtWidgets.QMenuBar)):
                continue
            if not _alive(widget) or not widget.isVisible():
                continue
            if menu:
                label = " ".join(filter(None, [
                    _window_title(widget), _tooltip(widget), _widget_text(widget),
                ]))
                if menu.lower() not in label.lower():
                    continue
            menus.append(widget)
        except Exception:
            continue
    # Active popup first, then the rest.
    menus.sort(key=lambda w: 0 if w is active else 1)

    candidates: list[tuple[int, Any, Any, dict[str, Any]]] = []
    for widget in menus:
        for action in _actions_info(widget):
            if action.get("separator"):
                continue
            score = _score(action.get("text", ""), text)
            if score <= 0:
                continue
            candidates.append((score, widget, action, action))
    if not candidates:
        raise KeyError(
            f"no action {text!r} in a visible menu; open the menu first "
            "(or pass menu= to choose among visible menus)"
        )
    candidates.sort(key=lambda c: -c[0])
    idx = max(0, int(index))
    if idx >= len(candidates):
        raise IndexError(f"only {len(candidates)} matching action(s); index {idx} out of range")
    _score_value, widget, action_info, _raw = candidates[idx]
    return widget, None, action_info, len(candidates)


def _alive(widget: Any) -> bool:
    if widget is None:
        return False
    try:
        widget.rect()
        widget.isVisible()
        return True
    except Exception:
        return False


def _hit_test(point: Any) -> Any:
    """Find the widget under a global point.

    QApplication.widgetAt() depends on the platform window being exposed; when
    Natron is on a disconnected RDP session, a virtual desktop or partly
    off-screen it can return None even though the widget tree is intact. Fall
    back to geometry hit-testing, preferring popup/active-window widgets, then
    interactive controls (buttons, tab bars, ...), then the deepest/smallest
    widget containing the point.
    """
    app = _app()
    QtCore, _QtGui, QtWidgets = _qt()
    widget = None
    try:
        widget = app.widgetAt(point)
    except Exception:
        widget = None
    if _alive(widget):
        return widget
    try:
        widget = app.topLevelAt(point)
    except Exception:
        widget = None
    if _alive(widget):
        return widget

    try:
        active = app.activeWindow()
    except Exception:
        active = None
    try:
        popup = app.activePopupWidget()
    except Exception:
        popup = None

    candidates: list[tuple[int, int, int, int, Any]] = []
    for candidate in app.allWidgets():
        try:
            if not _alive(candidate) or not candidate.isVisible():
                continue
            width, height = candidate.width(), candidate.height()
            if width <= 0 or height <= 0:
                continue
            attr = getattr(QtCore.Qt.WidgetAttribute, "WA_TransparentForMouseEvents", None)
            if attr is not None and candidate.testAttribute(attr):
                continue
            origin = candidate.mapToGlobal(QtCore.QPoint(0, 0))
            if not (origin.x() <= point.x() < origin.x() + width and
                    origin.y() <= point.y() < origin.y() + height):
                continue
            depth = 0
            parent = candidate
            while parent is not None:
                depth += 1
                try:
                    parent = parent.parentWidget()
                except Exception:
                    parent = None
            special = 0
            top = candidate.window()
            if popup is not None and (candidate is popup or popup.isAncestorOf(candidate)):
                special = 2
            elif active is not None and top is active:
                special = 1
            candidates.append((special, _interactive_priority(candidate), depth,
                               -(width * height), candidate))
        except Exception:
            continue
    if not candidates:
        return None
    candidates.sort(key=lambda c: (-c[0], -c[1], -c[2], -c[3]))
    return candidates[0][4]


def _mouse_event(event_type: Any, local: Any, global_point: Any, button: Any,
                 buttons: Any, modifiers: Any) -> Any:
    QtCore, QtGui, _QtWidgets = _qt()
    try:
        return QtGui.QMouseEvent(event_type,
                                 QtCore.QPointF(local), QtCore.QPointF(global_point),
                                 button, buttons, modifiers)
    except TypeError:  # PySide2/Qt5
        return QtGui.QMouseEvent(event_type, local, global_point,
                                 button, buttons, modifiers)


def _enum(holder_name: str, member: str) -> Any:
    QtCore, _QtGui, _QtWidgets = _qt()
    holder = getattr(QtCore.Qt, holder_name, QtCore.Qt)
    return getattr(holder, member)


def _send_click(widget: Any, global_point: Any, button: Any, clicks: int,
                modifiers: Any) -> None:
    QtCore, QtGui, QtWidgets = _qt()
    QEvent = QtCore.QEvent
    if not widget:
        return
    local = widget.mapFromGlobal(global_point)
    no_button = _enum("MouseButton", "NoButton")
    # Hover first: menus/buttons use it to update their internal state.
    try:
        move = _mouse_event(QEvent.MouseMove, local, global_point, no_button,
                            no_button, modifiers)
        QtWidgets.QApplication.sendEvent(widget, move)
    except Exception:
        pass
    press = _mouse_event(QEvent.MouseButtonPress, local, global_point, button,
                         button, modifiers)
    QtWidgets.QApplication.sendEvent(widget, press)
    release = _mouse_event(QEvent.MouseButtonRelease, local, global_point, button,
                           no_button, modifiers)
    QtWidgets.QApplication.sendEvent(widget, release)
    if clicks > 1:
        dbl = _mouse_event(QEvent.MouseButtonDblClick, local, global_point, button,
                           button, modifiers)
        QtWidgets.QApplication.sendEvent(widget, dbl)
        release2 = _mouse_event(QEvent.MouseButtonRelease, local, global_point, button,
                                no_button, modifiers)
        QtWidgets.QApplication.sendEvent(widget, release2)
    # A real right-click also delivers a context-menu event; synthesize it so
    # customContextMenuRequested and contextMenuEvent handlers fire.
    if button == _enum("MouseButton", "RightButton"):
        try:
            context = QtGui.QContextMenuEvent(QtGui.QContextMenuEvent.Mouse, local,
                                              global_point, modifiers)
            QtWidgets.QApplication.sendEvent(widget, context)
        except Exception:
            pass


def _send_mouse_event(target: Any, event_type: Any, global_point: Any,
                      button: Any, buttons: Any, modifiers: Any) -> None:
    _QtCore, _QtGui, QtWidgets = _qt()
    local = target.mapFromGlobal(global_point)
    event = _mouse_event(event_type, local, global_point, button, buttons, modifiers)
    QtWidgets.QApplication.sendEvent(target, event)


def _resolve_pointer(x: int | None, y: int | None, text: str | None,
                     object_name: str | None, class_name: str | None,
                     index: int, offset: Iterable[int] | None
                     ) -> tuple[Any, dict[str, Any] | None, Any, Any, int]:
    """Resolve a screen point and the widget that should receive it."""
    QtCore, _QtGui, _QtWidgets = _qt()
    dx = dy = 0
    if offset:
        values = list(offset)
        if len(values) != 2:
            raise ValueError("offset must be [dx, dy]")
        dx, dy = int(values[0]), int(values[1])
    target_widget = None
    target_info: dict[str, Any] | None = None
    match_count = 1
    if x is not None or y is not None:
        if x is None or y is None:
            raise ValueError("pass both x and y (global screen pixels)")
        point = QtCore.QPoint(int(x) + dx, int(y) + dy)
    else:
        target_widget, target_info, selector_point, match_count = _resolve_widget(
            text=text, object_name=object_name, class_name=class_name, index=index)
        point = QtCore.QPoint(int(selector_point.x()) + dx,
                              int(selector_point.y()) + dy)
    hit_widget = _hit_test(point) or target_widget
    if target_widget is not None and hit_widget is not target_widget:
        try:
            if not target_widget.isAncestorOf(hit_widget):
                hit_widget = target_widget
        except Exception:
            hit_widget = target_widget
    if not _alive(hit_widget):
        hit_widget = target_widget if _alive(target_widget) else None
    if hit_widget is None:
        raise KeyError(
            f"nothing is under screen point ({point.x()}, {point.y()}); "
            "call gui_widgets for current geometry"
        )
    return target_widget, target_info, point, hit_widget, match_count


def gui_drag(x: int | None = None, y: int | None = None,
             to_x: int | None = None, to_y: int | None = None,
             dx: int | None = None, dy: int | None = None,
             text: str | None = None, object_name: str | None = None,
             class_name: str | None = None, index: int = 0,
             button: str = "left", modifiers: Iterable[str] | None = None,
             steps: int = 8, duration_ms: int = 120,
             offset: Iterable[int] | None = None,
             dry_run: bool = False) -> dict[str, Any]:
    """Press, move and release a mouse drag on a Natron GUI widget.

    This is what drives the 3D viewport camera: a drag with the active
    navigation binding (see ``viewport_navigate`` for semantic orbit/pan/dolly)
    turns, tracks or dollies the camera. Use ``gui_scroll`` for wheel dolly.

    Target the start with ``x``/``y`` or ``text``/``object_name``/``class_name``.
    End at ``to_x``/``to_y`` or by ``dx``/``dy`` pixels. The sequence is queued
    on the Qt event loop with ``steps`` moves over ``duration_ms`` so Natron
    paints and processes between moves.
    """
    QtCore, _QtGui, _QtWidgets = _qt()
    mod = _modifiers(modifiers)
    btn = _button(button)
    count = max(1, min(int(steps), 200))
    duration = max(0, int(duration_ms))
    interval = duration // count if duration > 0 else 0
    _target_widget, target_info, start, hit_widget, match_count = _resolve_pointer(
        x, y, text, object_name, class_name, index, offset)
    if to_x is not None or to_y is not None:
        if to_x is None or to_y is None:
            raise ValueError("pass both to_x and to_y")
        end = QtCore.QPoint(int(to_x), int(to_y))
    else:
        if dx is None and dy is None:
            raise ValueError("pass to_x/to_y or dx/dy for the drag end")
        end = QtCore.QPoint(start.x() + int(dx or 0), start.y() + int(dy or 0))

    result: dict[str, Any] = {
        "dispatched": False,
        "dry_run": bool(dry_run),
        "start": [int(start.x()), int(start.y())],
        "end": [int(end.x()), int(end.y())],
        "button": (button or "left").lower(),
        "modifiers": [str(m) for m in (modifiers or [])],
        "steps": count,
        "duration_ms": duration,
        "matches": match_count,
        "target": target_info,
        "hit": _widget_info(hit_widget),
    }
    if dry_run:
        result["note"] = "dry_run: drag plan returned, no event sent"
        return result

    no_button = _enum("MouseButton", "NoButton")
    QEvent = QtCore.QEvent

    def _step(i: int) -> None:
        try:
            if i == 0:
                _send_mouse_event(hit_widget, QEvent.MouseMove, start,
                                  no_button, no_button, mod)
                _send_mouse_event(hit_widget, QEvent.MouseButtonPress, start,
                                  btn, btn, mod)
            elif i >= count:
                _send_mouse_event(hit_widget, QEvent.MouseMove, end,
                                  no_button, btn, mod)
                _send_mouse_event(hit_widget, QEvent.MouseButtonRelease, end,
                                  btn, no_button, mod)
            else:
                t = i / float(count)
                point = QtCore.QPoint(
                    int(round(start.x() + (end.x() - start.x()) * t)),
                    int(round(start.y() + (end.y() - start.y()) * t)))
                _send_mouse_event(hit_widget, QEvent.MouseMove, point,
                                  no_button, btn, mod)
        except Exception:
            pass
        if i < count:
            QtCore.QTimer.singleShot(interval, lambda: _step(i + 1))
        else:
            try:
                _pending.remove(_step)
            except ValueError:
                pass

    _pending.append(_step)
    QtCore.QTimer.singleShot(0, lambda: _step(0))
    result["dispatched"] = True
    result["async"] = True
    result["note"] = "drag queued on the Qt main loop; call gui_widgets/capture to verify"
    return result


def _wheel_event(local: Any, global_point: Any, angle_delta: Any,
                 modifiers: Any) -> Any:
    QtCore, QtGui, _QtWidgets = _qt()
    no_button = _enum("MouseButton", "NoButton")
    pixel_delta = QtCore.QPoint(0, 0)
    try:
        return QtGui.QWheelEvent(QtCore.QPointF(local), QtCore.QPointF(global_point),
                                 pixel_delta, angle_delta, no_button, modifiers,
                                 QtCore.Qt.ScrollPhase.NoScrollPhase, False)
    except TypeError:  # PySide2/Qt5
        return QtGui.QWheelEvent(local, global_point, pixel_delta, angle_delta,
                                 no_button, modifiers, QtCore.Qt.NoScrollPhase, False)


def gui_scroll(x: int | None = None, y: int | None = None,
               delta: int = 1, horizontal: int = 0,
               text: str | None = None, object_name: str | None = None,
               class_name: str | None = None, index: int = 0,
               modifiers: Iterable[str] | None = None,
               offset: Iterable[int] | None = None,
               dry_run: bool = False) -> dict[str, Any]:
    """Send a wheel event at a screen point or widget (3D wheel dolly/zoom)."""
    QtCore, _QtGui, QtWidgets = _qt()
    if int(delta) == 0 and int(horizontal) == 0:
        raise ValueError("delta and horizontal cannot both be zero")
    mod = _modifiers(modifiers)
    _target_widget, target_info, point, hit_widget, match_count = _resolve_pointer(
        x, y, text, object_name, class_name, index, offset)
    result = {
        "dispatched": False,
        "dry_run": bool(dry_run),
        "position": [int(point.x()), int(point.y())],
        "delta": int(delta),
        "horizontal": int(horizontal),
        "matches": match_count,
        "target": target_info,
        "hit": _widget_info(hit_widget),
    }
    if dry_run:
        result["note"] = "dry_run: no wheel event sent"
        return result
    angle = QtCore.QPoint(int(horizontal) * 120, int(delta) * 120)
    try:
        local = hit_widget.mapFromGlobal(point)
        event = _wheel_event(local, point, angle, mod)
        QtWidgets.QApplication.sendEvent(hit_widget, event)
        result["dispatched"] = True
        result["note"] = "wheel event sent"
    except Exception as exc:
        result["error"] = "%s: %s" % (type(exc).__name__, exc)
    return result


_KEY_ALIASES = {
    "return": "Key_Return", "enter": "Key_Return",
    "escape": "Key_Escape", "esc": "Key_Escape",
    "space": "Key_Space", "tab": "Key_Tab",
    "delete": "Key_Delete", "del": "Key_Delete",
    "backspace": "Key_Backspace",
    "left": "Key_Left", "right": "Key_Right",
    "up": "Key_Up", "down": "Key_Down",
    "home": "Key_Home", "end": "Key_End",
}


def _key_code(key: str) -> int:
    QtCore, _QtGui, _QtWidgets = _qt()
    name = str(key or "").strip()
    if not name:
        raise ValueError("key is required")
    low = name.lower()
    if low in _KEY_ALIASES:
        return int(getattr(QtCore.Qt.Key, _KEY_ALIASES[low]))
    if len(name) == 1:
        candidate = "Key_" + name.upper()
        if hasattr(QtCore.Qt.Key, candidate):
            return int(getattr(QtCore.Qt.Key, candidate))
    candidate = "Key_" + low.capitalize()
    if hasattr(QtCore.Qt.Key, candidate):
        return int(getattr(QtCore.Qt.Key, candidate))
    raise ValueError("unknown key: %r (use a letter, digit or special key name)" % key)


def gui_key(key: str = "F", modifiers: Iterable[str] | None = None,
            text: str | None = None, object_name: str | None = None,
            class_name: str | None = None, index: int = 0,
            dry_run: bool = False) -> dict[str, Any]:
    """Send a key press/release to a widget (or the focused widget).

    Handy for the 3D viewport: ``F`` frames the selection/reset, ``W``/``E``/``R``
    select translate/rotate/scale gizmo mode. Target the viewport explicitly
    with ``class_name="Natron::Viewport3D"`` when it may not have focus.
    """
    QtCore, QtGui, QtWidgets = _qt()
    mod = _modifiers(modifiers)
    code = _key_code(key)
    target_widget = None
    target_info = None
    match_count = 1
    if text or object_name or class_name:
        target_widget, target_info, _point, match_count = _resolve_widget(
            text=text, object_name=object_name, class_name=class_name, index=index)
    else:
        app = QtWidgets.QApplication.instance()
        target_widget = app.focusWidget() if app is not None else None
        if target_widget is None and app is not None:
            target_widget = app.activeWindow()
        if target_widget is None:
            raise KeyError("no focused widget; pass class_name/text to choose a target")
        target_info = _widget_info(target_widget)
    result = {
        "dispatched": False,
        "dry_run": bool(dry_run),
        "key": str(key),
        "modifiers": [str(m) for m in (modifiers or [])],
        "matches": match_count,
        "target": target_info,
    }
    if dry_run:
        result["note"] = "dry_run: no key event sent"
        return result
    text_value = str(key) if len(str(key)) == 1 else ""
    try:
        target_widget.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)
        press = QtGui.QKeyEvent(QtCore.QEvent.KeyPress, code, mod, text_value)
        release = QtGui.QKeyEvent(QtCore.QEvent.KeyRelease, code, mod, text_value)
        QtWidgets.QApplication.sendEvent(target_widget, press)
        QtWidgets.QApplication.sendEvent(target_widget, release)
        result["dispatched"] = True
        result["note"] = "key events sent"
    except Exception as exc:
        result["error"] = "%s: %s" % (type(exc).__name__, exc)
    return result


def _button(name: str) -> Any:
    QtCore, _QtGui, _QtWidgets = _qt()
    key = (name or "left").strip().lower()
    mapping = {
        "left": "LeftButton",
        "right": "RightButton",
        "middle": "MiddleButton",
    }
    if key not in mapping:
        raise ValueError("button must be one of: left, right, middle")
    return _enum("MouseButton", mapping[key])


def _modifiers(names: Iterable[str] | None) -> Any:
    QtCore, _QtGui, _QtWidgets = _qt()
    value = _enum("KeyboardModifier", "NoModifier")
    mapping = {
        "shift": "ShiftModifier",
        "ctrl": "ControlModifier",
        "control": "ControlModifier",
        "alt": "AltModifier",
        "meta": "MetaModifier",
    }
    for name in names or []:
        key = str(name).strip().lower()
        if key not in mapping:
            raise ValueError("modifiers must be among: shift, ctrl, alt, meta")
        value |= _enum("KeyboardModifier", mapping[key])
    return value


def gui_click(x: int | None = None, y: int | None = None,
              text: str | None = None, object_name: str | None = None,
              class_name: str | None = None, action: str | None = None,
              menu: str | None = None, index: int = 0,
              button: str = "left", clicks: int = 1,
              modifiers: Iterable[str] | None = None,
              offset: Iterable[int] | None = None,
              dry_run: bool = False) -> dict[str, Any]:
    """Synthesize a mouse click on a Natron GUI widget.

    Target resolution, in priority order:

    * ``action`` — label of an item in a currently visible menu (open the menu
      with a previous click first); ``menu`` optionally narrows by menu label.
    * ``x``/``y`` — global screen pixel coordinates (as returned by
      ``gui_widgets``).
    * ``text`` / ``object_name`` / ``class_name`` — visible widget selector;
      ``index`` picks among duplicates.

    ``click`` supports left/right/middle, single/double click, keyboard
    modifiers, and a pixel ``offset`` from the resolved center. The event is
    queued on the Qt main loop (one turn) so a click that opens a modal dialog
    cannot wedge the bridge; call ``gui_widgets`` afterwards to observe.
    """
    QtCore, _QtGui, _QtWidgets = _qt()
    mod = _modifiers(modifiers)
    btn = _button(button)
    count = max(1, min(int(clicks), 3))
    dx = dy = 0
    if offset:
        values = list(offset)
        if len(values) != 2:
            raise ValueError("offset must be [dx, dy]")
        dx, dy = int(values[0]), int(values[1])

    target_widget = None
    target_info: dict[str, Any] | None = None
    matched_action: dict[str, Any] | None = None
    match_count = 1

    if action:
        menu_widget, _unused, action_info, match_count = _resolve_action(
            action, menu=menu, index=index)
        point = QtCore.QPoint(int(action_info["center"][0]) + dx,
                              int(action_info["center"][1]) + dy)
        target_widget = menu_widget
        target_info = _widget_info(menu_widget)
        matched_action = action_info
        hit_widget = menu_widget
    elif x is not None or y is not None:
        if x is None or y is None:
            raise ValueError("pass both x and y (global screen pixels)")
        point = QtCore.QPoint(int(x) + dx, int(y) + dy)
        hit_widget = _hit_test(point)
    else:
        target_widget, target_info, selector_point, match_count = _resolve_widget(
            text=text, object_name=object_name, class_name=class_name, index=index)
        point = QtCore.QPoint(int(selector_point.x()) + dx,
                              int(selector_point.y()) + dy)
        hit_widget = _hit_test(point) or target_widget
        if hit_widget is not target_widget and target_widget is not None:
            try:
                if not target_widget.isAncestorOf(hit_widget):
                    hit_widget = target_widget
            except Exception:
                hit_widget = target_widget
    if not _alive(hit_widget):
        hit_widget = target_widget if _alive(target_widget) else None
    if hit_widget is None:
        raise KeyError(
            f"nothing is under screen point ({point.x()}, {point.y()}); "
            "call gui_widgets for current geometry"
        )
    hit_info = _widget_info(hit_widget)

    result: dict[str, Any] = {
        "dispatched": False,
        "dry_run": bool(dry_run),
        "position": [int(point.x()), int(point.y())],
        "button": (button or "left").lower(),
        "clicks": count,
        "modifiers": [str(m) for m in (modifiers or [])],
        "matches": match_count,
        "target": target_info,
        "hit": hit_info,
    }
    if matched_action is not None:
        result["action"] = matched_action

    if dry_run:
        result["note"] = "dry_run: target resolved, no event sent"
        return result

    def _deliver() -> None:
        try:
            _send_click(hit_widget, point, btn, count, mod)
        except Exception:
            pass
        finally:
            try:
                _pending.remove(_deliver)
            except ValueError:
                pass

    _pending.append(_deliver)
    QtCore.QTimer.singleShot(0, _deliver)
    result["dispatched"] = True
    result["async"] = True
    result["note"] = ("Qt mouse event queued on the main loop; allow one event-loop turn "
                      "and call gui_widgets to verify the result")
    return result
