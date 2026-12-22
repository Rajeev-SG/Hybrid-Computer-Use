#!/usr/bin/env python3
"""`open` lets input follow only into a window of the application it opened.

The processes are real; only the X server's answers and the desktop entries
are made up.
"""

import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from runtime_test_support import *  # noqa: F401,F403
from runtime_test_support import launch
from runtime_tests.gui_test_helpers import patch_gui_capture

PIXELS = {"data": b"\0\0\0", "stride": 3, "channels": 3, "width": 1, "height": 1}
ENTER = {"type": "keypress", "keys": ["ENTER"]}
real_run = subprocess.run


class Entry:
    def __init__(self, name, command, types=()):
        self.name, self.command, self.types = name, command, types

    def get_display_name(self): return self.name
    def get_name(self): return self.name
    def get_id(self): return "org.example.{}.desktop".format(self.name)
    def get_executable(self): return self.command.split()[0]
    def get_nodisplay(self): return False
    def get_boolean(self, _key): return False
    def get_string(self, _key): return None
    def get_supported_types(self): return self.types
    def get_commandline(self): return self.command


class Screen:
    """The windows an X server would report, bottom to top, and the active one."""

    def __init__(self):
        self.windows, self.active, self.readable = {}, "0x0", True

    def show(self, window, pid, title, window_class="Unknown", front=True):
        self.windows[window] = (pid, title, window_class)
        if front:
            self.active = window

    def run(self, argv, **options):
        def answer(text, code=0):
            return subprocess.CompletedProcess(argv, code, text, "")
        if argv[:2] == ["xprop", "-root"]:
            return answer("_NET_CLIENT_LIST_STACKING(WINDOW): window id # {}\n"
                          "_NET_ACTIVE_WINDOW(WINDOW): window id # {}\n".format(
                              ", ".join(self.windows), self.active), 0 if self.readable else 1)
        if argv[:2] == ["xprop", "-id"]:
            pid, _title, window_class = self.windows["0x%x" % int(argv[2], 16)]
            return answer(("_NET_WM_PID(CARDINAL) = {}\n".format(pid) if pid else
                           "_NET_WM_PID:  not found.\n")
                          + 'WM_CLASS(STRING) = "instance", "{}"\n'.format(window_class))
        if argv[0] == "wmctrl":
            return answer("".join("0x{:08x}  0 host {}\n".format(int(window, 16), title)
                                  for window, (_pid, title, _class) in self.windows.items()))
        if "x11_client_identity" in " ".join(map(str, argv)):
            return answer("{}")
        return real_run(argv, **options)

    def activate(self, window, *_args, **_options):
        self.active = "0x%x" % int(window, 16)


class OpenOwnershipTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.file = self.folder / "report.txt"
        self.file.write_text("text")
        self.screen, self.launched = Screen(), []

    def program(self, name):
        """A program of its own in its own folder."""
        path = self.folder / name / name
        path.parent.mkdir()
        shutil.copy("/bin/sleep", path)
        return path

    def script(self, name, text):
        path = self.folder / name / name
        path.parent.mkdir()
        path.write_text("#!/bin/sh\n" + text)
        path.chmod(0o755)
        return path

    def start(self, path):
        process = subprocess.Popen([path, "60"])
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        return process.pid

    def open(self, entry, target, meanwhile=lambda pid: None, following=(ENTER,)):
        """Open the target, let things happen, and return the result and whether input was sent."""
        gio = mock.Mock()
        gio.AppInfo.get_all.return_value = [entry]
        gio.AppInfo.get_default_for_type.return_value = entry
        gio.content_type_guess.return_value = ("text/plain", False)
        popen = subprocess.Popen

        def started(*args, **options):
            process = popen(*args, **options)
            if not self.launched:
                self.addCleanup(process.wait)
                self.addCleanup(process.kill)
            self.launched.append(process)
            return process

        def wait(_bounds, _seconds, activity=None, **_options):
            deadline = time.monotonic() + 0.4
            while activity and time.monotonic() < deadline:
                activity.sample()
                if self.launched[0].poll() is not None:
                    break
                time.sleep(0.02)
            meanwhile(self.launched[0].pid)
            return {"ready": True, "elapsed_s": 1.0, "changed": True, "settle": {
                "stable": True, "elapsed_ms": 1000, "polls": 20, "pixels": PIXELS,
                "stable_samples": 20, "stable_for_ms": 1000}}

        with mock.patch.object(launch, "_gio", return_value=gio), \
                mock.patch.object(subprocess, "run", side_effect=self.screen.run), \
                mock.patch.object(subprocess, "Popen", side_effect=started), \
                mock.patch.object(runtime, "desktop_bounds", return_value={
                    "x": 0.0, "y": 0.0, "width": 1000.0, "height": 700.0}), \
                mock.patch.object(runtime, "parse_key", return_value=([], "ENTER")), \
                mock.patch.object(runtime, "execute_gui_action") as execute, \
                mock.patch.object(runtime, "request_window_activation", side_effect=self.screen.activate), \
                mock.patch.object(runtime, "capture_window_pixels", return_value=PIXELS), \
                mock.patch.object(runtime, "wait_until_ready", side_effect=wait), \
                mock.patch.object(runtime, "wait_for_gui_settle", return_value={
                    "stable": True, "elapsed_ms": 1, "polls": 1}), \
                patch_gui_capture(return_value={
                    "frameId": "layout", "screenshotPngBase64": "png", "pixels": PIXELS}):
            response = runtime.perform_gui([{"type": "open", "target": str(target)}, *following])
        return response, execute.called

    def assertStopped(self, outcome, reason):
        response, typed = outcome
        self.assertFalse(typed, "input was sent")
        self.assertFalse(response["ok"], response)
        self.assertIn(reason, response["error"])

    def assertOpened(self, outcome):
        response, typed = outcome
        self.assertTrue(response["ok"], response)
        self.assertTrue(typed)

    # The two ways input reached another application's window.

    def test_a_new_window_of_another_application_stops_the_batch(self):
        other = self.start(self.program("other"))
        editor = Entry("Editor", "{} 60".format(self.program("editor")))
        self.assertStopped(self.open(
            editor, "Editor", lambda pid: self.screen.show("0x9", other, "Update available")),
            "not known to belong to it")

    def test_a_page_titled_like_the_file_is_not_raised(self):
        browser, editor = self.start(self.program("browser")), self.program("editor")
        running = self.start(editor)
        self.screen.show("0x1", browser, "{} - Editor".format(self.file))
        self.screen.show("0x2", running, "report.txt - Editor")
        outcome = self.open(Entry("Editor", "{} %f".format(editor)), self.file)
        self.assertEqual(self.screen.active, "0x2")
        self.assertStopped(outcome, "it showed no new window")

    # Everything else that is not known to be the application's window.

    def test_an_owner_that_cannot_be_determined_stops_the_batch(self):
        editor = Entry("Editor", "{} 60".format(self.program("editor")))
        self.assertStopped(self.open(
            editor, "Editor", lambda pid: self.screen.show("0x9", None, "Editor")),
            "not known to belong to it")

    def test_an_unreadable_window_list_stops_the_batch(self):
        def fail(_pid):
            self.screen.readable = False
        editor = Entry("Editor", "{} 60".format(self.program("editor")))
        self.assertStopped(self.open(editor, "Editor", fail), "window list could not be read")

    def test_its_window_behind_another_new_one_stops_the_batch(self):
        other = self.start(self.program("other"))

        def both(pid):
            self.screen.show("0x8", pid, "Untitled - Editor")
            self.screen.show("0x9", other, "Update available")
        editor = Entry("Editor", "{} 60".format(self.program("editor")))
        self.assertStopped(self.open(editor, "Editor", both), "not known to belong to it")

    def test_another_window_in_front_is_reported_without_input_too(self):
        other = self.start(self.program("other"))
        self.screen.show("0x1", other, "Other")
        editor = Entry("Editor", "{} 60".format(self.program("editor")))
        for following in ((), ({"type": "wait"},)):
            self.launched.clear()
            response, _ = self.open(editor, "Editor", following=following)
            self.assertFalse(response["ok"], response)
            self.assertNotIn("input after it", response["error"])

    def test_two_scripts_of_one_interpreter_are_two_applications(self):
        python = shutil.which("python3")
        scripts = []
        for name in ("one", "two"):
            path = self.folder / (name + ".py")
            path.write_text("import time; time.sleep(60)")
            scripts.append(path)
        process = subprocess.Popen([python, scripts[1]])
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        one = Entry("One", "{} {}".format(python, scripts[0]))
        self.assertStopped(self.open(
            one, "One", lambda pid: self.screen.show("0x9", process.pid, "Two")),
            "not known to belong to it")

    def test_a_browser_window_is_never_recognised_by_its_title(self):
        browser = self.program("browser")
        running = self.start(browser)
        self.screen.show("0x1", running, str(self.file))
        self.screen.show("0x2", running, "Other page")
        self.open(Entry("Browser", "{} %u".format(browser), ["x-scheme-handler/http"]), self.file)
        self.assertEqual(self.screen.active, "0x2")

    # What has to keep working.

    def test_a_window_of_the_started_process(self):
        editor = Entry("Editor", "{} 60".format(self.program("editor")))
        self.assertOpened(self.open(
            editor, "Editor", lambda pid: self.screen.show("0x9", pid, "Untitled - Editor")))

    def test_a_running_process_that_takes_over(self):
        editor = self.program("editor")
        running = self.start(editor)
        self.assertOpened(self.open(
            Entry("Editor", "{} %f".format(editor)), self.file,
            lambda pid: self.screen.show("0x9", running, "report.txt - Editor")))

    def test_a_running_process_from_the_folder_of_the_start_script(self):
        suite = self.program("suite")
        starter = suite.with_name("start")
        starter.write_text("#!/bin/sh\n")
        starter.chmod(0o755)
        running = self.start(suite)
        self.assertOpened(self.open(
            Entry("Suite", "{} %f".format(starter)), self.file,
            lambda pid: self.screen.show("0x9", running, "report.txt - Suite")))

    def test_a_running_process_behind_a_general_launcher(self):
        viewer = self.program("viewer")
        running = self.start(viewer)
        launcher = self.script("launcher", "{} 0.1\n".format(viewer))
        self.assertOpened(self.open(
            Entry("Launcher", str(launcher)), "Launcher",
            lambda pid: self.screen.show("0x9", running, "Viewer")))

    def test_a_child_process_that_outlives_its_parent(self):
        worker, note = self.program("worker"), self.folder / "pid"
        # A session of its own and a parent that ended: only the mark it inherited is left.
        starter = self.script("starter", "setsid {} 60 &\necho $! > {}\n".format(worker, note))

        def show(_pid):
            while not (note.exists() and note.read_text().strip()):
                time.sleep(0.02)
            child = int(note.read_text())
            self.addCleanup(os.kill, child, 9)
            self.screen.show("0x9", child, "Worker")
        self.assertOpened(self.open(Entry("Starter", str(starter)), "Starter", show))

    def test_an_open_file_is_raised(self):
        editor, other = self.program("editor"), self.start(self.program("other"))
        running = self.start(editor)
        self.screen.show("0x1", running, "{} - Editor".format(self.file))
        self.screen.show("0x2", other, "Other")
        self.assertOpened(self.open(Entry("Editor", "{} %f".format(editor)), self.file))
        self.assertEqual(self.screen.active, "0x1")

    def test_a_window_with_the_class_of_the_desktop_entry(self):
        # A service that the desktop's message bus starts has no other link to the entry.
        server = self.start(self.program("server"))
        self.assertOpened(self.open(
            Entry("Terminal", "{} 60".format(self.program("client"))), "Terminal",
            lambda pid: self.screen.show("0x9", server, "~", "org.example.Terminal")))


if __name__ == "__main__":
    unittest.main()
