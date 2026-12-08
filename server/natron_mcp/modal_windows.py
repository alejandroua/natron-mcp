"""OS-level modal dialog inspection/dismissal for Natron host processes.

Why this exists: when a Python-initiated modal dialog (e.g. Natron's
"Save changes?" on project reset, or a script-triggered file dialog) blocks
the host's main thread, NO Python code runs inside the host — not even timer
callbacks — so the in-host bridge cannot answer or self-heal. Detection and
dismissal must therefore happen from the MCP server process via window APIs.

Implementation: Win32 via ctypes (visible top-level windows of the host PID,
child button enumeration, WM_CLOSE / BM_CLICK). On non-Windows platforms this
module reports `supported=False` and callers degrade gracefully (in-host
bridge ops still cover most cases there).
"""
from __future__ import annotations

import ctypes
import sys
from typing import Any

WM_CLOSE = 0x0010
BM_CLICK = 0x00F5
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
VK_RETURN = 0x0D
VK_ESCAPE = 0x1B

_IS_WIN = sys.platform.startswith("win")
if _IS_WIN:
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetWindow.restype = wintypes.HWND
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    EnumChildProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def supported() -> bool:
    return _IS_WIN


def _window_text(hwnd: int) -> str:
    n = user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _class_name(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def _rect(hwnd: int) -> dict[str, int] | None:
    class RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                    ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

    rc = RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rc)):
        return None
    return {"w": rc.right - rc.left, "h": rc.bottom - rc.top}


def _child_buttons(hwnd: int) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []

    @EnumChildProc
    def cb(child, _lparam):  # noqa: N803
        if user32.IsWindowVisible(child):
            text = _window_text(child)
            cls = _class_name(child)
            out.append({"hwnd": child, "text": text, "class": cls})
        return True

    user32.EnumChildWindows(hwnd, cb, None)
    return out


def list_windows(pid: int) -> list[dict[str, Any]]:
    """Visible top-level windows belonging to pid (dialog candidates)."""
    if not _IS_WIN or not pid:
        return []
    found: list[dict[str, Any]] = []

    @EnumWindowsProc
    def cb(hwnd, _lparam):  # noqa: N803
        owner = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value != pid or not user32.IsWindowVisible(hwnd):
            return True
        text = _window_text(hwnd)
        cls = _class_name(hwnd)
        r = _rect(hwnd)
        if not text and not (r and r["w"] > 0 and r["h"] > 0):
            return True
        found.append({
            "hwnd": hwnd,
            "title": text,
            "class": cls,
            "size": r,
            "visible": True,
            "owner": user32.GetWindow(hwnd, 4),  # GW_OWNER
            "buttons": [b["text"] for b in _child_buttons(hwnd) if b["text"]],
        })
        return True

    user32.EnumWindows(cb, None)
    return found


def _area(win: dict[str, Any]) -> int:
    s = win.get("size") or {}
    return int(s.get("w", 0)) * int(s.get("h", 0))


def _is_main_window(win: dict[str, Any]) -> bool:
    """The Natron main window: unowned (dialogs get an owner) and the largest.

    Size alone is not enough: Natron's main window is only ~600x600 during
    start-up, well under a "big window" threshold, and treating it as a dialog
    made the watchdog WM_CLOSE the application.
    """
    return not win.get("owner") and _area(win) > 200 * 150


def _find_main_window(wins: list[dict[str, Any]]) -> dict[str, Any] | None:
    unowned = [w for w in wins if _is_main_window(w)]
    pool = unowned or [w for w in wins if w.get("visible")]
    if not pool:
        return None
    return max(pool, key=_area)


def dialog_candidates(pid: int) -> list[dict[str, Any]]:
    """Non-main visible captioned windows (likely dialogs), main window excluded."""
    wins = list_windows(pid)
    if not wins:
        return []
    main = _find_main_window(wins)
    main_hwnd = main["hwnd"] if main else None
    main_area = _area(main) if main else 0
    cands = [w for w in wins if w["hwnd"] != main_hwnd]
    # keep windows that look like dialogs: captioned, reasonably small, and
    # smaller than the main window (a dialog is never the biggest window)
    out = []
    for w in cands:
        if not w["title"]:
            continue
        if not (w.get("size") or {}).get("w", 0):
            continue
        if (w.get("size") or {}).get("w", 99999) >= 1200:
            continue
        if main_area and _area(w) >= main_area:
            continue
        out.append(w)
    return out


def modal_status(pid: int) -> dict[str, Any]:
    if not _IS_WIN:
        return {"supported": False, "modal_active": None, "note": "os-level modal tools are Windows-only"}
    cands = dialog_candidates(pid)
    out: dict[str, Any] = {
        "supported": True,
        "pid": pid,
        "modal_active": bool(cands),
        "windows": [{"title": w["title"], "class": w["class"],
                     "size": w.get("size"), "buttons": w["buttons"]} for w in cands],
    }
    try:
        from .uia_dialogs import inspect_hwnds, supported as uia_supported
        if uia_supported():
            out["uia_supported"] = True
            if cands:
                out["uia_windows"] = inspect_hwnds([w["hwnd"] for w in cands])
        else:
            out["uia_supported"] = False
    except Exception as exc:
        out["uia_supported"] = False
        out["uia_error"] = "%s: %s" % (type(exc).__name__, exc)
    return out


_ACTION_KEYS = {
    "discard": ("discard", "don't save", "dont save", "no"),
    "save": ("save", "yes"),
    "cancel": ("cancel",),
    "close": ("close", "ok", "dismiss"),
}


def _pick_window(cands: list[dict[str, Any]], title_sub: str | None) -> dict[str, Any] | None:
    if title_sub:
        t = title_sub.lower()
        for w in cands:
            if t in w["title"].lower():
                return w
        return None
    return cands[0] if len(cands) == 1 else None


def modal_dismiss(pid: int, action: str = "close", title_sub: str | None = None) -> dict[str, Any]:
    """Dismiss a dialog of the host process via window messages.

    WM_CLOSE on a QDialog triggers reject/cancel — safe, cross-process.
    BM_CLICK on child buttons is attempted for save/discard, though Qt hosts
    often render buttons without native child HWNDs (WM_CLOSE then applies).
    """
    if not _IS_WIN:
        return {"dismissed": False, "supported": False,
                "note": "os-level modal tools are Windows-only"}
    cands = dialog_candidates(pid)
    if not cands:
        return {"dismissed": False, "modal_active": False}
    target = _pick_window(cands, title_sub)
    if target is None:
        return {"dismissed": False, "modal_active": True,
                "windows": [w["title"] for w in cands],
                "note": "multiple dialog windows; pass title_sub to pick one"}
    if action in ("save", "discard"):
        keys = _ACTION_KEYS[action]
        for b in _child_buttons(target["hwnd"]):
            text = b["text"].replace("&", "").strip().lower()
            if not text:
                continue
            if action == "save" and any(bad in text for bad in ("discard", "don't", "dont")):
                continue
            if any(text == k or k in text for k in keys):
                if user32.PostMessageW(b["hwnd"], BM_CLICK, 0, 0):
                    return {"dismissed": True, "method": "button_click",
                            "button": b["text"], "window": target["title"]}
    # default/close/cancel/failed-button paths: close the dialog (== cancel)
    if user32.PostMessageW(target["hwnd"], WM_CLOSE, 0, 0):
        return {"dismissed": True, "method": "wm_close", "window": target["title"],
                "note": "WM_CLOSE acts as cancel/reject on most dialogs"}
    return {"dismissed": False, "error": "PostMessage failed"}


def _post_vk(hwnd: int, vk: int) -> bool:
    """Post a key down/up pair to a window (works without focus)."""
    ok1 = bool(user32.PostMessageW(hwnd, WM_KEYDOWN, vk, 0))
    ok2 = bool(user32.PostMessageW(hwnd, WM_KEYUP, vk, 0xC0000001))
    return ok1 and ok2


_ACCEPT_KEYS = ("yes", "ok", "save", "restore", "open", "apply", "accept", "continue", "retry")
_REJECT_KEYS = ("no", "discard", "don't save", "dont save", "cancel", "close", "abort", "quit", "reject")


def modal_answer(pid: int, action: str = "accept", title_sub: str | None = None,
                 button: str | None = None, dry_run: bool = False,
                 index: int = 0, checkbox: str | None = None,
                 checkbox_state: bool = True) -> dict[str, Any]:
    """Answer a wedged dialog from outside the host process (Windows).

    Strategy, in order:
    1. UI Automation: read the accessibility tree, find the button/checkbox by
       name/role, and invoke it (works even when Qt has no native child HWNDs);
    2. if `button` is given, BM_CLICK a native child button whose text matches;
    3. if a native child button matches the semantic action (Yes/No/Save/
       Discard/...), BM_CLICK it;
    4. otherwise post Return for accept-like actions or Escape for reject-like
       actions. This activates the default button / rejects the dialog even
       when Qt rendered its buttons as alien widgets (no child HWNDs).

    UIA is the only path that can select an arbitrary non-default button and
    toggle a "Don't ask again" checkbox while the host is wedged.
    """
    if not _IS_WIN:
        return {"answered": False, "supported": False,
                "note": "os-level dialog answering is Windows-only"}
    key = (action or "accept").strip().lower()
    wanted = (button or "").strip().lower()

    # 1. UI Automation (no focus, no native HWNDs, arbitrary button/checkbox).
    uia_error = None
    try:
        from .uia_dialogs import answer_pid
        uia = answer_pid(int(pid), key, title_sub or None,
                         button or None, checkbox, checkbox_state,
                         index=index, dry_run=dry_run)
        if uia.get("found") and (dry_run or uia.get("answered")):
            return uia
        if uia.get("found") and uia.get("error"):
            uia_error = uia.get("error")
    except Exception as exc:
        uia_error = "%s: %s" % (type(exc).__name__, exc)

    cands = dialog_candidates(pid)
    if not cands:
        return {"answered": False, "modal_active": False}
    target = _pick_window(cands, title_sub)
    if target is None:
        return {"answered": False, "modal_active": True,
                "windows": [w["title"] for w in cands],
                "note": "multiple dialog windows; pass title_sub to pick one"}

    accept = key in _ACCEPT_KEYS or key in ("accept", "save", "yes", "ok", "restore")
    reject = key in _REJECT_KEYS or key in ("reject", "discard", "cancel", "close", "no")

    native = []
    try:
        native = _child_buttons(target["hwnd"])
    except Exception:
        native = []

    def _find_native(match_text: str) -> dict[str, Any] | None:
        needle = match_text.replace("&", "").strip().lower()
        if not needle:
            return None
        for b in native:
            text = b["text"].replace("&", "").strip().lower()
            if not text:
                continue
            if text == needle:
                return b
        for b in native:
            text = b["text"].replace("&", "").strip().lower()
            if text and needle in text:
                return b
        return None

    candidate_text = wanted or None
    if candidate_text is None:
        keys = _ACCEPT_KEYS if accept else (_REJECT_KEYS if reject else ())
        for k in keys:
            b = _find_native(k)
            if b is not None:
                candidate_text = b["text"]
                break
    else:
        b = _find_native(candidate_text)
        if b is not None:
            candidate_text = b["text"]

    if dry_run:
        out = {
            "answered": False,
            "dry_run": True,
            "window": target["title"],
            "action": key,
            "button": candidate_text,
            "native_buttons": [b["text"] for b in native if b["text"]],
            "planned_method": ("button_click" if candidate_text and
                               _find_native(candidate_text) else
                               ("key_return" if accept else "key_escape")),
            "note": "OS-level fallback; in-host dialog details are unavailable",
        }
        if uia_error:
            out["uia_error"] = uia_error
        return out

    if candidate_text:
        b = _find_native(candidate_text)
        if b is not None and user32.PostMessageW(b["hwnd"], BM_CLICK, 0, 0):
            return {"answered": True, "method": "button_click",
                    "button": b["text"], "window": target["title"]}

    if accept:
        if _post_vk(target["hwnd"], VK_RETURN):
            return {"answered": True, "method": "key_return",
                    "window": target["title"],
                    "note": "pressed Return: activates the dialog's default button"}
    elif reject:
        if _post_vk(target["hwnd"], VK_ESCAPE):
            return {"answered": True, "method": "key_escape",
                    "window": target["title"],
                    "note": "pressed Escape: rejects/cancels the dialog"}
    if user32.PostMessageW(target["hwnd"], WM_CLOSE, 0, 0):
        return {"answered": True, "method": "wm_close",
                "window": target["title"],
                "note": "no native button; WM_CLOSE acts as cancel/reject"}
    return {"answered": False, "error": "PostMessage failed", "window": target["title"]}
