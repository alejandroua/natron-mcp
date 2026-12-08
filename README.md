# natron-mcp — MCP access to Natron for AI agents

This MCP tool is specifically designed for Natron 3D 2.6+ fork: https://github.com/Niik-l/Natron

Not tested on upstream releases (but still might work with minimal effort).

Standalone implementation of the plan in [`docs/IMPLEMENTATION-PLAN.md`](docs/IMPLEMENTATION-PLAN.md)
(rev 2; M0 + M1 complete). Two components, cross-platform pure Python:

- **`bridge/natron_mcp_bridge/`** — runs *inside* Natron (GUI, NatronRenderer,
  or natron-python). TCP server (127.0.0.1), NDJSON wire protocol, op
  dispatcher, AST safety gate, audit log, session registry. All ops execute on
  Natron's main thread (Qt dispatcher in GUI mode; op-queue drain loop in
  headless mode).
- **`server/natron_mcp/`** — the MCP server (FastMCP). Runs in its own Python
  (>= 3.10), discovers running Natron sessions via `~/.Natron/natron-mcp/sessions.json`,
  forwards tools to the bridge. stdio transport by default, `--http` for
  streamable HTTP on 127.0.0.1:8765.

Works with any Natron 2.6 build exposing the Python API — verified against the
[Niik-l fork](https://github.com/Niik-l/Natron) on Windows (portable build) and
Linux (AppImage); see [`docs/LINUX-VERIFICATION.md`](docs/LINUX-VERIFICATION.md).

## Installing into a Natron (portable install or build tree)

`install.py` (plus `install.bat` / `install.sh` shims) packages natron-mcp for
distribution: clone this repo (or unzip a release) and run the installer.

```powershell
python install.py                     # interactive: asks where Natron lives
python install.py --natron "D:\Natron-2.6" --action install --yes
python install.py --natron "D:\Natron-2.6" --action remove  --yes
python install.py --with-server       # also create the MCP server venv
python install.py --dry-run           # preview
```

The target is auto-classified:

- **Portable Natron install** (dir containing `App\Natron.exe`, `Natron.exe`,
  `Renderer\NatronRenderer.exe`, or an *extracted AppImage* with
  `usr\bin\Natron`):
  - bridge staged to `<root>\Resources\natron-mcp\bridge\` (AppImage layout:
    `<root>\usr\Resources\natron-mcp\bridge\`)
  - autoload at `<root>\Plugins\PyPlugs\natron-mcp\{init.py,initGui.py}` —
    Natron runs these itself (`init.py` in all modes, `initGui.py` in GUI
    sessions) and adds the folder to `sys.path`, so the generated scripts
    self-locate the bridge at runtime: **the install stays relocatable**
  - `Resources\natron-mcp\manifest.json` records everything installed (bridge,
    autoload, and the server venv), so **remove** (and repair = remove + install)
    is exact and leaves the rest of the install untouched; remove also deletes
    the `<root>\natron-mcp\server-venv`, while **repair keeps it** so the server
    is not re-downloaded
  - writes `~/.Natron/natron-mcp/{bridge-dir.txt,install.json}` so an
    independently pip-installed MCP server can find the staged bridge and
    binaries for `sessions_spawn`
- **Fork build tree** (dir containing `tools/win-build/06-install.sh`):
  - injects a marker-delimited staging block into `06-install.sh` (idempotent;
    strip via `--action remove` restores the file byte-identical)
  - generates relocatable autoload scripts into `installer-assets/`
    that the build then stages into every new install
  - if `<tree>\Natron-install` exists, offers to install into it directly

Detection: running the installer again offers install / remove / repair based
on the manifest (absent / partial / installed). Natron must not be running
while installing or removing.

### Which parts do I need?

natron-mcp has two halves and you need both:

- the **bridge** (installed into Natron by this installer — always required), and
- the **MCP server** (a separate Python process your AI client actually
  connects to — required unless you never use AI clients).

The installer decides `--with-server` for you unless you force it:

- a usable server already found (server-venv in the Natron root, `natron-mcp`
  on PATH, or `import natron_mcp` in any Python) → skipped, the existing one
  is used and printed as the client config;
- no server found → offered interactively (default: yes), and in unattended
  mode (`--yes`) it is created automatically;
- `--with-server` / `--no-server` force either behavior.

## Quick start (headless)

```powershell
# 1. start a headless Natron with the bridge (stays alive serving ops)
$env:NATRON_MCP_PORT = "0"    # 0 = auto-pick, written to the session registry
D:\Natron-2.6\Renderer\NatronRenderer.exe bridge\natron_mcp_bridge\bootstrap_headless.py
# (extracted AppImage: squashfs-root/usr/bin/NatronRenderer, same script arg)

# 2. MCP server for your client (separate terminal, server venv)
D:\Natron-2.6\natron-mcp\server-venv\Scripts\natron-mcp.exe          # stdio
D:\Natron-2.6\natron-mcp\server-venv\Scripts\natron-mcp.exe --http   # or HTTP
# or run straight from the repo:
pip install -e server; natron-mcp

# 3. tests (contract tests run a real headless Natron end-to-end)
$env:NATRON_BIN = "D:\Natron-2.6\Renderer\NatronRenderer.exe"
pip install pytest; python -m pytest tests -v
```

## Quick start (GUI) — verified by tests

Launch GUI Natron with the bridge bootstrap (or autoload via initGui.py,
see `bridge/initGui-snippet.py`):

```powershell
$env:NATRON_MCP_PORT = "0"; $env:NATRON_MCP_BRIDGE_DIR = "<repo>\bridge"
Natron.exe bridge\natron_mcp_bridge\bootstrap_gui.py
```

The GUI session registers as `mode: "gui"` in the session registry; the same
MCP server and tools work unchanged. `test_contract_gui.py` runs 8 live tests
against a real GUI session (allow ~40 s: Natron needs 15-25 s to settle before
graph mutations are safe).

Add to `~/.Natron/initGui.py` (see `bridge/initGui-snippet.py`):

```python
import sys
sys.path.insert(0, r"<path-to-this-repo>\bridge")
import natron_mcp_bridge as mcp
try:
    mcp.bind_app(app)
except NameError:
    pass
_srv = mcp.start_gui()          # registers the session, prints the port
print("natron-mcp bridge on port", _srv.port)
```

## Client configuration

Claude Desktop (`claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "natron": {
      "command": "C:\\...\\natron-mcp\\server\\.venv\\Scripts\\natron-mcp.exe"
    }
  }
}
```

Claude Code (`.claude/mcp.json`): `{"natron": {"command": "C:\\...\\natron-mcp.exe"}}`.
For the HTTP transport point any MCP client at `http://127.0.0.1:8765/mcp`.

## Tool surface (Phase-1 lean core, M1 session ops, GUI input)

`sessions_list`, `session_info`, `project_info`, `project_set_settings`,
`project_save/load/new`, `nodes_list`, `node_get`, `node_create`,
`node_create_reader`, `node_create_writer`, `node_delete`, `node_connect`,
`node_disconnect`, `node_position_set`, `knobs_get`, `knobs_set`,
`param_expression_set/get`, `param_keyframe_set/remove`,
`param_keyframes_get`, `param_animated_get`, `plugins_search`, `layers_list`,
`gui_widgets`, `gui_click`, `gui_drag`, `gui_scroll`, `gui_key`,
`viewport_navigate` (GUI sessions: enumerate controls, synthesize mouse/key
input, navigate the 3D viewport), `viewport_screenshot`, `viewer_capture` (GUI
sessions: PNG of a 3D viewport or 2D viewer framebuffer), `exec_python`
(AST-gated, enabled by default), `render_start`,
`render_status`, `tasks_list`, `events_poll`, plus M1's `sessions_spawn`,
`session_kill`, `session_restart`, `session_modal_status`,
`session_modal_dismiss`, and dialog interception's `session_dialogs`,
`session_dialog_answer`.

All tool docstrings are the agent-facing contracts. Op naming on the wire
mirrors the Python API 1:1 (`project.*`, `nodes.*`, `knobs.*`, `params.*`,
`render.*`, `plugins.*`, `gui.*`, `capture.*`, `exec.*`, `session.*`, `meta.*`).

### GUI mouse input

Natron's Python API does not expose every GUI action (the 3D viewport pane is
created only from a tab widget's context menu). `gui_widgets` lists visible
widgets, menu actions and tabs with global-screen coordinates; `gui_click`
sends in-process Qt mouse events (left/right/middle, double-click, modifiers)
to a coordinate, widget, tab or open-menu action. No OS-level cursor automation
is used, so it is cross-platform and does not move the physical mouse.

```text
gui_widgets(query="Manage the layouts")   # pane layout buttons
gui_click(text="pane1")                   # open that pane's menu
gui_widgets(query="New 3D viewport")      # transient QMenu is listed now
gui_click(action="New 3D viewport")       # creates Natron::Viewport3DTab
```

Clicks are deferred one Qt event-loop turn so a click that opens a modal
dialog cannot wedge the bridge. See [`docs/GUI-INPUT.md`](docs/GUI-INPUT.md)
for the full contract, limits and safety notes.

### 3D viewport navigation

`viewport_navigate` drives the visible `Natron::Viewport3D` pane through the
same Qt mouse/key handlers a user uses:

```text
viewport_navigate(action="orbit", dx=100, dy=20)     # Maya/Nuke preset
viewport_navigate(action="pan",   dx=60,  dy=30)
viewport_navigate(action="dolly", dx=40,  dy=0)
viewport_navigate(action="wheel", wheel=2)           # wheel dolly/zoom
viewport_navigate(action="frame")                    # F: frame/reset
viewport_navigate(action="reset")                    # toolbar Reset camera
```

`preset` is `maya` (default), `blender` or `legacy` and must match
Preferences > 3D Viewport > Navigation preset. The generic primitives are
`gui_drag`, `gui_scroll` and `gui_key` for other panes/widgets.

### Dialog interception

`session_dialogs` inspects visible dialogs with their real contents: title,
message, informative/detailed text, buttons with Qt roles and QMessageBox
standard-button identities, checkboxes and input fields. `session_dialog_answer`
answers by semantics (`accept`, `reject`, `save`, `discard`, `cancel`, …) or an
explicit button label, and can set a “Don’t ask again” checkbox.

When the bridge is wedged by a *Python-initiated* modal (it holds the GIL),
the server falls back to Windows UI Automation: it reads the Qt accessibility
tree (message text, button names/automation IDs, checkboxes) and invokes a
specific button or toggles a checkbox. If UIA is unavailable or does not find
the control, it sends `BM_CLICK` to native buttons, else Return for
accept/default-Yes and Escape for reject/No/Cancel. This makes auto-save
recovery prompts answerable even when no Python runs in the host and without
bringing Natron to the foreground. In-host rich inspection works on every
platform; the wedged-dialog fallback is Windows-only and needs `comtypes`.
See [`docs/M1-NOTES.md`](docs/M1-NOTES.md).

### Framebuffer capture

`viewport_screenshot` and `viewer_capture` read a pane's own GL framebuffer
(`QOpenGLWidget::grabFramebuffer()`) and write a PNG, returning its path, pixel
size, byte count and the widget geometry (rect/center/dpr) so the pane can be
clicked afterwards. Because the read happens in-process it works while the
window is covered, unfocused or on another desktop — no screen capture, no DPI
scaling surprises from the OS.

```text
viewport_screenshot()                      # 3D viewport -> PNG path
viewport_screenshot(kind="vr")             # VR viewer pane
viewer_capture(viewer=1, path="C:/tmp/v1.png")   # 2D viewer pane
```

`index` selects among multiple visible viewports (on-screen order); `embed=True`
also returns the image as base64 for clients without filesystem access. The
image is always the *device-pixel* framebuffer, so it is larger than the
widget's logical size at display scaling above 100%.


## Safety

- `exec_python` is enabled by default but AST-gated (deletion, subprocess,
  eval/exec, write-mode open, app.closeProject/resetProject, dynamic
  indirection, homoglyphs are blocked; network calls require `timeout=`).
  Server-side and bridge-side checks.
- Every op is appended to `~/.Natron/natron-mcp/audit-<session>.jsonl`.
- `NATRON_MCP_DISABLE_EXEC=1` turns exec off; `NATRON_MCP_READONLY=1` starts
  a read-only session.

## Platform notes

- Windows: fully verified (portable build; GUI + headless contract tests).
- Linux: verified against the fork's Linux AppImage under WSL2/Xvfb —
  35/35; see `docs/LINUX-VERIFICATION.md` for required distro packages and
  caveats (OS-level modal dismissal is Windows-only and degrades gracefully).
- No Node.js runtime; no OS-specific code paths in bridge or server beyond
  the explicitly-fenced process-control and modal layers.

## Architecture notes (learned in M0/M1, see docs/)

- Natron's Python API is main-thread-only; the bridge queues every op to the
  main thread and never blocks it for long (renders queue and are polled).
- Headless Natron has a QCoreApplication but **no running event loop** — the
  bridge pumps `processEvents()` so deferred work (e.g. node deletion)
  completes.
- `App` inherits the `Group` wrapper: `app.getChildren()` enumerates nodes.
- Modal dialogs opened by *Python-initiated* calls hold the GIL across the
  C++ call: in-host watchdogs cannot fire. The server provides OS-level
  detection/dismissal (Win32 via ctypes) plus session lifecycle ops —
  see `docs/M1-NOTES.md`.

## License

GPL-2.0 — see [`LICENSE`](LICENSE). The bridge loads inside Natron (GPLv2);
keeping the whole project GPLv2 matches the host's license.
