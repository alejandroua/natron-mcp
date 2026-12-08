"""Live contract test against a real GUI Natron session (Natron.exe).

Run with NATRON_GUI_BIN pointing at Natron.exe:
    NATRON_GUI_BIN=C:/.../Natron.exe python -m pytest tests/test_contract_gui.py -v
A Natron window will open on the desktop while the tests run.
Skipped when NATRON_GUI_BIN is unset.

NOTE: node deletion in the GUI triggers an intermittent fork bug (deferred
destroy crashes the GUI graph, see docs/M0-VERIFICATION.md). All delete-free
tests run first; the delete test is last so a crash there cannot cascade.
"""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

TOOLS_DIR = Path(__file__).resolve().parent
BRIDGE_DIR = TOOLS_DIR.parent / "bridge"
sys.path.insert(0, str(BRIDGE_DIR))

from test_contract_headless import TinyClient  # noqa: E402


@pytest.fixture(scope="module")
def gui_session():
    natron_bin = os.environ.get("NATRON_GUI_BIN")
    if not natron_bin:
        pytest.skip("NATRON_GUI_BIN not set")
    tmp = tempfile.mkdtemp(prefix="natron-mcp-gui-")
    env = dict(os.environ)
    env["NATRON_MCP_PORT"] = "0"
    env["NATRON_MCP_BRIDGE_DIR"] = str(BRIDGE_DIR)
    bin_dir = Path(natron_bin).parent
    out_path = Path(tmp) / "natron-stdout.log"
    out_fh = open(out_path, "w", encoding="utf-8")
    proc = subprocess.Popen(
        [str(Path(natron_bin)),
         str(BRIDGE_DIR / "natron_mcp_bridge" / "bootstrap_gui.py")],
        cwd=str(bin_dir),
        env=env,
        stdout=out_fh,
        stderr=subprocess.STDOUT,
    )
    client = None
    try:
        from natron_mcp_bridge import session as sess

        deadline = time.time() + 120
        while time.time() < deadline:
            if proc.poll() is not None:
                out_fh.close()
                out = out_path.read_text(encoding="utf-8", errors="replace")
                raise AssertionError(f"Natron GUI exited early (rc={proc.returncode}):\n{out[-4000:]}")
            sessions = [s for s in sess.load_sessions(check_liveness=True) if s.get("mode") == "gui"]
            if sessions:
                s = sessions[-1]
                cand = None
                try:
                    cand = TinyClient(s["host"], s["port"])
                    # The socket can be bound before Natron's main loop is
                    # ready to dispatch ops. Prove the dispatcher answers
                    # before accepting this session (startup can take 20-30 s).
                    cand.call("meta.instance_info", timeout=10)
                    client = cand
                    break
                except Exception:
                    try:
                        cand.close()
                    except Exception:
                        pass
            time.sleep(0.5)
        if client is None:
            raise AssertionError("no reachable GUI bridge session within 120s")
        assert client.hello["mode"] == "gui", f"expected gui session, got {client.hello}"
        last = -1
        stable = 0
        ready_deadline = time.time() + 120
        while time.time() < ready_deadline:
            try:
                info = client.call("meta.instance_info", timeout=10)
            except Exception:
                time.sleep(1)
                continue
            count = info.get("plugin_count") or 0
            if count == last and count > 0:
                stable += 1
            else:
                stable = 0
            last = count
            if stable >= 3:
                break
            time.sleep(1)
        time.sleep(15)
        yield client
        try:
            client.call("session.shutdown", timeout=5)
        except Exception:
            pass
    finally:
        if client:
            client.close()
        time.sleep(1)
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
        try:
            out_fh.close()
        except Exception:
            pass


def test_gui_instance_info(gui_session):
    info = gui_session.call("meta.instance_info")
    assert info["mode"] == "gui"
    assert info["version"].startswith("2.6")
    # Sanity floor for ANY host (workspace Windows build ~2348 plugins, the
    # Linux AppImage ships 562, older upstream portable builds ~539-554).
    # Catches "no plugins scanned" regressions without assuming one bundle.
    assert info["plugin_count"] > 400, f"implausibly few plugins, got {info['plugin_count']}"


def test_gui_node_create_get_position(gui_session):
    created = gui_session.call("nodes.create", {"plugin_id": "net.sf.openfx.NoOpPlugin"})
    name = created["script_name"]
    got = gui_session.call("nodes.get", {"node": name})
    assert got["plugin_id"] == "net.sf.openfx.NoOpPlugin"
    gui_session.call("nodes.position_set", {"node": name, "x": 50.0, "y": 60.0})
    listed = [n["script_name"] for n in gui_session.call("nodes.list")["nodes"]]
    assert name in listed


def test_gui_knobs_and_user_params(gui_session):
    created = gui_session.call("nodes.create", {"plugin_id": "net.sf.openfx.NoOpPlugin"})
    name = created["script_name"]
    res = gui_session.call("knobs.set", {"node": name, "values": {"disableNode": True}})
    assert res["set"] == ["disableNode"]
    val = gui_session.call("knobs.get", {"node": name, "filter": "disableNode"})
    assert val["knobs"]["disableNode"]["value"] is True
    gui_session.call("knobs.set", {"node": name, "values": {"disableNode": False}})
    code = "\n".join([
        f"node = app.getNode('{name}')",
        "p = node.createDoubleParam('guiTest', 'GUI Test')",
        "p.setAddNewLine(False)",
        "p.setValue(9.5)",
        "result = p.getValue()",
    ])
    out = gui_session.call("exec.python", {"code": code})
    assert out["status"] == "ok" and out["result"] == 9.5


def test_gui_viewer_and_gui_module_introspection(gui_session):
    out = gui_session.call("exec.python", {"code": "\n".join([
        "out = {}",
        "import NatronGui",
        "out['NatronGui'] = 'ok'",
        "gui = NatronGui.natron.getGuiInstance(0) if hasattr(NatronGui.natron, 'getGuiInstance') else None",
        "out['gui_instance'] = 'yes' if gui is not None else 'no'",
        "for name in ('getActiveViewer','getViewersList','getViewer'):",
        "    out['gui.' + name] = 'yes' if (gui is not None and hasattr(gui, name)) else 'no'",
        "for name in ('getActiveViewer','getViewersList'):",
        "    out['app.' + name] = 'yes' if hasattr(app, name) else 'no'",
        "if gui is not None and hasattr(gui, 'getViewersList'):",
        "    vs = gui.getViewersList()",
        "    out['viewer_count'] = len(vs)",
        "    if vs:",
        "        v = vs[0]",
        "        methods = [m for m in dir(v) if not m.startswith('_')]",
        "        out['viewer_methods_sample'] = methods[:40]",
        "result = out",
    ])})
    assert out["status"] == "ok", out
    res = out["result"]
    assert res["NatronGui"] == "ok"
    assert res["gui_instance"] == "yes"


def test_gui_plugins_search(gui_session):
    res = gui_session.call("plugins.search", {"filter": "CyclesRender"})
    assert any("CyclesRender" in p for p in res["plugins"])


def test_gui_project_save_load(gui_session):
    tmp = tempfile.mkdtemp(prefix="natron-mcp-gui-proj-")
    p = str(Path(tmp) / "gui-test.ntp")
    saved = gui_session.call("project.save", {"path": p})
    assert saved["saved"] and Path(p).exists()


def test_gui_node_delete_last(gui_session):
    """Runs last: deferred destroy has an intermittent fork crash (documented)."""
    created = gui_session.call("nodes.create", {"plugin_id": "net.sf.openfx.NoOpPlugin"})
    name = created["script_name"]
    gui_session.call("nodes.delete", {"node": name})
    time.sleep(4)
    proc_alive = True
    try:
        remaining = [n["script_name"] for n in gui_session.call("nodes.list", timeout=10)["nodes"]]
    except OSError:
        proc_alive = False
        remaining = None
    if proc_alive:
        assert name not in remaining
        print("delete survived and node removed")
    else:
        pytest.xfail("known fork bug: deferred destroy crashed the GUI (M1 fix target)")


def test_gui_project_new_with_dirty_project(gui_session):
    """Runs after delete: the save-changes modal must never wedge the bridge.

    Reproduces the 2026-10-11 Cherry Studio wedge: dirty project + project
    reset used to pop a modal 'Save changes?' that blocked the GUI main
    thread. The bridge now pre-saves to a scratch file (guard) and a modal
    watchdog auto-answers any remaining dialog, so reset completes.
    """
    created = gui_session.call("nodes.create", {"plugin_id": "net.sf.openfx.NoOpPlugin"})
    name = created["script_name"]
    gui_session.call("knobs.set", {"node": name, "values": {"disableNode": True}})
    # dirty project now; reset must complete without human interaction
    reset = gui_session.call("project.new", timeout=60)
    assert reset.get("reset") is True
    time.sleep(3)
    listed = gui_session.call("nodes.list", timeout=15)["nodes"]
    assert name not in [n["script_name"] for n in listed]
    # the bridge itself must still be responsive after the reset
    info = gui_session.call("meta.instance_info", timeout=15)
    assert info["mode"] == "gui"


def _wait_gui_widgets(gui_session, query: str, predicate, timeout: float = 8.0):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = gui_session.call("gui.widgets", {"query": query, "limit": 100})
        for widget in last.get("widgets", []):
            if predicate(widget):
                return last, widget
        time.sleep(0.25)
    return last, None


def test_gui_widgets_and_dry_run_click(gui_session):
    """Widget enumeration + target resolution must work without moving the mouse."""
    res = gui_session.call("gui.widgets", {"query": "Manage the layouts", "limit": 50})
    assert res.get("available") is True
    buttons = [w for w in res["widgets"] if "Manage the layouts" in w.get("tooltip", "")]
    assert buttons, res
    button = buttons[0]
    dry = gui_session.call("gui.click",
                           {"x": button["center"][0], "y": button["center"][1],
                            "dry_run": True})
    assert dry["dry_run"] is True
    assert dry["dispatched"] is False
    assert dry["hit"]["enabled"] is True
    assert dry["hit"]["rect"] == button["rect"]


def test_gui_click_opens_pane_menu(gui_session):
    """Mouse-click a pane's layout button and see the transient menu (the
    3D-viewport entry is created by C++ only when this menu opens)."""
    res = gui_session.call("gui.widgets", {"query": "Manage the layouts", "limit": 50})
    buttons = [w for w in res["widgets"] if "Manage the layouts" in w.get("tooltip", "")]
    assert buttons, res
    button = buttons[0]
    click = gui_session.call("gui.click",
                             {"x": button["center"][0], "y": button["center"][1]})
    assert click["dispatched"] is True

    _last, menu = _wait_gui_widgets(
        gui_session, "New 3D viewport",
        lambda w: w.get("class") == "QMenu" and any(
            a.get("text") == "New 3D viewport" for a in w.get("actions", [])))
    assert menu is not None, "pane menu did not open or lacks 'New 3D viewport'"
    action = [a for a in menu["actions"] if a.get("text") == "New 3D viewport"][0]
    assert action["enabled"] is True
    assert action["rect"][2] > 0 and action["rect"][3] > 0
    # Close the transient menu; it is a QMenu popup, not a QDialog button.
    try:
        gui_session.call("session.modal_dismiss", {"action": "close"}, timeout=3)
    except Exception:
        pass


def test_gui_dialogs_list_and_answer(gui_session):
    """Rich dialog interception: read a custom dialog and answer it by role."""
    code = "\n".join([
        "from PySide6.QtWidgets import (QApplication, QDialog, QVBoxLayout, QLabel,",
        "                               QCheckBox, QDialogButtonBox)",
        "app2 = QApplication.instance()",
        "dlg = QDialog()",
        "dlg.setWindowTitle('natron-mcp test dialog')",
        "lay = QVBoxLayout(dlg)",
        "lay.addWidget(QLabel('Custom dialog body text.'))",
        "cb = QCheckBox(\"Don't ask again\")",
        "lay.addWidget(cb)",
        "bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)",
        "bb.accepted.connect(dlg.accept)",
        "bb.rejected.connect(dlg.reject)",
        "lay.addWidget(bb)",
        "app2._natron_mcp_test_dialog = dlg",
        "dlg.show()",
        "result = {'shown': True}",
    ])
    out = gui_session.call("exec.python", {"code": code})
    assert out["status"] == "ok", out

    res = gui_session.call("dialogs.list")
    matches = [d for d in res.get("dialogs", []) if d.get("title") == "natron-mcp test dialog"]
    assert matches, res
    dialog = matches[0]
    texts = [b["text"] for b in dialog["buttons"]]
    assert "OK" in texts and "Cancel" in texts
    assert any("Don't ask again" in cb["text"] for cb in dialog["checkboxes"])

    dry = gui_session.call("dialogs.answer", {
        "action": "accept", "title": "natron-mcp test dialog",
        "checkbox": "Don't ask again", "dry_run": True})
    assert dry["dry_run"] is True
    assert dry["button"]["text"] == "OK"
    assert dry["checkbox"]["checked"] is True

    answered = gui_session.call("dialogs.answer", {
        "action": "accept", "title": "natron-mcp test dialog",
        "checkbox": "Don't ask again"})
    assert answered["answered"] is True
    time.sleep(0.5)
    res2 = gui_session.call("dialogs.list")
    remaining = [d for d in res2.get("dialogs", [])
                 if d.get("title") == "natron-mcp test dialog"]
    assert not remaining, "dialog still open after answer"


def test_gui_viewport_screenshot(gui_session):
    """Create a 3D viewport pane, then capture its framebuffer to a PNG."""
    import os

    # Open the pane menu and create the viewport (C++-only action).
    res = gui_session.call("gui.widgets", {"query": "Manage the layouts", "limit": 50})
    buttons = [w for w in res["widgets"] if "Manage the layouts" in w.get("tooltip", "")]
    if not buttons:
        pytest.skip("no pane menu in this layout")
    gui_session.call("gui.click", {"x": buttons[0]["center"][0], "y": buttons[0]["center"][1]})
    _last, menu = _wait_gui_widgets(
        gui_session, "New 3D viewport",
        lambda w: w.get("class") == "QMenu" and any(
            a.get("text") == "New 3D viewport" for a in w.get("actions", [])))
    if menu is None:
        pytest.skip("pane menu did not open")
    gui_session.call("gui.click", {"action": "New 3D viewport"})

    deadline = time.time() + 10
    shot = None
    while time.time() < deadline:
        try:
            shot = gui_session.call("capture.viewport", {"index": 0}, timeout=60)
        except Exception:
            shot = None
        if shot and shot.get("bytes"):
            break
        time.sleep(0.5)

    assert shot, "capture.viewport returned nothing"
    assert shot["class"] == "Natron::Viewport3D"
    assert os.path.getsize(shot["path"]) == shot["bytes"] > 0
    img_w, img_h = shot["image_size"]
    widget = shot["widget"]
    # The framebuffer is the device-pixel size, so it is never smaller than the
    # widget's logical size.
    assert img_w >= widget["widget_size"][0]
    assert img_h >= widget["widget_size"][1]
    assert shot["widget"]["device_pixel_ratio"] >= 1.0
    os.remove(shot["path"])


def test_gui_viewport_navigation(gui_session):
    """Orbit/wheel a 3D viewport and prove the framebuffer changes."""
    import hashlib

    try:
        first = gui_session.call("capture.viewport", {"index": 0}, timeout=60)
    except Exception:
        pytest.skip("no 3D viewport in this layout")
    before = Path(first["path"])
    try:
        h0 = hashlib.sha256(before.read_bytes()).hexdigest()

        orbit = gui_session.call("viewport.navigate", {
            "action": "orbit", "dx": 100, "dy": 20, "preset": "maya"})
        assert orbit["dispatch"]["dispatched"] is True
        time.sleep(1.2)
        second = gui_session.call("capture.viewport", {
            "index": 0, "path": str(before.with_name("nav-orbit.png"))}, timeout=60)
        h1 = hashlib.sha256(Path(second["path"]).read_bytes()).hexdigest()
        assert h1 != h0, "orbit did not change the viewport framebuffer"

        wheel = gui_session.call("viewport.navigate", {
            "action": "wheel", "wheel": 2})
        assert wheel["dispatch"]["dispatched"] is True
        time.sleep(0.8)
        third = gui_session.call("capture.viewport", {
            "index": 0, "path": str(before.with_name("nav-wheel.png"))}, timeout=60)
        h2 = hashlib.sha256(Path(third["path"]).read_bytes()).hexdigest()
        assert h2 != h1, "wheel did not change the viewport framebuffer"

        frame = gui_session.call("viewport.navigate", {"action": "frame"})
        assert frame["dispatch"]["dispatched"] is True
        reset = gui_session.call("viewport.navigate", {"action": "reset"})
        assert reset["dispatch"]["dispatched"] is True
        Path(second["path"]).unlink(missing_ok=True)
        Path(third["path"]).unlink(missing_ok=True)
    finally:
        before.unlink(missing_ok=True)
