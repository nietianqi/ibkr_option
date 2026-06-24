from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone

from .bot import BotService
from .config import load_config
from .exceptions import BotError
from .ibkr import IbkrClient
from .journal import Journal
from .models import dataclass_to_jsonable


def main(argv: list[str] | None = None) -> int:
    config_parent = argparse.ArgumentParser(add_help=False)
    config_parent.add_argument("--config", default=None, help="Path to TOML config")
    parser = argparse.ArgumentParser(prog="ibkr_option_bot", parents=[config_parent])
    subparsers = parser.add_subparsers(dest="command", required=True)
    for name in ("account", "scan", "trade", "monitor"):
        subparsers.add_parser(name, parents=[config_parent])
    report_parser = subparsers.add_parser("report", parents=[config_parent])
    report_parser.add_argument("--account", default=None, help="Filter the report to one account id")
    run_parser = subparsers.add_parser("run", parents=[config_parent])
    run_parser.add_argument("--interval-seconds", type=float, default=60.0, help="Seconds between daemon iterations")
    run_parser.add_argument("--max-iterations", type=int, default=0, help="Testing/debug limit; 0 means run forever")
    run_parser.add_argument("--trade", action="store_true", help="Submit paper entry orders when candidates pass risk")

    args = parser.parse_args(argv)
    try:
        config = load_config(args.config or "config/paper.toml")
        if args.command == "run":
            return _run_forever(config, args.interval_seconds, args.max_iterations, args.trade)
        if args.command == "report":
            journal = Journal(config.execution.journal_db_path, config.execution.event_log_path)
            _print_json(journal.summarize_performance(getattr(args, "account", None)))
            return 0
        if args.command == "monitor":
            journal = Journal(config.execution.journal_db_path, config.execution.event_log_path)
            if not journal.load_open_positions():
                _print_json([])
                return 0

        client = IbkrClient()
        try:
            client.connect_and_start(
                config.execution.host,
                config.execution.port,
                config.execution.client_id,
            )
            service = BotService(config, client)
            if args.command == "account":
                _print_json(service.account())
            elif args.command == "scan":
                _print_json(
                    [
                        {"candidate": candidate, "risk_decision": decision}
                        for candidate, decision in service.scan()
                    ]
                )
            elif args.command == "trade":
                _print_json(service.trade())
            elif args.command == "monitor":
                _print_json(service.monitor())
            return 0
        finally:
            if client.isConnected():
                client.disconnect()
    except BotError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("Interrupted", file=sys.stderr)
        return 130


def _print_json(value) -> None:
    print(json.dumps(dataclass_to_jsonable(value), ensure_ascii=False, indent=2, sort_keys=True))


def _print_json_line(value) -> None:
    print(json.dumps(dataclass_to_jsonable(value), ensure_ascii=False, sort_keys=True), flush=True)


def _run_forever(config, interval_seconds: float, max_iterations: int, allow_trade: bool) -> int:
    iteration = 0
    interval_seconds = max(1.0, interval_seconds)
    _print_json_line(
        {
            "event": "daemon_start",
            "time": datetime.now(timezone.utc),
            "interval_seconds": interval_seconds,
            "max_iterations": max_iterations,
            "trade_enabled": allow_trade,
        }
    )
    while max_iterations <= 0 or iteration < max_iterations:
        iteration += 1
        started = time.monotonic()
        _print_json_line({"event": "iteration_start", "iteration": iteration, "time": datetime.now(timezone.utc)})
        client = IbkrClient()
        try:
            client.connect_and_start(
                config.execution.host,
                config.execution.port,
                config.execution.client_id,
            )
            service = BotService(config, client)
            monitor_result = service.monitor()
            _print_json_line({"event": "monitor_result", "iteration": iteration, "result": monitor_result})
            if allow_trade:
                trade_result = service.trade()
                _print_json_line({"event": "trade_result", "iteration": iteration, "result": trade_result})
            else:
                scan_result = service.scan()
                _print_json_line(
                    {
                        "event": "scan_result",
                        "iteration": iteration,
                        "candidate_count": len(scan_result),
                        "allowed_count": sum(1 for _, decision in scan_result if decision.allowed),
                    }
                )
        except BotError as exc:
            _print_json_line(
                {
                    "event": "iteration_error",
                    "iteration": iteration,
                    "error_type": type(exc).__name__,
                    "message": str(exc),
                    "fail_closed": True,
                }
            )
        except Exception as exc:  # Keep the daemon alive while still making unexpected failures visible.
            _print_json_line(
                {
                    "event": "iteration_error",
                    "iteration": iteration,
                    "error_type": type(exc).__name__,
                    "message": str(exc),
                    "fail_closed": True,
                }
            )
        finally:
            if client.isConnected():
                client.disconnect()

        elapsed = time.monotonic() - started
        _print_json_line({"event": "iteration_end", "iteration": iteration, "elapsed_seconds": round(elapsed, 3)})
        if max_iterations > 0 and iteration >= max_iterations:
            break
        time.sleep(max(1.0, interval_seconds - elapsed))

    _print_json_line({"event": "daemon_stop", "time": datetime.now(timezone.utc), "iterations": iteration})
    return 0
