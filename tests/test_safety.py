"""
The guarantees that make this tool safe to point at real files.

Each test here corresponds to a way the previous implementation could have
destroyed data: it deleted by path with no content check, kept no copy, and
unlinked rather than moved.
"""

from pathlib import Path

import pytest

from dbxclean.safety import DuplicateGroup, Quarantine, content_hash, find_duplicates


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    (tmp_path / "a").mkdir()
    (tmp_path / "b" / "nested").mkdir(parents=True)
    (tmp_path / "a" / "one.txt").write_text("identical content here")
    (tmp_path / "b" / "two.txt").write_text("identical content here")
    (tmp_path / "b" / "nested" / "three.txt").write_text("identical content here")
    (tmp_path / "a" / "only.txt").write_text("unique file")
    # Same byte length, different contents. Matching on size alone would call
    # these duplicates and delete one.
    (tmp_path / "a" / "clash.bin").write_bytes(b"same size diff bytes A")
    (tmp_path / "b" / "clash.bin").write_bytes(b"same size diff bytes B")
    return tmp_path


def test_groups_only_byte_identical_files(tree: Path):
    groups = find_duplicates(tree)
    assert len(groups) == 1, "the two same-size files differ and must not be grouped"
    assert len(groups[0].paths) == 3


def test_same_size_different_content_is_not_a_duplicate(tree: Path):
    a = content_hash(tree / "a" / "clash.bin")
    b = content_hash(tree / "b" / "clash.bin")
    assert (tree / "a" / "clash.bin").stat().st_size == (tree / "b" / "clash.bin").stat().st_size
    assert a != b


def test_a_unique_file_is_never_in_a_group(tree: Path):
    for group in find_duplicates(tree):
        assert tree / "a" / "only.txt" not in group.paths


def test_one_copy_is_always_kept(tree: Path):
    group = find_duplicates(tree)[0]
    assert group.keeper in group.paths
    assert group.keeper not in group.removable
    assert len(group.removable) == len(group.paths) - 1


def test_keeper_choice_is_stable(tree: Path):
    first = find_duplicates(tree)[0].keeper
    second = find_duplicates(tree)[0].keeper
    assert first == second, "a second run must not choose a different survivor"


def test_quarantine_moves_rather_than_deletes(tree: Path):
    group = find_duplicates(tree)[0]
    quarantine = Quarantine(tree)
    moved = [quarantine.hold(p, digest=group.digest, keeper=group.keeper) for p in group.removable]

    assert group.keeper.exists(), "the kept copy must survive"
    for original, target in zip(group.removable, moved):
        assert not original.exists()
        assert target.exists(), "the file must still be on disk, just elsewhere"
        assert target.read_text() == "identical content here"


def test_restore_puts_everything_back(tree: Path):
    group = find_duplicates(tree)[0]
    originals = list(group.removable)
    quarantine = Quarantine(tree)
    for path in originals:
        quarantine.hold(path, digest=group.digest, keeper=group.keeper)

    assert not any(p.exists() for p in originals)
    quarantine.restore_all()
    assert all(p.exists() for p in originals), "restore must return every file"


def test_restore_refuses_to_replace_new_file(tree: Path):
    group = find_duplicates(tree)[0]
    original = group.removable[0]
    quarantine = Quarantine(tree)
    target = quarantine.hold(original, digest=group.digest, keeper=group.keeper)
    original.write_text("new file")
    with pytest.raises(FileExistsError):
        quarantine.restore_one(target)
    assert original.read_text() == "new file"
    assert target.read_text() == "identical content here"


def test_a_second_scan_ignores_quarantine(tree: Path):
    group = find_duplicates(tree)[0]
    quarantine = Quarantine(tree)
    for path in group.removable:
        quarantine.hold(path, digest=group.digest, keeper=group.keeper)

    # Only the kept copy remains in the tree proper, so nothing is duplicated.
    assert find_duplicates(tree) == []


def test_empty_files_are_left_alone(tmp_path: Path):
    (tmp_path / "x").write_text("")
    (tmp_path / "y").write_text("")
    assert find_duplicates(tmp_path) == [], "zero length files are not worth reclaiming"


def test_review_counts_only_extra_copies_and_defaults_to_cancel(tree, monkeypatch, capsys):
    from dbxclean import keys, tui

    group = find_duplicates(tree)[0]
    size = 2 * len(b"identical content here")
    assert group.extra_copy_bytes == size
    presses = iter([keys.SPACE, keys.ENTER, keys.ENTER])
    monkeypatch.setattr(keys, "read_key", lambda: next(presses))
    assert tui.review_groups([group], tree) == {0}
    assert not tui.confirm(2, size)
    output = capsys.readouterr().out
    assert f"{size} B in extra copies" in output
    assert f"{size} B to move" in output
    assert "Quarantine does not free disk space" in output
    assert "reclaim" not in output


def test_binary_units():
    from dbxclean.tui import human

    assert human(1023) == "1023 B"
    assert human(1024) == "1.0 KiB"
    assert human(3 * 1024 ** 2 // 2) == "1.5 MiB"
    assert human(1024 ** 3) == "1.0 GiB"
    assert human(1024 ** 4) == "1.0 TiB"


@pytest.mark.parametrize("changed", ["keeper", "extra"])
def test_hold_rejects_changes_since_review(tree, changed):
    group = find_duplicates(tree)[0]
    extra = group.removable[0]
    (group.keeper if changed == "keeper" else extra).write_bytes(b"new contents")
    with pytest.raises(ValueError, match="changed"):
        Quarantine(tree).hold(extra, digest=group.digest, keeper=group.keeper)
    assert all(p.exists() for p in group.paths)


def test_file_named_like_log_round_trips(tmp_path):
    keeper = tmp_path / "kept.txt"
    extra = tmp_path / "operations.jsonl"
    for p in (keeper, extra):
        p.write_bytes(b"original")
    quarantine = Quarantine(tmp_path)
    target = quarantine.hold(extra, digest=content_hash(extra), keeper=keeper)
    assert target != quarantine.oplog
    assert target.read_bytes() == b"original"
    assert quarantine.restore_all() == [(target, extra)]
    assert extra.read_bytes() == b"original"


def test_hold_rolls_back_if_log_fails(tree, monkeypatch):
    group = find_duplicates(tree)[0]
    extra = group.removable[0]
    quarantine = Quarantine(tree)

    def fail(entry):
        raise OSError("Log unavailable")

    monkeypatch.setattr(quarantine, "_record", fail)
    with pytest.raises(OSError, match="Log unavailable"):
        quarantine.hold(extra, digest=group.digest, keeper=group.keeper)
    assert content_hash(extra) == group.digest


def test_restore_conflict_reports_error_and_keeps_quarantine(tree, capsys):
    from dbxclean.cli import main

    group = find_duplicates(tree)[0]
    extra = group.removable[0]
    target = Quarantine(tree).hold(extra, digest=group.digest, keeper=group.keeper)
    extra.write_text("replacement")
    assert main(["--restore", str(tree)]) == 1
    assert "already exists" in capsys.readouterr().err
    assert extra.read_text() == "replacement"
    assert content_hash(target) == group.digest


def test_restore_accepts_quarantine_paths_from_previous_versions(tmp_path):
    import json

    quarantine = Quarantine(tmp_path)
    quarantine.dir.mkdir()
    old_target = quarantine.dir / "held.txt"
    old_target.write_bytes(b"original")
    original = tmp_path / "held.txt"
    quarantine.oplog.write_text(json.dumps({
        "action": "quarantine", "from": str(original), "to": str(old_target),
        "digest": content_hash(old_target),
    }) + "\n")
    assert quarantine.restore_all() == [(old_target, original)]
    assert original.read_bytes() == b"original"


def test_cli_rejects_symlinked_log(tree):
    quarantine = Quarantine(tree)
    quarantine.dir.mkdir()
    other = tree / "other.txt"
    other.write_text("keep")
    quarantine.oplog.symlink_to(other)
    group = find_duplicates(tree)[0]
    with pytest.raises(ValueError, match="symlinks"):
        quarantine.hold(group.removable[0], digest=group.digest, keeper=group.keeper)
    assert other.read_text() == "keep"
    assert all(p.exists() for p in group.paths)
