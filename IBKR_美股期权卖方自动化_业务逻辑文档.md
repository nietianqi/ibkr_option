# IBKR 美股期权卖方自动化 — 业务逻辑文档

> **版本：** v1.0  
> **日期：** 2026-05-05  
> **定位：** 美股夜盘收益增强 + 风险定义现金流模块  
> **核心铁律：** **先定义最大亏损，再谈收益率。**  
> **适用对象：** 使用 IBKR / IB Gateway / TWS API 做美股指数与 ETF 期权自动化交易的个人或小团队  
> **重要声明：** 本文档用于策略研究、系统设计和风险框架梳理，不构成投资建议。期权交易存在本金亏损、保证金、滑点、流动性和系统故障风险，实盘前必须先做 paper trading、回测和小资金验证。

---

## 0. 总结一句话

**美股短期期权卖方不是“最容易赚钱”，而是“有真实收益来源，但必须用风控把尾部风险锁死”的收益增强策略。**

系统目标不是追求暴利，而是把美股期权卖方策略做成一个：

```text
风险定义
亏损封顶
可回测
可复盘
可自动停机
可长期迭代
```

的夜盘现金流模块。

---

# 第一部分：先把“容易赚钱”拆清楚

## 1. “容易赚钱”的真实含义

很多人问“哪个市场、哪个品种最容易赚钱”，但这个问题不能只看收益率。真正可落地的“容易赚钱”是以下四个维度的乘积：

| 维度 | 含义 | 为什么重要 |
|---|---|---|
| 市场无效性密度 | 散户占比、制度摩擦、信息不对称、结构性机会 | 决定有没有 alpha |
| 零售可达性 | API、数据、保证金、税务、外资身份、券商权限 | 决定你能不能执行 |
| 容量天花板 | 个人/小基金能跑多大资金 | 决定策略能不能扩张 |
| 能力匹配度 | 语言、时区、账户、代码栈、市场理解 | 决定你能不能稳定落地 |

核心判断：

```text
理论 alpha 高但你够不到 = 0
理论 alpha 中等但你能跑到生产 = 真钱
```

---

## 2. 按真实 ROI 的多市场策略排序

### 第一档：性价比最高，最匹配当前 setup

| 排名 | 方向 | 说明 | 适合度 |
|---|---|---|---:|
| 1 | 日股事件套利 | IPO/PO 折价、TOB/MBO、index rebalance、低 PBR 改革、回购/分红 | ★★★★★ |
| 2 | 美股期权 vol premium，风险定义版 | SPX/XSP/SPY/QQQ credit spread / iron condor，但必须锁死尾部风险 | ★★★★☆ |

### 第二档：很值得做，但配置成本更高

| 排名 | 方向 | 说明 | 适合度 |
|---|---|---|---:|
| 3 | 中国商品期货系统化 | 黑色、农产品、有色、能化；CTP/vn.py 生态成熟 | ★★★★☆ |
| 4 | ADR / 双重上市套利 | 中概 ADR vs HK、日股 ADR vs TSE、欧洲双重上市 | ★★★★ |
| 5 | 全球期货 calendar / cross-market spread | ES/NQ 比、CL calendar、铜/金、SOFR 曲线 | ★★★★ |

### 第三档：有结构性 edge，但需要专门基础设施

| 排名 | 方向 | 说明 | 适合度 |
|---|---|---|---:|
| 6 | 可转债策略 | 中国可转债强赎/下修/回售；美股 CB arb 需要借券 | ★★★☆ |
| 7 | 港股打新 | 依赖 IPO 周期、中签率、融资成本和多账户能力 | ★★★☆ |
| 8 | 日股微结构 HFT | alpha 密度高但容量小，适合技术训练，不适合无限扩张 | ★★★ |

### 第四档：红海，难做出差异化 edge

| 排名 | 方向 | 问题 |
|---|---|---|
| 9 | 美股个股统计套利 | 专业 stat arb fund 太多，retail 难差异化 |
| 10 | A 股量化多因子 / 动量 / PEAD | 渠道、监管、外资身份、执行限制较多 |
| 11 | 大盘指数 ETF 趋势策略 | 更偏 beta，不是纯 alpha |
| 12 | 港股大盘股短线 | 流动性集中头部，交易成本和竞争都高 |

### 第五档：不建议投入太多时间

| 排名 | 方向 | 原因 |
|---|---|---|
| 13 | 现货 FX 主要货币对 | 零售端长期 edge 很弱，容易被点差/滑点/LP 吃掉 |
| 14 | 散户日内单股 day trading | 各市场都容易被 HFT 和机构执行优势碾压 |
| 15 | 通过 retail broker 做加密合约 | 要做加密应上 native exchange，IBKR 等 broker 不是最优体验 |
| 16 | 美股 penny stock / OTC | pump and dump 风险高，更像赌博而非 edge |

---

## 3. 结合当前能力的战略组合

建议组合不是单押一个方向，而是构建低相关性策略池：

```text
核心 alpha：日股事件套利
第二增长曲线：中国商品期货系统化 / 日本先物系统化
夜盘收益增强：美股期权 defined-risk vol premium
中后期扩展：ADR / 双重上市套利
底仓防守：美国 / 日本宽基 ETF 与现金管理
```

如果只有一个新方向：

| 选择逻辑 | 建议 |
|---|---|
| 想最大化已有优势 | 先系统化日股事件套利 |
| 想扩展新能力、利用美股夜盘 | 小仓位研究美股期权 vol premium |
| 想复用 vn.py/CTP 代码栈 | 中国商品期货系统化 |

---

# 第二部分：IBKR 美股期权卖方自动化系统

## 4. 为什么要重新定位美股短期期权卖方

### 4.1 0DTE 市场已经非常拥挤

Cboe 披露：

- 2025 年 2 月，SPX 期权月均日成交量达到 **349 万张**，其中 **56%** 来自 0DTE，创当时纪录。
- 2025 年 5 月，SPX 0DTE 占比进一步升至 **61%**，Cboe 指出主要由零售交易反弹推动。
- 2025 年全年，SPX 0DTE 期权日均成交约 **230 万张**，占 SPX 总成交量约 **59%**。

这说明：

```text
流动性很强
容量很大
但参与者极多
它不是“无人发现的机会”
```

### 4.2 0DTE 的风险本质是 Gamma 极高

Schwab 提示，0DTE 由于寿命极短，需要密切监控，标的轻微日内波动都可能显著影响期权价值。

ECB 也指出，短期限期权对标的价格变化更敏感，0DTE 风险敞口如果累积过大，可能在市场单边时放大无序波动。

因此，美股期权卖方可以做，但不能靠：

```text
每天无脑卖
裸卖 call / put
重仓 0DTE iron condor
亏损后加倍
靠 theta 躺赚
```

---

## 5. 系统定位：美股夜盘“风险定义现金流策略”

### 5.1 正确做法

```text
标的：SPX / XSP / SPY / QQQ
期限：7DTE-30DTE 为主
结构：defined-risk spread
风控：每笔亏损封顶、单日亏损封顶、事件停机
前提：只在波动率溢价存在时做
执行：IBKR API 自动筛选、下单、监控、止盈止损
```

### 5.2 错误做法

```text
每天卖 0DTE
重仓 iron condor
裸卖 call / put
亏损后加倍
用马丁格尔扛亏损
为了最后一点 theta 持有到期
不看 CPI/FOMC/NFP 事件
```

### 5.3 在整体交易体系中的位置

| 项目 | 定位 |
|---|---|
| 策略角色 | 夜盘收益增强 + 现金流模块 |
| 不是 | 核心 alpha / 主仓位 / 暴利系统 |
| 适合资金 | 中小资金先从 XSP/SPY，小仓位验证 |
| 关键能力 | 风控、执行、复盘、参数迭代 |
| 最大风险 | 尾部行情、跳空、Gamma、流动性、系统故障 |

---

# 第三部分：交易品种与策略结构

## 6. 品种优先级

### 6.1 第一选择：SPX / XSP

| 品种 | 类型 | 结算 | 行权 | 特点 | 适合账户 |
|---|---|---|---|---|---|
| SPX | S&P 500 指数期权 | 现金结算 | 欧式 | 无提前行权、无实物交割，流动性强 | 资金较大 |
| XSP | Mini-SPX，约 SPX 的 1/10 | 现金结算 | 欧式 | 名义规模接近 SPY，但继承指数期权优势 | 中小资金 |

SPX 名义规模约等于：

```text
SPX 指数点位 × 100
```

因此当 SPX 在 6500 点附近时，一张 SPX 期权名义规模约为 65 万美元。XSP 大约为其 1/10。

### 6.2 第二选择：SPY / QQQ

| 品种 | 类型 | 优点 | 缺点 |
|---|---|---|---|
| SPY | ETF 期权 | 流动性强、点差小、资金门槛低 | 美式行权、实物交割、提前行权风险 |
| QQQ | ETF 期权 | 波动更大、权利金更高 | 趋势更剧烈，风险更高 |

### 6.3 新手路径

```text
资金 > 50,000 USD：优先研究 SPX
资金 10,000-50,000 USD：优先 XSP
资金更小：SPY 小宽度 spread 起步
想做纳指波动：QQQ / NDX / XND 后续再加
避免：单股期权、0DTE、裸卖
```

---

## 7. 策略结构：只做 defined-risk

### 7.1 Put Credit Spread：MVP 首选

适用场景：判断大盘不会大跌。

结构：

```text
Sell Put：卖出较高行权价 Put
Buy Put：买入较低行权价 Put
约束：Sell Put Strike > Buy Put Strike
```

收益风险：

```text
最大收益 = 收到的净权利金
最大亏损 = spread 宽度 × 合约乘数 - 收到的净权利金
盈亏平衡点 = 短腿 strike - 净权利金 / 合约乘数
```

适合条件：

```text
指数趋势未破坏
不在暴跌中
VIX/IV 不极低
权利金足够覆盖风险
```

---

### 7.2 Iron Condor：第二阶段

适用场景：区间震荡。

结构：

```text
Put Credit Spread
+
Call Credit Spread
```

优点：

```text
同时收两边权利金
适合震荡行情
资金利用率较高
```

风险：

```text
趋势行情会打穿一边
两边都需要监控
调整逻辑复杂
不适合 MVP 起步
```

---

### 7.3 Call Credit Spread：少做

适用场景：

```text
短期明显过热
VIX 低位但指数冲高
FOMC/CPI 后冲高回落
接近前高或技术压力位
上涨动能衰减
```

限制：

```text
不作为常规策略
只做机会单
持仓风险不超过总风险预算的 20%
强牛市中避免频繁卖上方 call
```

---

# 第四部分：DTE、入场、风控

## 8. DTE 分层

| DTE | 特征 | 建议 | 系统阶段 |
|---|---|---|---|
| 0DTE | Gamma 极高，容易瞬时爆亏 | 起步不做 | 后期独立模块 |
| 1-3DTE | 仍高度敏感，执行要求高 | 谨慎 | 第三阶段后 |
| 7-14DTE | 短期期权卖方主战场 | 熟练后可做 | 第二阶段 |
| 21-30DTE | 调整空间大，最稳 | MVP 起步 | 第一阶段 |
| 45DTE+ | 偏传统 theta 策略 | 可研究 | 后续研究 |

默认规则：

```text
MVP：21-30DTE
系统稳定后：下探到 14-21DTE
熟练后：测试 7-14DTE
0DTE：只做独立实验模块，不进入主策略
```

---

## 9. 入场过滤器

必须同时满足以下三类条件，系统才允许开仓。

### 9.1 波动率过滤

```text
VIX 不在极低位
IV Rank / IV Percentile > 30
权利金 / 最大亏损 ≥ 1:3
期权 bid/ask spread 不过宽
```

说明：

```text
如果市场太平静，卖方收到的钱太少
看起来胜率高，但风险收益比差
```

### 9.2 趋势过滤

Put Credit Spread 条件：

```text
SPX 收在 20日均线之上
SPX 收在 50日均线之上
不在连续暴跌中
不在重大跳空后失控行情中
```

Call Credit Spread 条件：

```text
短期过热
接近压力位
动能衰减
不是强趋势突破
```

Iron Condor 条件：

```text
ATR 收缩
指数处于区间震荡
无明确趋势方向
IVR 处于中性或偏高区间
```

### 9.3 事件过滤

以下事件前后禁止新开仓：

```text
CPI
FOMC
NFP 非农
美联储主席讲话
重大银行/流动性风险事件
战争/地缘政治突发事件
大型科技股财报密集期
VIX 日涨幅 > 20%
SPX 跳空超过配置阈值
```

默认事件规则：

```text
CPI/FOMC/NFP 前 24 小时不开新仓
事件当天不开新仓
已持仓遇到事件：降低风险或提前平仓
```

---

## 10. 风控与仓位规则

### 10.1 风控参数

| 项目 | 建议值 | MVP 默认值 |
|---|---:|---:|
| 单笔最大亏损 | 账户 0.25%-0.75% | 0.5% |
| 单日最大亏损 | 账户 1%-2% | 1.5% |
| 单周最大亏损 | 账户 3%-4% | 4% |
| 单月最大亏损 | 账户 6%-8% | 8% |
| 同方向风险敞口 | 风险预算 10%-20% | 15% |
| 连续亏损 | 连亏 2-3 笔暂停 | 连亏 2 笔当天暂停 |

### 10.2 合约数量计算

```text
合约数 = floor(账户净值 × 单笔风险比例 / 单张最大亏损)
```

例子：

```text
账户资金 = 10,000 USD
单笔风险 = 0.5% = 50 USD
某个 XSP spread 单张最大亏损 = 200 USD
合约数 = floor(50 / 200) = 0
结论：不能开仓，需要换更窄价差或更小合约
```

核心原则：

```text
只要合约数计算结果为 0，系统必须禁止开仓。
不能为了交易而放宽风控。
```

---

## 11. 止盈止损

### 11.1 止盈

```text
达到最大利润的 40%-60% 平仓
MVP 默认：达到 50% 最大利润平仓
不等待权利金归零
不为了最后一点 theta 扛尾部风险
```

### 11.2 止损

以下任一条件触发，即执行平仓：

```text
亏损达到收到权利金的 1.5-2 倍
MVP 默认：亏损达到权利金 2 倍
标的价格触及短腿 strike
短腿 Delta 从 0.15 上升到 0.30-0.35
账户当日亏损达到限制
趋势条件被破坏
重大事件触发风控
```

### 11.3 到期前退出

默认不持有到期。

```text
SPY / QQQ：到期前 1 个交易日强制平仓
SPX / XSP：默认也不持有到期，除非开启 expiry_mode
DTE < 3 且未达到止盈：进入强制评估
```

卖方真正赚钱靠：

```text
长期避免大亏
不是每笔吃满权利金
```

---

# 第五部分：IBKR 自动化业务流程

## 12. 核心业务流程

```text
启动系统
↓
连接 IBKR Gateway / TWS
↓
同步账户资金、持仓、未成交订单
↓
读取交易日历与宏观事件
↓
判断是否允许交易
↓
获取标的行情与历史数据
↓
获取期权链
↓
筛选 DTE
↓
筛选 Delta / Strike / 权利金 / 流动性
↓
构建 spread 候选
↓
计算最大收益、最大亏损、风险收益比
↓
执行风控检查
↓
生成 BAG 组合订单
↓
发送 IBKR 限价单
↓
监控成交状态
↓
监控持仓风险
↓
触发止盈 / 止损 / 到期前退出
↓
记录交易日志
↓
生成复盘统计
```

---

## 13. 系统模块设计

### 13.1 Account Module：账户模块

职责：

```text
读取 Net Liquidation
读取 Available Funds
读取 Buying Power
读取 Realized / Unrealized PnL
读取持仓和未成交订单
判断是否达到日/周/月熔断
```

禁止开仓条件：

```text
账户净值低于最低阈值
当日亏损超过限制
已有同方向敞口过大
存在异常未成交订单
IBKR 连接异常
无法确认持仓状态
```

---

### 13.2 Market Data Module：行情模块

职责：

```text
获取 SPX/SPY/QQQ/XSP 标的行情
获取 VIX
获取历史 K 线
计算 MA20/MA50/ATR/RSI
获取期权链
获取 bid/ask/mid/volume/open interest
获取 Delta/Gamma/Theta/Vega/IV
```

注意：

```text
不要一次性订阅所有期权合约
先筛选到期日和 strike 范围
只订阅候选合约
不需要的行情及时取消订阅
```

---

### 13.3 Event Filter Module：事件过滤模块

职责：

```text
维护 CPI/FOMC/NFP 日历
维护大型科技股财报周
维护特殊事件黑名单
判断是否允许开仓
判断是否需要提前减仓或平仓
```

---

### 13.4 Signal Module：信号模块

职责：

```text
判断趋势条件
判断波动率条件
判断 DTE 条件
判断 Delta 条件
判断收益风险比
输出交易候选
```

---

### 13.5 Spread Builder：价差构建模块

职责：

```text
选择短腿 strike
选择长腿 strike
计算净权利金
计算最大收益
计算最大亏损
计算盈亏平衡点
计算合约数量
生成候选 spread 排名
```

排序指标：

```text
风险收益比
距离现价安全边际
Delta 合理性
bid/ask spread
Open Interest
成交量
权利金充足度
```

---

### 13.6 Risk Engine：风控引擎

职责：

```text
单笔风险限制
单日风险限制
单周风险限制
单月风险限制
同方向敞口限制
连续亏损限制
事件熔断
波动率熔断
连接异常熔断
```

原则：

```text
没有通过 Risk Engine 的订单，绝不允许进入 Order Module。
```

---

### 13.7 Order Module：订单模块

职责：

```text
生成 IBKR BAG 组合订单
使用 Limit Order
根据 mid price 挂单
未成交时有限度让价
超时取消订单
禁止单腿裸露
禁止无保护市价单
```

订单原则：

```text
多腿期权必须优先使用组合订单
不能先成交一条腿再补另一条腿
不能 override 风控限制
```

---

### 13.8 Position Monitor：持仓监控模块

职责：

```text
监控 spread 当前价格
监控短腿 Delta
监控标的距离短腿 strike 的距离
监控未实现盈亏
监控 DTE
监控 VIX 变化
监控账户当日 PnL
触发止盈、止损、强制退出
```

---

### 13.9 Journal Module：日志复盘模块

每笔交易必须记录：

```text
trade_id
account_id
strategy_type
underlying
option_symbol
expiration
dte
short_strike
long_strike
short_delta
long_delta
short_gamma
net_credit
max_profit
max_loss
risk_reward_ratio
position_size
entry_time
entry_price
exit_time
exit_price
exit_reason
realized_pnl
commission
slippage
vix_at_entry
iv_rank
trend_filter_result
event_filter_result
risk_check_result
notes
```

退出原因枚举：

```text
TAKE_PROFIT
STOP_LOSS
DELTA_STOP
STRIKE_TOUCH
DTE_EXIT
EVENT_EXIT
DAILY_LOSS_LIMIT
WEEKLY_LOSS_LIMIT
MONTHLY_LOSS_LIMIT
MANUAL_EXIT
API_ERROR_EXIT
```

---

# 第六部分：IBKR API 实现要点

## 14. 推荐技术方案

| 场景 | 推荐方式 |
|---|---|
| 自动化实盘交易 | IB Gateway + TWS API |
| 账户/组合/辅助管理 | Client Portal API 可作为补充 |
| 开发语言 | Python 优先 |
| API 封装 | ibapi / ib_insync / ib_async |
| 初期验证 | IBKR Paper Trading |

IBKR TWS API 是基于 TWS 或 IB Gateway 的 TCP Socket API，可用于自主获取数据和发送订单，并支持 Python、Java、C++、C# 等语言。

---

## 15. 关键 API 能力

| 业务需求 | IBKR API 能力 |
|---|---|
| 获取期权链 | `reqSecDefOptParams` |
| 获取历史数据 | `reqHistoricalData` |
| 获取实时行情 | `reqMktData` |
| 获取 Greeks | option market data / model greeks |
| 下组合订单 | BAG contract + ComboLeg + `placeOrder` |
| 监控账户 PnL | `reqPnL` / `reqPnLSingle` |
| 查询持仓 | positions / portfolio updates |
| 撤单 | cancelOrder / global cancel |

注意：

```text
reqSecDefOptParams 比使用模糊 reqContractDetails 拉整条期权链更适合期权链发现。
组合价差应使用 BAG + ComboLeg，而不是单腿分开下单。
市价单没有价格保护，价差订单优先使用限价单。
```

---

# 第七部分：MVP 设计

## 16. MVP 最低可行版本

### 16.1 MVP 目标

只做一个简单、可控、可复盘的策略：

```text
XSP / SPY Put Credit Spread 自动化
```

### 16.2 MVP 参数

```yaml
strategy:
  name: put_credit_spread_mvp
  underlyings: ["XSP", "SPY"]
  min_dte: 21
  max_dte: 30
  short_delta_min: 0.10
  short_delta_max: 0.20
  take_profit_ratio: 0.50
  stop_loss_credit_multiple: 2.0
  max_single_trade_risk_pct: 0.005
  max_daily_loss_pct: 0.015
  max_weekly_loss_pct: 0.04
  max_monthly_loss_pct: 0.08
  no_0dte: true
  allow_naked_options: false
  allow_martingale: false

filters:
  iv_rank_min: 30
  min_credit_to_max_loss_ratio: 0.333
  require_above_ma20: true
  require_above_ma50: true
  no_trade_before_event_hours: 24
  vix_daily_jump_halt_pct: 20

execution:
  order_type: LIMIT
  use_combo_order: true
  initial_price: MID
  max_price_concession_pct: 0.15
  order_timeout_seconds: 60
  scan_window: "US_MARKET_CLOSE_MINUS_1H"
```

### 16.3 MVP 执行流程

```text
每日美股收盘前 1 小时扫描
↓
检查事件过滤
↓
检查账户风控
↓
筛选 XSP/SPY 21-30DTE put chain
↓
选择 Delta 0.10-0.20 的短腿
↓
选择 $2-$5 宽度的保护长腿
↓
计算最大亏损和合约数量
↓
通过风控后下 BAG 限价单
↓
成交后持续监控
↓
达到 50% 利润平仓
或亏损达到 2 倍权利金平仓
或 Delta ≥ 0.30 平仓
```

---

## 17. MVP 验收标准

### 17.1 功能验收

| 编号 | 验收项 | 通过标准 |
|---|---|---|
| A01 | IBKR 连接 | 能稳定连接 paper account |
| A02 | 账户同步 | 能读取净值、可用资金、PnL、持仓 |
| A03 | 期权链获取 | 能获取 XSP/SPY 到期日和 strikes |
| A04 | Greeks 获取 | 能读取或计算 Delta/IV |
| A05 | Spread 构建 | 能自动生成符合 DTE/Delta/宽度要求的 PCS |
| A06 | 风控检查 | 单笔/单日/事件过滤能阻止订单 |
| A07 | 组合下单 | 能用 BAG 组合限价单下单 |
| A08 | 持仓监控 | 能监控 PnL、Delta、DTE、strike 距离 |
| A09 | 自动退出 | 能执行止盈/止损/事件退出 |
| A10 | 日志复盘 | 每笔交易字段完整 |

### 17.2 风控验收

| 风控项 | 验收条件 |
|---|---|
| 单笔风险 | 超过 0.5% 账户净值时禁止下单 |
| 单日亏损 | 达到 1.5% 时禁止新开仓，只允许平仓 |
| 事件过滤 | CPI/FOMC/NFP 前 24h 不开新仓 |
| 裸卖限制 | 任何单腿裸卖订单都应被拒绝 |
| 0DTE 限制 | MVP 中 DTE=0 的候选必须被过滤 |
| 系统异常 | 无法确认持仓时进入 HALTED 状态 |

---

# 第八部分：系统状态机

## 18. 状态定义

```text
INIT
CONNECTED
READY
SCANNING
SIGNAL_FOUND
RISK_CHECK
ORDER_PENDING
POSITION_OPEN
MONITORING
EXIT_PENDING
CLOSED
HALTED
ERROR
```

正常流转：

```text
INIT
→ CONNECTED
→ READY
→ SCANNING
→ SIGNAL_FOUND
→ RISK_CHECK
→ ORDER_PENDING
→ POSITION_OPEN
→ MONITORING
→ EXIT_PENDING
→ CLOSED
```

异常流转：

```text
任意状态
→ ERROR
→ HALTED
```

HALTED 状态规则：

```text
禁止新开仓
允许取消订单
允许减仓/平仓
必须人工确认后恢复
```

---

# 第九部分：后续版本路线图

## 19. 版本规划

### V1：基础自动交易版

```text
IBKR 连接
账户同步
XSP/SPY 期权链
Put Credit Spread 筛选
BAG 组合限价单
止盈止损
交易日志
```

### V2：风控增强版

```text
CPI/FOMC/NFP 日历
VIX 过滤
趋势过滤
波动率过滤
单日/单周/月度熔断
Telegram / 邮件告警
```

### V3：策略扩展版

```text
支持 SPX
支持 QQQ
支持 Call Credit Spread
支持 Iron Condor
支持 14-21DTE
支持候选 spread 排名
```

### V4：组合管理版

```text
多策略组合
多标的风险聚合
总 Delta/Gamma/Vega 敞口管理
回测与实盘对比
参数优化
收益曲线分析
```

### V5：0DTE 独立实验模块

```text
独立账户或独立风险预算
只做 defined-risk
更严格的秒级监控
更小仓位
不与主策略共享风险额度
默认关闭
```

---

# 第十部分：开发优先级

| 优先级 | 模块 | 说明 |
|---|---|---|
| P0 | IBKR 连接模块 | 账户、行情、订单基础能力 |
| P0 | 风控模块 | 没有风控不允许下单 |
| P0 | Put Spread 构建模块 | MVP 核心 |
| P0 | BAG 组合订单模块 | 避免单腿裸露 |
| P0 | 持仓监控模块 | 止盈止损、强制退出 |
| P1 | 事件过滤模块 | CPI/FOMC/NFP |
| P1 | VIX / 趋势过滤 | 提高交易质量 |
| P1 | 日志复盘模块 | 必须长期统计 |
| P2 | SPX/QQQ 扩展 | 扩大品种 |
| P2 | Iron Condor | 第二阶段策略 |
| P3 | 参数优化 / ML | 不建议早期做 |

---

# 第十一部分：最终业务原则

系统必须永久遵守以下原则：

```text
先定义最大亏损，再谈收益率。
```

```text
只做风险定义策略。
```

```text
不裸卖。
```

```text
不马丁格尔。
```

```text
不重仓 0DTE。
```

```text
不在重大事件日前盲目卖波动。
```

```text
单笔亏损必须可接受。
单日亏损必须可控制。
极端行情必须能活下来。
```

这套系统的最终定位是：

```text
美股夜盘收益增强模块
+
风险定义现金流策略
+
长期可复盘的自动化期权卖方系统
```

不是：

```text
暴利系统
核心主仓位
每天稳赚系统
无脑 theta 收割机
```

---

# 参考资料

1. Cboe, **SPX® 0DTE Options Jumped to Record 56% Share in Feb**, 2025-03-03.  
   https://www.cboe.com/insights/posts/spx-0-dte-options-jumped-to-record-56-share-in-feb/
2. Cboe, **SPX® 0DTE Options Jump to 61% Share on Retail Resurgence**, 2025-06-02.  
   https://www.cboe.com/insights/posts/spx-0-dte-options-jump-to-61-share-on-retail-resurgence/
3. Cboe, **The State of the Options Industry: 2025**, 2026-01-22.  
   https://www.cboe.com/insights/posts/the-state-of-the-options-industry-2025/
4. Schwab, **What Are 0DTE Options? Learn the Basics**, 2025-12-02.  
   https://www.schwab.com/learn/story/zeroing-on-0dte-options-learn-basics
5. ECB, **The risks from hidden leverage in short-term equity options**, 2023-11.  
   https://www.ecb.europa.eu/press/financial-stability-publications/fsr/focus/2023/html/ecb.fsrbox202311_02~0cf2c71d00.en.html
6. Cboe, **S&P 500 Index Options / SPX Options**.  
   https://www.cboe.com/tradable-products/sp-500/spx-options/
7. Cboe, **XSP / Mini-SPX Index Options**.  
   https://www.cboe.com/tradable-products/sp-500/xsp-options/
8. Cboe, **Why Option Settlement Style Matters**.  
   https://www.cboe.com/insights/posts/why-option-settlement-style-matters/
9. Interactive Brokers, **TWS API Documentation**.  
   https://www.interactivebrokers.com/campus/ibkr-api-page/trader-workstation-api/
10. Interactive Brokers, **TWS Python API Placing Complex Orders**.  
    https://www.interactivebrokers.com/campus/trading-lessons/python-complex-orders/
11. Interactive Brokers, **TWS API Options**.  
    https://interactivebrokers.github.io/tws-api/options.html
12. Interactive Brokers, **TWS API PnL**.  
    https://interactivebrokers.github.io/tws-api/pnl.html
13. Interactive Brokers, **TWS API Contracts / Spreads / ComboLegs**.  
    https://www.interactivebrokers.com/campus/ibkr-api-page/contracts/
14. Interactive Brokers, **TWS API Basic Orders — Market vs Limit risk note**.  
    https://interactivebrokers.github.io/tws-api/basic_orders.html
