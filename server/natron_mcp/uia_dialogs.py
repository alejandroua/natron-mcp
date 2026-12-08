"""Windows UI Automation access to Natron dialogs from outside the host.

This is the fallback for dialogs that wedge the bridge: a Python-initiated
modal holds the GIL, so no code inside Natron can inspect it. UIA talks to the
Qt accessibility tree through the OS, which lets us read labels and invoke
specific buttons/checkboxes without focus and without native child HWNDs.

Windows only. ``comtypes`` is imported lazily; when it (or UIAutomation) is
unavailable every entry point degrades to ``supported=False`` and the old
WM_CLOSE / Return / Escape path in ``modal_windows`` still works.

Threading: COM is initialized per calling thread and the UIA client is cached
in thread-local storage. The server's watchdog thread and tool threads each
get their own apartment.
"""
from __future__ import annotations

import sys
import threading
from typing import Any

_IS_WIN = sys.platform.startswith("win")
_tls = threading.local()
_module_lock = threading.Lock()
_uia_module: Any = None


def _load_module() -> Any:
    global _uia_module
    if _uia_module is not None:
        return _uia_module
    with _module_lock:
        if _uia_module is not None:
            return _uia_module
        import comtypes.client  # noqa: F401
        try:
            comtypes.client.GetModule("UIAutomationCore.dll")
        except Exception:
            comtypes.client.GetModule("UIAutomationClient.dll")
        from comtypes.gen import UIAutomationClient as UIA  # noqa: F401
        _uia_module = UIA
    return _uia_module


def _uia():
    if not _IS_WIN:
        raise RuntimeError("UI Automation is Windows-only")
    cached = getattr(_tls, "uia", None)
    if cached is not None:
        return cached
    import comtypes
    UIA = _load_module()
    try:
        comtypes.CoInitialize()
    except Exception:
        pass
    client = comtypes.client.CreateObject(UIA.CUIAutomation,
                                         interface=UIA.IUIAutomation)
    _tls.uia = client
    return client


def supported() -> bool:
    if not _IS_WIN:
        return False
    try:
        _uia()
        return True
    except Exception:
        return False


_CONTROL_TYPE_IDS = {
    "Button": "UIA_ButtonControlTypeId",
    "Calendar": "UIA_CalendarControlTypeId",
    "CheckBox": "UIA_CheckBoxControlTypeId",
    "ComboBox": "UIA_ComboBoxControlTypeId",
    "Edit": "UIA_EditControlTypeId",
    "Hyperlink": "UIA_HyperlinkControlTypeId",
    "Image": "UIA_ImageControlTypeId",
    "ListItem": "UIA_ListItemControlTypeId",
    "Menu": "UIA_MenuControlTypeId",
    "MenuBar": "UIA_MenuBarControlTypeId",
    "MenuItem": "UIA_MenuItemControlTypeId",
    "ProgressBar": "UIA_ProgressBarControlTypeId",
    "RadioButton": "UIA_RadioButtonControlTypeId",
    "ScrollBar": "UIA_ScrollBarControlTypeId",
    "Slider": "UIA_SliderControlTypeId",
    "Spinner": "UIA_SpinnerControlTypeId",
    "StatusBar": "UIA_StatusBarControlTypeId",
    "Tab": "UIA_TabControlTypeId",
    "TabItem": "UIA_TabItemControlTypeId",
    "Text": "UIA_TextControlTypeId",
    "ToolBar": "UIA_ToolBarControlTypeId",
    "ToolTip": "UIA_ToolTipControlTypeId",
    "Tree": "UIA_TreeControlTypeId",
    "TreeItem": "UIA_TreeItemControlTypeId",
    "Window": "UIA_WindowControlTypeId",
    "Document": "UIA_DocumentControlTypeId",
    "Group": "UIA_GroupControlTypeId",
    "Pane": "UIA_PaneControlTypeId",
    "TitleBar": "UIA_TitleBarControlTypeId",
}

_INVOKE_PATTERN = "UIA_InvokePatternId"
_TOGGLE_PATTERN = "UIA_TogglePatternId"
_VALUE_PATTERN = "UIA_ValuePatternId"
_SELECTION_ITEM_PATTERN = "UIA_SelectionItemPatternId"
_LEGACY_PATTERN = "UIA_LegacyIAccessiblePatternId"

_PATTERN_INTERFACES = {
    _INVOKE_PATTERN: "IUIAutomationInvokePattern",
    _TOGGLE_PATTERN: "IUIAutomationTogglePattern",
    _VALUE_PATTERN: "IUIAutomationValuePattern",
    _SELECTION_ITEM_PATTERN: "IUIAutomationSelectionItemPattern",
    _LEGACY_PATTERN: "IUIAutomationLegacyIAccessiblePattern",
}


def _control_type_name(element: Any) -> str:
    try:
        UIA = _load_module()
        value = int(element.CurrentControlType)
    except Exception:
        return ""
    for name, const in _CONTROL_TYPE_IDS.items():
        try:
            if int(getattr(UIA, const)) == value:
                return name
        except Exception:
            continue
    return str(value)


def _rect(element: Any) -> dict[str, int] | None:
    try:
        r = element.CurrentBoundingRectangle
        return {"x": int(r.left), "y": int(r.top),
                "w": int(r.right - r.left), "h": int(r.bottom - r.top)}
    except Exception:
        return None


def _pattern(element: Any, name: str) -> Any:
    try:
        import ctypes
        UIA = _load_module()
        raw = element.GetCurrentPattern(int(getattr(UIA, name)))
        if raw is None:
            return None
        try:
            if not raw:
                return None
        except Exception:
            pass
        iface = _PATTERN_INTERFACES.get(name)
        if iface:
            return ctypes.cast(raw, ctypes.POINTER(getattr(UIA, iface)))
        return raw
    except Exception:
        return None


def _toggle_state(element: Any) -> bool | None:
    pattern = _pattern(element, _TOGGLE_PATTERN)
    if pattern is None:
        return None
    try:
        return bool(pattern.CurrentToggleState)
    except Exception:
        return None


def _value(element: Any) -> str | None:
    pattern = _pattern(element, _VALUE_PATTERN)
    if pattern is None:
        return None
    try:
        return str(pattern.CurrentValue)
    except Exception:
        return None


def _element_info(element: Any, include_text: bool = False) -> dict[str, Any]:
    info: dict[str, Any] = {
        "name": _safe(element, "CurrentName"),
        "automation_id": _safe(element, "CurrentAutomationId"),
        "class_name": _safe(element, "CurrentClassName"),
        "control_type": _control_type_name(element),
        "enabled": bool(_safe(element, "CurrentIsEnabled", False)),
        "offscreen": bool(_safe(element, "CurrentIsOffscreen", False)),
        "focused": bool(_safe(element, "CurrentHasKeyboardFocus", False)),
    }
    rect = _rect(element)
    if rect:
        info["rect"] = rect
        info["center"] = [rect["x"] + rect["w"] // 2, rect["y"] + rect["h"] // 2]
    if include_text:
        value = _value(element)
        if value is not None:
            info["value"] = value
        state = _toggle_state(element)
        if state is not None:
            info["checked"] = state
    return info


def _safe(element: Any, attr: str, default: Any = "") -> Any:
    try:
        value = getattr(element, attr)
        return default if value is None else value
    except Exception:
        return default


def _descendants(element: Any, limit: int = 800) -> list[Any]:
    try:
        uia = _uia()
        UIA = _load_module()
        condition = uia.CreateTrueCondition()
        found = element.FindAll(int(UIA.TreeScope_Descendants), condition)
    except Exception:
        return []
    out: list[Any] = []
    if found is None:
        return out
    try:
        n = int(found.Length)
    except Exception:
        return out
    for i in range(min(n, limit)):
        try:
            out.append(found.GetElement(i))
        except Exception:
            continue
    return out


def inspect_window(hwnd: int, limit: int = 800) -> dict[str, Any]:
    """Read a dialog's UIA element tree: text, buttons, checkboxes, edits."""
    uia = _uia()
    element = uia.ElementFromHandle(int(hwnd))
    root = _element_info(element)
    texts: list[str] = []
    controls: list[dict[str, Any]] = []
    for child in _descendants(element, limit=limit):
        info = _element_info(child, include_text=True)
        ctype = info.get("control_type", "")
        if ctype in ("Text", "Document") and info.get("name"):
            if info["name"] not in texts:
                texts.append(info["name"])
        if ctype in ("Button", "CheckBox", "Edit", "ComboBox", "RadioButton",
                     "ListItem", "TabItem", "MenuItem", "Hyperlink"):
            controls.append(info)
    root["texts"] = texts[:40]
    root["controls"] = controls[:200]
    root["buttons"] = [c for c in controls if c.get("control_type") == "Button" and
                       (c.get("class_name") or c.get("automation_id"))]
    root["checkboxes"] = [c for c in controls if c.get("control_type") == "CheckBox"]
    return root


def inspect_hwnds(hwnds: list[int], limit: int = 800) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for hwnd in hwnds:
        try:
            out.append(inspect_window(hwnd, limit=limit))
        except Exception as exc:
            out.append({"hwnd": int(hwnd), "error": "%s: %s" % (type(exc).__name__, exc)})
    return out


def inspect_pid(pid: int, title_sub: str | None = None,
                limit: int = 800) -> dict[str, Any]:
    """Inspect all captioned top-level windows of a process via UIA."""
    if not _IS_WIN:
        return {"supported": False, "windows": [],
                "note": "UI Automation is Windows-only"}
    from .modal_windows import dialog_candidates

    cands = dialog_candidates(int(pid))
    if title_sub:
        t = title_sub.lower()
        cands = [w for w in cands if t in w["title"].lower()]
    out: list[dict[str, Any]] = []
    for w in cands:
        try:
            info = inspect_window(w["hwnd"], limit=limit)
            info["hwnd"] = w["hwnd"]
            out.append(info)
        except Exception as exc:
            out.append({"hwnd": w["hwnd"], "title": w["title"],
                        "error": "%s: %s" % (type(exc).__name__, exc)})
    return {"supported": True, "pid": int(pid), "count": len(out), "windows": out}


def _score(candidate: str, wanted: str) -> int:
    c = (candidate or "").strip().lower().replace("&", "")
    w = (wanted or "").strip().lower().replace("&", "")
    if not c or not w:
        return 0
    if c == w:
        return 6
    if c.startswith(w):
        return 5
    if w in c:
        return 4
    return 0


_ACTION_TEXTS = {
    "accept": ("yes", "ok", "save", "apply", "open", "continue", "restore", "retry"),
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


def _pick_button(buttons: list[dict[str, Any]], action: str,
                 wanted: str | None) -> dict[str, Any] | None:
    best = None
    best_score = 0
    candidates = _ACTION_TEXTS.get(action, ())
    for button in buttons:
        if not button.get("enabled") or button.get("offscreen"):
            continue
        # Skip title-bar chrome (Close/System) exposed as nameless-class buttons;
        # real dialog buttons are QPushButton/QToolButton or native Button.
        if not button.get("class_name") and not button.get("automation_id"):
            continue
        name = button.get("name", "")
        aid = button.get("automation_id", "")
        cls = button.get("class_name", "")
        if action in ("accept", "save", "ok", "yes") and any(
                bad in name.lower() for bad in ("discard", "don't save", "dont save", "not save")):
            continue
        score = 0
        if wanted:
            score = max(_score(name, wanted), _score(aid, wanted), _score(cls, wanted))
        else:
            for rank, key in enumerate(candidates):
                hit = max(_score(name, key), _score(aid, key))
                if hit:
                    score = max(score, hit * 10 - rank)
        if score > best_score:
            best, best_score = button, score
    return best


def _find_element_by_info(root: Any, info: dict[str, Any], limit: int = 800) -> Any:
    """Re-find the live UIA element for a control info dict."""
    target_name = info.get("name", "")
    target_aid = info.get("automation_id", "")
    target_type = info.get("control_type", "")
    for child in _descendants(root, limit=limit):
        try:
            if target_type and _control_type_name(child) != target_type:
                continue
            if target_aid and _safe(child, "CurrentAutomationId") != target_aid:
                continue
            if target_name and _safe(child, "CurrentName") != target_name:
                continue
            return child
        except Exception:
            continue
    return None


def _invoke(element: Any) -> str | None:
    pattern = _pattern(element, _INVOKE_PATTERN)
    if pattern is not None:
        try:
            pattern.Invoke()
            return "uia_invoke"
        except Exception:
            pass
    pattern = _pattern(element, _LEGACY_PATTERN)
    if pattern is not None:
        try:
            pattern.DoDefaultAction()
            return "uia_legacy_default"
        except Exception:
            pass
    pattern = _pattern(element, _SELECTION_ITEM_PATTERN)
    if pattern is not None:
        try:
            pattern.Select()
            return "uia_select"
        except Exception:
            pass
    return None


def _toggle(element: Any, desired: bool) -> str | None:
    state = _toggle_state(element)
    if state is not None and bool(state) == bool(desired):
        return "uia_already"
    pattern = _pattern(element, _TOGGLE_PATTERN)
    if pattern is None:
        return None
    try:
        pattern.Toggle()
        return "uia_toggle"
    except Exception:
        return None


def answer_window(hwnd: int, action: str = "accept", button: str | None = None,
                  checkbox: str | None = None, checkbox_state: bool = True,
                  dry_run: bool = False, limit: int = 800) -> dict[str, Any]:
    """Answer one dialog by UIA; returns found=False when no button matched."""
    uia = _uia()
    root = uia.ElementFromHandle(int(hwnd))
    info = inspect_window(hwnd, limit=limit)
    key = (action or "accept").strip().lower()
    chosen = _pick_button(info.get("buttons", []), key, button or None)
    cb_info = None
    if checkbox:
        needle = checkbox.lower()
        for item in info.get("checkboxes", []):
            if needle in (item.get("name") or "").lower() or \
               needle == (item.get("automation_id") or "").lower():
                cb_info = item
                break
    if chosen is None and cb_info is None:
        return {"answered": False, "found": False, "window": info.get("name"),
                "uia_supported": True, "button": None, "checkbox": None}
    result: dict[str, Any] = {
        "answered": False,
        "found": True,
        "uia_supported": True,
        "window": info.get("name"),
        "button": chosen,
        "checkbox": cb_info,
        "dry_run": bool(dry_run),
    }
    if dry_run:
        result["method"] = "uia_invoke" if chosen is not None else "uia_toggle"
        return result

    if cb_info is not None:
        element = _find_element_by_info(root, cb_info, limit=limit)
        if element is not None:
            method = _toggle(element, bool(checkbox_state))
            if method:
                result["checkbox_method"] = method

    if chosen is not None:
        element = _find_element_by_info(root, chosen, limit=limit)
        if element is None:
            result["error"] = "button element disappeared"
        else:
            method = _invoke(element)
            if method:
                result["answered"] = True
                result["method"] = method
            else:
                result["error"] = "no invokable UIA pattern on button"

    return result


def answer_pid(pid: int, action: str = "accept", title_sub: str | None = None,
               button: str | None = None, checkbox: str | None = None,
               checkbox_state: bool = True, index: int = 0,
               dry_run: bool = False) -> dict[str, Any]:
    """Find a dialog window of ``pid`` and answer it through UIA."""
    if not _IS_WIN:
        return {"answered": False, "found": False, "supported": False,
                "note": "UI Automation is Windows-only"}
    from .modal_windows import dialog_candidates

    cands = dialog_candidates(int(pid))
    if title_sub:
        t = title_sub.lower()
        cands = [w for w in cands if t in w["title"].lower()]
    if not cands:
        return {"answered": False, "found": False, "supported": True,
                "modal_active": False}
    idx = max(0, int(index))
    if idx >= len(cands):
        return {"answered": False, "found": False, "supported": True,
                "windows": [w["title"] for w in cands],
                "error": "dialog index out of range"}
    target = cands[idx]
    result = answer_window(target["hwnd"], action, button, checkbox,
                           checkbox_state, dry_run=dry_run)
    result["window_hwnd"] = target["hwnd"]
    result["window"] = result.get("window") or target["title"]
    return result
