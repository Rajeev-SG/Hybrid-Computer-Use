"""Decide whether a window belongs to the application that `open` resolved.

A window belongs to it when the process behind the window
- was started by this launch, however many processes deep, or
- runs the same program: an application that is already running often takes
  over the request, and the new process ends, or
- the window's class in WM_CLASS is that of the application, which is how
  the desktop itself matches windows to applications. The program sets it,
  not the document or page it shows.

The title is no evidence: a web page or a document chooses it. When none of
this can be read, the window does not count as the application's.
"""

import os
import re
import shlex
import subprocess
import uuid

from .readiness import ProcessActivity
from .x11_client_identity import x11_client_pids

LAUNCH_MARK = "HCU_OPEN_LAUNCH"
# One of these can run any application, so it says nothing about which one.
_INTERPRETER = re.compile(
    r"(?:env|sh|bash|dash|zsh|ksh|busybox|python|perl|ruby|node|nodejs|java|gjs|gjs-console|mono|"
    r"electron|wine|wine64|flatpak|bwrap|snap|xdg-open|exo-open|gio|gapplication)[\d.]*")
# Folders that many applications share.
_SHARED_FOLDER = re.compile(
    r"(?:s?bin|games|lib\d*|libexec|share|local|usr|opt|snap|tmp|home|[^/]*-linux-gnu[^/]*)?")


def program_of(argv):
    """The file that a command line runs, without `env` and its assignments."""
    words = list(argv)
    while words and (os.path.basename(words[0]) == "env" or re.match(r"[A-Za-z_]\w*=", words[0])):
        words.pop(0)
    if not words:
        return None
    return _which(words[0]) if not _is_interpreter(words[0]) else _script_of(words)


def _which(name):
    if os.path.isabs(name):
        return name
    for folder in os.environ.get("PATH", os.defpath).split(os.pathsep):
        candidate = os.path.join(folder, name)
        if os.access(candidate, os.X_OK) and os.path.isfile(candidate):
            return candidate
    return None


def _is_interpreter(path):
    return bool(_INTERPRETER.fullmatch(os.path.basename(path)))


def _script_of(words):
    """The script that an interpreter's command line runs, or None."""
    for word in words[1:]:
        if not word.startswith("-"):
            return word if os.path.isabs(word) and os.path.isfile(word) else None
    return None


def _own_folder(path):
    """The folder of a program when it belongs to one application, or None."""
    folder = os.path.dirname(path)
    # Some applications keep only their start script in a bin folder.
    if os.path.basename(folder) == "bin" and not _SHARED_FOLDER.fullmatch(
            os.path.basename(os.path.dirname(folder))):
        folder = os.path.dirname(folder)
    if _SHARED_FOLDER.fullmatch(os.path.basename(folder)) or folder == os.path.expanduser("~") \
            or os.path.dirname(folder) in ("/", "/home"):
        return None
    return folder


def runs_program(pid, program, proc_root="/proc"):
    """Whether a process runs this program or another one of its application."""
    running, script = process_program(pid, proc_root)
    if not running or _is_interpreter(program):
        return False
    running, program = os.path.realpath(running), os.path.realpath(program)
    # A folder of scripts can hold many small applications.
    folder = None if script else _own_folder(running)
    return running == program or folder is not None and folder == _own_folder(program)


def process_program(pid, proc_root="/proc"):
    """The program a process runs, and whether it is an interpreter's script."""
    folder = os.path.join(proc_root, str(pid))
    try:
        program = os.readlink(os.path.join(folder, "exe")).removesuffix(" (deleted)")
        if not _is_interpreter(program):
            return program, False
        with open(os.path.join(folder, "cmdline"), "rb") as stream:
            return _script_of(os.fsdecode(stream.read()).rstrip("\0").split("\0")), True
    except OSError:
        return None, False


class OpenedApplication:
    """The application of one `open`, and the processes its launch started."""

    def __init__(self, argv, window_class=None, shows_pages=False, proc_root="/proc"):
        self.argv = argv
        # A browser's window titles are chosen by the pages.
        self.shows_pages = shows_pages
        self.mark = "{}={}".format(LAUNCH_MARK, uuid.uuid4().hex)
        self._root = proc_root
        program = program_of(argv)
        self._programs = {program} if program else set()
        self._classes = {name.casefold() for name in (
            window_class, program and os.path.basename(program)) if name}
        self._started, self._others = set(), set()

    def environment(self):
        name, value = self.mark.split("=")
        return {**os.environ, name: value}

    def _started_here(self, pid):
        """Whether the process carries this launch's mark, which children inherit.

        None while the process has no environment to read, as in the middle of
        starting a program.
        """
        try:
            with open(os.path.join(self._root, str(pid), "environ"), "rb") as stream:
                environment = stream.read()
            return self.mark.encode() in environment.split(b"\0") if environment else None
        except OSError:
            return False

    def note_processes(self, pids):
        """Remember which programs the launch runs, before they hand over and end."""
        for pid in set(pids) - self._others:
            started = pid in self._started or self._started_here(pid)
            if started:
                self._started.add(pid)
                program, _script = process_program(pid, self._root)
                if program:
                    self._programs.add(program)
            elif started is False:
                self._others.add(pid)

    def owns(self, window_id):
        """Whether this window is known to belong to the application."""
        pid, window_class = window_identity(window_id)
        if pid:
            if self._started_here(pid):
                return True
            if any(runs_program(pid, program, self._root) for program in self._programs):
                return True
        return bool(window_class) and window_class.casefold() in self._classes


class LaunchActivity(ProcessActivity):
    """The desktop's activity, which also notes the programs of a launch."""

    def __init__(self, application):
        super().__init__()
        self._application = application

    def _read(self):
        ticks, blocked = super()._read()
        self._application.note_processes(ticks)
        return ticks, blocked


def window_identity(window_id):
    """The process id and the class of a window; None for what it does not say."""
    try:
        result = subprocess.run(["xprop", "-id", window_id, "_NET_WM_PID", "WM_CLASS"],
                                capture_output=True, text=True, timeout=1)
    except (OSError, subprocess.TimeoutExpired):
        return None, None
    if result.returncode != 0:
        return None, None
    pid = re.search(r"^_NET_WM_PID\(CARDINAL\) = (\d+)", result.stdout, re.MULTILINE)
    names = re.search(r"^WM_CLASS\(STRING\) = (.*)$", result.stdout, re.MULTILINE)
    pid = int(pid[1]) if pid else x11_client_pids([window_id]).get(window_id)
    try:
        # The instance name before the class can hold the address of a page.
        return pid or None, shlex.split(names[1])[-1] if names else None
    except (ValueError, IndexError):
        return pid or None, None
