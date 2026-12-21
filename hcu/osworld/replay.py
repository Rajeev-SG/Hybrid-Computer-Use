"""Replay of recorded computer-use calls with every click target re-resolved through AX.

A recorded GUI click carries the AX element it hit at record time: its app, role, name and
ordinal among elements with the same role and name. At replay the target is looked up again in
the live AX tree, and only the element's current bounds are turned into a click point. A click
whose target is no longer in the AX tree fails the step; the recorded coordinates are never used.

Pure logic: the AX observation, the GUI call and the AX call are injected, so the module is
testable without a desktop.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable

# Roles that wrap other elements. A click target is the smallest element under the point that is
# not one of these.
CONTAINER_ROLES = frozenset({
    "window", "frame", "generic", "group", "tablist", "table", "toolbar", "panel", "filler",
    "scroll pane", "list", "tree", "status", "dialog", "menu bar", "page tab list", "separator",
})

CLICK_TYPES = frozenset({"click", "double_click"})
# AX-only action types with no GUI equivalent. A recording that uses one cannot be replayed yet.
AX_ONLY_TYPES = frozenset({"set_value", "select", "activate", "close", "scroll"})

# GUI actions accept only these fields (the public GUI schema). Anything else is dropped.
GUI_FIELDS = {
    "click": {"type", "x", "y", "button", "keys"},
    "double_click": {"type", "x", "y", "keys"},
    "move": {"type", "x", "y", "keys"},
    "scroll": {"type", "x", "y", "scroll_x", "scroll_y", "keys"},
    "type": {"type", "text"},
    "keypress": {"type", "keys"},
    "wait": {"type"},
    "screenshot": {"type"},
}


@dataclass(frozen=True)
class Target:
    """An AX element named by app, role, name and its ordinal among equal (role, name) peers."""

    app: str
    role: str
    name: str | None
    ordinal: int

    def to_json(self) -> dict:
        return {"app": self.app, "role": self.role, "name": self.name, "ordinal": self.ordinal}

    @staticmethod
    def from_json(obj: dict) -> "Target":
        return Target(app=obj["app"], role=obj["role"], name=obj.get("name"),
                      ordinal=int(obj.get("ordinal", 0)))


@dataclass(frozen=True)
class Point:
    x: float
    y: float


def image_to_screen(x: float, y: float, image: tuple[int, int], screen: tuple[int, int]) -> Point:
    """Map a screenshot pixel (the GUI coordinate space) to a real screen pixel."""
    return Point(x * screen[0] / image[0], y * screen[1] / image[1])


def screen_to_image(x: float, y: float, image: tuple[int, int], screen: tuple[int, int]) -> Point:
    return Point(x * image[0] / screen[0], y * image[1] / screen[1])


def _bounds(element: dict) -> tuple[float, float, float, float] | None:
    b = element.get("bounds")
    if not b or len(b) != 4:
        return None
    return float(b[0]), float(b[1]), float(b[2]), float(b[3])


def _contains(bounds: tuple[float, float, float, float], p: Point) -> bool:
    x, y, w, h = bounds
    return x <= p.x < x + w and y <= p.y < y + h


def ordinal_of(elements: list[dict], index: int) -> int:
    """Number of earlier elements with the same role and name as elements[index]."""
    role, name = elements[index].get("role"), elements[index].get("name")
    return sum(1 for e in elements[:index] if e.get("role") == role and e.get("name") == name)


def hit_candidates(elements: list[dict], screen_point: Point, app: str) -> list[tuple[float, Target]]:
    """Every non-container element containing the point, with its area, smallest first."""
    found: list[tuple[float, int, Target]] = []
    for i, e in enumerate(elements):
        if e.get("role") in CONTAINER_ROLES:
            continue
        b = _bounds(e)
        if b is None or not _contains(b, screen_point):
            continue
        target = Target(app=app, role=e.get("role", ""), name=e.get("name"),
                        ordinal=ordinal_of(elements, i))
        # Equal areas: the later element is the deeper one in document order.
        found.append((b[2] * b[3], -i, target))
    found.sort(key=lambda item: (item[0], item[1]))
    return [(area, target) for area, _, target in found]


def hit_test(elements: list[dict], screen_point: Point, app: str) -> Target | None:
    """The AX target under a real screen point: the smallest non-container element containing it."""
    candidates = hit_candidates(elements, screen_point, app)
    return candidates[0][1] if candidates else None


def resolve(elements: list[dict], target: Target) -> tuple[float, float, float, float] | None:
    """Current bounds of the target element, or None when the live tree no longer has it."""
    peers = [e for e in elements
             if e.get("role") == target.role and e.get("name") == target.name and _bounds(e)]
    if target.ordinal >= len(peers):
        return None
    return _bounds(peers[target.ordinal])


def center(bounds: tuple[float, float, float, float]) -> Point:
    x, y, w, h = bounds
    return Point(x + w / 2, y + h / 2)


def clean_gui_action(action: dict) -> dict:
    """Keep only the fields the public GUI schema accepts for this action type."""
    kind = action.get("type")
    allowed = GUI_FIELDS.get(kind)
    if allowed is None:
        return dict(action)
    return {k: v for k, v in action.items() if k in allowed}


@dataclass
class StepResult:
    name: str
    ok: bool
    detail: str = ""


@dataclass
class ReplayReport:
    steps: list[StepResult]
    resolved: int = 0
    unresolved: int = 0
    gui_calls: int = 0
    ax_calls: int = 0

    @property
    def ok(self) -> bool:
        return all(s.ok for s in self.steps)


class Replayer:
    """Runs a recording with injected AX and GUI transports.

    observe(app) -> list of AX elements (dicts with role, name, bounds) for the live app.
    gui(actions) -> (ok, text) for one GUI call.
    ax(args) -> (ok, text) for one AX call that needs no target (apps).
    image_size, screen_size: the screenshot size and the real screen size, in pixels.
    """

    def __init__(self, observe: Callable[[str], list[dict]],
                 gui: Callable[[list[dict]], tuple[bool, str]],
                 ax: Callable[[dict], tuple[bool, str]],
                 image_size: tuple[int, int], screen_size: tuple[int, int],
                 settle_attempts: int = 3):
        self.observe = observe
        self.gui = gui
        self.ax = ax
        self.image_size = image_size
        self.screen_size = screen_size
        self.settle_attempts = settle_attempts

    def _resolve_target(self, target: Target, report: ReplayReport) -> Point | None:
        """Look the target up in the live AX tree; the first miss is retried after a short settle.

        The retry is a GUI `wait` (one second, the public wait action), not a shell sleep.
        """
        for attempt in range(self.settle_attempts):
            if attempt:
                report.gui_calls += 1
                self.gui([{"type": "wait"}])
            try:
                elements = self.observe(target.app)
            except Exception:  # noqa: BLE001 - an AX failure is a failed resolution, not a crash
                continue
            bounds = resolve(elements, target)
            if bounds is not None:
                report.resolved += 1
                return center(bounds)
        report.unresolved += 1
        return None

    def run(self, steps: Iterable[dict]) -> ReplayReport:
        report = ReplayReport(steps=[])
        for step in steps:
            name, args = step["name"], step.get("input", {})
            if name == "AX":
                self._ax_step(args, report)
            elif name == "GUI":
                self._gui_step(args, report)
            else:
                report.steps.append(StepResult(name, False, f"unknown tool {name}"))
            if not report.steps[-1].ok:
                # Later steps assume this one happened; stop at the first failure.
                break
        return report

    def _ax_step(self, args: dict, report: ReplayReport) -> None:
        mode = args.get("mode")
        if mode == "apps":
            # Inventory only; the replay does not depend on its output.
            report.ax_calls += 1
            ok, text = self.ax({"mode": "apps"})
            report.steps.append(StepResult("AX", ok, text[:120]))
            return
        if mode == "act":
            # Actions named by AX refs are replayed as GUI input on the re-resolved target.
            self._action_list(args.get("actions", []), report)
            return
        # observe and find are how the model looked at the screen. Replay re-resolves each
        # target itself, so these calls are not replayed.
        report.steps.append(StepResult("AX", True, f"skipped {mode} (targets re-resolved)"))

    def _gui_step(self, args: dict, report: ReplayReport) -> None:
        self._action_list(args.get("actions", []), report)

    def _action_list(self, actions: list[dict], report: ReplayReport) -> None:
        pending: list[dict] = []
        for action in actions:
            if action.get("type") in AX_ONLY_TYPES:
                self._flush(pending, report)
                report.steps.append(StepResult("AX", False, f"{action.get('type')} has no GUI replay"))
                return
            if action.get("type") in CLICK_TYPES and action.get("target") is not None:
                if not self._flush(pending, report):
                    return
                pending = []
                target = Target.from_json(action["target"])
                point = self._resolve_target(target, report)
                if point is None:
                    report.steps.append(StepResult("GUI", False,
                                                   f"target not in AX tree: {target.role} {target.name!r}"))
                    return
                img = screen_to_image(point.x, point.y, self.image_size, self.screen_size)
                click = {k: v for k, v in action.items() if k != "target"}
                click.update(x=round(img.x), y=round(img.y))
                if not self._send([clean_gui_action(click)], report):
                    return
            elif action.get("type") in CLICK_TYPES:
                # A click with no AX target is never sent: the recording has no AX evidence for it.
                self._flush(pending, report)
                report.steps.append(StepResult("GUI", False, "click without AX target"))
                return
            else:
                pending.append(clean_gui_action(action))
        self._flush(pending, report)

    def _flush(self, pending: list[dict], report: ReplayReport) -> bool:
        return self._send(list(pending), report) if pending else True

    def _send(self, actions: list[dict], report: ReplayReport) -> bool:
        report.gui_calls += 1
        ok, text = self.gui(actions)
        report.steps.append(StepResult("GUI", ok, text[:120]))
        return ok


# ---------------------------------------------------------------------------
# Tiered resolution of a compiled workflow.
#
# A workflow step lists the tiers it may use, in order. Each tier is tried, and its result is
# accepted only when the step's post-condition holds:
#   ax      click the AX target (re-resolved through the live tree)
#   route   a compiled keyboard, launch or command route for the step
#   visual  a template re-located in the current frame (not used by the lane's tasks)
#   model   one hand-off to a model (not used by the lane's tasks)
# A step with no accepted tier stops the workflow.
# ---------------------------------------------------------------------------

TIERS = ("ax", "route", "visual", "model")


@dataclass
class TierOutcome:
    index: int
    tier: str | None
    ok: bool
    detail: str = ""
    tried: tuple[str, ...] = ()


class TieredRunner:
    """Runs workflow steps through their tiers.

    The executor provides available(tier, step), try_<tier>(step) -> (ok, detail) and
    post(step) -> bool. A tier that succeeds but fails its post-condition counts as failed.
    """

    def __init__(self, executor):
        self.executor = executor

    def run(self, steps: Iterable[dict]) -> list[TierOutcome]:
        outcomes: list[TierOutcome] = []
        for index, step in enumerate(steps):
            tried: list[str] = []
            outcome = TierOutcome(index, None, False, "no tier available", ())
            for tier in step.get("tiers", TIERS):
                if tier not in TIERS or not self.executor.available(tier, step):
                    continue
                tried.append(tier)
                ok, detail = getattr(self.executor, f"try_{tier}")(step)
                if ok and self.executor.post(step):
                    outcome = TierOutcome(index, tier, True, detail, tuple(tried))
                    break
                outcome = TierOutcome(index, None, False, detail or "post-condition failed", tuple(tried))
            outcomes.append(outcome)
            if not outcome.ok:
                break
        return outcomes
