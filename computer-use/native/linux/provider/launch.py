"""Open an application, file or folder the way the desktop does.

The target resolves through the installed desktop entries and the MIME
defaults, so it can only start what the desktop's own menus and file manager
can start. It is never run as a command line.
"""

import os
import re
import shlex
import subprocess

from .foundation import OperationFailure
from .window_ownership import OpenedApplication

MAX_CANDIDATES = 60


def _failure(message):
    return OperationFailure(message, "open_target_not_found", "precondition")


def _gio():
    from gi.repository import Gio
    return Gio


def _local_path(target):
    """The absolute path a target names, or None when it reads as an app name."""
    if target.startswith("file://"):
        return _gio().File.new_for_uri(target).get_path()
    expanded = os.path.expanduser(target)
    if os.path.isabs(expanded):
        return expanded
    in_home = os.path.join(os.path.expanduser("~"), expanded)
    if "/" in target or os.path.exists(in_home):
        return in_home
    return None


def _entry_names(entry):
    executable = os.path.basename(entry.get_executable() or "")
    identifier = (entry.get_id() or "").rsplit(".desktop", 1)[0]
    generic = entry.get_generic_name() if hasattr(entry, "get_generic_name") else None
    return [name.casefold() for name in (
        entry.get_display_name(), entry.get_name(), identifier, executable, generic) if name]


def _offered(entry):
    """Whether the desktop offers this entry to a user as a windowed application.

    OnlyShowIn is not checked: sessions without XDG_CURRENT_DESKTOP would lose
    their own settings dialogs.
    """
    return not entry.get_nodisplay() and not entry.get_boolean("Terminal")


def find_application(name, entries=None):
    """Return the one desktop entry a name refers to; fail with the choices otherwise."""
    entries = _gio().AppInfo.get_all() if entries is None else entries
    entries = [entry for entry in entries if _offered(entry)]
    wanted = name.strip().casefold()
    exact = [entry for entry in entries if wanted in _entry_names(entry)]
    if exact:
        # Several entries can share an executable; prefer the shortest command.
        return min(exact, key=lambda entry: len(entry.get_commandline() or ""))
    # Part of a name counts from the start of a word: "calc", not "sh".
    word = re.compile(r"\b" + re.escape(wanted)) if wanted else None
    partial = [entry for entry in entries if word
               and any(word.search(candidate) for candidate in _entry_names(entry))]
    if len(partial) == 1:
        return partial[0]
    if not partial:
        near = _near_match(wanted, entries)
        if near is not None:
            return near
    raise _failure("{} application matches {!r}. {}: {}".format(
        "More than one" if partial else "No", name,
        "Matches" if partial else "Installed",
        ", ".join(sorted({entry.get_display_name() for entry in partial or entries})[:MAX_CANDIDATES])))


def _near_match(wanted, entries):
    """The one entry a longer or shorter form of its name refers to, or None.

    Longer: "window manager settings" for "Window Manager". Shorter: "localc"
    for "LibreOffice Calc", whose letters contain it in order.
    """
    def within(short, long):
        letters = iter(long)
        return all(letter in letters for letter in short)

    # "xfce4-wm-settings" for "xfce-wm-settings".
    plain = re.sub(r"\d", "", wanted)
    same = [entry for entry in entries if plain and any(
        re.sub(r"\d", "", candidate) == plain for candidate in _entry_names(entry))]
    if len(same) == 1:
        return same[0]
    padded = " {} ".format(wanted)
    longer = [entry for entry in entries
              if " {} ".format((entry.get_display_name() or "").casefold()) in padded]
    if longer:
        return max(longer, key=lambda entry: len(entry.get_display_name()))
    if len(wanted) < 5:
        return None
    shorter = [entry for entry in entries if any(
        candidate[0] == wanted[0] and within(wanted, candidate) for candidate in _entry_names(entry))]
    return shorter[0] if len(shorter) == 1 else None


def expand_command(command_line, argument=None):
    """Fill a desktop entry's Exec line with one file or URI, without a shell.

    A field code stands for a whole argument. One inside a larger argument
    is refused: that argument can be a script for a shell, which would run
    what a file name contains.
    """
    argv, used = [], False
    for part in shlex.split(command_line):
        if part in ("%f", "%F", "%u", "%U"):
            if argument is not None:
                argv.append(argument)
                used = True
            continue
        if part in ("%i", "%c", "%k"):
            continue
        if re.search(r"%[fFuU]", part.replace("%%", "")):
            raise _failure("the application's start command {!r} is not supported".format(command_line))
        argv.append(part.replace("%%", "%"))
    if argument is not None and not used:
        argv.append(argument)
    return argv


def open_command(target):
    """Resolve a target to the application, with the argv, that opens it."""
    gio = _gio()
    scheme = target.split("://", 1)[0].lower() if "://" in target else None
    if scheme and scheme != "file":
        entry = gio.AppInfo.get_default_for_uri_scheme(scheme)
        argument = target
    else:
        argument = _local_path(target)
        if argument is None:
            entry = find_application(target)
        elif not os.path.exists(argument):
            raise _failure("{} does not exist".format(argument))
        else:
            kind = "inode/directory" if os.path.isdir(argument) else \
                gio.content_type_guess(argument, None)[0]
            entry = gio.AppInfo.get_default_for_type(kind, False)
    if entry is None or not entry.get_commandline():
        raise _failure("no application is registered to open {!r}".format(target))
    return OpenedApplication(
        expand_command(entry.get_commandline(), argument),
        entry.get_string("StartupWMClass") or (entry.get_id() or "").rsplit(".desktop", 1)[0],
        shows_pages="x-scheme-handler/http" in (entry.get_supported_types() or ()))


def title_names_file(title, path, home=None):
    """Return whether a window title identifies exactly this file.

    Only a title that also gives the folder does: "notes.txt" alone can be a
    file of that name anywhere, and "meeting-notes.txt" is another file.
    """
    home = home or os.path.expanduser("~")

    def spellings(name):
        yield name
        if name == home or name.startswith(home + os.sep):
            yield "~" + name[len(home):]

    # Editors mark unsaved changes in front of the name.
    title = title.strip().lstrip("*\u2022 ")
    if any(title == name or title.startswith(name + " ") for name in spellings(path)):
        return True
    folder, base = os.path.split(path)
    return any(title.startswith("{} ({})".format(base, name)) for name in spellings(folder))


def window_showing_file(target, application):
    """The X11 id of the application's one window that shows the file, or None.

    An application that already shows the file often keeps its window in the
    background when asked again: the window manager refuses to let it take
    focus, because the request carries no user input time. Input that follows
    goes to the window raised here, so a doubtful match is no match. A page
    in a browser can carry any title, so the application must own the window.
    """
    path = _local_path(target)
    if application.shows_pages or path is None or not os.path.isfile(path):
        return None
    try:
        listing = subprocess.run(["wmctrl", "-l"], capture_output=True, text=True, timeout=1)
    except Exception:
        return None
    matches = []
    for line in listing.stdout.splitlines():
        window_id, *rest = line.split(None, 3)
        if len(rest) == 3 and title_names_file(rest[2], os.path.normpath(path)):
            matches.append(window_id)
    matches = [window_id for window_id in matches if application.owns(window_id)]
    return matches[0] if len(matches) == 1 else None


def launch(application):
    """Start it in its own session, detached from the provider's pipes."""
    subprocess.Popen(application.argv, env=application.environment(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True,
                     cwd=os.path.expanduser("~"))
