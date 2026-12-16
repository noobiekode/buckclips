from typer.testing import CliRunner

import buckclips
from buckclips_cli.main import app


def test_version_flag_prints_version() -> None:
    result = CliRunner().invoke(app, ["--version"])
    assert result.exit_code == 0
    assert buckclips.__version__ in result.stdout
