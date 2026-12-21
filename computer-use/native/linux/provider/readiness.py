"""Decide when the desktop has finished reacting to input.

A wait ends on evidence instead of a fixed time. Three signals have to agree
over the same quiet period:

- the desktop changed since the frame taken before the last input;
- the pixels then stayed the same;
- the applications stopped working: no CPU time used, no disk wait.

The last signal covers the gap that pixels alone miss: an application that is
still starting, or that paints a first frame and is still loading, holds the
screen still while it uses CPU. When the signals never agree, the caller's
time limit applies, as it did with a fixed wait.
"""

import os
import time

from .gui_capture import capture_window_pixels

POLL_SECONDS = 0.05
# How long the desktop must stay unchanged and idle after input before a wait
# concludes that the input has no visible effect.
UNCHANGED_LIMIT_SECONDS = 1.0
QUIET_SECONDS = 0.3
# Share of one CPU, over the quiet period, that still counts as idle: panels,
# caret timers and accessibility bookkeeping stay below it.
IDLE_CPU_SHARE = 0.1
# A text caret is a few pixels wide. A change no wider than this is not a
# reaction to input, and does not restart the quiet period.
CARET_MAX_WIDTH = 4
# The X server's work is mostly this provider's own screen captures.
IGNORED_PROCESSES = {"Xvfb", "Xorg", "Xvnc", "Xtigervnc", "computer-use"}

_TICKS = os.sysconf("SC_CLK_TCK")


def changed_box(before, after):
    """Bounding box (x, y, width, height) of every differing pixel, or None.

    Exact and quick: only rows that differ are searched, and each search is
    one integer XOR of the row.
    """
    if not before or not after:
        return None
    if any(before[key] != after[key] for key in ("width", "height", "stride", "channels")):
        return (0, 0, after["width"], after["height"])
    a, b = before["data"], after["data"]
    if a == b:
        return None
    stride, channels = before["stride"], before["channels"]
    row_bytes = before["width"] * channels
    left, right, top, bottom = row_bytes, -1, None, None
    for y in range(before["height"]):
        start = y * stride
        row_a, row_b = a[start:start + row_bytes], b[start:start + row_bytes]
        if row_a == row_b:
            continue
        difference = int.from_bytes(row_a, "little") ^ int.from_bytes(row_b, "little")
        left = min(left, ((difference & -difference).bit_length() - 1) // 8)
        right = max(right, (difference.bit_length() - 1) // 8)
        top = y if top is None else top
        bottom = y
    if top is None:
        return None
    x0, x1 = left // channels, right // channels
    return (x0, top, x1 - x0 + 1, bottom - top + 1)


def material_change(before, after):
    """True when the frames differ by more than a blinking text caret."""
    box = changed_box(before, after)
    return box is not None and box[2] > CARET_MAX_WIDTH


class ProcessActivity:
    """CPU time used by the desktop's processes, sampled from /proc."""

    def __init__(self, proc_root="/proc", own_pid=None):
        self._root = proc_root
        self._own = own_pid or os.getpid()
        self._previous = None

    def _read(self):
        ticks, blocked = {}, False
        for entry in os.listdir(self._root):
            if not entry.isdigit() or int(entry) == self._own:
                continue
            try:
                with open(os.path.join(self._root, entry, "stat"), "rb") as stream:
                    raw = stream.read().decode("utf-8", "replace")
            except OSError:
                continue
            # The process name is in parentheses and may contain spaces.
            name = raw[raw.find("(") + 1:raw.rfind(")")]
            fields = raw[raw.rfind(")") + 2:].split()
            if name in IGNORED_PROCESSES or len(fields) < 13:
                continue
            ticks[int(entry)] = int(fields[11]) + int(fields[12])
            blocked = blocked or fields[0] == "D"
        return ticks, blocked

    def sample(self):
        """Return (CPU seconds since the last sample, whether one is in disk wait)."""
        try:
            ticks, blocked = self._read()
        except OSError:
            # Without /proc the pixel signals decide alone.
            return 0.0, False
        previous, self._previous = self._previous, ticks
        if previous is None:
            return 0.0, blocked
        # A process seen for the first time started since the last sample.
        used = sum(max(0, value - previous.get(pid, 0)) for pid, value in ticks.items())
        return used / _TICKS, blocked


def wait_until_ready(bounds, seconds, reference=None, reacted=None, unchanged_limit=None,
                     clock=None, sleep=None, activity=None):
    """Wait up to `seconds` for the desktop to change and then come to rest.

    reference is the frame from before the input whose effect is awaited.
    reacted, when given, must also return true before the wait can end; a
    launch uses it to require a window. Without any change the wait runs its
    full length: an idle desktop may still be waiting for a timer or a server.
    unchanged_limit ends it earlier, once the desktop stayed unchanged that
    long and is idle.
    """
    clock = clock or time.monotonic
    sleep = sleep or time.sleep
    activity = activity or ProcessActivity()
    previous = capture_window_pixels(bounds)
    start = quiet_since = clock()
    if previous is None:
        sleep(seconds)
        return {"ready": False, "elapsed_s": seconds}
    changed = reference is not None and material_change(reference, previous)
    activity.sample()
    polls, still_samples = 0, 1
    recent = []  # (time, CPU seconds, blocked) within the quiet period
    while True:
        elapsed = clock() - start
        if elapsed >= seconds:
            return {"ready": False, "changed": changed, "elapsed_s": elapsed}
        sleep(min(POLL_SECONDS, seconds - elapsed))
        current = capture_window_pixels(bounds)
        now = clock()
        cpu, blocked = activity.sample()
        recent = [item for item in recent if now - item[0] <= QUIET_SECONDS]
        recent.append((now, cpu, blocked))
        if current is None or material_change(previous, current):
            changed = True
            quiet_since = now
            still_samples = 0
        still_samples += 1
        polls += 1
        previous = current if current is not None else previous
        if now - quiet_since < QUIET_SECONDS or now - start < QUIET_SECONDS:
            continue
        if not changed and (unchanged_limit is None or now - start < unchanged_limit):
            continue
        busy = any(item[2] for item in recent) or (
            sum(item[1] for item in recent) > IDLE_CPU_SHARE * QUIET_SECONDS)
        if not busy and (reacted is None or reacted()):
            # The settle fields let the caller reuse this as its stillness check.
            return {"ready": True, "changed": changed, "elapsed_s": now - start, "settle": {
                "stable": True, "elapsed_ms": int(round((now - start) * 1000)), "polls": polls,
                "pixels": current, "stable_samples": still_samples,
                "stable_for_ms": int(round((now - quiet_since) * 1000))}}
