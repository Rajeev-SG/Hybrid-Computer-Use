"""Replay of recorded calls with AX re-resolution of every click target (hcu/osworld/replay.py)."""

import unittest

from hcu.osworld.replay import (
    Point,
    Replayer,
    Target,
    TieredRunner,
    clean_gui_action,
    hit_test,
    image_to_screen,
    resolve,
    screen_to_image,
)

IMAGE = (1229, 768)
SCREEN = (1280, 800)

TREE = [
    {"role": "window", "name": "Documents", "bounds": [0, 0, 650, 514], "depth": 0},
    {"role": "toolbar", "bounds": [5, 54, 640, 42], "depth": 1},
    {"role": "button", "name": "Back", "bounds": [9, 58, 37, 35], "depth": 2},
    {"role": "button", "name": "Back", "bounds": [300, 58, 37, 35], "depth": 2},
    {"role": "button", "name": "Open", "bounds": [0, 0, 100, 100], "depth": 2},
    {"role": "button", "name": "Open", "bounds": [200, 200, 20, 20], "depth": 2},
    {"role": "menu", "name": "File", "bounds": [10, 10, 40, 20], "depth": 2},
]


class Geometry(unittest.TestCase):
    def test_image_and_screen_points_round_trip(self):
        p = image_to_screen(445, 165, IMAGE, SCREEN)
        q = screen_to_image(p.x, p.y, IMAGE, SCREEN)
        self.assertAlmostEqual(q.x, 445)
        self.assertAlmostEqual(q.y, 165)

    def test_clean_gui_action_drops_fields_the_schema_rejects(self):
        self.assertEqual(clean_gui_action({"type": "wait", "timeout_ms": 2000}), {"type": "wait"})
        self.assertEqual(clean_gui_action({"type": "click", "x": 1, "y": 2, "keys": [], "ref": "r1"}),
                         {"type": "click", "x": 1, "y": 2, "keys": []})


class HitTest(unittest.TestCase):
    def test_smallest_non_container_element_wins(self):
        target = hit_test(TREE, Point(20, 65), "thunar")
        self.assertEqual((target.role, target.name), ("button", "Back"))
        self.assertEqual(target.ordinal, 0)

    def test_ordinal_counts_earlier_peers_with_the_same_role_and_name(self):
        target = hit_test(TREE, Point(310, 70), "thunar")
        self.assertEqual((target.name, target.ordinal), ("Back", 1))

    def test_container_only_points_have_no_target(self):
        self.assertIsNone(hit_test(TREE, Point(600, 500), "thunar"))

    def test_equal_area_prefers_the_later_element(self):
        tree = [
            {"role": "button", "name": "A", "bounds": [0, 0, 10, 10]},
            {"role": "button", "name": "B", "bounds": [0, 0, 10, 10]},
        ]
        self.assertEqual(hit_test(tree, Point(1, 1), "app").name, "B")


class Resolve(unittest.TestCase):
    def test_resolves_by_ordinal_to_the_live_bounds(self):
        self.assertEqual(resolve(TREE, Target("thunar", "button", "Open", 1)), (200, 200, 20, 20))

    def test_returns_none_when_the_element_is_gone(self):
        self.assertIsNone(resolve(TREE, Target("thunar", "button", "Save", 0)))
        self.assertIsNone(resolve(TREE, Target("thunar", "button", "Open", 2)))


class FakeDesktop:
    """Records every call; AX has the given tree for app 'thunar'."""

    def __init__(self, tree):
        self.tree = tree
        self.gui_calls = []
        self.ax_calls = []

    def observe(self, app):
        if app != "thunar":
            raise RuntimeError("no such app")
        return self.tree

    def gui(self, actions):
        self.gui_calls.append(actions)
        return True, "ok"

    def ax(self, args):
        self.ax_calls.append(args)
        return True, "apps"


def replayer(desk):
    return Replayer(desk.observe, desk.gui, desk.ax, IMAGE, SCREEN, settle_attempts=2)


def click(x, y, target):
    return {"type": "click", "x": x, "y": y, "target": target}


class Replay(unittest.TestCase):
    def test_click_is_sent_at_the_resolved_element_centre_not_the_recorded_point(self):
        desk = FakeDesktop(TREE)
        target = {"app": "thunar", "role": "button", "name": "Open", "ordinal": 1}
        report = replayer(desk).run([{"name": "GUI", "input": {"actions": [click(1, 1, target)]}}])
        self.assertTrue(report.ok)
        sent = desk.gui_calls[0][0]
        # Centre of the live element (210, 210) in screen pixels, as a screenshot pixel.
        self.assertEqual((sent["x"], sent["y"]), (202, 202))
        self.assertEqual(report.resolved, 1)

    def test_missing_target_fails_the_step_and_sends_no_click(self):
        desk = FakeDesktop(TREE)
        target = {"app": "thunar", "role": "button", "name": "Save", "ordinal": 0}
        report = replayer(desk).run([{"name": "GUI", "input": {"actions": [click(445, 165, target)]}}])
        self.assertFalse(report.ok)
        self.assertEqual(report.unresolved, 1)
        self.assertEqual(desk.gui_calls, [[{"type": "wait"}]])  # the settle wait only, no click

    def test_click_without_a_target_is_never_sent(self):
        desk = FakeDesktop(TREE)
        report = replayer(desk).run([{"name": "GUI", "input": {"actions": [
            {"type": "click", "x": 445, "y": 165, "target": None}]}}])
        self.assertFalse(report.ok)
        self.assertEqual(desk.gui_calls, [])

    def test_failure_stops_later_steps(self):
        desk = FakeDesktop(TREE)
        missing = {"app": "thunar", "role": "button", "name": "Save", "ordinal": 0}
        report = replayer(desk).run([
            {"name": "GUI", "input": {"actions": [click(1, 1, missing)]}},
            {"name": "GUI", "input": {"actions": [{"type": "keypress", "keys": ["ENTER"]}]}},
        ])
        self.assertFalse(report.ok)
        self.assertEqual(len(report.steps), 1)  # the failed click only; no keypress after it
        self.assertNotIn([{"type": "keypress", "keys": ["ENTER"]}], desk.gui_calls)

    def test_keyboard_actions_between_targets_are_batched_in_order(self):
        desk = FakeDesktop(TREE)
        target = {"app": "thunar", "role": "button", "name": "Back", "ordinal": 0}
        report = replayer(desk).run([{"name": "GUI", "input": {"actions": [
            {"type": "keypress", "keys": ["CTRL", "A"]},
            {"type": "type", "text": "x", "timeout_ms": 1},
            click(1, 1, target),
            {"type": "wait", "timeout_ms": 5},
        ]}}])
        self.assertTrue(report.ok)
        self.assertEqual(desk.gui_calls[0], [{"type": "keypress", "keys": ["CTRL", "A"]},
                                             {"type": "type", "text": "x"}])
        self.assertEqual(desk.gui_calls[1][0]["type"], "click")
        self.assertEqual(desk.gui_calls[2], [{"type": "wait"}])

    def test_apps_is_replayed_and_observation_calls_are_not(self):
        desk = FakeDesktop(TREE)
        report = replayer(desk).run([
            {"name": "AX", "input": {"mode": "apps"}},
            {"name": "AX", "input": {"mode": "find", "window_ref": "w5", "query": {"name_contains": "x"}}},
        ])
        self.assertTrue(report.ok)
        self.assertEqual(desk.ax_calls, [{"mode": "apps"}])

    def test_ax_only_actions_fail_rather_than_guess(self):
        desk = FakeDesktop(TREE)
        report = replayer(desk).run([{"name": "AX", "input": {"mode": "act", "actions": [
            {"type": "set_value", "ref": "r8", "value": "order"}]}}])
        self.assertFalse(report.ok)
        self.assertEqual(desk.gui_calls, [])


class FakeTiers:
    """An executor whose tiers succeed or fail as configured."""

    def __init__(self, available=("route",), results=None, post=True):
        self.avail = set(available)
        self.results = results or {}
        self.post_ok = post
        self.tried = []

    def available(self, tier, step):
        return tier in self.avail

    def _try(self, tier, step):
        self.tried.append((step["id"], tier))
        return self.results.get((step["id"], tier), (True, tier))

    def try_ax(self, step):
        return self._try("ax", step)

    def try_route(self, step):
        return self._try("route", step)

    def try_visual(self, step):
        return self._try("visual", step)

    def try_model(self, step):
        return self._try("model", step)

    def post(self, step):
        return self.post_ok


class TieredWorkflow(unittest.TestCase):
    def test_first_available_tier_wins_and_later_tiers_are_not_tried(self):
        ex = FakeTiers(available=("ax", "route"))
        out = TieredRunner(ex).run([{"id": "s1", "tiers": ["ax", "route"], "target": {}, "route": {}}])
        self.assertEqual((out[0].ok, out[0].tier), (True, "ax"))
        self.assertEqual(ex.tried, [("s1", "ax")])

    def test_a_tier_that_fails_its_post_condition_falls_through(self):
        ex = FakeTiers(available=("ax", "route"))
        ex.post_ok = False
        out = TieredRunner(ex).run([{"id": "s1", "tiers": ["ax", "route"]}])
        self.assertFalse(out[0].ok)
        self.assertEqual(out[0].tried, ("ax", "route"))

    def test_unavailable_tiers_are_skipped_and_the_step_fails_when_none_is_left(self):
        ex = FakeTiers(available=("route",), results={("s1", "route"): (False, "gui error")})
        out = TieredRunner(ex).run([{"id": "s1", "tiers": ["ax", "visual", "model", "route"]}])
        self.assertFalse(out[0].ok)
        self.assertEqual(out[0].detail, "gui error")
        self.assertEqual(out[0].tried, ("route",))

    def test_a_failed_step_stops_the_workflow(self):
        ex = FakeTiers(available=("route",), results={("s1", "route"): (False, "x")})
        out = TieredRunner(ex).run([{"id": "s1", "tiers": ["route"]}, {"id": "s2", "tiers": ["route"]}])
        self.assertEqual(len(out), 1)
        self.assertEqual(ex.tried, [("s1", "route")])

    def test_unknown_tier_names_are_ignored(self):
        ex = FakeTiers(available=("route",))
        out = TieredRunner(ex).run([{"id": "s1", "tiers": ["hand", "route"]}])
        self.assertTrue(out[0].ok)
        self.assertEqual(out[0].tier, "route")


if __name__ == "__main__":
    unittest.main()
