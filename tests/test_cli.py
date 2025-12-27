from __future__ import annotations

from ppcs.__main__ import main


def test_cli_nonexistent_path_exits_cleanly(capsys) -> None:
    exit_code = main(["/path/does/not/exist.imscc", "/tmp/output"])

    captured = capsys.readouterr()

    assert exit_code == 2
    assert "error: input path does not exist" in captured.err
