import pytest

from repo_embed_orchestrator.changes import Change, ChangeKind, parse_name_status_z


def test_parse_added_modified_deleted():
    data = b"A\0src/new.py\0M\0src/old.py\0D\0src/gone.py\0"
    assert parse_name_status_z(data) == [
        Change(ChangeKind.ADDED, "src/new.py"),
        Change(ChangeKind.MODIFIED, "src/old.py"),
        Change(ChangeKind.DELETED, "src/gone.py"),
    ]


def test_parse_empty_output():
    assert parse_name_status_z(b"") == []


def test_typechange_is_modified():
    assert parse_name_status_z(b"T\0src/a.py\0") == [
        Change(ChangeKind.MODIFIED, "src/a.py")
    ]


def test_rename_with_no_renames_flag_appears_as_delete_plus_add():
    # git diff-tree --no-renames emits D old + A new for a rename.
    data = b"D\0src/old_name.py\0A\0src/new_name.py\0"
    changes = parse_name_status_z(data)
    assert Change(ChangeKind.DELETED, "src/old_name.py") in changes
    assert Change(ChangeKind.ADDED, "src/new_name.py") in changes


def test_unpaired_tokens_raise():
    with pytest.raises(ValueError):
        parse_name_status_z(b"A\0")


def test_unknown_status_raises():
    with pytest.raises(ValueError):
        parse_name_status_z(b"X\0src/a.py\0")
