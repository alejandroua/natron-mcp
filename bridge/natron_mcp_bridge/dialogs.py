"""Rich inspection and answering of Natron GUI dialogs (in-host).

The Fortran-era bug in modal automation is guessing what a dialog says. This
module reads QDialog / QMessageBox contents (text, informative text, detailed
text, button roles, checkboxes, inputs) and answers by semantic role
(accept/reject/save/discard/...) or by explicit button text.

It runs on Natron's main thread, so it can only answer dialogs while Python
code is executing. A modal dialog opened by *Python* (a script-triggered file
dialog, a Python-initiated QMessageBox.exec) holds the GIL across the call:
no Python runs inside the host and this module cannot help. For those, the
server's OS-level fallback (Windows: WM_CLOSE / BM_CLICK / Return / Escape)
is the only path; see ``modal_windows.py``.
"""
from __future__ import annotations

from typing import Any

from .gui_input import _alive, _app, _clean, _qt, _rect_info, _score


def _role_name(dialog: Any, button: Any) -> str:
    try:
        from PySide6.QtWidgets import QMessageBox
    except ImportError:
        from PySide2.QtWidgets import QMessageBox  # type: ignore
    if not isinstance(dialog, QMessageBox):
        return ""
    try:
        role = dialog.buttonRole(button)
        return str(getattr(role, "name", None) or role).split(".")[-1]
    except Exception:
        return ""


def _standard_name(dialog: Any, button: Any) -> str:
    try:
        from PySide6.QtWidgets import QMessageBox
    except ImportError:
        from PySide2.QtWidgets import QMessageBox  # type: ignore
    if not isinstance(dialog, QMessageBox):
        return ""
    try:
        std = dialog.standardButton(button)
        return str(getattr(std, "name", None) or std).split(".")[-1]
    except Exception:
        return ""


def _button_info(dialog: Any, button: Any, index: int) -> dict[str, Any]:
    _QtCore, _QtGui, QtWidgets = _qt()
    info: dict[str, Any] = {
        "index": index,
        "class": button.metaObject().className(),
        "object_name": _clean(button.objectName()),
        "text": _clean(button.text()),
        "enabled": bool(button.isEnabled()),
        "visible": bool(button.isVisible()),
        "checkable": bool(button.isCheckable()),
        "checked": bool(button.isChecked()) if button.isCheckable() else False,
        "role": _role_name(dialog, button),
        "standard_button": _standard_name(dialog, button),
    }
    if isinstance(button, QtWidgets.QPushButton):
        info["default"] = bool(button.isDefault())
        info["auto_default"] = bool(button.autoDefault())
    try:
        info.update(_rect_info(button, button.rect()))
    except Exception:
        pass
    return info


def _checkbox_info(box: Any, index: int) -> dict[str, Any]:
    return {
        "index": index,
        "class": box.metaObject().className(),
        "object_name": _clean(box.objectName()),
        "text": _clean(box.text()),
        "checked": bool(box.isChecked()),
        "tristate": bool(box.isTristate()),
        "enabled": bool(box.isEnabled()),
        "visible": bool(box.isVisible()),
    }


def _dialog_texts(dialog: Any) -> dict[str, Any]:
    QtCore, _QtGui, QtWidgets = _qt()
    out: dict[str, Any] = {
        "title": _clean(dialog.windowTitle()),
        "text": "",
        "informative_text": "",
        "detailed_text": "",
        "labels": [],
    }
    if isinstance(dialog, QtWidgets.QMessageBox):
        for key, fn_name in (("text", "text"),
                            ("informative_text", "informativeText"),
                            ("detailed_text", "detailedText")):
            try:
                out[key] = _clean(getattr(dialog, fn_name)())
            except Exception:
                pass
        try:
            icon = dialog.icon()
            out["icon"] = str(getattr(icon, "name", None) or icon).split(".")[-1]
        except Exception:
            pass
    else:
        labels: list[str] = []
        for label in dialog.findChildren(QtWidgets.QLabel):
            try:
                if label.isVisible():
                    text = _clean(label.text())
                    if text and text not in labels:
                        labels.append(text)
            except Exception:
                continue
        out["labels"] = labels[:20]
        out["text"] = labels[0] if labels else ""
    if isinstance(dialog, QtWidgets.QFileDialog):
        try:
            out["selected_files"] = list(dialog.selectedFiles())
            out["directory"] = dialog.directory().absolutePath()
            out["name_filter"] = dialog.selectedNameFilter()
        except Exception:
            pass
    if isinstance(dialog, QtWidgets.QInputDialog):
        for key, fn_name in (("label", "labelText"), ("text_value", "textValue"),
                            ("int_value", "intValue"), ("double_value", "doubleValue")):
            try:
                out[key] = getattr(dialog, fn_name)()
            except Exception:
                pass
    return out


def _inputs_info(dialog: Any) -> list[dict[str, Any]]:
    _QtCore, _QtGui, QtWidgets = _qt()
    out: list[dict[str, Any]] = []
    for edit in dialog.findChildren(QtWidgets.QLineEdit):
        try:
            if not edit.isVisible():
                continue
            out.append({"class": edit.metaObject().className(),
                        "object_name": _clean(edit.objectName()),
                        "text": _clean(edit.text()),
                        "placeholder": _clean(edit.placeholderText()),
                        "read_only": bool(edit.isReadOnly())})
        except Exception:
            continue
    for combo in dialog.findChildren(QtWidgets.QComboBox):
        try:
            if not combo.isVisible():
                continue
            out.append({"class": combo.metaObject().className(),
                        "object_name": _clean(combo.objectName()),
                        "current_text": _clean(combo.currentText()),
                        "items": [_clean(combo.itemText(i)) for i in range(combo.count())][:30]})
        except Exception:
            continue
    for spin in dialog.findChildren(QtWidgets.QAbstractSpinBox):
        try:
            if not spin.isVisible():
                continue
            out.append({"class": spin.metaObject().className(),
                        "object_name": _clean(spin.objectName()),
                        "text": _clean(spin.text())})
        except Exception:
            continue
    for edit in dialog.findChildren(QtWidgets.QTextEdit):
        try:
            if not edit.isVisible():
                continue
            out.append({"class": edit.metaObject().className(),
                        "object_name": _clean(edit.objectName()),
                        "text": _clean(edit.toPlainText(), 500)})
        except Exception:
            continue
    for edit in dialog.findChildren(QtWidgets.QPlainTextEdit):
        try:
            if not edit.isVisible():
                continue
            out.append({"class": edit.metaObject().className(),
                        "object_name": _clean(edit.objectName()),
                        "text": _clean(edit.toPlainText(), 500)})
        except Exception:
            continue
    return out[:40]


def _dialog_info(dialog: Any, index: int, active: bool) -> dict[str, Any]:
    _QtCore, _QtGui, QtWidgets = _qt()
    info: dict[str, Any] = {
        "index": index,
        "id": hex(id(dialog)),
        "class": dialog.metaObject().className(),
        "object_name": _clean(dialog.objectName()),
        "visible": bool(dialog.isVisible()),
        "enabled": bool(dialog.isEnabled()),
        "modal": bool(dialog.isModal()),
        "active": bool(active),
    }
    info.update(_dialog_texts(dialog))
    try:
        info.update(_rect_info(dialog, dialog.rect()))
    except Exception:
        pass
    buttons = []
    for button in dialog.findChildren(QtWidgets.QAbstractButton):
        try:
            if not button.isVisible():
                continue
            if isinstance(button, (QtWidgets.QCheckBox, QtWidgets.QRadioButton)):
                continue
            buttons.append(_button_info(dialog, button, len(buttons)))
        except Exception:
            continue
    info["buttons"] = buttons
    checkboxes = []
    for box in dialog.findChildren(QtWidgets.QCheckBox):
        try:
            if _alive(box):
                checkboxes.append(_checkbox_info(box, len(checkboxes)))
        except Exception:
            continue
    info["checkboxes"] = checkboxes
    inputs = _inputs_info(dialog)
    if inputs:
        info["inputs"] = inputs
    try:
        default = dialog.defaultButton() if hasattr(dialog, "defaultButton") else None
        if default is not None:
            info["default_button"] = _clean(default.text())
    except Exception:
        pass
    return info


def _entries() -> list[tuple[Any, dict[str, Any]]]:
    app = _app()
    QtCore, _QtGui, QtWidgets = _qt()
    try:
        active = app.activeModalWidget()
    except Exception:
        active = None
    found: list[tuple[Any, dict[str, Any], int]] = []
    for widget in app.topLevelWidgets():
        try:
            if not _alive(widget) or not widget.isVisible():
                continue
            is_dialog = isinstance(widget, QtWidgets.QDialog)
            if not is_dialog and not widget.isModal() and widget is not active:
                continue
            if widget is active:
                order = 0
            else:
                order = 1
            found.append((widget, {}, order))
        except Exception:
            continue
    # Active modal first, then titled dialogs, then the rest.
    found.sort(key=lambda e: (e[2], not bool(e[0].windowTitle()),
                              _clean(e[0].windowTitle())))
    out: list[tuple[Any, dict[str, Any]]] = []
    for widget, _info, _order in found:
        try:
            out.append((widget, _dialog_info(widget, len(out), widget is active)))
        except Exception:
            continue
    return out


def list_dialogs() -> dict[str, Any]:
    """Everything visible that looks like a dialog, with rich contents."""
    _app()  # fail clearly in headless mode
    entries = _entries()
    active = next((info["index"] for _w, info in entries if info.get("active")), None)
    return {
        "available": True,
        "count": len(entries),
        "active": active,
        "dialogs": [info for _w, info in entries],
        "note": "answer with session_dialog_answer(action=... or button=...).",
    }


def _resolve_dialog(title: str | None, index: int) -> tuple[Any, dict[str, Any], int]:
    entries = _entries()
    if not entries:
        raise KeyError("no visible dialog in this Natron session")
    if title:
        needle = title.lower()
        matches = []
        for widget, info in entries:
            blob = " ".join([
                info.get("title", ""), info.get("text", ""),
                info.get("informative_text", ""), info.get("detailed_text", ""),
                *info.get("labels", []),
            ]).lower()
            if needle in blob:
                matches.append((widget, info))
        if not matches:
            raise KeyError(
                "no dialog matched %r; visible titles: %s"
                % (title, [info.get("title") for _w, info in entries])
            )
        entries = matches
    idx = max(0, int(index))
    if idx >= len(entries):
        raise IndexError(f"only {len(entries)} matching dialog(s); index {idx} out of range")
    widget, info = entries[idx]
    return widget, info, len(entries)


_ACTION_TEXTS = {
    "accept": ("yes", "ok", "save", "apply", "open", "accept", "continue", "restore", "retry"),
    "reject": ("no", "cancel", "close", "discard", "abort", "quit", "reject"),
    "save": ("save", "yes", "ok", "apply"),
    "discard": ("discard", "don't save", "dont save", "no", "reject"),
    "cancel": ("cancel", "close", "no"),
    "close": ("close", "ok", "cancel"),
    "ok": ("ok", "yes", "save", "apply"),
    "yes": ("yes", "ok", "save", "apply"),
    "no": ("no", "discard", "cancel"),
    "retry": ("retry",),
    "ignore": ("ignore",),
    "reset": ("reset",),
    "help": ("help",),
}
_ACCEPT_ROLES = {"AcceptRole", "YesRole", "ApplyRole"}
_REJECT_ROLES = {"RejectRole", "NoRole", "CancelRole", "DestructiveRole"}
_ACCEPT_STANDARD = {"Yes", "Ok", "Save", "Apply", "Open", "Retry", "RestoreDefaults"}
_REJECT_STANDARD = {"No", "Cancel", "Discard", "Close", "Abort", "Ignore"}


def _button_score(info: dict[str, Any], action: str, wanted: str | None) -> int:
    text = (info.get("text") or "").lower()
    standard = (info.get("standard_button") or "").lower()
    role = (info.get("role") or "").lower()
    object_name = (info.get("object_name") or "").lower()
    if wanted:
        w = wanted.lower()
        scores = [
            6 if text == w else 0,
            5 if standard == w else 0,
            5 if role == w else 0,
            4 if text.startswith(w) else 0,
            4 if object_name == w else 0,
            3 if w in text else 0,
            3 if w in object_name else 0,
        ]
        return max(scores)
    candidates = _ACTION_TEXTS.get(action)
    if not candidates:
        return 0
    if action in ("accept", "save", "ok", "yes") and any(
            bad in text for bad in ("discard", "don't save", "dont save", "not save")):
        return 0
    score = 0
    for rank, candidate in enumerate(candidates):
        if text == candidate:
            score = max(score, 100 - rank)
        elif text.startswith(candidate):
            score = max(score, 80 - rank)
        elif candidate in text:
            score = max(score, 60 - rank)
    if action in ("accept", "save", "ok", "yes"):
        if info.get("standard_button") in _ACCEPT_STANDARD:
            score = max(score, 70)
        if info.get("role") in _ACCEPT_ROLES:
            score = max(score, 50)
        if info.get("default"):
            score = max(score, 40)
    elif action in ("reject", "no", "discard", "cancel", "close"):
        if info.get("standard_button") in _REJECT_STANDARD:
            score = max(score, 70)
        if info.get("role") in _REJECT_ROLES:
            score = max(score, 50)
    return score


def _resolve_button(info: dict[str, Any], action: str,
                    button: str | None) -> dict[str, Any] | None:
    best = None
    best_score = 0
    for item in info.get("buttons", []):
        score = _button_score(item, action, button)
        if score > best_score:
            best, best_score = item, score
    return best


def answer_dialog(action: str = "accept", button: str | None = None,
                  title: str | None = None, index: int = 0,
                  checkbox: str | None = None, checkbox_state: bool = True,
                  dry_run: bool = False) -> dict[str, Any]:
    """Answer a visible dialog by semantic action or exact button label."""
    key = (action or "accept").strip().lower()
    if button:
        key = "button"
    elif key not in _ACTION_TEXTS and key not in ("accept", "reject", "close", "button"):
        raise ValueError(
            "action must be one of: %s (or pass button=...)"
            % ", ".join(sorted(set(_ACTION_TEXTS) | {"accept", "reject", "close", "button"}))
        )
    _QtCore, _QtGui, QtWidgets = _qt()
    dialog, info, count = _resolve_dialog(title, index)
    result: dict[str, Any] = {
        "answered": False,
        "dry_run": bool(dry_run),
        "matches": count,
        "dialog": info,
    }

    if checkbox:
        boxes = info.get("checkboxes", [])
        match = None
        needle = checkbox.lower()
        for box in boxes:
            if needle in (box.get("text") or "").lower() or needle == (box.get("object_name") or "").lower():
                match = box
                break
        if match is None:
            raise KeyError("no checkbox matched %r; checkboxes: %s"
                           % (checkbox, [b.get("text") for b in boxes]))
        if not dry_run:
            widget_boxes = dialog.findChildren(QtWidgets.QCheckBox)
            target_box = None
            for widget in widget_boxes:
                try:
                    if (match.get("text") and _clean(widget.text()) == match["text"]) or \
                       (match.get("object_name") and widget.objectName() == match["object_name"]):
                        target_box = widget
                        break
                except Exception:
                    continue
            if target_box is None:
                raise KeyError("checkbox disappeared before it could be set")
            target_box.setChecked(bool(checkbox_state))
            result["checkbox"] = {"text": match.get("text"),
                                  "checked": bool(target_box.isChecked())}
        else:
            result["checkbox"] = {"text": match.get("text"),
                                  "checked": bool(checkbox_state)}

    chosen = _resolve_button(info, key, button)
    if chosen is not None:
        result["button"] = chosen
        if dry_run:
            result["method"] = "button"
            return result
        # Re-find the real widget by its text/role (the info dict is a copy).
        target = None
        for widget in dialog.findChildren(QtWidgets.QAbstractButton):
            try:
                if not widget.isVisible():
                    continue
                if _clean(widget.text()) == chosen.get("text") and \
                   widget.metaObject().className() == chosen.get("class"):
                    target = widget
                    break
            except Exception:
                continue
        if target is None:
            # Fall back to index among visible buttons.
            visible = []
            for widget in dialog.findChildren(QtWidgets.QAbstractButton):
                try:
                    if widget.isVisible():
                        visible.append(widget)
                except Exception:
                    continue
            idx = int(chosen.get("index", -1))
            target = visible[idx] if 0 <= idx < len(visible) else None
        if target is None:
            raise KeyError("button disappeared before it could be clicked")
        target.click()
        result["answered"] = True
        result["method"] = "button"
        return result

    if dry_run:
        result["method"] = key
        return result

    # No matching button: use the dialog's accept/reject/close verbs.
    if key in ("accept", "ok", "yes", "save", "apply", "retry"):
        fn = getattr(dialog, "accept", None)
        if callable(fn):
            result["method"] = "accept"
            fn()
        else:
            dialog.close()
            result["method"] = "close"
    elif key in ("reject", "no", "discard", "cancel", "abort", "quit"):
        fn = getattr(dialog, "reject", None)
        if callable(fn):
            result["method"] = "reject"
            fn()
        else:
            dialog.close()
            result["method"] = "close"
    else:  # close
        result["method"] = "close"
        dialog.close()
    result["answered"] = True
    return result
