import pytest

from rc64 import __version__
from rc64.cli import build_parser, main


def test_version_matches_package() -> None:
    assert __version__


def test_help_runs_without_command(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0
    assert "rc64" in capsys.readouterr().out


def test_doctor_subcommand_exists() -> None:
    parser = build_parser()
    args = parser.parse_args(["doctor"])
    assert args.command == "doctor"
