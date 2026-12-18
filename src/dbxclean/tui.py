"""
The interface. Arrow keys and enter, nothing typed in.

Every screen is a list of lines cut to the terminal's width and height. Only the
lines that changed since the last frame are rewritten, so moving the cursor does
not clear and repaint the whole window.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import sys
import textwrap
import time
import unicodedata
from contextlib import contextmanager
from pathlib import Path

from dbxclean import keys
from dbxclean.safety import QUARANTINE_DIRNAME, DuplicateGroup

RESET = "\033[0m"
_STYLES = {
    "bold": "1",
    "dim": "2",
    "accent": "36",
    "focus": "1;36",
    "keep": "32",
    "move": "33",
    "warn": "33",
    "error": "31",
}
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


# ----------------------------------------------------------------------------
# Text that fits


def color_enabled(stream=None) -> bool:
    stream = stream or sys.stdout
    if os.environ.get("NO_COLOR") or os.environ.get("TERM") == "dumb":
        return False
    return bool(getattr(stream, "isatty", lambda: False)())


def paint(text: str, style: str) -> str:
    if not text or not color_enabled():
        return text
    return f"\033[{_STYLES[style]}m{text}{RESET}"


def safe(text: str) -> str:
    """A file name drawn as one line, whatever characters it contains."""
    return "".join("?" if unicodedata.category(c)[0] == "C" else c for c in str(text))


def _cell(char: str) -> int:
    if unicodedata.combining(char):
        return 0
    return 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1


def width(text: str) -> int:
    return sum(_cell(c) for c in _ANSI.sub("", text))


def fit(text: str, limit: int) -> str:
    """Cut to a visible width without splitting an escape sequence."""
    if width(text) <= limit:
        return text
    out, seen, index = [], 0, 0
    while index < len(text):
        match = _ANSI.match(text, index)
        if match:
            out.append(match.group())
            index = match.end()
            continue
        cell = _cell(text[index])
        if seen + cell > limit - 1:
            break
        out.append(text[index])
        seen += cell
        index += 1
    return "".join(out) + "…" + (RESET if color_enabled() else "")


def pad(text: str, size: int) -> str:
    return text + " " * max(0, size - width(text))


def clip_path(text: str, limit: int) -> str:
    """Shorten a path in the middle, keeping the file name readable."""
    text = safe(text)
    if width(text) <= limit:
        return text
    head, _, name = text.rpartition("/")
    if not head or width(name) + 2 > limit:
        return fit(text, limit)
    room = limit - width(name) - 2  # "…/"
    kept = ""
    for char in head:
        if width(kept + char) > room:
            break
        kept += char
    return f"{kept}…/{name}"


def human(size: int) -> str:
    value = float(size)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TiB"


def tilde(path: Path) -> str:
    """The path as a person would say it, with the home folder as ~."""
    try:
        rel = Path(path).relative_to(Path.home())
    except ValueError:
        return safe(str(path))
    return "~" if str(rel) == "." else "~/" + safe(str(rel))


def shell_path(path: Path) -> str:
    """A path that pastes into a shell, keeping ~ outside the quotes."""
    try:
        rel = Path(path).relative_to(Path.home())
    except ValueError:
        return shlex.quote(str(path))
    return "~" if str(rel) == "." else "~/" + shlex.quote(str(rel))


def plural(count: int, word: str) -> str:
    return f"{count:,} {word}{'' if count == 1 else 's'}"


# ----------------------------------------------------------------------------
# Drawing


class Screen:
    """
    Draws whole frames. In full-screen mode it owns the alternate screen buffer,
    so the shell's scrollback is untouched when the tool exits.
    """

    def __init__(self, out=None, *, fullscreen: bool = False):
        self._out = out
        self.fullscreen = fullscreen
        self.previous: list[str] = []
        self.dims: tuple[int, int] | None = None

    @property
    def out(self):
        # Looked up on each use, so a replaced sys.stdout is respected.
        return self._out or sys.stdout

    def __enter__(self) -> "Screen":
        if self.fullscreen:
            self.out.write("\033[?1049h\033[?25l\033[H\033[2J")
            self.out.flush()
        return self

    def __exit__(self, *_exc) -> None:
        if self.fullscreen:
            self.out.write(RESET + "\033[?25h\033[?1049l")
            self.out.flush()
        self.previous, self.dims = [], None

    def size(self) -> tuple[int, int]:
        cols, rows = shutil.get_terminal_size((80, 24))
        return max(cols, 24), max(rows, 8)

    def draw(self, lines: list[str]) -> None:
        cols, rows = self.size()
        # One column spare, so a full line never makes the terminal wrap.
        frame = [fit(line, cols - 1) for line in lines][:rows]
        if not self.fullscreen:
            self.out.write("\n".join(frame) + "\n")
            self.out.flush()
            return
        parts = []
        if (cols, rows) != self.dims:
            parts.append("\033[H\033[2J")
            self.previous = []
        for row in range(max(len(frame), len(self.previous))):
            line = frame[row] if row < len(frame) else ""
            if row >= len(self.previous) or self.previous[row] != line:
                parts.append(f"\033[{row + 1};1H{line}{RESET}\033[K")
        if parts:
            self.out.write("".join(parts))
            self.out.flush()
        self.previous, self.dims = frame, (cols, rows)


_screen = Screen()


@contextmanager
def session():
    """Full-screen drawing for the duration of the block."""
    global _screen
    previous = _screen
    _screen = Screen(fullscreen=True)
    try:
        with _screen:
            yield _screen
    finally:
        _screen = previous


def _rule(size: int) -> str:
    encoding = (getattr(sys.stdout, "encoding", "") or "").lower()
    return paint(("─" if "utf" in encoding else "-") * size, "dim")


def _hints(pairs: list[tuple], room: int) -> str:
    """
    Key hints in their given order. When they do not fit, the least important
    go first: a third element ranks a pair, lower meaning more important.
    """
    ranked = [(p[0], p[1], p[2] if len(p) > 2 else 2, n) for n, p in enumerate(pairs)]
    while ranked:
        line = "   ".join(f"{key} {paint(label, 'dim')}" for key, label, _, _ in ranked)
        if width(line) <= room:
            return line
        drop = max(ranked, key=lambda p: (p[2], p[3]))
        ranked.remove(drop)
    return ""


def frame(context: str, status: str, body: list[str], *, notice: str = "",
          hints: list[tuple] = (), short_status: str = "") -> list[str]:
    """The shared page: name and context, status on the right, body, notice, keys."""
    cols, rows = _screen.size()
    margin = 2 if cols >= 50 else 1
    room = cols - 1 - 2 * margin
    left = paint("dbxclean", "bold") + paint("  ·  ", "dim") + context
    header = fit(left, room)
    for option in (status, short_status):
        right = paint(option, "dim") if option else ""
        if right and width(left) + width(right) + 3 <= room:
            header = pad(left, room - width(right)) + right
            break
    top = [header, _rule(room)]
    if rows >= 18:
        top.append("")
    bottom = [_rule(room), fit(notice, room) if notice else "", _hints(list(hints), room)]
    space = rows - len(top) - len(bottom)
    body = body[:space] + [""] * max(0, space - len(body))
    indent = " " * margin
    return [indent + line if line else "" for line in top + body + bottom]


def body_size() -> tuple[int, int]:
    """Width and height available between the header and the key hints."""
    cols, rows = _screen.size()
    margin = 2 if cols >= 50 else 1
    return cols - 1 - 2 * margin, rows - (3 if rows >= 18 else 2) - 3


def _window(index: int, count: int, visible: int, start: int) -> int:
    """First visible row, moving only as far as needed to keep index on screen."""
    visible = max(1, visible)
    start = min(start, index)
    if index >= start + visible:
        start = index - visible + 1
    return max(0, min(start, max(0, count - visible)))


def _move(key: str, index: int, count: int, page: int) -> int:
    step = {keys.UP: -1, keys.DOWN: 1, keys.PAGE_UP: -page, keys.PAGE_DOWN: page}
    if key in step:
        return max(0, min(count - 1, index + step[key]))
    if key == keys.HOME:
        return 0
    if key == keys.END:
        return count - 1
    return index


# ----------------------------------------------------------------------------
# Choosing a directory


def _subfolders(path: Path) -> list[Path]:
    with os.scandir(path) as entries:
        folders = [Path(e.path) for e in entries
                   if not e.name.startswith(".") and e.is_dir(follow_symlinks=False)]
    return sorted(folders, key=lambda p: p.name.lower())


def pick_directory(start: Path) -> Path | None:
    """Choose a directory by walking into it, without typing a path."""
    current = start.resolve()
    try:
        folders = _subfolders(current)
    except OSError as exc:
        folders, notice = [], paint(f"Cannot list this folder: {exc.strerror or exc}", "error")
    else:
        notice = ""
    index, scroll = 0, 0

    def go(target: Path, focus: Path | None = None) -> str:
        nonlocal current, folders, index, scroll
        try:
            found = _subfolders(target)
        except OSError as exc:
            reason = (exc.strerror or str(exc)).lower()
            return paint(f"Cannot open {safe(target.name) or target}: {reason}", "error")
        current, folders, scroll = target, found, 0
        index = 2 + found.index(focus) if focus in found else 0
        return ""

    while True:
        width_, height = body_size()
        has_parent = current.parent != current
        rows: list[tuple[str, Path | None]] = [("scan", None)]
        if has_parent:
            rows.append(("up", current.parent))
        rows += [("dir", f) for f in folders]
        index = min(index, len(rows) - 1)
        visible = max(1, height - 2)
        scroll = _window(index, len(rows), visible, scroll)

        lines = []
        where = paint(clip_path(tilde(current), width_ - 14), "bold")
        if len(rows) > visible:
            span = f"{scroll + 1}-{min(len(rows), scroll + visible)} of {len(rows)}"
            where = pad(where, width_ - len(span)) + paint(span, "dim")
        lines += [where, ""]
        for at in range(scroll, min(len(rows), scroll + visible)):
            kind, target = rows[at]
            focused = at == index
            marker = paint(">", "focus") if focused else " "
            if kind == "scan":
                label = "Scan this folder"
                hint = "nothing moves until you confirm"
            elif kind == "up":
                label = "../"
                hint = tilde(target)
            else:
                label = safe(target.name) + "/"
                hint = ""
            label = paint(label, "bold") if focused else label
            line = f"{marker} {pad(label, 28)}"
            if hint:
                line += "  " + paint(clip_path(hint, max(0, width_ - width(line) - 2)), "dim")
            lines.append(line)

        kind = rows[index][0]
        enter = {"scan": "scan here", "up": "go up", "dir": "open"}[kind]
        status = plural(len(folders), "folder")
        hints = [("Enter", enter, 0), ("Up/Down", "move", 3), ("Right", "open", 2), ("Left", "up", 1)]
        if kind != "scan":
            hints.append(("s", "scan this folder", 2))
        hints.append(("Esc", "quit", 1))
        _screen.draw(frame("choose a folder to scan", status, lines, notice=notice, hints=hints))

        key = keys.read_key()
        notice = ""
        if key in (keys.QUIT, keys.BACK):
            return None
        if key in (keys.UP, keys.DOWN, keys.PAGE_UP, keys.PAGE_DOWN, keys.HOME, keys.END):
            index = _move(key, index, len(rows), visible)
        elif key == keys.LEFT and has_parent:
            notice = go(current.parent, focus=current)
        elif key == keys.RIGHT and kind == "dir":
            notice = go(rows[index][1])
        elif key == keys.ENTER:
            if kind == "scan":
                return current
            notice = go(rows[index][1], focus=current if kind == "up" else None)
        elif key == "s" or (key == keys.SPACE and kind == "scan"):
            return current


# ----------------------------------------------------------------------------
# Scanning


class Scan:
    """Draws progress while files are listed and compared."""

    def __init__(self, root: Path):
        self.root = root
        self.listed = 0
        self.hashed = 0
        self.to_hash = 0
        self.stage = "listing"
        self.drawn = 0.0

    def __call__(self, stage: str, done: int, total: int) -> None:
        self.stage = stage
        if stage == "listing":
            self.listed = done
        else:
            self.hashed, self.to_hash = done, total
        now = time.monotonic()
        if now - self.drawn >= 0.05 or (stage == "hashing" and done == total):
            self.drawn = now
            self.draw()

    def draw(self) -> None:
        width_, _ = body_size()
        bar_width = max(10, min(32, width_ - 34))
        lines = [paint("Scanning " + clip_path(tilde(self.root), width_ - 9), "bold"), ""]
        lines.append(pad("Listing files", 18) + f"{self.listed:,} found")
        if self.stage == "hashing":
            share = self.hashed / self.to_hash if self.to_hash else 1.0
            filled = int(share * bar_width)
            bar = "[" + paint("#" * filled, "accent") + paint("." * (bar_width - filled), "dim") + "]"
            lines.append(pad("Comparing", 18) + f"{bar}  {self.hashed:,} of {self.to_hash:,}")
        else:
            lines.append(paint(pad("Comparing", 18) + "waiting for the file list", "dim"))
        lines += ["", paint("Only files of equal size are read and hashed. Nothing moves yet.", "dim")]
        _screen.draw(frame(tilde(self.root), "scanning", lines, hints=[("Ctrl+C", "stop")]))


# ----------------------------------------------------------------------------
# Reviewing duplicate groups


def _group_row(group: DuplicateGroup, focused: bool, chosen: bool, room: int) -> str:
    marker = paint(">", "focus") if focused else " "
    box = paint("[x]", "accent") if chosen else paint("[ ]", "dim")
    copies = f"{len(group.paths)} copies".rjust(9)
    size = human(group.extra_copy_bytes).rjust(10)
    name = safe(group.keeper.name)
    name = paint(name, "bold") if focused else name
    head = f"{marker} {box} {copies}   {size}   "
    return head + fit(name, max(4, room - width(head)))


def _group_detail(group: DuplicateGroup, root: Path, room: int, height: int) -> list[str]:
    each = human(group._sizes.get(group.keeper, 0))
    title = (paint(safe(group.keeper.name), "bold") + paint(
        f"   {len(group.paths)} copies of {each} · {human(group.extra_copy_bytes)} in extra copies", "dim"))
    lines = [fit(title, room)]
    path_room = room - 10

    def rel(path: Path) -> str:
        try:
            return str(path.relative_to(root))
        except ValueError:
            return str(path)

    rows = [(paint("keep", "keep") + "      ", group.keeper)]
    rows += [(paint("move ->", "move") + "   ", p) for p in group.removable]
    limit = max(1, height - 1)
    if len(rows) > limit:
        shown = rows[: limit - 1]
        hidden = len(rows) - len(shown)
        for label, path in shown:
            lines.append(label + clip_path(rel(path), path_room))
        lines.append(paint(f"          and {hidden} more", "dim"))
    else:
        for label, path in rows:
            lines.append(label + clip_path(rel(path), path_room))
    return lines


def review_groups(groups: list[DuplicateGroup], root: Path, *, allow_back: bool = False) -> set[int] | None:
    """
    Walk the duplicate groups and let the user mark which to act on.

    Nothing is selected to begin with. Acting on files is an explicit choice,
    made group by group, rather than something you opt out of.

    Returns the chosen indexes on Enter, an empty set on q, and None on Esc when
    allow_back is set, meaning "go back and pick another folder".
    """
    selected: set[int] = set()
    index, scroll, notice = 0, 0, ""
    while True:
        room, height = body_size()
        group = groups[index]
        detail_height = min(len(group.paths) + 1, max(2, height // 2 - 1), 8)
        detail = _group_detail(group, root, room, detail_height)
        overflow = len(groups) > max(1, height - len(detail) - 1)
        visible = max(1, min(len(groups), height - len(detail) - (2 if overflow else 1)))
        scroll = _window(index, len(groups), visible, scroll)

        lines = []
        for at in range(scroll, min(len(groups), scroll + visible)):
            lines.append(_group_row(groups[at], at == index, at in selected, room))
        if overflow:
            span = f"{scroll + 1}-{min(len(groups), scroll + visible)} of {len(groups)}"
            lines.append(paint(span.rjust(room), "dim"))
        lines.append("")
        lines += detail

        total = sum(groups[i].extra_copy_bytes for i in selected)
        status = f"{len(selected)} of {len(groups)} selected · {human(total)} to move"
        hints = [("Space", "select", 0), ("Enter", "continue", 0), ("a", "all", 2),
                 ("Left/Right", "switch kept copy", 3), ("Esc", "back" if allow_back else "quit", 1),
                 ("q", "quit", 2)]
        short = f"{len(selected)}/{len(groups)} · {human(total)}"
        _screen.draw(frame(tilde(root), status, lines, notice=notice, hints=hints, short_status=short))

        key = keys.read_key()
        notice = ""
        if key == keys.QUIT:
            return set()
        if key == keys.BACK:
            return None if allow_back else set()
        if key in (keys.UP, keys.DOWN, keys.PAGE_UP, keys.PAGE_DOWN, keys.HOME, keys.END):
            index = _move(key, index, len(groups), visible)
        elif key == keys.SPACE:
            selected.symmetric_difference_update({index})
        elif key == "a":
            selected = set() if len(selected) == len(groups) else set(range(len(groups)))
        elif key in (keys.LEFT, keys.RIGHT):
            members = group.paths
            step = 1 if key == keys.RIGHT else -1
            group.choose_keeper(members[(members.index(group.keeper) + step) % len(members)])
            notice = paint("keep", "keep") + "  " + clip_path(tilde(group.keeper), room - 6)
        elif key == keys.ENTER:
            if selected:
                return selected
            notice = paint("Select a group with Space first, or press a to select every group.", "warn")


def confirm(count: int, size: int, *, groups: int | None = None, root: Path | None = None,
            paths: list[Path] | None = None) -> bool:
    """
    The one place a destructive action is agreed to.

    It names the number of files and defaults to no, so holding enter through
    the interface cannot move anything.
    """
    index = 0
    files = plural(count, "file")
    destination = tilde(root / QUARANTINE_DIRNAME) if root else QUARANTINE_DIRNAME
    while True:
        room, _ = body_size()
        facts = [
            ("files", files + (f" from {plural(groups, 'group')}" if groups else "")),
            ("size", f"{human(size)} to move"),
            ("into", destination),
        ]
        _, height = body_size()
        head = [paint(f"Move {files} into quarantine?", "bold"), ""]
        head += [pad(paint(label, "dim"), 8) + value for label, value in facts]
        head.append("")
        note = ("One copy of every group stays where it is. Nothing is deleted, and "
                "dbxclean --restore puts every file back. Quarantine does not free disk space.")
        wrapped = textwrap.wrap(note, max(20, room))
        # The question, the facts and both answers always fit. The note and the
        # list of files take what is left, the note first.
        spare = height - len(head) - 2
        if len(wrapped) + 1 > spare:
            wrapped = [fit("Nothing is deleted. Quarantine does not free disk space.", room)]
        spare -= len(wrapped) + 1
        listing = []
        if paths and spare >= 2:
            room_for = spare - 1
            listed = paths if len(paths) <= room_for else paths[: room_for - 1]
            for path in listed:
                shown = str(path.relative_to(root)) if root and path.is_relative_to(root) else str(path)
                listing.append(paint("move ->", "move") + "  " + clip_path(shown, room - 9))
            if len(listed) < len(paths):
                listing.append(paint(f"         and {len(paths) - len(listed)} more", "dim"))
            listing.append("")
        lines = head + listing + [paint(part, "dim") for part in wrapped] + [""]
        options = ["No, go back to the review", f"Yes, move {files}"]
        for at, label in enumerate(options):
            focused = at == index
            text = paint(label, "bold") if focused else label
            lines.append(f"{paint('>', 'focus') if focused else ' '} {text}")
        _screen.draw(frame(tilde(root) if root else "confirm", "confirm", lines, hints=[
            ("Enter", "choose", 0), ("Up/Down", "move", 2), ("y", "yes", 1), ("Esc", "no", 0),
        ]))
        key = keys.read_key()
        if key in (keys.UP, keys.DOWN, keys.HOME, keys.END, keys.TAB):
            index = 1 - index if key in (keys.UP, keys.DOWN, keys.TAB) else (0 if key == keys.HOME else 1)
        elif key == "y":
            index = 1
        elif key == keys.ENTER:
            return index == 1
        elif key in (keys.BACK, keys.QUIT, "n"):
            return False


def moving(done: int, total: int, root: Path) -> None:
    room, _ = body_size()
    bar_width = max(10, min(32, room - 30))
    filled = int(done / total * bar_width) if total else bar_width
    bar = "[" + paint("#" * filled, "accent") + paint("." * (bar_width - filled), "dim") + "]"
    lines = [paint("Moving into quarantine", "bold"), "", f"{bar}  {done:,} of {plural(total, 'file')}"]
    _screen.draw(frame(tilde(root), "moving", lines, hints=[]))
