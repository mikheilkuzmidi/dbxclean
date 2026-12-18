"""
Entry point for the sorter.

Dry run is not a flag you remember to pass. It is what the tool does unless you
walk through the interface and confirm otherwise, and even then the answer is
"move into quarantine", never "delete".
"""

from __future__ import annotations

import sys
from pathlib import Path

from dbxclean import __version__, keys, tui
from dbxclean.safety import Quarantine, find_duplicates

USAGE = """dbxclean - find duplicate files and set them aside safely

Usage:
  dbxclean            Start the interface, choose a directory, review
  dbxclean --help, -h     Show this message
  dbxclean --version, -v  Print the installed version and exit
  dbxclean --restore [DIRECTORY]  Put files back out of quarantine

Nothing is ever deleted. Duplicates you select are moved into a quarantine
directory beside the files, and every move is logged so it can be undone. One
copy of every group is always kept. Quarantine does not free disk space.
"""


def _say(lines: list[str], stream=None) -> None:
    print("\n".join(lines), file=stream or sys.stdout)


def run_restore(root: Path | None = None) -> int:
    root = (root or Path.cwd()).expanduser().resolve()
    quarantine = Quarantine(root)
    restored = quarantine.restore_all()
    if not restored:
        print(f"Nothing in quarantine under {tui.tilde(root)}. No files were touched.")
        return 0
    for _src, dst in restored:
        try:
            shown = str(dst.relative_to(root))
        except ValueError:
            shown = str(dst)
        print(f"{tui.paint('restored', 'keep')}  {tui.safe(shown)}")
    print(f"\n{tui.plural(len(restored), 'file')} restored under {tui.tilde(root)}.")
    return 0


def _interactive() -> list[str]:
    """Run the screens. Returns the lines to print once the screen is handed back."""
    start = Path.cwd()
    while True:
        root = tui.pick_directory(start)
        if root is None:
            return ["Nothing scanned. No files were touched."]

        progress = tui.Scan(root)
        progress.draw()
        groups = find_duplicates(root, progress=progress)
        if not groups:
            return [f"No duplicates under {tui.tilde(root)}. "
                    f"{tui.plural(progress.listed, 'file')} checked, nothing was touched."]

        while True:
            selected = tui.review_groups(groups, root, allow_back=True)
            if selected is None or not selected:
                break
            chosen = [groups[i] for i in sorted(selected)]
            count = sum(len(g.removable) for g in chosen)
            size = sum(g.extra_copy_bytes for g in chosen)
            moving = [path for group in chosen for path in group.removable]
            if tui.confirm(count, size, groups=len(chosen), root=root, paths=moving):
                return _quarantine(root, chosen, count, size)
        if selected is not None:
            return ["Nothing moved. No files were touched."]
        start = root


def _quarantine(root: Path, chosen, count: int, size: int) -> list[str]:
    quarantine = Quarantine(root)
    moved = 0
    tui.moving(0, count, root)
    for group in chosen:
        keeper = group.keeper
        for path in group.removable:
            quarantine.hold(path, digest=group.digest, keeper=keeper)
            moved += 1
            tui.moving(moved, count, root)
    label = tui.paint
    return [
        f"{label('Moved', 'keep')} {tui.plural(moved, 'file')} ({tui.human(size)}) into quarantine.",
        "",
        f"  {label('kept', 'dim')}    one copy in each of {tui.plural(len(chosen), 'group')}",
        f"  {label('folder', 'dim')}  {tui.tilde(quarantine.dir)}",
        f"  {label('log', 'dim')}     {tui.tilde(quarantine.oplog)}",
        f"  {label('undo', 'dim')}    dbxclean --restore {tui.shell_path(root)}",
        "",
        "Quarantined files still occupy disk space.",
    ]


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)

    if args in (["-v"], ["--version"]):
        print(__version__)
        return 0
    if any(a in ("-h", "--help") for a in args):
        print(USAGE)
        return 0
    if "--restore" in args:
        if args[0] != "--restore" or len(args) > 2:
            print(USAGE, file=sys.stderr)
            return 2
        try:
            return run_restore(Path(args[1]) if len(args) == 2 else None)
        except (OSError, ValueError) as exc:
            print(f"Restore stopped. {exc}", file=sys.stderr)
            return 1
    if args:
        print(USAGE, file=sys.stderr)
        return 2

    try:
        with keys.raw_mode():
            with tui.session():
                lines = _interactive()
        _say(lines)
        return 0
    except keys.NotATerminal:
        # Piped, redirected, or running under CI. A menu cannot be driven there,
        # and a stack trace would make this look like a crash.
        print(
            "dbxclean is an interactive tool and needs a terminal.\n"
            "Run it directly rather than through a pipe or redirect, "
            "or use --help to see what it does.",
            file=sys.stderr,
        )
        return 2
    except (OSError, ValueError) as exc:
        print(f"Stopped. {exc}", file=sys.stderr)
        print("Use dbxclean --restore to undo completed moves.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Interrupted. Use dbxclean --restore to undo completed moves.")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
