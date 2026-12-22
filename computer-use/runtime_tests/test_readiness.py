#!/usr/bin/env python3
"""Readiness waits (change, stillness and process idleness together) and the open action."""

import os
import socket
import sys
import tempfile
import threading
from pathlib import Path

from runtime_test_support import *  # noqa: F401,F403
from runtime_test_support import launch, network_activity, readiness
from runtime_tests.gui_test_helpers import captured, patch_gui_capture

WIDTH, HEIGHT = 64, 48


def picture(value=0, box=None):
    """A solid frame, optionally with a white box (x, y, width, height)."""
    data = bytearray([value]) * (WIDTH * HEIGHT * 3)
    if box:
        x, y, width, height = box
        for row in range(y, y + height):
            start = (row * WIDTH + x) * 3
            data[start:start + width * 3] = b"\xff" * (width * 3)
    return {"data": bytes(data), "stride": WIDTH * 3, "channels": 3,
            "width": WIDTH, "height": HEIGHT}


class Desktop:
    """A desktop whose frame and CPU use are functions of the simulated time."""

    def __init__(self, frame_at, cpu_at=lambda now: 0.0, blocked_at=lambda now: False,
                 network_used=lambda *_: False):
        self.now = 0.0
        self.network_used = network_used
        self.frame_at, self.cpu_at, self.blocked_at = frame_at, cpu_at, blocked_at

    def sleep(self, seconds):
        self.now += seconds

    def sample(self):
        # cpu_at is the share of one CPU in use; a sample covers one poll.
        return self.cpu_at(self.now) * readiness.POLL_SECONDS, self.blocked_at(self.now)

    def wait(self, seconds, **options):
        with mock.patch.object(
                readiness, "capture_window_pixels", side_effect=lambda _: self.frame_at(self.now)), \
                mock.patch.object(readiness, "network_used", self.network_used):
            return readiness.wait_until_ready(
                {}, seconds, clock=lambda: self.now, sleep=self.sleep, activity=self, **options)


class ReadinessTests(unittest.TestCase):
    old, new = picture(0), picture(200)

    def test_ends_once_a_change_has_come_to_rest(self):
        desktop = Desktop(lambda now: self.new if now >= 0.2 else self.old)
        result = desktop.wait(3.0)
        self.assertTrue(result["ready"])
        self.assertAlmostEqual(result["elapsed_s"], 0.5, delta=0.06)
        self.assertIs(result["settle"]["pixels"], self.new)

    def test_network_use_since_the_input_keeps_the_full_wait(self):
        asked = []
        desktop = Desktop(lambda now: self.new if now >= 0.2 else self.old,
                          network_used=lambda seconds, _pids: asked.append(seconds) or True)
        result = desktop.wait(3.0)
        self.assertFalse(result["ready"])
        self.assertAlmostEqual(result["elapsed_s"], 3.0, delta=0.06)
        self.assertEqual(len(asked), 1)
        self.assertGreater(asked[0], readiness.INPUT_LEAD_SECONDS)

    def test_network_use_can_be_waited_for_with_a_limit(self):
        desktop = Desktop(lambda now: self.new if now >= 0.2 else self.old,
                          network_used=lambda *_: True)
        result = desktop.wait(10.0, network_limit=2.0)
        self.assertTrue(result["ready"])
        self.assertAlmostEqual(result["elapsed_s"], 2.5, delta=0.1)

    def test_a_change_made_while_input_was_sent_counts(self):
        desktop = Desktop(lambda now: self.new)
        result = desktop.wait(3.0, reference=self.old)
        self.assertTrue(result["ready"])
        self.assertLess(result["elapsed_s"], 0.4)

    def test_runs_in_full_when_nothing_changes(self):
        result = Desktop(lambda now: self.old).wait(1.0, reference=self.old)
        self.assertFalse(result["ready"])
        self.assertAlmostEqual(result["elapsed_s"], 1.0, delta=0.01)

    def test_a_still_screen_is_not_ready_while_an_application_works(self):
        # A first paint at 0.1 s, then a silent load until 1.5 s.
        desktop = Desktop(lambda now: self.new if now >= 0.1 else self.old,
                          cpu_at=lambda now: 0.9 if now < 1.5 else 0.0)
        result = desktop.wait(5.0)
        self.assertTrue(result["ready"])
        self.assertGreater(result["elapsed_s"], 1.5)

    def test_a_still_screen_is_not_ready_during_disk_wait(self):
        desktop = Desktop(lambda now: self.new if now >= 0.1 else self.old,
                          blocked_at=lambda now: now < 1.0)
        self.assertGreater(desktop.wait(5.0)["elapsed_s"], 1.0)

    def test_an_animation_uses_the_whole_limit(self):
        desktop = Desktop(lambda now: picture(int(now * 100) % 250))
        result = desktop.wait(1.0)
        self.assertFalse(result["ready"])
        self.assertTrue(result["changed"])

    def test_a_blinking_caret_is_neither_a_change_nor_unrest(self):
        caret = picture(0, (10, 10, 2, 14))
        blinking = Desktop(lambda now: caret if int(now * 10) % 2 else self.old)
        self.assertFalse(blinking.wait(1.0)["changed"])
        typed = Desktop(lambda now: caret if int(now * 10) % 2 else self.old)
        self.assertTrue(typed.wait(1.0, reference=self.new)["ready"])

    def test_a_launch_needs_its_window_as_well(self):
        desktop = Desktop(lambda now: self.new if now >= 0.1 else self.old)
        result = desktop.wait(5.0, reacted=lambda: desktop.now >= 2.0)
        self.assertGreaterEqual(result["elapsed_s"], 2.0)
        self.assertTrue(result["ready"])

    def test_unchanged_limit_ends_an_idle_wait(self):
        result = Desktop(lambda now: self.old).wait(10.0, unchanged_limit=3.0)
        self.assertTrue(result["ready"])
        self.assertAlmostEqual(result["elapsed_s"], 3.0, delta=0.06)

    def test_changed_box_is_exact(self):
        self.assertIsNone(readiness.changed_box(self.old, picture(0)))
        self.assertEqual(readiness.changed_box(self.old, picture(0, (5, 7, 9, 3))), (5, 7, 9, 3))
        self.assertEqual(readiness.changed_box(self.old, self.new), (0, 0, WIDTH, HEIGHT))

    def test_process_activity_counts_new_processes_and_skips_the_x_server(self):
        with tempfile.TemporaryDirectory() as root:
            def process(pid, name, ticks, state="S"):
                path = Path(root, str(pid))
                path.mkdir(exist_ok=True)
                (path / "stat").write_text(
                    "{} ({}) {} ".format(pid, name, state) + "0 " * 10 + "{} 0 0 0".format(ticks))
            process(10, "my app (1)", 100)
            process(11, "Xvfb", 100)
            activity = readiness.ProcessActivity(proc_root=root, own_pid=99)
            self.assertEqual(activity.sample(), (0.0, False))
            process(10, "my app (1)", 150)
            process(11, "Xvfb", 900)
            process(12, "child", 50, state="D")
            used, blocked = activity.sample()
            self.assertAlmostEqual(used, 100 / os.sysconf("SC_CLK_TCK"))
            self.assertTrue(blocked)


class GuiWaitBatchTests(unittest.TestCase):
    bounds = {"x": 0.0, "y": 0.0, "width": 1000.0, "height": 700.0}
    pixels = {"data": b"\0\0\0", "stride": 3, "channels": 3, "width": 1, "height": 1}

    def run_batch(self, actions, ready):
        result = {"ready": ready, "elapsed_s": 0.4, "changed": True, "settle": {
            "stable": True, "elapsed_ms": 400, "polls": 6, "pixels": self.pixels,
            "stable_samples": 6, "stable_for_ms": 300}}
        with mock.patch.object(runtime, "desktop_bounds", return_value=self.bounds), \
                mock.patch.object(runtime, "parse_key", return_value=([], "F2")), \
                mock.patch.object(runtime, "execute_gui_action") as execute, \
                mock.patch.object(runtime, "capture_window_pixels", return_value=self.pixels), \
                mock.patch.object(runtime, "wait_until_ready", return_value=result) as wait, \
                mock.patch.object(runtime, "wait_for_gui_settle",
                                  return_value={"stable": False, "elapsed_ms": 800, "polls": 8,
                                                "timed_out": True}) as settle, \
                patch_gui_capture(return_value={
                    "frameId": "layout", "screenshotPngBase64": "png", "pixels": self.pixels}):
            response = runtime.perform_gui(actions)
        self.assertTrue(response["ok"], response)
        self.assertEqual(response["dispatched"], len(actions))
        return execute, wait, settle

    def test_stacked_waits_are_one_wait_and_replace_the_settle(self):
        execute, wait, settle = self.run_batch(
            [{"type": "keypress", "keys": ["F2"]}, {"type": "wait"}, {"type": "wait"}], True)
        self.assertEqual(execute.call_count, 1)
        wait.assert_called_once()
        self.assertEqual(wait.call_args.args[1], 2.0)
        self.assertIs(wait.call_args.kwargs["reference"], self.pixels)
        self.assertEqual(wait.call_args.kwargs["unchanged_limit"], 1.0)
        settle.assert_not_called()

    def test_a_wait_without_input_before_it_keeps_its_length(self):
        _, wait, _ = self.run_batch([{"type": "wait"}, {"type": "wait"}], True)
        self.assertIsNone(wait.call_args.kwargs["reference"])
        self.assertIsNone(wait.call_args.kwargs["unchanged_limit"])

    def test_input_after_a_wait_is_waited_for_again(self):
        _, wait, settle = self.run_batch(
            [{"type": "keypress", "keys": ["F2"]}, {"type": "wait"},
             {"type": "keypress", "keys": ["ENTER"]}, {"type": "wait"}], True)
        self.assertEqual(wait.call_count, 2)
        settle.assert_not_called()
        _, _, settle = self.run_batch(
            [{"type": "wait"}, {"type": "keypress", "keys": ["ENTER"]}], True)
        settle.assert_called_once()

    def test_a_wait_that_ran_out_keeps_the_settle_check(self):
        _, _, settle = self.run_batch([{"type": "keypress", "keys": ["F2"]}, {"type": "wait"}], False)
        settle.assert_called_once()


class OpenBatchTests(unittest.TestCase):
    bounds, pixels = GuiWaitBatchTests.bounds, GuiWaitBatchTests.pixels

    def run_open(self, following, before, after, shown=None):
        ready = {"ready": True, "elapsed_s": 3.0, "changed": False, "settle": {
            "stable": True, "elapsed_ms": 3000, "polls": 60, "pixels": self.pixels,
            "stable_samples": 60, "stable_for_ms": 3000}}
        application = mock.Mock(**{"owns.return_value": True})
        with mock.patch.object(runtime, "desktop_bounds", return_value=self.bounds), \
                mock.patch.object(runtime, "parse_key", return_value=([], "ENTER")), \
                mock.patch.object(runtime, "execute_gui_action") as execute, \
                mock.patch.object(runtime, "open_command", return_value=application), \
                mock.patch.object(runtime, "launch"), \
                mock.patch.object(runtime, "window_showing_file", return_value=shown), \
                mock.patch.object(runtime, "request_window_activation"), \
                mock.patch.object(runtime, "x11_root_window_state", side_effect=[before] + [after] * 9), \
                mock.patch.object(runtime, "capture_window_pixels", return_value=self.pixels), \
                mock.patch.object(runtime, "wait_until_ready", return_value=ready), \
                patch_gui_capture(return_value={
                    "frameId": "layout", "screenshotPngBase64": "png", "pixels": self.pixels}):
            return runtime.perform_gui([{"type": "open", "target": "App"}, *following]), execute

    old = {"windowIds": {"0x1", "0x2"}, "activeWindow": "0x1"}
    enter = {"type": "keypress", "keys": ["ENTER"]}

    def test_input_after_an_open_without_a_window_is_not_sent(self):
        for following in ([self.enter], [{"type": "wait"}, self.enter]):
            response, execute = self.run_open(following, self.old, self.old)
            execute.assert_not_called()
            self.assertFalse(response["ok"])
            self.assertIn("it showed no new window", response["error"])
            self.assertTrue(response["effect_unknown"])

    def test_input_follows_a_window_that_came_to_the_front(self):
        for after, shown in (({"windowIds": {"0x1", "0x2", "0x3"}, "activeWindow": "0x3"}, None),
                             ({"windowIds": {"0x1", "0x2"}, "activeWindow": "0x2"}, None),
                             (self.old, "0x00000001")):  # it already was in front
            response, execute = self.run_open([self.enter], self.old, after, shown)
            self.assertTrue(response["ok"], response)
            execute.assert_called_once()

    def test_an_open_without_input_after_it_only_reports(self):
        response, _ = self.run_open([{"type": "wait"}], self.old, self.old)
        self.assertTrue(response["ok"], response)


class Entry:
    def __init__(self, name, executable, identifier=None, shown=True, command=None, terminal=False):
        self.name, self.executable, self.shown, self.terminal = name, executable, shown, terminal
        self.identifier = identifier or executable + ".desktop"
        self.command = command or executable + " %U"

    def get_display_name(self): return self.name
    def get_name(self): return self.name
    def get_id(self): return self.identifier
    def get_executable(self): return self.executable
    def get_nodisplay(self): return not self.shown
    def get_boolean(self, key): return key == "Terminal" and self.terminal
    def get_commandline(self): return self.command


class OpenTargetTests(unittest.TestCase):
    entries = [Entry("Thunar File Manager", "thunar"), Entry("File Manager Settings", "thunar-settings"),
               Entry("LibreOffice Calc", "libreoffice", "libreoffice-calc.desktop"),
               Entry("LibreOffice Draw", "libreoffice", "libreoffice-draw.desktop", shown=False),
               Entry("Window Manager", "xfwm4-settings", "xfce-wm-settings.desktop"), Entry("Python", "python3", terminal=True)]

    def test_application_names_resolve_by_name_id_or_executable(self):
        for name, wanted in (("thunar", 0), ("LIBREOFFICE CALC", 2), ("libreoffice-calc", 2),
                             ("File Manager Settings", 1), ("libreoffice", 2), ("Calc", 2),
                             # Longer and shorter forms of one name.
                             ("Window Manager Settings", 4), ("localc", 2),
                             ("xfce4-wm-settings", 4)):
            self.assertIs(launch.find_application(name, self.entries), self.entries[wanted], name)

    def test_unknown_and_ambiguous_names_list_the_choices(self):
        for name, text in (("Nonesuch", "No application"), ("file manager", "More than one"),
                           # The middle of a word, a hidden entry, a terminal program, nothing.
                           ("eoffice", "No application"), ("LibreOffice Draw", "No application"),
                           ("python3", "No application"), (" ", "No application")):
            with self.assertRaises(runtime.OperationFailure) as caught:
                launch.find_application(name, self.entries)
            self.assertIn(text, str(caught.exception))
            self.assertIn("File Manager Settings", str(caught.exception))
            self.assertFalse(caught.exception.input_events_emitted)

    def test_a_field_code_inside_an_argument_is_refused(self):
        for command in ('sh -c "viewer %f"', "viewer --file=%f"):
            with self.assertRaises(runtime.OperationFailure):
                launch.expand_command(command, "/tmp/a; touch x")
        self.assertEqual(launch.expand_command("viewer 100%%f", "/a"), ["viewer", "100%f", "/a"])

    def test_only_a_title_that_names_the_file_identifies_its_window(self):
        path, home = "/home/me/Documents/notes.txt", "/home/me"
        for title in ("/home/me/Documents/notes.txt - Mousepad", "*~/Documents/notes.txt - Mousepad",
                      "~/Documents/notes.txt", "notes.txt (~/Documents) - gedit"):
            self.assertTrue(launch.title_names_file(title, path, home), title)
        # A longer name, a copy in another folder, and a name without its
        # folder can all be a different document.
        for title in ("meeting-notes.txt - Mousepad", "my notes.txt - Mousepad", "notes.txt.bak - Mousepad",
                      "/tmp/notes.txt - Mousepad", "/mnt/home/me/Documents/notes.txt - Mousepad",
                      "notes.txt (/tmp) - gedit", "notes.txt \u2014 LibreOffice Writer", "Notes"):
            self.assertFalse(launch.title_names_file(title, path, home), title)

    def test_two_windows_that_show_the_file_are_no_answer(self):
        application = mock.Mock(shows_pages=False, **{"owns.return_value": True})
        with tempfile.NamedTemporaryFile() as file:
            one = "0x01  0 host {} - Mousepad\n".format(file.name)
            for listing, wanted in ((one, "0x01"), (one + one.replace("0x01", "0x02"), None), ("", None)):
                with mock.patch.object(launch.subprocess, "run", return_value=mock.Mock(stdout=listing)):
                    self.assertEqual(launch.window_showing_file(file.name, application), wanted)

    def test_exec_line_is_filled_without_a_shell(self):
        path = "/tmp/a b; touch x"
        self.assertEqual(launch.expand_command("mousepad %U", path), ["mousepad", path])
        self.assertEqual(launch.expand_command('env A="b c" app --x=%% %i'), ["env", "A=b c", "app", "--x=%"])
        self.assertEqual(launch.expand_command("viewer", path), ["viewer", path])

    def test_missing_path_fails_before_anything_starts(self):
        with self.assertRaises(runtime.OperationFailure) as caught:
            launch.open_command("/nonexistent/file.txt")
        self.assertEqual(caught.exception.failure_code, "open_target_not_found")


@unittest.skipUnless(sys.platform.startswith("linux"), "needs the Linux socket interface")
class NetworkActivityTests(unittest.TestCase):
    def setUp(self):
        self.server = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(self.server.close)
        self.client = socket.create_connection(self.server.getsockname())
        self.addCleanup(self.client.close)
        self.peer, _ = self.server.accept()
        self.addCleanup(self.peer.close)
        try:
            ages = network_activity.connection_ages()
        except OSError:
            ages = {}
        if os.fstat(self.client.fileno()).st_ino not in ages:
            self.skipTest("this kernel does not report connections")

    def test_a_connection_counts_while_data_moves(self):
        self.client.sendall(b"request")
        self.assertTrue(network_activity.network_used(5.0, lambda: {os.getpid()}))
        threading.Event().wait(0.3)
        self.assertFalse(network_activity.network_used(0.1, lambda: {os.getpid()}))

    def test_a_connection_of_a_process_without_a_window_does_not_count(self):
        self.client.sendall(b"request")
        self.assertFalse(network_activity.network_used(5.0, lambda: set()))

    def test_children_of_a_window_process_count(self):
        self.assertIn(os.getpid(), network_activity.with_descendants({os.getppid()}))

    def test_no_figures_means_no_network_use(self):
        with mock.patch.object(network_activity, "connection_ages", side_effect=OSError):
            self.assertFalse(network_activity.network_used(5.0, lambda: {os.getpid()}))


if __name__ == "__main__":
    unittest.main()
