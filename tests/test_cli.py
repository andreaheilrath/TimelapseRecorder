"""Exit codes of the command line that systemd acts on."""

import pytest

from zeitmaschine.__main__ import CONFIG_ERROR, main


@pytest.mark.parametrize("command", [["web"], ["scene", "list"]])
def test_a_config_error_exits_with_ex_config_not_2(tmp_path, capsys, command):
    # The web unit stops restarting on 2 (argparse's usage error); after a
    # typo in config.toml it must keep restarting, so the web interface
    # comes back once the file is fixed.
    (tmp_path / "config.toml").write_text("[web]\nport = 0\n")

    code = main([*command, "--data-dir", str(tmp_path)])

    assert code == CONFIG_ERROR == 78
    assert "config.toml: web.port" in capsys.readouterr().err
