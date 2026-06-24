# IBKR 美股期权卖方机器人 — 策略完善设计

> 日期：2026-06-23
> 范围：把业务文档承诺、但代码留了占位/空接口的功能填实，并按风险优先级分阶段扩展。
> 铁律不变：先定义最大亏损，再谈收益率；只做 defined-risk；不裸卖；不马丁格尔；不重仓 0DTE。

## 现状基线

- MVP/P0 已实现：IBKR 连接、账户、期权链、Greeks、PCS 价差构建、BAG 组合限价单、持仓监控、自动止盈、SQLite 日志。41 个测试全过。
- 业务文档承诺但**未实现**的功能（配置项/枚举已存在，逻辑为空）：
  1. 趋势过滤 MA20/MA50（`require_above_ma20/ma50`，`trend_filter_result=NOT_IMPLEMENTED_P1`）
  2. 波动率过滤 IV Rank（`iv_rank_min`，`iv_rank=NOT_IMPLEMENTED_P1`）+ VIX 获取 + 单日跳涨熔断
  3. 连续亏损熔断（`max_consecutive_losses`，枚举 `CONSECUTIVE_LOSSES` 已定义但无逻辑）
  4. 同方向敞口限制（`same_direction_risk_pct`，枚举 `SAME_DIRECTION_RISK` 已定义但无逻辑）
  5. 复盘统计汇总（有原始日志，无汇总报告）

## 设计原则与向后兼容

- **纯逻辑与 IO 分离**：均线、IV Rank、百分比变化等放入纯函数模块 `signals.py`，可完全单测；IBKR 历史数据/VIX 拉取放入 `ibkr.py`（集成层，沿用现有 fake 适配器测试模式）。
- **风控引擎保持单一入口**：所有硬阻断仍走 `RiskEngine.evaluate_new_trade`。新增参数全部带安全默认值，使既有的直接调用（`evaluate_new_trade(candidate, account)`）行为不变、测试全绿。
  - 新签名：`evaluate_new_trade(candidate, account, now=None, market=None, consecutive_losses=0, open_same_direction_risk=0.0)`
  - `market=None` → 趋势/波动率过滤跳过（遗留/测试路径）。
  - `consecutive_losses=0`、`open_same_direction_risk=0.0` → 不触发对应阻断。
- **失败语义**：当 bot 主动请求 market context 但数据缺失/不可靠（如均线算不出）时，对应过滤器 **fail-closed（阻断）**，符合"活下来"原则；当适配器根本不提供 context（遗留 fake）时记 `NOT_IMPLEMENTED_P1` 并跳过。
- bot 通过 `getattr(adapter, "get_market_context", None)` 探测能力，保证既有 `FakeMarketAdapter` 测试不破。

## Phase 1：风控/过滤缺口（最高优先）

### 1.1 `signals.py`（纯函数）
- `simple_moving_average(values, period) -> float | None`
- `iv_rank(history, current) -> float | None`（`(current-min)/(max-min)*100`，区间退化返回 None）
- `pct_change(current, previous) -> float | None`

### 1.2 模型（`models.py`）
- `TrendSnapshot(underlying, close, ma20, ma50)`，属性 `above_ma20/above_ma50`（数据缺失→False）
- `VolatilitySnapshot(underlying, vix, vix_prev_close, iv_rank)`，属性 `vix_jump_pct`
- `MarketContext(underlying, trend, volatility, available)`
- 新增 `RiskBlockReason`：`TREND_FILTER`、`VOLATILITY_FILTER`、`VIX_JUMP_HALT`（`SAME_DIRECTION_RISK`/`CONSECUTIVE_LOSSES` 已存在）

### 1.3 配置（`models.py` + 校验 `config.py`）
- `FilterConfig` 新增：`require_iv_rank_filter`（默认 True）、`vix_jump_halt_enabled`（默认 True）、`trend_ma_lookback_days`（默认 70）、`iv_rank_lookback_days`（默认 252）
- `RiskConfig` 已有 `same_direction_risk_pct`、`max_consecutive_losses`，补 `enforce_consecutive_losses`/`enforce_same_direction_risk` 开关（默认 True）

### 1.4 风控逻辑（`risk.py`）
按顺序追加阻断（在既有检查之后）：
- 趋势：`require_above_ma20` 且非 `above_ma20` → `TREND_FILTER`；MA50 同理。
- 波动率：`iv_rank < iv_rank_min` → `VOLATILITY_FILTER`；`vix_jump_pct >= vix_daily_jump_halt_pct` → `VIX_JUMP_HALT`。
- 连续亏损：`consecutive_losses >= max_consecutive_losses` → `CONSECUTIVE_LOSSES`。
- 同方向敞口：`open_same_direction_risk + candidate.total_max_loss > net_liq * same_direction_risk_pct` → `SAME_DIRECTION_RISK`。

### 1.5 journal 查询（`journal.py`）
- `get_consecutive_losses_today(account_id, now=None, tz)`：当天已平仓交易按 exit_time 倒序，统计尾部连续亏损（`realized_pnl < 0`）笔数。
- `get_open_same_direction_risk(account_id)`：未平仓 PCS 的 `SUM(max_loss * position_size)`。

### 1.6 IBKR 适配器（`ibkr.py`）
- `historicalData`/`historicalDataEnd` 回调 + `get_daily_closes(symbol, lookback)`（`whatToShow=TRADES`，日线）
- `get_iv_history(symbol, lookback)`（`whatToShow=OPTION_IMPLIED_VOLATILITY`）
- `get_vix_snapshot()`（VIX 指数现价 + 昨收）
- `get_market_context(strategy, timeout) -> dict[str, MarketContext]`

### 1.7 bot 串联（`bot.py`）
- scan 时：探测并拉取 market context；从 journal 取 consecutive_losses 与 open_same_direction_risk；传入 risk。
- 下单记录：把真实 `vix_at_entry`/`iv_rank`/`trend_filter_result` 写入 journal（context 不可用时仍记 `NOT_IMPLEMENTED_P1`，保持既有测试）。

## Phase 2：复盘统计与报告
- `journal.py` 新增 `summarize_performance(account_id, since=None)`：交易数、胜率、平均盈/亏、盈亏比(profit factor)、累计 realized PnL、按 `exit_reason` 分组计数与 PnL。
- `cli.py` 新增 `report` 子命令（只读，不需要连 IBKR）；JSON 输出。

## Phase 3：策略扩展（V3）
- 标的泛化：SPX/NDX（现金结算欧式，CBOE）、QQQ；`underlying_contract` 已部分支持，补全。
- 结构泛化：抽象 `SpreadCandidate` 支持 Call Credit Spread（CCS）与 Iron Condor（PCS+CCS 组合）。新增 builder 或泛化现有 builder。
- 候选排名：沿用并增强 `_score`，跨结构可比。
- 风控相应扩展（CCS 的趋势条件相反；IC 双边监控）。
- 默认配置仍只开 PCS，扩展项通过 config 显式开启（YAGNI：不默认启用）。

## Phase 4：健壮性（已落地范围）
- 已做（可测）：铁鹰双腿 delta 止损（任一短腿 |delta|≥0.30 触发）、铁鹰双边 strike-touch、
  多结构配置校验、README/配置文档补全、全结构离线端到端校验。
- 刻意未做：不重写已在工作的 IBKR 线程/重连/下单重试逻辑——现有实现已具备防御性
  （每轮 `run` 新建连接、错误隔离保持 daemon 存活、PnL 不确认即 fail-closed、风控未过不下单），
  在缺少实盘 gateway 无法验证的情况下改动会引入回归风险而无可验证收益。若需进一步加固，
  建议作为独立、带集成测试的专项。

## 测试策略
- 全程 TDD：先写失败测试再实现。
- 纯函数（signals）、风控（risk）、journal 查询、报告汇总：完整单测。
- IBKR 集成层：沿用 fake 适配器，bot 级行为测试覆盖串联逻辑。
- 每个 Phase 结束运行 `python -m pytest`，保持全绿。

## 备注
- 当前 git 仓库根在 `D:/`，本项目未被跟踪；不在此仓库提交，代码直接落地到工作区。
