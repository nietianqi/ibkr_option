from ibkr_option_bot.cli import main


def test_monitor_command_smoke(tmp_path):
    config = tmp_path / "paper.toml"
    config.write_text(
        f"""
[execution]
journal_db_path = "{(tmp_path / 'journal.sqlite3').as_posix()}"
event_log_path = "{(tmp_path / 'events.jsonl').as_posix()}"
""",
        encoding="utf-8",
    )

    assert main(["--config", str(config), "monitor"]) == 0
    assert main(["monitor", "--config", str(config)]) == 0


def test_report_command_smoke(tmp_path, capsys):
    config = tmp_path / "paper.toml"
    config.write_text(
        f"""
[execution]
journal_db_path = "{(tmp_path / 'journal.sqlite3').as_posix()}"
event_log_path = "{(tmp_path / 'events.jsonl').as_posix()}"
""",
        encoding="utf-8",
    )

    assert main(["report", "--config", str(config)]) == 0
    out = capsys.readouterr().out
    assert '"closed_trades": 0' in out


def test_run_command_keeps_daemon_errors_nonfatal(tmp_path):
    config = tmp_path / "paper.toml"
    config.write_text(
        f"""
[execution]
host = "127.0.0.1"
port = 1
journal_db_path = "{(tmp_path / 'journal.sqlite3').as_posix()}"
event_log_path = "{(tmp_path / 'events.jsonl').as_posix()}"
""",
        encoding="utf-8",
    )

    assert main(["run", "--config", str(config), "--interval-seconds", "1", "--max-iterations", "1"]) == 0
