"""
Raw keyboard input, so the interface is driven by pressing rather than typing.

The sibling project dbxpull asks its questions with input() prompts.
That means typing a path, typing a number, pressing enter. For a tool whose
whole job is deciding which files to remove, typing is the wrong input method:
a mistyped index deletes something you did not mean. Arrow keys and enter make
the wrong choice impossible to express.

This uses termios and tty directly rather than pulling in curses or Textual.
The dependency footprint of the sibling tool is one package, and matching that
is worth more than a widget library for a menu this small.
"""

from __future__ import annotations

import os
import select
import signal
import sys
from contextlib import contextmanager

UP = "up"
DOWN = "down"
LEFT = "left"
RIGHT = "right"
HOME = "home"
END = "end"
PAGE_UP = "page-up"
PAGE_DOWN = "page-down"
TAB = "tab"
BACKTAB = "backtab"
ENTER = "enter"
SPACE = "space"
QUIT = "quit"
BACK = "back"
RESIZE = "resize"
OTHER = "other"

# How long to wait for the rest of an escape sequence. A terminal sends a whole
# sequence in one write, so anything slower than this is a bare Escape key.
ESCAPE_TIMEOUT = 0.05

_CSI = {
    b"A": UP, b"B": DOWN, b"C": RIGHT, b"D": LEFT,
    b"H": HOME, b"F": END, b"1~": HOME, b"7~": HOME, b"4~": END, b"8~": END,
    b"5~": PAGE_UP, b"6~": PAGE_DOWN, b"Z": BACKTAB,
}
_PLAIN = {
    b"\r": ENTER, b"\n": ENTER, b" ": SPACE, b"\t": TAB,
    b"q": QUIT, b"Q": QUIT, b"\x03": QUIT, b"\x04": QUIT,
    b"k": UP, b"K": UP, b"j": DOWN, b"J": DOWN,
    b"h": LEFT, b"l": RIGHT, b"g": HOME, b"G": END,
    b"\x7f": LEFT, b"\x08": LEFT,
}

_wake: tuple[int, int] | None = None


class NotATerminal(RuntimeError):
    """Raised when stdin cannot be put into raw mode."""


def _on_resize(_signum, _frame) -> None:
    if _wake is not None:
        try:
            os.write(_wake[1], b"r")
        except OSError:
            pass


@contextmanager
def raw_mode():
    """Put the terminal into cbreak mode for the duration of the block."""
    global _wake
    if not sys.stdin.isatty():
        raise NotATerminal("stdin is not a terminal")

    import termios
    import tty

    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    previous = signal.getsignal(signal.SIGWINCH)
    _wake = os.pipe()
    for end in _wake:
        os.set_blocking(end, False)
    try:
        tty.setcbreak(fd)
        attrs = termios.tcgetattr(fd)
        attrs[3] &= ~termios.ECHO
        termios.tcsetattr(fd, termios.TCSANOW, attrs)
        signal.signal(signal.SIGWINCH, _on_resize)
        yield
    finally:
        # Restore on the way out whatever happened, otherwise the shell is left
        # without echo and the user has to run `reset` blind.
        signal.signal(signal.SIGWINCH, previous)
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)
        for end in _wake:
            os.close(end)
        _wake = None


def _ready(fds: list[int], timeout: float | None) -> list[int]:
    return select.select(fds, [], [], timeout)[0]


def _byte(fd: int) -> bytes:
    return os.read(fd, 1)


def read_key(timeout: float | None = None) -> str | None:
    """
    Wait for one keypress and return one of the constants above.

    Returns RESIZE when the window changed size, and None when timeout passed
    without input. A sequence the interface does not use is read in full and
    reported as OTHER, so Shift+Arrow or a function key can never be mistaken
    for Escape.
    """
    fd = sys.stdin.fileno()
    watch = [fd] + ([_wake[0]] if _wake else [])
    ready = _ready(watch, timeout)
    if not ready:
        return None
    if _wake and _wake[0] in ready:
        try:
            while os.read(_wake[0], 64):
                pass
        except OSError:
            pass
        return RESIZE

    first = _byte(fd)
    if first == b"\x1b":
        if not _ready([fd], ESCAPE_TIMEOUT):
            return BACK
        kind = _byte(fd)
        if kind not in (b"[", b"O"):
            return OTHER  # Alt with a key
        body = b""
        while len(body) < 16 and _ready([fd], ESCAPE_TIMEOUT):
            char = _byte(fd)
            body += char
            if 0x40 <= char[0] <= 0x7E:
                break
        return _CSI.get(body, OTHER)
    if first and first[0] >= 0x80:
        # The rest of a UTF-8 character. Nothing in the interface is typed.
        lead = first[0]
        more = 3 if lead >= 0xF0 else 2 if lead >= 0xE0 else 1 if lead >= 0xC0 else 0
        for _ in range(more):
            if not _ready([fd], ESCAPE_TIMEOUT):
                break
            os.read(fd, 1)
        return OTHER
    if not first:
        return QUIT
    if first in _PLAIN:
        return _PLAIN[first]
    char = first.decode("ascii", "replace")
    # Unbound printable keys come back as themselves, lowercased, so a screen
    # can bind a letter without its own table.
    return char.lower() if char.isprintable() else OTHER
