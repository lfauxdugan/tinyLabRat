import os

import pytest

from tinylabrat.upgrade import _upgrade_posix, prepare_directory, state_directory


def test_primary_state_directory_uses_current_name():
    assert state_directory().name == ("tinyLabRat" if os.name == "nt" else "tinylabrat")


def test_custom_profile_does_not_start_a_default_folder_migration(tmp_path, monkeypatch):
    def unexpected(*args, **kwargs):
        raise AssertionError("A custom data folder must not invoke the default migration helper")

    monkeypatch.setattr("tinylabrat.upgrade.subprocess.run", unexpected)
    assert prepare_directory(tmp_path / "custom-profile") == (tmp_path / "custom-profile").resolve()


@pytest.mark.skipif(
    os.name == "nt", reason="POSIX redirect and fcntl locking; Windows has native script checks"
)
def test_posix_move_retains_task_bytes_and_blocks_conflicts(tmp_path):
    old, new = tmp_path / "slackassist", tmp_path / "tinylabrat"
    old.mkdir()
    (old / "tasks.db").write_bytes(b"unchanged database")
    _upgrade_posix(old, new)
    assert old.is_symlink() and old.resolve() == new
    assert (new / "tasks.db").read_bytes() == b"unchanged database"
    _upgrade_posix(old, new)
    old.unlink()
    old.mkdir()
    (old / "tasks.db").write_bytes(b"different data")
    with pytest.raises(ValueError, match="not merged or overwritten"):
        _upgrade_posix(old, new)
    assert (old / "tasks.db").read_bytes() == b"different data"
    assert (new / "tasks.db").read_bytes() == b"unchanged database"
