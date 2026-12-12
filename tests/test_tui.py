"""
The keyboard interface: keys, layout at different terminal sizes, and a full
run through a real pseudo-terminal.
"""

from __future__ import annotations

import io
import os
import pty
import re
import select
import subprocess
import sys
import time
from pathlib import Path

import pytest

from dbxclean import keys, tui
from dbxclean.safety import find_duplicates, looks_like_copy

ROOT = Path(__file__).resolve().parents[1]


class FakeStdin:
    def __init__(self, fd: int):
        self.fd = fd

    def fileno(self) -> int:
        return self.fd


@pytest.fixture
def typed(monkeypatch):
    """Feed bytes to read_key through a pipe, the way a terminal delivers them."""
    read, write = os.pipe()
    monkeypatch.setattr(sys, "stdin", FakeStdin(read))

    def feed(data: bytes):
        os.write(write, data)

    yield feed
    os.close(read)
    os.close(write)


@pytest.mark.parametrize("data, expected", [
    (b"\x1b[A", keys.UP), (b"\x1b[B", keys.DOWN), (b"\x1bOC", keys.RIGHT), (b"\x1b[D", keys.LEFT),
    (b"\x1b[H", keys.HOME), (b"\x1b[4~", keys.END), (b"\x1b[5~", keys.PAGE_UP), (b"\x1b[6~", keys.PAGE_DOWN),
    (b"\x1b[Z", keys.BACKTAB), (b"\r", keys.ENTER), (b" ", keys.SPACE), (b"q", keys.QUIT), (b"a", "a"),
    (b"Y", "y"), (b"\t", keys.TAB),
])
def test_keys_decode(typed, data, expected):
    typed(data)
    assert keys.read_key() == expected


def test_bare_escape_is_back_without_waiting_for_another_key(typed):
    typed(b"\x1b")
    started = time.monotonic()
    assert keys.read_key() == keys.BACK
    assert time.monotonic() - started < 0.5


@pytest.mark.parametrize("sequence", [b"\x1b[1;2A", b"\x1b[15~", b"\x1bx", b"\x1b[200~"])
def test_unknown_sequences_are_never_escape(typed, sequence):
    typed(sequence + b"j")
    assert keys.read_key() == keys.OTHER
    assert keys.read_key() == keys.DOWN, "the next key must survive intact"


def test_utf8_character_is_consumed_whole(typed):
    typed("é".encode() + b"k")
    assert keys.read_key() == keys.OTHER
    assert keys.read_key() == keys.UP


def test_read_key_times_out(typed):
    assert keys.read_key(timeout=0.01) is None


def test_width_and_fit_count_terminal_cells():
    assert tui.width("abc") == 3
    assert tui.width("日本") == 4
    assert tui.width("\033[1mbold\033[0m") == 4
    cut = tui.fit("日本語のファイル名.txt", 9)
    assert tui.width(cut) <= 9 and cut.endswith("…")


def test_clip_path_keeps_the_file_name():
    path = "Photos/2026/Baker-Beach/Long/Nested/Folder/DSC_0118.NEF"
    clipped = tui.clip_path(path, 30)
    assert clipped.endswith("/DSC_0118.NEF")
    assert tui.width(clipped) <= 30
    assert tui.clip_path("a/b.txt", 30) == "a/b.txt"


def test_control_characters_in_names_cannot_break_lines():
    assert "\n" not in tui.safe("evil\nname\r.txt")


def test_tilde_and_shell_path(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert tui.tilde(tmp_path / "Dropbox") == "~/Dropbox"
    assert tui.shell_path(tmp_path / "My Dropbox") == "~/'My Dropbox'"
    assert tui.shell_path(Path("/opt/x y")) == "'/opt/x y'"


def test_screen_rewrites_only_changed_lines(monkeypatch):
    out = io.StringIO()
    screen = tui.Screen(out, fullscreen=True)
    monkeypatch.setattr(tui.Screen, "size", lambda self: (40, 10))
    screen.draw(["one", "two", "three"])
    first = out.getvalue()
    assert "\033[2J" in first
    out.truncate(0)
    out.seek(0)
    screen.draw(["one", "TWO", "three"])
    second = out.getvalue()
    assert "\033[2J" not in second, "a redraw must not clear the screen"
    assert "TWO" in second and "one" not in second and "three" not in second


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    (tmp_path / "Photos" / "2026").mkdir(parents=True)
    (tmp_path / "Downloads").mkdir()
    for name in ("Photos/IMG_0421.jpg", "Photos/2026/IMG_0421 copy.jpg", "Downloads/IMG_0421 (1).jpg"):
        (tmp_path / name).write_bytes(b"photo bytes" * 100)
    for name in ("Downloads/invoice.pdf", "Downloads/invoice (1).pdf"):
        (tmp_path / name).write_bytes(b"invoice" * 50)
    return tmp_path


def test_keeper_prefers_the_original_name(tree):
    groups = {g.keeper.suffix: g for g in find_duplicates(tree)}
    assert groups[".jpg"].keeper == tree / "Photos" / "IMG_0421.jpg"
    assert groups[".pdf"].keeper == tree / "Downloads" / "invoice.pdf"
    assert looks_like_copy(Path("x copy.jpg")) and not looks_like_copy(Path("copyright.txt"))


def test_choose_keeper_only_accepts_members(tree):
    group = find_duplicates(tree)[0]
    other = group.removable[0]
    group.choose_keeper(other)
    assert group.keeper == other and other not in group.removable
    with pytest.raises(ValueError):
        group.choose_keeper(tree / "elsewhere.txt")


def _frames(monkeypatch, cols, rows):
    out = io.StringIO()
    monkeypatch.setattr(tui, "_screen", tui.Screen(out))
    monkeypatch.setattr(tui.Screen, "size", lambda self: (cols, rows))
    return out


def _check_frames(text: str, cols: int, rows: int):
    frames = [f for f in text.split("dbxclean") if f.strip()]
    assert frames
    for line in text.splitlines():
        assert tui.width(line) <= cols - 1, line
    # Each drawn frame is exactly the terminal's height, never more.
    lines = text.splitlines()
    assert len(lines) % rows == 0


@pytest.mark.parametrize("cols, rows", [(60, 16), (80, 24), (120, 36), (24, 8)])
def test_review_fits_every_terminal_size(monkeypatch, tree, cols, rows):
    out = _frames(monkeypatch, cols, rows)
    groups = find_duplicates(tree) * 6  # enough groups to need scrolling
    presses = iter([keys.END, keys.SPACE, keys.PAGE_UP, keys.RIGHT, keys.ENTER])
    monkeypatch.setattr(keys, "read_key", lambda: next(presses))
    assert tui.review_groups(groups, tree) == {len(groups) - 1}
    _check_frames(out.getvalue(), cols, rows)


@pytest.mark.parametrize("cols, rows", [(60, 16), (100, 30)])
def test_confirm_fits_and_defaults_to_no(monkeypatch, tree, cols, rows):
    out = _frames(monkeypatch, cols, rows)
    paths = [g.removable[0] for g in find_duplicates(tree)] * 10
    presses = iter([keys.ENTER])
    monkeypatch.setattr(keys, "read_key", lambda: next(presses))
    assert tui.confirm(len(paths), 1000, groups=2, root=tree, paths=paths) is False
    _check_frames(out.getvalue(), cols, rows)
    text = out.getvalue()
    assert "Yes, move 20 files" in text, "both answers stay on screen at any size"
    if rows >= 30:
        assert "move ->" in text and "more" in text


@pytest.mark.parametrize("sequence, expected", [
    ([keys.BACK], False), (["n"], False), (["y", keys.ENTER], True), ([keys.DOWN, keys.ENTER], True),
])
def test_confirm_keys(monkeypatch, tree, sequence, expected):
    _frames(monkeypatch, 80, 24)
    presses = iter(sequence)
    monkeypatch.setattr(keys, "read_key", lambda: next(presses))
    assert tui.confirm(1, 10, root=tree) is expected


def test_review_needs_a_selection_and_a_selects_all(monkeypatch, tree):
    out = _frames(monkeypatch, 80, 24)
    groups = find_duplicates(tree)
    presses = iter([keys.ENTER, "a", keys.ENTER])
    monkeypatch.setattr(keys, "read_key", lambda: next(presses))
    assert tui.review_groups(groups, tree) == set(range(len(groups)))
    assert "Select a group with Space first" in out.getvalue()


def test_review_escape_goes_back_when_allowed(monkeypatch, tree):
    _frames(monkeypatch, 80, 24)
    groups = find_duplicates(tree)
    monkeypatch.setattr(keys, "read_key", lambda: keys.BACK)
    assert tui.review_groups(groups, tree, allow_back=True) is None
    assert tui.review_groups(groups, tree) == set()


def test_directory_picker_walks_and_returns(monkeypatch, tree):
    _frames(monkeypatch, 80, 24)
    # Folders: scan, ../, Downloads, Photos. Open Photos, go back up, scan.
    presses = iter([keys.DOWN, keys.DOWN, keys.DOWN, keys.RIGHT, keys.LEFT, keys.HOME, keys.ENTER])
    monkeypatch.setattr(keys, "read_key", lambda: next(presses))
    assert tui.pick_directory(tree) == tree.resolve()


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read any folder")
def test_unreadable_folder_is_a_notice_not_a_crash(monkeypatch, tree):
    out = _frames(monkeypatch, 80, 24)
    locked = tree / "Locked"
    locked.mkdir()
    locked.chmod(0)
    try:
        # scan, ../, Downloads, Locked, Photos
        presses = iter([keys.DOWN, keys.DOWN, keys.DOWN, keys.RIGHT, keys.QUIT])
        monkeypatch.setattr(keys, "read_key", lambda: next(presses))
        assert tui.pick_directory(tree) is None
    finally:
        locked.chmod(0o755)
    assert "Cannot open Locked" in out.getvalue()


def _run_in_pty(cwd: Path, script: list[tuple[str, bytes]], cols=90, rows=26) -> tuple[int, bytes]:
    """Run the real command in a pseudo-terminal and press keys as text appears."""
    master, slave = pty.openpty()
    import fcntl
    import struct
    import termios
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "HOME": str(cwd.parent), "TERM": "xterm-256color"}
    env.pop("NO_COLOR", None)
    proc = subprocess.Popen([sys.executable, "-m", "dbxclean"], cwd=cwd, stdin=slave, stdout=slave,
                            stderr=slave, env=env, start_new_session=True)
    os.close(slave)
    seen = b""
    try:
        for marker, press in script:
            deadline = time.monotonic() + 10
            while marker.encode() not in seen:
                if time.monotonic() > deadline:
                    raise AssertionError(f"never saw {marker!r}:\n{seen[-1500:]!r}")
                if select.select([master], [], [], 0.2)[0]:
                    seen += os.read(master, 65536)
            seen = seen[seen.index(marker.encode()) + len(marker):] if press else seen
            if press:
                os.write(master, press)
        deadline = time.monotonic() + 10
        while proc.poll() is None and time.monotonic() < deadline:
            if select.select([master], [], [], 0.1)[0]:
                try:
                    seen += os.read(master, 65536)
                except OSError:
                    break
        try:
            while select.select([master], [], [], 0.1)[0]:
                chunk = os.read(master, 65536)
                if not chunk:
                    break
                seen += chunk
        except OSError:
            pass
        return proc.wait(timeout=5), seen
    finally:
        if proc.poll() is None:
            proc.kill()
        os.close(master)


def test_full_run_in_a_pseudo_terminal(tree):
    code, output = _run_in_pty(tree, [
        ("Scan this folder", b"\r"),
        ("selected", b" "),
        ("1 of 2 selected", b"\r"),
        ("Move 2 files into quarantine?", b"y"),
        ("Yes, move 2 files", b"\r"),
    ])
    text = re.sub(rb"\x1b\[[0-9;?]*[A-Za-z]", b"", output).decode()
    assert code == 0, text[-800:]
    assert "Moved" in text and "2 files" in text
    # The screen is handed back: alternate buffer left, cursor visible again.
    assert output.rfind(b"\x1b[?1049l") > output.rfind(b"\x1b[?1049h")
    assert output.rfind(b"\x1b[?25h") > output.rfind(b"\x1b[?25l")
    assert (tree / "Photos" / "IMG_0421.jpg").exists(), "the original name is kept"
    assert not (tree / "Photos" / "2026" / "IMG_0421 copy.jpg").exists()


def test_escape_quits_from_the_picker_without_touching_files(tree):
    code, output = _run_in_pty(tree, [("Scan this folder", b"\x1b")])
    assert code == 0
    assert b"Nothing scanned" in output
    assert len(list(tree.rglob("*.jpg"))) == 3
