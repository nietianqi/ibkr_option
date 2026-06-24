# IBKR Option Bot

An IBKR (paper-trading) automation for defined-risk US index/ETF option selling,
built from `IBKR_美股期权卖方自动化_业务逻辑文档.md`.

Iron law: **define the maximum loss first, then talk about returns.** Only
defined-risk structures, no naked legs, no martingale, no heavy 0DTE.

## Commands

```powershell
python -m ibkr_option_bot account --config config/paper.toml   # account sync
python -m ibkr_option_bot scan    --config config/paper.toml   # build + risk-check candidates
python -m ibkr_option_bot trade   --config config/paper.toml   # submit at most one unit
python -m ibkr_option_bot monitor --config config/paper.toml   # manage open positions
python -m ibkr_option_bot report  --config config/paper.toml   # performance summary (no IBKR needed)
python -m ibkr_option_bot run     --config config/paper.toml --interval-seconds 60
```

`run` is the long-running daemon. By default it only monitors and scans. Add
`--trade` to let it submit paper entry orders (one new unit per iteration, up to
`max_open_units`).

`report` reads the local journal and prints win rate, profit factor, cumulative
PnL, and a breakdown by exit reason. Pass `--account DU123` to filter.

## Strategy structures

Enabled via `strategy.structures` in the config. Default is put-credit-spread
only; opt into the others explicitly.

| Structure | `structures` value | Notes |
|---|---|---|
| Put credit spread | `PUT_CREDIT_SPREAD` | MVP default; wants the underlying above MA20/MA50 |
| Call credit spread | `CALL_CREDIT_SPREAD` | mirror image; wants the underlying below MA20/MA50 |
| Iron condor | `IRON_CONDOR` | true 4-leg BAG combo; direction-neutral; one-sided max loss |

Underlyings are configurable (`strategy.underlyings`). Index symbols
(XSP/SPX/NDX/XND/VIX) are routed to `IND`/CBOE; ETFs (SPY/QQQ) to `STK`/SMART.

## Entry filters & risk engine

Every candidate must pass the risk engine before any order is built. In addition
to the position-sizing and loss-limit rails, the engine enforces:

- **Trend filter** — MA20/MA50 from daily history, direction depends on structure.
- **Volatility filter** — IV rank (from the underlying's implied-vol history) must
  clear `iv_rank_min`; VIX intraday jump above `vix_daily_jump_halt_pct` halts new entries.
- **Consecutive-loss circuit breaker** — pauses new entries after the configured
  run of same-day losing trades.
- **Same-direction exposure cap** — aggregate open max-loss is capped at
  `same_direction_risk_pct` of net liquidation.

Market data (trend, IV rank, VIX) is fetched per scan. If the adapter supports
market context but a reading is missing, the dependent filter **fails closed**
(blocks the trade) rather than trading blind.

## Safety defaults

- `trading_mode = "paper"` only; `allow_live_trading = false` is mandatory.
- At most `max_open_units` open units; each entry is exactly 1 combo unit.
- On fill, a separate take-profit combo order is submitted immediately.
- Single-leg naked orders are never built; every entry is a BAG combo limit order.
- A candidate with computed quantity `0` is blocked by the risk engine.

## IBKR setup

`config/paper.toml` defaults to TWS paper:

```toml
host = "127.0.0.1"
port = 7497
client_id = 711
```

Use `port = 4002` for IB Gateway paper.

## Tests

```powershell
python -m pytest
```

## Design notes

See `docs/superpowers/specs/2026-06-23-strategy-completion-design.md` for the
phased completion design (filters → reporting → CCS → iron condor → robustness).
