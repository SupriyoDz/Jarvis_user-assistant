"""Opaque-box E2E tests for F16–F18 (Desktop UI Core, Status Indicators, Interactive Controls).

Covers Tiers 1 & 2 (30 tests):
- F16 (T1-F16-01..05, T2-F16-01..05): JarvisApp & create_app launch, layout bboxes,
  no overlapping siblings, no clipping, non-blocking app.py import, compact/large resize,
  defaults(None, None), clean destroy, rapid render_response calls.
- F17 (T1-F17-01..05, T2-F17-01..05): IDLE/LISTENING/PROCESSING/SPEAKING/ERROR status
  transitions, background submit_query transition, default IDLE label, 250-char status
  resilience, error response & voice failure recovery, rapid state sequence.
- F18 (T1-F18-01..05, T2-F18-01..05): submit_query transcript, populate_extracted_values,
  render_response, trigger_voice, open_settings Toplevel, empty submit, empty dict,
  nested/Unicode values, 2500-char scrollable reply, Clear conversation reset.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
from typing import Any, Dict, List, Optional, Sequence, Tuple
import unittest

from tests_e2e.helpers import (
    DUMMY_API_KEY,
    FakeLLMTransport,
    FakePyWhatKitLoader,
    FakeSMTPFactory,
    FakeSTTFactory,
    FakeTTSFactory,
    FakeWebBrowser,
    FakeWikipedia,
    FixedClock,
    PROJECT_ROOT,
    PYTHON_EXE,
    build_test_config,
    clean_env_vars,
    collect_widget_bboxes,
    is_strict_mode,
    pump_tk_events,
    require_attr,
    require_module,
)


def _make_service(
    *,
    env_values: Optional[Dict[str, str]] = None,
    clock: Optional[FixedClock] = None,
    wikipedia_mod: Optional[FakeWikipedia] = None,
    pywhatkit_loader: Optional[FakePyWhatKitLoader] = None,
    webbrowser_open: Optional[FakeWebBrowser] = None,
    smtp_factory: Optional[FakeSMTPFactory] = None,
    transport: Optional[FakeLLMTransport] = None,
    tts_factory: Optional[FakeTTSFactory] = None,
    stt_factory: Optional[FakeSTTFactory] = None,
) -> Tuple[Any, Any]:
    ActionRegistry = require_attr("jarvis.actions", "ActionRegistry")
    LLMClient = require_attr("jarvis.llm", "LLMClient")
    VoiceService = require_attr("jarvis.voice", "VoiceService")
    AssistantService = require_attr("jarvis.assistant", "AssistantService")

    with tempfile.TemporaryDirectory() as tmp:
        cfg = build_test_config(tmp_dir=Path(tmp), env_values=env_values or {})

    actions = ActionRegistry(
        config=cfg,
        webbrowser_open=webbrowser_open or FakeWebBrowser(),
        wikipedia_mod=wikipedia_mod or FakeWikipedia(),
        pywhatkit_loader=pywhatkit_loader or FakePyWhatKitLoader(),
        smtp_factory=smtp_factory or FakeSMTPFactory(),
        clock=clock or FixedClock(),
    )
    llm_client = LLMClient(config=cfg, transport=transport or FakeLLMTransport())
    voice = VoiceService(
        config=cfg,
        tts_factory=tts_factory or FakeTTSFactory(),
        stt_factory=stt_factory or FakeSTTFactory(),
    )
    service = AssistantService(
        config=cfg,
        llm_client=llm_client,
        actions=actions,
        voice=voice,
    )
    return cfg, service


def _destroy_root(root: Optional[tk.Tk]) -> None:
    if root is None:
        return
    try:
        for child in list(root.winfo_children()):
            if isinstance(child, tk.Toplevel):
                try:
                    child.destroy()
                except tk.TclError:
                    pass
    except tk.TclError:
        pass
    try:
        root.quit()
    except tk.TclError:
        pass
    try:
        root.destroy()
    except tk.TclError:
        pass


def _map_offscreen(root: tk.Tk, geometry: Optional[str] = None) -> None:
    """Map Tk window offscreen at zero alpha so widget bounding boxes are measurable."""
    try:
        root.attributes("-alpha", 0.0)
    except tk.TclError:
        pass
    if geometry is not None:
        root.geometry(f"{geometry}+-32000+-32000")
    else:
        root.update_idletasks()
        w = max(root.winfo_width(), root.winfo_reqwidth(), 800)
        h = max(root.winfo_height(), root.winfo_reqheight(), 550)
        root.geometry(f"{w}x{h}+-32000+-32000")
    root.deiconify()
    pump_tk_events(root)


def _walk_widgets(node: Any) -> List[Any]:
    found: List[Any] = []
    try:
        children = list(node.winfo_children())
    except tk.TclError:
        return found
    for child in children:
        found.append(child)
        found.extend(_walk_widgets(child))
    return found


def _read_widget_text(root: tk.Misc, widget: Any) -> str:
    parts: List[str] = []
    try:
        cls_name = widget.winfo_class()
    except tk.TclError:
        return ""

    if cls_name == "Text":
        try:
            parts.append(widget.get("1.0", "end-1c"))
        except tk.TclError:
            pass
    elif cls_name in ("Entry", "TEntry", "TCombobox"):
        try:
            parts.append(str(widget.get()))
        except tk.TclError:
            pass
    elif cls_name == "Treeview":
        try:
            for iid in widget.get_children(""):
                item = widget.item(iid)
                if item.get("text"):
                    parts.append(str(item["text"]))
                for val in item.get("values") or ():
                    parts.append(str(val))
        except tk.TclError:
            pass
    elif cls_name == "Listbox":
        try:
            for val in widget.get(0, "end"):
                parts.append(str(val))
        except tk.TclError:
            pass
    else:
        try:
            txt = widget.cget("text")
            if txt:
                parts.append(str(txt))
        except tk.TclError:
            pass
        try:
            tvar = str(widget.cget("textvariable"))
            if tvar:
                parts.append(str(root.getvar(tvar)))
        except tk.TclError:
            pass
    return "\n".join(p for p in parts if p)


def _collect_text_blobs(root: tk.Misc) -> Dict[str, List[str]]:
    transcripts: List[str] = []
    labels: List[str] = []
    data_items: List[str] = []
    all_parts: List[str] = []

    for widget in _walk_widgets(root):
        try:
            cls_name = widget.winfo_class()
        except tk.TclError:
            continue
        txt = _read_widget_text(root, widget)
        if not txt:
            continue
        all_parts.append(txt)
        if cls_name == "Text":
            transcripts.append(txt)
        elif cls_name in ("Label", "TLabel", "Labelframe", "TLabelframe"):
            labels.append(txt)
        elif cls_name in ("Treeview", "Listbox"):
            data_items.append(txt)

    return {
        "transcript": "\n".join(transcripts),
        "labels": labels,
        "labels_joined": "\n".join(labels),
        "data_items": "\n".join(data_items),
        "all": "\n".join(all_parts),
    }


def _find_buttons(root: tk.Misc, keywords: Sequence[str]) -> List[Any]:
    matches: List[Any] = []
    lowered = [k.lower() for k in keywords]
    for widget in _walk_widgets(root):
        try:
            cls_name = widget.winfo_class()
        except tk.TclError:
            continue
        if cls_name not in ("Button", "TButton"):
            continue
        txt = _read_widget_text(root, widget).lower()
        if any(kw in txt for kw in lowered):
            matches.append(widget)
    return matches


def _has_ancestor_class(widget: Any, class_names: Sequence[str]) -> bool:
    current = widget
    while current is not None:
        try:
            parent_name = current.winfo_parent()
            if not parent_name:
                break
            parent = current.nametowidget(parent_name)
            if parent.winfo_class() in class_names:
                return True
            current = parent
        except (tk.TclError, KeyError):
            break
    return False


def _assert_no_overlapping_siblings(test_case: unittest.TestCase, boxes: List[Dict[str, Any]]) -> None:
    by_parent: Dict[str, List[Dict[str, Any]]] = {}
    for box in boxes:
        w = box["widget"]
        if box["class"] in ("Tk", "Toplevel"):
            continue
        try:
            parent_key = str(w.winfo_parent())
        except tk.TclError:
            continue
        by_parent.setdefault(parent_key, []).append(box)

    overlaps: List[str] = []
    for parent_key, siblings in by_parent.items():
        for i in range(len(siblings)):
            a = siblings[i]
            for j in range(i + 1, len(siblings)):
                b = siblings[j]
                ox = min(a["x2"], b["x2"]) - max(a["x"], b["x"])
                oy = min(a["y2"], b["y2"]) - max(a["y"], b["y"])
                if ox > 2 and oy > 2:
                    overlaps.append(
                        f"parent={parent_key}: {a['class']}({a['name']}) vs {b['class']}({b['name']}) overlap {ox}x{oy}"
                    )
    test_case.assertEqual(overlaps, [], f"Overlapping sibling widgets detected: {overlaps}")


def _assert_controls_in_bounds(test_case: unittest.TestCase, boxes: List[Dict[str, Any]]) -> None:
    root_boxes = [b for b in boxes if b["class"] == "Tk"]
    test_case.assertTrue(root_boxes, "Expected root Tk bounding box")
    rb = root_boxes[0]

    interactive_classes = {
        "Entry",
        "TEntry",
        "Button",
        "TButton",
        "Checkbutton",
        "TCheckbutton",
        "TCombobox",
        "Text",
    }
    clipped: List[str] = []
    for box in boxes:
        if box["class"] == "Tk":
            continue
        if _has_ancestor_class(box["widget"], ("Canvas",)):
            continue
        if box["class"] in interactive_classes:
            if (
                box["x"] < rb["x"] - 2
                or box["y"] < rb["y"] - 2
                or box["x2"] > rb["x2"] + 2
                or box["y2"] > rb["y2"] + 2
            ):
                clipped.append(
                    f"{box['class']}({box['name']}) bbox=({box['x']},{box['y']},{box['x2']},{box['y2']}) "
                    f"outside root=({rb['x']},{rb['y']},{rb['x2']},{rb['y2']})"
                )
    test_case.assertEqual(clipped, [], f"Clipped/out-of-bounds controls: {clipped}")


class TestUICoreAndLayoutE2E(unittest.TestCase):
    """F16: Modern Desktop UI Core & Layout (Tiers 1 & 2)."""

    def test_T1_F16_01_create_app_returns_tk_and_jarvis_app(self) -> None:
        JarvisApp = require_attr("jarvis.ui", "JarvisApp")
        create_app = require_attr("jarvis.ui", "create_app")
        cfg, svc = _make_service()

        root = None
        try:
            result = create_app(config=cfg, assistant_service=svc)
            self.assertIsInstance(result, tuple)
            self.assertEqual(len(result), 2)
            root, app = result
            root.withdraw()
            self.assertIsInstance(root, tk.Tk)
            self.assertIsInstance(app, JarvisApp)
            for method_name in (
                "submit_query",
                "trigger_voice",
                "set_state",
                "open_settings",
                "populate_extracted_values",
                "render_response",
            ):
                self.assertTrue(callable(getattr(app, method_name, None)), f"Missing {method_name}")
            pump_tk_events(root)
        finally:
            _destroy_root(root)

    def test_T1_F16_02_window_title_geometry_and_nonzero_bboxes(self) -> None:
        create_app = require_attr("jarvis.ui", "create_app")
        cfg, svc = _make_service(env_values={"JARVIS_BOT_NAME": "Jarvis"})

        root = None
        try:
            root, _app = create_app(config=cfg, assistant_service=svc)
            _map_offscreen(root)
            title = root.title()
            self.assertTrue(title.strip(), "Window title must not be empty")
            self.assertGreaterEqual(root.winfo_width(), 500)
            self.assertGreaterEqual(root.winfo_height(), 350)

            boxes = collect_widget_bboxes(root)
            self.assertGreater(len(boxes), 3, "Expected mapped UI widgets")
            for box in boxes:
                self.assertGreater(box["width"], 0)
                self.assertGreater(box["height"], 0)
        finally:
            _destroy_root(root)

    def test_T1_F16_03_no_overlapping_sibling_controls(self) -> None:
        create_app = require_attr("jarvis.ui", "create_app")
        cfg, svc = _make_service()

        root = None
        try:
            root, _app = create_app(config=cfg, assistant_service=svc)
            _map_offscreen(root)
            boxes = collect_widget_bboxes(root)
            _assert_no_overlapping_siblings(self, boxes)
        finally:
            _destroy_root(root)

    def test_T1_F16_04_primary_controls_fit_inside_window_bounds(self) -> None:
        create_app = require_attr("jarvis.ui", "create_app")
        cfg, svc = _make_service()

        root = None
        try:
            root, _app = create_app(config=cfg, assistant_service=svc)
            _map_offscreen(root)
            boxes = collect_widget_bboxes(root)
            _assert_controls_in_bounds(self, boxes)
        finally:
            _destroy_root(root)

    def test_T1_F16_05_import_app_subprocess_non_blocking(self) -> None:
        require_module("jarvis.ui")
        app_file = PROJECT_ROOT / "app.py"
        if not app_file.exists():
            if is_strict_mode():
                self.fail("app.py missing in strict E2E mode")
            self.skipTest("Pending implementation: app.py")

        with clean_env_vars() as env_dict:
            env_copy = dict(env_dict)
        proc = subprocess.run(
            [str(PYTHON_EXE), "-c", "import app; print('IMPORTED_OK')"],
            cwd=str(PROJECT_ROOT),
            env=env_copy,
            capture_output=True,
            text=True,
            timeout=10.0,
        )
        self.assertEqual(proc.returncode, 0, f"stderr={proc.stderr}")
        self.assertIn("IMPORTED_OK", proc.stdout)
        self.assertNotIn("Traceback", proc.stderr)

    def test_T2_F16_01_compact_resize_720x520_no_overlap_or_clipping(self) -> None:
        create_app = require_attr("jarvis.ui", "create_app")
        cfg, svc = _make_service()

        root = None
        try:
            root, _app = create_app(config=cfg, assistant_service=svc)
            _map_offscreen(root, geometry="720x520")
            boxes = collect_widget_bboxes(root)
            _assert_no_overlapping_siblings(self, boxes)
            _assert_controls_in_bounds(self, boxes)
        finally:
            _destroy_root(root)

    def test_T2_F16_02_large_resize_1440x900_expands_cleanly(self) -> None:
        create_app = require_attr("jarvis.ui", "create_app")
        cfg, svc = _make_service()

        root = None
        try:
            root, _app = create_app(config=cfg, assistant_service=svc)
            _map_offscreen(root, geometry="1440x900")
            self.assertGreaterEqual(root.winfo_width(), 1400)
            self.assertGreaterEqual(root.winfo_height(), 850)
            boxes = collect_widget_bboxes(root)
            _assert_no_overlapping_siblings(self, boxes)
            _assert_controls_in_bounds(self, boxes)
        finally:
            _destroy_root(root)

    def test_T2_F16_03_create_app_with_defaults_none_none(self) -> None:
        create_app = require_attr("jarvis.ui", "create_app")
        JarvisApp = require_attr("jarvis.ui", "JarvisApp")

        root = None
        try:
            with clean_env_vars():
                root, app = create_app(config=None, assistant_service=None)
            root.withdraw()
            self.assertIsInstance(root, tk.Tk)
            self.assertIsInstance(app, JarvisApp)
            pump_tk_events(root)
        finally:
            _destroy_root(root)

    def test_T2_F16_04_clean_destroy_without_background_thread_errors(self) -> None:
        create_app = require_attr("jarvis.ui", "create_app")
        clock = FixedClock(datetime(2026, 11, 27, 9, 30, 0))
        _cfg, svc = _make_service(clock=clock)

        thread_errors: List[Any] = []
        orig_hook = getattr(threading, "excepthook", None)

        def _capture_thread_exc(args: Any) -> None:
            thread_errors.append(args)

        if orig_hook is not None:
            threading.excepthook = _capture_thread_exc  # type: ignore[assignment]

        root = None
        try:
            root, app = create_app(config=_cfg, assistant_service=svc)
            root.withdraw()
            app.submit_query("what time is it")
            pump_tk_events(root)
            _destroy_root(root)
            root = None
        finally:
            if orig_hook is not None:
                threading.excepthook = orig_hook  # type: ignore[assignment]
            _destroy_root(root)

        self.assertEqual(thread_errors, [], f"Background thread errors after destroy: {thread_errors}")

    def test_T2_F16_05_twenty_rapid_sequential_render_response_calls(self) -> None:
        create_app = require_attr("jarvis.ui", "create_app")
        AssistantResponse = require_attr("jarvis.models", "AssistantResponse")
        AssistantState = require_attr("jarvis.models", "AssistantState")
        cfg, svc = _make_service()

        root = None
        try:
            root, app = create_app(config=cfg, assistant_service=svc)
            root.withdraw()
            for idx in range(20):
                resp = AssistantResponse(
                    ok=True,
                    state=AssistantState.IDLE,
                    reply=f"Sequential reply #{idx}",
                    action="chat",
                    data={"seq": idx},
                    extracted_values={"iteration": str(idx), "status": "ok"},
                    used_llm=True,
                )
                app.render_response(resp)
            pump_tk_events(root)
            blobs = _collect_text_blobs(root)
            self.assertIn("Sequential reply #19", blobs["all"])
            self.assertIn("19", blobs["all"])
        finally:
            _destroy_root(root)


class TestUIStatusAndFeedbackE2E(unittest.TestCase):
    """F17: UI Status & Feedback Indicators (Tiers 1 & 2)."""

    def test_T1_F17_01_initial_state_is_idle(self) -> None:
        create_app = require_attr("jarvis.ui", "create_app")
        AssistantState = require_attr("jarvis.models", "AssistantState")
        cfg, svc = _make_service()

        root = None
        try:
            root, app = create_app(config=cfg, assistant_service=svc)
            root.withdraw()
            pump_tk_events(root)
            blobs = _collect_text_blobs(root)
            joined = blobs["labels_joined"].lower()
            self.assertTrue(
                "idle" in joined or "ready" in joined,
                f"Expected initial IDLE/Ready indicator in labels, got: {blobs['labels']}",
            )
            if hasattr(app, "current_state"):
                self.assertEqual(app.current_state, AssistantState.IDLE)
        finally:
            _destroy_root(root)

    def test_T1_F17_02_set_state_listening_displays_custom_text(self) -> None:
        create_app = require_attr("jarvis.ui", "create_app")
        AssistantState = require_attr("jarvis.models", "AssistantState")
        cfg, svc = _make_service()

        root = None
        try:
            root, app = create_app(config=cfg, assistant_service=svc)
            root.withdraw()
            app.set_state(AssistantState.LISTENING, "Listening...")
            pump_tk_events(root)
            blobs = _collect_text_blobs(root)
            self.assertIn("Listening...", blobs["labels_joined"])
        finally:
            _destroy_root(root)

    def test_T1_F17_03_set_state_processing_and_speaking(self) -> None:
        create_app = require_attr("jarvis.ui", "create_app")
        AssistantState = require_attr("jarvis.models", "AssistantState")
        cfg, svc = _make_service()

        root = None
        try:
            root, app = create_app(config=cfg, assistant_service=svc)
            root.withdraw()
            app.set_state(AssistantState.PROCESSING, "Thinking on query")
            pump_tk_events(root)
            self.assertIn("Thinking on query", _collect_text_blobs(root)["labels_joined"])

            app.set_state(AssistantState.SPEAKING, "Speaking response")
            pump_tk_events(root)
            self.assertIn("Speaking response", _collect_text_blobs(root)["labels_joined"])
        finally:
            _destroy_root(root)

    def test_T1_F17_04_set_state_error_displays_error_message(self) -> None:
        create_app = require_attr("jarvis.ui", "create_app")
        AssistantState = require_attr("jarvis.models", "AssistantState")
        cfg, svc = _make_service()

        root = None
        try:
            root, app = create_app(config=cfg, assistant_service=svc)
            root.withdraw()
            app.set_state(AssistantState.ERROR, "Missing API Key")
            pump_tk_events(root)
            self.assertIn("Missing API Key", _collect_text_blobs(root)["labels_joined"])
        finally:
            _destroy_root(root)

    def test_T1_F17_05_background_submit_query_transitions_processing_to_idle(self) -> None:
        create_app = require_attr("jarvis.ui", "create_app")
        clock = FixedClock(datetime(2026, 11, 27, 9, 30, 0))
        cfg, svc = _make_service(clock=clock)

        root = None
        try:
            root, app = create_app(config=cfg, assistant_service=svc)
            root.withdraw()
            app.submit_query("what time is it")

            def _done() -> bool:
                blobs = _collect_text_blobs(root)
                joined_labels = blobs["labels_joined"].lower()
                return "09:30:00" in blobs["all"] and ("idle" in joined_labels or "ready" in joined_labels)

            completed = pump_tk_events(root, predicate=_done, timeout_sec=4.0)
            self.assertTrue(completed, f"Timed out waiting for IDLE + reply; blobs={_collect_text_blobs(root)}")
        finally:
            _destroy_root(root)

    def test_T2_F17_01_set_state_idle_none_uses_non_empty_default_label(self) -> None:
        create_app = require_attr("jarvis.ui", "create_app")
        AssistantState = require_attr("jarvis.models", "AssistantState")
        cfg, svc = _make_service()

        root = None
        try:
            root, app = create_app(config=cfg, assistant_service=svc)
            root.withdraw()
            app.set_state(AssistantState.ERROR, "Temporary error")
            pump_tk_events(root)
            app.set_state(AssistantState.IDLE, None)
            pump_tk_events(root)

            blobs = _collect_text_blobs(root)
            joined = blobs["labels_joined"].lower()
            self.assertNotIn("temporary error", joined)
            self.assertTrue("idle" in joined or "ready" in joined)
        finally:
            _destroy_root(root)

    def test_T2_F17_02_long_250_char_error_status_does_not_push_controls_offscreen(self) -> None:
        create_app = require_attr("jarvis.ui", "create_app")
        AssistantState = require_attr("jarvis.models", "AssistantState")
        cfg, svc = _make_service()

        root = None
        try:
            root, app = create_app(config=cfg, assistant_service=svc)
            _map_offscreen(root, geometry="960x640")
            long_err = "ERR-" + ("X" * 246)
            app.set_state(AssistantState.ERROR, long_err)
            pump_tk_events(root)
            boxes = collect_widget_bboxes(root)
            _assert_controls_in_bounds(self, boxes)
        finally:
            _destroy_root(root)

    def test_T2_F17_03_error_response_from_assistant_transitions_ui_to_error(self) -> None:
        create_app = require_attr("jarvis.ui", "create_app")
        transport = FakeLLMTransport(responses=[(401, {"error": {"message": "Invalid API key"}})])
        cfg, svc = _make_service(
            env_values={"JARVIS_LLM_API_KEY": DUMMY_API_KEY},
            transport=transport,
        )

        root = None
        try:
            root, app = create_app(config=cfg, assistant_service=svc)
            root.withdraw()
            app.submit_query("Summarize quantum mechanics for me")

            def _errored() -> bool:
                blobs = _collect_text_blobs(root)
                labels_lower = blobs["labels_joined"].lower()
                return "error" in labels_lower or "401" in labels_lower or "api key" in labels_lower

            ok = pump_tk_events(root, predicate=_errored, timeout_sec=4.0)
            self.assertTrue(ok, f"Expected ERROR feedback in UI; got {_collect_text_blobs(root)}")
        finally:
            _destroy_root(root)

    def test_T2_F17_04_voice_failure_transitions_ui_to_error_and_remains_usable(self) -> None:
        create_app = require_attr("jarvis.ui", "create_app")
        clock = FixedClock(datetime(2026, 11, 27, 15, 20, 10))
        stt_factory = FakeSTTFactory(raise_exc=RuntimeError("Microphone disconnected"))
        cfg, svc = _make_service(clock=clock, stt_factory=stt_factory)

        root = None
        try:
            root, app = create_app(config=cfg, assistant_service=svc)
            root.withdraw()
            app.trigger_voice()

            def _voice_err() -> bool:
                blobs = _collect_text_blobs(root)
                labels_lower = blobs["labels_joined"].lower()
                return "error" in labels_lower or "microphone" in labels_lower

            self.assertTrue(pump_tk_events(root, predicate=_voice_err, timeout_sec=4.0))

            app.submit_query("what time is it")
            recovered = pump_tk_events(
                root,
                predicate=lambda: "15:20:10" in _collect_text_blobs(root)["all"],
                timeout_sec=4.0,
            )
            self.assertTrue(recovered, "UI failed to recover for subsequent text query")
        finally:
            _destroy_root(root)

    def test_T2_F17_05_rapid_state_sequence_transitions_cleanly(self) -> None:
        create_app = require_attr("jarvis.ui", "create_app")
        AssistantState = require_attr("jarvis.models", "AssistantState")
        cfg, svc = _make_service()

        root = None
        try:
            root, app = create_app(config=cfg, assistant_service=svc)
            root.withdraw()
            sequence = [
                (AssistantState.IDLE, "Idle 0"),
                (AssistantState.LISTENING, "Listening 1"),
                (AssistantState.PROCESSING, "Processing 2"),
                (AssistantState.SPEAKING, "Speaking 3"),
                (AssistantState.IDLE, "Ready final"),
            ]
            for st, msg in sequence:
                app.set_state(st, msg)
            pump_tk_events(root)
            labels_joined = _collect_text_blobs(root)["labels_joined"]
            self.assertIn("Ready final", labels_joined)
            self.assertNotIn("Processing 2", labels_joined)
        finally:
            _destroy_root(root)


class TestUIControlsAndDataPanelE2E(unittest.TestCase):
    """F18: Interactive Controls & Retrieved Data Panel (Tiers 1 & 2)."""

    def test_T1_F18_01_submit_query_appends_prompt_and_reply_to_transcript(self) -> None:
        create_app = require_attr("jarvis.ui", "create_app")
        clock = FixedClock(datetime(2026, 11, 27, 9, 30, 0))
        cfg, svc = _make_service(clock=clock)

        root = None
        try:
            root, app = create_app(config=cfg, assistant_service=svc)
            root.withdraw()
            app.submit_query("what time is it")

            ok = pump_tk_events(
                root,
                predicate=lambda: "09:30:00" in _collect_text_blobs(root)["transcript"],
                timeout_sec=4.0,
            )
            self.assertTrue(ok)
            transcript = _collect_text_blobs(root)["transcript"]
            self.assertIn("what time is it", transcript)
            self.assertIn("09:30:00", transcript)
        finally:
            _destroy_root(root)

    def test_T1_F18_02_populate_extracted_values_renders_keys_and_values(self) -> None:
        create_app = require_attr("jarvis.ui", "create_app")
        cfg, svc = _make_service()

        root = None
        try:
            root, app = create_app(config=cfg, assistant_service=svc)
            root.withdraw()
            app.populate_extracted_values({"topic": "Mars", "temp": "-60C"})
            pump_tk_events(root)

            all_text = _collect_text_blobs(root)["all"]
            self.assertIn("topic", all_text)
            self.assertIn("Mars", all_text)
            self.assertIn("temp", all_text)
            self.assertIn("-60C", all_text)
        finally:
            _destroy_root(root)

    def test_T1_F18_03_render_response_displays_reply_and_extracted_values(self) -> None:
        create_app = require_attr("jarvis.ui", "create_app")
        AssistantResponse = require_attr("jarvis.models", "AssistantResponse")
        AssistantState = require_attr("jarvis.models", "AssistantState")
        cfg, svc = _make_service()

        root = None
        try:
            root, app = create_app(config=cfg, assistant_service=svc)
            root.withdraw()
            resp = AssistantResponse(
                ok=True,
                state=AssistantState.IDLE,
                reply="Mars averages -60C at the equator.",
                action="wikipedia",
                data={"title": "Mars"},
                extracted_values={"planet": "Mars", "avg_temp": "-60C"},
                used_llm=True,
            )
            app.render_response(resp)
            pump_tk_events(root)

            blobs = _collect_text_blobs(root)
            self.assertIn("Mars averages -60C at the equator.", blobs["all"])
            self.assertIn("planet", blobs["all"])
            self.assertIn("Mars", blobs["all"])
            self.assertIn("avg_temp", blobs["all"])
            self.assertIn("-60C", blobs["all"])
        finally:
            _destroy_root(root)

    def test_T1_F18_04_trigger_voice_captures_stt_and_updates_transcript(self) -> None:
        create_app = require_attr("jarvis.ui", "create_app")
        clock = FixedClock(datetime(2026, 11, 27, 11, 22, 33))
        stt_factory = FakeSTTFactory(text="what time is it")
        cfg, svc = _make_service(clock=clock, stt_factory=stt_factory)

        root = None
        try:
            root, app = create_app(config=cfg, assistant_service=svc)
            root.withdraw()
            app.trigger_voice()

            ok = pump_tk_events(
                root,
                predicate=lambda: (
                    "11:22:33" in _collect_text_blobs(root)["transcript"]
                    and "what time is it" in _collect_text_blobs(root)["transcript"]
                ),
                timeout_sec=4.0,
            )
            self.assertTrue(ok)
            self.assertGreaterEqual(stt_factory.calls, 1)
            self.assertIn("what time is it", _collect_text_blobs(root)["transcript"])
        finally:
            _destroy_root(root)

    def test_T1_F18_05_open_settings_opens_non_blocking_toplevel_with_config_widgets(self) -> None:
        create_app = require_attr("jarvis.ui", "create_app")
        cfg, svc = _make_service(env_values={"JARVIS_USER_NAME": "Jordan"})

        root = None
        try:
            root, app = create_app(config=cfg, assistant_service=svc)
            root.withdraw()
            app.open_settings()
            pump_tk_events(root)

            toplevels = [w for w in root.winfo_children() if isinstance(w, tk.Toplevel)]
            self.assertTrue(toplevels, "open_settings() must open a non-blocking Toplevel dialog")
            dlg = toplevels[0]
            self.assertTrue(bool(dlg.winfo_exists()))

            dlg_widgets = _walk_widgets(dlg)
            entry_widgets = [
                w for w in dlg_widgets if w.winfo_class() in ("Entry", "TEntry", "TCombobox")
            ]
            button_widgets = [
                w for w in dlg_widgets if w.winfo_class() in ("Button", "TButton")
            ]
            self.assertTrue(entry_widgets, "Settings dialog must contain editable config fields")
            self.assertTrue(button_widgets, "Settings dialog must contain action buttons")
            dlg.destroy()
        finally:
            _destroy_root(root)

    def test_T2_F18_01_empty_and_whitespace_submit_query_handled_gracefully(self) -> None:
        create_app = require_attr("jarvis.ui", "create_app")
        transport = FakeLLMTransport()
        clock = FixedClock(datetime(2026, 11, 27, 9, 45, 0))
        cfg, svc = _make_service(
            env_values={"JARVIS_LLM_API_KEY": DUMMY_API_KEY},
            clock=clock,
            transport=transport,
        )

        root = None
        try:
            root, app = create_app(config=cfg, assistant_service=svc)
            root.withdraw()
            app.submit_query("")
            app.submit_query("   \t\n  ")
            pump_tk_events(root)
            self.assertEqual(len(transport.requests), 0)

            app.submit_query("what time is it")
            ok = pump_tk_events(
                root,
                predicate=lambda: "09:45:00" in _collect_text_blobs(root)["transcript"],
                timeout_sec=4.0,
            )
            self.assertTrue(ok)
        finally:
            _destroy_root(root)

    def test_T2_F18_02_populate_extracted_values_empty_dict_resets_display(self) -> None:
        create_app = require_attr("jarvis.ui", "create_app")
        cfg, svc = _make_service()

        root = None
        try:
            root, app = create_app(config=cfg, assistant_service=svc)
            root.withdraw()
            app.populate_extracted_values({"city": "Tokyo", "population": "14M"})
            pump_tk_events(root)
            self.assertIn("Tokyo", _collect_text_blobs(root)["all"])

            app.populate_extracted_values({})
            pump_tk_events(root)
            self.assertNotIn("Tokyo", _collect_text_blobs(root)["all"])
        finally:
            _destroy_root(root)

    def test_T2_F18_03_populate_extracted_values_nested_dict_list_unicode(self) -> None:
        create_app = require_attr("jarvis.ui", "create_app")
        cfg, svc = _make_service()

        root = None
        try:
            root, app = create_app(config=cfg, assistant_service=svc)
            root.withdraw()
            app.populate_extracted_values(
                {
                    "city": "São Paulo",
                    "temps": [21, 24],
                    "meta": {"unit": "C"},
                }
            )
            pump_tk_events(root)
            all_text = _collect_text_blobs(root)["all"]
            self.assertIn("São Paulo", all_text)
            self.assertIn("21", all_text)
            self.assertIn("24", all_text)
            self.assertIn("unit", all_text)
        finally:
            _destroy_root(root)

    def test_T2_F18_04_long_2500_char_reply_stays_scrollable_and_within_bounds(self) -> None:
        create_app = require_attr("jarvis.ui", "create_app")
        AssistantResponse = require_attr("jarvis.models", "AssistantResponse")
        AssistantState = require_attr("jarvis.models", "AssistantState")
        cfg, svc = _make_service()

        root = None
        try:
            root, app = create_app(config=cfg, assistant_service=svc)
            _map_offscreen(root, geometry="1000x680")
            long_reply = "BEGIN_MARKER " + ("word " * 490) + "END_MARKER"
            self.assertGreaterEqual(len(long_reply), 2400)
            resp = AssistantResponse(
                ok=True,
                state=AssistantState.IDLE,
                reply=long_reply,
                action="chat",
                data={},
                extracted_values={},
                used_llm=True,
            )
            app.render_response(resp)
            pump_tk_events(root)

            transcript = _collect_text_blobs(root)["transcript"]
            self.assertIn("BEGIN_MARKER", transcript)
            self.assertIn("END_MARKER", transcript)
            boxes = collect_widget_bboxes(root)
            _assert_controls_in_bounds(self, boxes)
        finally:
            _destroy_root(root)

    def test_T2_F18_05_clear_conversation_resets_transcript_and_allows_next_query(self) -> None:
        create_app = require_attr("jarvis.ui", "create_app")
        clock = FixedClock(datetime(2026, 11, 27, 9, 30, 0))
        cfg, svc = _make_service(clock=clock)

        root = None
        try:
            root, app = create_app(config=cfg, assistant_service=svc)
            root.withdraw()
            app.submit_query("what time is it")
            ok1 = pump_tk_events(
                root,
                predicate=lambda: "09:30:00" in _collect_text_blobs(root)["transcript"],
                timeout_sec=4.0,
            )
            self.assertTrue(ok1)

            clear_buttons = _find_buttons(root, ["clear"])
            if clear_buttons:
                clear_buttons[0].invoke()
            elif callable(getattr(app, "clear_conversation", None)):
                app.clear_conversation()
            else:
                self.fail("Expected a Clear button or clear_conversation() hook on JarvisApp")

            pump_tk_events(root)
            self.assertNotIn("09:30:00", _collect_text_blobs(root)["transcript"])

            clock.set(datetime(2026, 11, 27, 10, 15, 45))
            app.submit_query("what time is it")
            ok2 = pump_tk_events(
                root,
                predicate=lambda: "10:15:45" in _collect_text_blobs(root)["transcript"],
                timeout_sec=4.0,
            )
            self.assertTrue(ok2)
        finally:
            _destroy_root(root)
