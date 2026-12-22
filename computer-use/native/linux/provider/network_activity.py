"""Whether an application with a window has used the network recently.

A browser that waits for a server uses no CPU time and leaves the screen
still, exactly like one that is finished. The kernel knows the difference:
it keeps, for every TCP connection, the time since data last went out and
came in.

Only processes with a window, and the processes they started, count. Remote
desktop servers and the harness itself use the network without the desktop
being busy.
"""

import os
import re
import socket
import struct

_SOCK_DIAG_BY_FAMILY = 20
_NLMSG_ERROR, _NLMSG_DONE = 2, 3
_REQUEST_DUMP = 0x301
_INET_DIAG_INFO = 2
_ESTABLISHED, _SYN_SENT = 1, 2
_HEADER = struct.Struct("=IHHII")
_MESSAGE_BYTES = 72  # struct inet_diag_msg; its last field is the inode
_LAST_SENT_OFFSET, _LAST_RECEIVED_OFFSET = 44, 52  # in struct tcp_info
_SOCKET_LINK = re.compile(r"socket:\[(\d+)\]")


def parse_connections(data):
    """Return ({inode: seconds since data last moved}, finished) for one reply.

    A connection that is still being opened counts as active now.
    """
    ages, offset = {}, 0
    while offset + _HEADER.size <= len(data):
        length, kind, _flags, _sequence, _pid = _HEADER.unpack_from(data, offset)
        if kind in {_NLMSG_DONE, _NLMSG_ERROR} or length < _HEADER.size:
            return ages, True
        message = data[offset + _HEADER.size:offset + length]
        offset += (length + 3) & ~3
        if kind != _SOCK_DIAG_BY_FAMILY or len(message) < _MESSAGE_BYTES:
            continue
        inode = struct.unpack_from("=I", message, _MESSAGE_BYTES - 4)[0]
        if message[1] == _SYN_SENT:
            ages[inode] = 0.0
            continue
        at = _MESSAGE_BYTES
        while at + 4 <= len(message):
            size, attribute = struct.unpack_from("=HH", message, at)
            if size < 4:
                break
            if attribute == _INET_DIAG_INFO and size >= 4 + _LAST_RECEIVED_OFFSET + 4:
                sent = struct.unpack_from("=I", message, at + 4 + _LAST_SENT_OFFSET)[0]
                received = struct.unpack_from("=I", message, at + 4 + _LAST_RECEIVED_OFFSET)[0]
                ages[inode] = min(sent, received) / 1000.0
            at += (size + 3) & ~3
    return ages, False


def connection_ages():
    """Seconds since data last moved, for every open TCP connection by inode."""
    ages = {}
    for family in (socket.AF_INET, socket.AF_INET6):
        with socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, 4) as link:
            link.settimeout(0.5)
            request = struct.pack(
                "=BBBxI48x", family, socket.IPPROTO_TCP, 1 << (_INET_DIAG_INFO - 1),
                1 << _ESTABLISHED | 1 << _SYN_SENT)
            link.send(_HEADER.pack(
                _HEADER.size + len(request), _SOCK_DIAG_BY_FAMILY, _REQUEST_DUMP, 1, 0) + request)
            finished = False
            while not finished:
                found, finished = parse_connections(link.recv(1 << 18))
                ages.update(found)
    return ages


def with_descendants(pids, proc_root="/proc"):
    """The given processes and everything they started."""
    children = {}
    for entry in os.listdir(proc_root):
        if not entry.isdigit():
            continue
        try:
            with open(os.path.join(proc_root, entry, "stat"), "rb") as stream:
                raw = stream.read()
        except OSError:
            continue
        # The process name is in parentheses and may contain spaces.
        parent = int(raw[raw.rfind(b")") + 2:].split()[1])
        children.setdefault(parent, []).append(int(entry))
    found, stack = set(), list(pids)
    while stack:
        pid = stack.pop()
        if pid not in found:
            found.add(pid)
            stack.extend(children.get(pid, ()))
    return found


def owns_socket(pids, inodes, proc_root="/proc"):
    """True when one of the processes holds one of the sockets."""
    for pid in pids:
        folder = os.path.join(proc_root, str(pid), "fd")
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for name in names:
            try:
                link = _SOCKET_LINK.fullmatch(os.readlink(os.path.join(folder, name)))
            except OSError:
                continue
            if link and int(link[1]) in inodes:
                return True
    return False


def network_used(seconds, window_pids):
    """True when data moved, or a connection was opened, within these seconds.

    window_pids is called only if any connection qualifies. Where the kernel
    does not offer the figures, the answer is False.
    """
    try:
        inodes = {inode for inode, age in connection_ages().items() if age <= seconds}
        return bool(inodes) and owns_socket(with_descendants(window_pids()), inodes)
    except (OSError, ValueError, struct.error):
        return False
