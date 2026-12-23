import os

import pytest

from briareo.files import read_file, write_file


def test_only_a_file_is_read_and_only_its_start(tmp_path):
    (tmp_path / "file").write_text("hello")
    os.mkfifo(tmp_path / "pipe")
    assert read_file(tmp_path / "file", 4) == b"hell"
    for wrong in ("pipe", "missing", "."):
        with pytest.raises(OSError):
            read_file(tmp_path / wrong, 10)


def test_what_a_link_points_to_is_not_written(tmp_path):
    yours, path = tmp_path / "yours", tmp_path / "state.json"
    yours.write_text("mine")
    (tmp_path / "state.tmp").symlink_to(yours)
    path.symlink_to(yours)
    write_file(path, "new")
    assert yours.read_text() == "mine" and path.read_text() == "new" and not path.is_symlink()
    assert path.stat().st_mode & 0o777 == 0o600
