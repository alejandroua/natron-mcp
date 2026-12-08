# GUI mouse input (`gui_widgets`, `gui_click`)

Natron's Python API exposes the node graph and parameters, but not every GUI
action has a Python entry point. The 3D viewport pane is the canonical example:
`Gui::addNewViewport3D()` is C++-only, the pane is created from the tab
widget's transient context menu (`TabWidget::createMenu` →
`newViewport3DHere`), and the action does not exist until that menu is open.

These two ops let an agent drive such controls the same way a user does — with
mouse events — without OS-level automation.

## Why in-process Qt events

`gui_click` synthesizes `QMouseEvent` press/release (plus move and, for
right-click, a `QContextMenuEvent`) inside Natron and sends them to the widget
on Natron's main thread. Compared with `SendInput`/`pyautogui` style automation:

- cross-platform (Windows, Linux, macOS) and no accessibility permissions;
- does not move the physical cursor or steal focus;
- works when the window is partly off-screen or on a disconnected RDP session
  (hit-testing falls back to widget-tree geometry when
  `QApplication.widgetAt()` cannot see an exposed window);
- events go through the widgets' normal handlers, so menus, buttons, tabs and
  checkboxes behave as if clicked.

## Ops

### `gui_widgets(query=None, include_actions=True, limit=250)`

Enumerates visible widgets with global-screen geometry (`rect`, `center`),
class, object name, text, tooltip, top-level window, enabled state, and
`on_screen`. Menus / menu bars / toolbars also list their visible actions, and
tab bars list their tabs — each with its own clickable `center`.

`query` filters by class, object name, text, tooltip, window title, action
label or tab label. On-screen targets are listed first.

### `gui_click(...)`

Targets, in priority order:

1. `action="New 3D viewport"` — an item in an **already-open** menu;
   `menu=` optionally narrows by menu label.
2. `x=, y=` — global screen pixels from `gui_widgets`' `center`.
3. `text=`, `object_name=`, `class_name=` — a visible widget, tab label or
   menu action; `index=` selects among duplicates.

Options: `button` (`left`/`right`/`middle`), `clicks=2` for double-click,
`modifiers=["shift","ctrl","alt","meta"]`, `offset=[dx,dy]`, and
`dry_run=True` to resolve the target without sending an event.

Delivery is **deferred one Qt event-loop turn**: the op returns immediately and
the event is delivered by a zero-delay timer. This is deliberate. A click that
opens a modal dialog (`QMenu.exec`, a file chooser) must not block the bridge
op and its response. Call `gui_widgets` again after a moment to verify the
result.

### `gui_drag(...)`

Press, move and release: for viewport orbit/pan/dolly, sliders, node-graph
panning. Start at `x`,`y` or a selector; end at `to_x`,`to_y` or by `dx`,`dy`.
The path is spread over `steps`/`duration_ms` so the widget paints between
moves. The drag is queued asynchronously; `dry_run=True` returns the plan.

### `gui_scroll(...)`

Wheel event at a point/widget. On the 3D viewport a positive `delta` dollies
in, negative out. Synchronous, so a following capture sees the result.

### `gui_key(...)`

Key press/release to a widget or the focused widget. For the 3D viewport:
`F` frames selection/reset, `W`/`E`/`R` choose the gizmo mode. Target it with
`class_name="Natron::Viewport3D"` when it lacks focus. Synchronous.

### `viewport_navigate(...)`

Semantic navigation of a visible `Natron::Viewport3D`:

| action | binding |
|---|---|
| `orbit` | Maya: Alt+LMB · Blender: MMB · Legacy: MMB |
| `pan` | Maya: Alt+MMB · Blender: Shift+MMB · Legacy: Shift+MMB |
| `dolly` | Maya: Alt+RMB · Blender: Ctrl+MMB · Legacy: Alt+RMB |
| `wheel` | wheel dolly/zoom (`wheel` notches) |
| `frame` | `F` frame selection / reset |
| `reset` | viewport toolbar “Reset” button |

`preset` is `maya` (default), `blender` or `legacy` and must match
Preferences > 3D Viewport > Navigation preset. `index` selects among visible
viewports. `dry_run=True` returns the binding and drag plan.

## Recipe: create the 3D viewport pane

```
# 1. find the pane's layout button ("Manage the layouts for this pane")
gui_widgets(query="Manage the layouts")

# 2. click it (the tooltip names the pane, e.g. "pane1")
gui_click(text="pane1")

# 3. the transient QMenu is now open; list it
gui_widgets(query="New 3D viewport")

# 4. click the menu item immediately (the menu can close on focus loss)
gui_click(action="New 3D viewport")
```

After step 4 a `Natron::Viewport3DTab` containing a `Natron::Viewport3D`
appears in `gui_widgets`. Verified live against the fork on 2026-12-08.

`gui_click(text="New 3D viewport")` also works while the menu is open, because
the selector resolves menu actions and uses the action's own rectangle. The
explicit `action=` form is preferred: it is unambiguous and does not depend on
how the menu's items are exposed as widgets.

## Scope and limits

- GUI sessions only. `NatronRenderer` / headless has no `QApplication`; both
  ops raise a clear error. `gui_widgets` is read-only and is allowed in
  `NATRON_MCP_READONLY=1` sessions; `gui_click` is a mutating op and is denied.
- GUI input is in-process Qt events. For parameters prefer `knobs_set`; use
  mouse/key input only for GUI-only actions and viewport navigation.
- Menus created by `QMenu.exec` are transient. Open the menu and click its
  action promptly; do not run long operations between the two calls.
- Every click is audit-logged like any other op.

## Safety

`gui_click` can press any control a user could press, including destructive
ones. Use `dry_run=True` first when the target is uncertain, prefer explicit
`action=`/`text=` selectors over stale coordinates, and keep the session in
`NATRON_MCP_READONLY=1` until GUI interaction is actually needed.

## Implementation

`bridge/natron_mcp_bridge/gui_input.py` (widget enumeration, resolution,
geometry hit-testing, event synthesis). Dispatcher ops: `gui.widgets` (read
only) and `gui.click` (mutating). Server tools: `gui_widgets` and `gui_click`.
