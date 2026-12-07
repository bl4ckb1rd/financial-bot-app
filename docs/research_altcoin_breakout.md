# Quantitative Research Proposal: Altcoin Breakout Scanner & Probability Scoring Engine

**Branch:** `feat/altcoin-breakout-probability`  
**Target Exchange:** Bybit API v5 (Spot execution + Linear Perpetual derivatives telemetry)  
**Safety Mode:** `BOT_TRADING_MODE=paper` / `BOT_DRY_RUN=true` by default

---

## 1. Executive Summary & Architectural Fit

The existing `financial_bot` implements a mean-reverting multi-asset Spot Grid strategy (`GridStrategyService` orchestrated by `PortfolioManagerService`) over a static 6-pair universe (`BTC/USDT`, `ETH/USDT`, `SOL/USDT`, `LTC/USDT`, `BNB/USDT`, `XRP/USDT`). While grid trading harvests range-bound oscillation, it structurally underperforms during asymmetric upside expansions (breakout trends) where selling into strength caps upside and leaves capital under-deployed.

This proposal specifies an orthogonal **Altcoin Breakout Scanner & Probability Scoring Engine** designed to detect pre-breakout microstructure setups across the full Bybit USDT Spot universe, score the calibrated probability $P_{\text{breakout}}$ of a $\ge +8\%$ upward expansion within a 24-hour horizon, and execute spot entries paired with tiered take-profits and an ATR-based trailing stop-loss.

### Integration with Existing Architecture
- **Strict `Decimal` Accounting:** All prices, quantities, notional values, fees, stops, take-profit levels, and realized/unrealized PnL strictly use `Decimal` and `src/financial_bot/domain/math.py` quantization helpers.
- **Safety & Custody:** Spot-only execution via `ExchangeService` (withdrawals permanently blocked). A dual safety gate (`BOT_TRADING_MODE` in `{"paper", "testnet", "live"}` + `BOT_DRY_RUN=true`) prevents accidental mainnet execution.
- **Persistence & Telemetry:** Breakout signals, positions, tier fills, and circuit-breaker triggers are persisted in SQLite (`StorageService`) and JSONL audit logs (`logs/audit.jsonl`), exposed through `/api/v1/breakout/*`.

---

## 2. Dynamic Universe Filtering (Bybit API v5)

To avoid illiquid traps, wash-traded microcaps, stablecoin pegs, and delisting candidates, the scanner builds a dynamic tradeable universe on every scan cycle using three batched public Bybit v5 REST calls (3 requests total, well within Bybit's 600 req / 5s public IP limit):

1. `GET /v5/market/instruments-info?category=spot` — instrument metadata, tick/lot filters, `status`, and `stTag`.
2. `GET /v5/market/tickers?category=spot` — 24h turnover, last/bid/ask prices, and 24h price change across all spot pairs in one response.
3. `GET /v5/market/tickers?category=linear` — cross-reference table mapping spot symbols (e.g., `SOLUSDT`) to active USDT linear perpetual contracts for Open Interest and Funding Rate enrichment.

### Filtering Rules

| Filter Criterion | Threshold (Default) | Rationale |
|---|---|---|
| Quote Asset | `quoteCoin == "USDT"` | Unified quote accounting matching existing portfolio |
| Instrument Status | `status == "Trading"` and `stTag == "0"` | Exclude halted, pre-listing, and Special Treatment (delisting risk) pairs |
| Exclusions | Stablecoins (`USDC`, `FDUSD`, `DAI`, `USDE`, `TUSD`, `PYUSD`, `EUR`, etc.) & leveraged tokens (`*3L`, `*3S`, `*2L`, `*2S`) | Remove non-trending pegs and decay products |
| 24h Spot Turnover | `turnover24h >= $5,000,000` (configurable) | Ensures sufficient liquidity for clean entry/exit without excessive market impact |
| Top-of-Book Spread | `(ask1 - bid1) / mid <= 35 bps` (0.35%) | Eliminates thin books and wide-spread traps |
| Anti-Chase Guard | `-8% <= price24hPcnt <= +18%` | Avoids catching falling knives or chasing already-parabolic +40% moves |
| Stage-2 Deep Scan Cap | Top `N = 25` candidates ranked by pre-screen momentum/turnover score | Minimizes per-symbol API weight for multi-TF klines, orderbook, and OI calls |

### Rate-Limit & Backoff Design
- Public Bybit v5 endpoints share an IP-level sliding window (`X-Bapi-Limit-Status` / `X-Bapi-Limit-Reset-Timestamp`).
- The scanner enforces bounded concurrency via `asyncio.Semaphore(6)` plus token-bucket pacing and exponential backoff with jitter on HTTP `429` or Bybit `retCode == 10006`.
- Instrument precision rules (`basePrecision`, `tickSize`, `minOrderAmt`) are cached from `/v5/market/instruments-info` so dynamically discovered altcoins obey exact exchange quantization.
- For open positions, live price monitoring supports Bybit v5 Spot WebSocket streams (`wss://stream.bybit.com/v5/public/spot`, topic `tickers.{SYMBOL}`) with automatic REST fallback.

---

## 3. Pre-Breakout Signal Detection & Feature Engineering

High-percentage altcoin breakouts typically follow a three-stage microstructure sequence: **(1) volatility compression / inventory absorption**, **(2) aggressive spot buy-side flow awakening**, and **(3) derivatives short-covering or leveraged continuation**. We engineer 8 normalized features across three pillars:

### Pillar A: Multi-Timeframe Volatility Compression (15m, 1h, 4h)
1. **TTM Squeeze Intensity (`squeeze_score`):**  
   On each timeframe (`15m`, `1h`, `4h`), compute 20-period Bollinger Bands ($\text{SMA}_{20} \pm 2.0\sigma$) and 20-period Keltner Channels ($\text{EMA}_{20} \pm 1.5 \cdot \text{ATR}_{20}$).
   - A bar is *in squeeze* when $\text{BB}_{\text{upper}} < \text{KC}_{\text{upper}}$ and $\text{BB}_{\text{lower}} > \text{KC}_{\text{lower}}$.
   - We measure both the squeeze ratio $r_{\text{sq}} = 1 - \frac{\text{BB}_{\text{width}}}{\text{KC}_{\text{width}}}$ and consecutive bars compressed before an initial expansion bar (*squeeze fire*).
   - Multi-timeframe weighted score: $0.25 \cdot S_{15m} + 0.40 \cdot S_{1h} + 0.35 \cdot S_{4h}$.
2. **ATR Contraction Ratio (`atr_contraction`):**  
   Compares short-term volatility $\text{ATR}_{14}$ against long-term baseline $\text{ATR}_{50}$ (on 1h candles):
   $$\text{ATR}_{\text{ratio}} = \frac{\text{ATR}_{14}}{\text{ATR}_{50}}$$
   Values below `0.75` indicate structural range compression preceding directional release.
3. **Range Breakout Proximity (`breakout_proximity`):**  
   Measures price position relative to the 20-bar Donchian high ($H_{20}$) on 1h candles, normalized by ATR:
   $$d_{\text{high}} = \frac{C_t - H_{20,\text{prev}}}{\text{ATR}_{14}}$$
   Rewards price pressing against or just crossing local resistance ($d_{\text{high}} \in [-0.5, +1.5]$) while penalizing overextended chases ($d_{\text{high}} > 3.0$).

### Pillar B: Volume & Order Flow Anomalies
4. **Relative Volume Spike (`rvol_score`):**  
   On 15m and 1h klines, compute:
   $$\text{RVOL}_t = \frac{V_t}{\frac{1}{20}\sum_{i=1}^{20} V_{t-i}}$$
   A breakout trigger requires volume confirmation ($\text{RVOL} \ge 2.5\times$ maps strongly positive; capped via smooth log-saturation so single anomalous print outliers do not dominate).
5. **Cumulative Volume Delta Divergence (`cvd_divergence`):**  
   Combines intra-bar taker buy/sell imbalance from recent spot trades (`/v5/market/recent-trade`, `side == "Buy"` vs `"Sell"`) with close-location-value (CLV) signed kline volume over the last 20 bars:
   $$\Delta V_i = V_i \cdot \frac{(C_i - L_i) - (H_i - C_i)}{\max(H_i - L_i, \epsilon)}$$
   Positive CVD slope while price is still flat or slightly coiled inside the Bollinger squeeze indicates stealth spot accumulation (*bullish CVD divergence*).
6. **Orderbook Imbalance (`orderbook_imbalance`):**  
   From `/v5/market/orderbook?category=spot&limit=25`, compute depth-weighted bid/ask imbalance across top 10 levels (decaying weight $w_k = 1 / (k + 1)$):
   $$\text{OBI} = \frac{\sum_{k=0}^{9} w_k Q^{\text{bid}}_k - \sum_{k=0}^{9} w_k Q^{\text{ask}}_k}{\sum_{k=0}^{9} w_k (Q^{\text{bid}}_k + Q^{\text{ask}}_k)} \in [-1, +1]$$
   Also compute simulated market-order slippage across ask levels (`expected_slippage_bps`) to enforce pre-trade liquidity guards.

### Pillar C: Derivatives Positioning (Linear Perpetuals, When Available)
If the spot symbol has a corresponding Bybit USDT linear perpetual contract:
7. **Open Interest Surge (`oi_surge_score`):**  
   From `/v5/market/open-interest?category=linear&intervalTime=15min&limit=20`, compute 4-hour OI change:
   $$\Delta \text{OI}_{4h} = \frac{\text{OI}_t - \text{OI}_{t-16}}{\text{OI}_{t-16}}$$
   Rising OI ($\ge +5\%$ to $+15\%$) paired with upward price/CVD confirms new directional capital entering rather than mere short-term churn.
8. **Dynamic-TWAP Funding Rate Squeeze Bias (`funding_squeeze_score`):**  
   Bybit's updated funding mechanism dynamically adjusts the settlement interval $N \in \{1, 2, 4, 8\}$ hours (`fundingIntervalHour` on `/v5/market/tickers?category=linear`) using a TWAP premium index over the interval. Raw per-interval funding rates are therefore not directly comparable across altcoins (e.g., `-0.05%` every 1h is $8\times$ more extreme than `-0.05%` every 8h).
   - We normalize every pair to an **8-hour equivalent funding rate**:
     $$f_{8h} = f_{\text{raw}} \cdot \frac{8}{N}$$
   - We also compare current $f_{8h}$ against the recent 3-period historical average from `/v5/market/funding/history` ($\Delta f_{8h}$).
   - **Short-squeeze setup:** Negative or deeply compressed $f_{8h}$ ($< -0.01\%$) coinciding with surging OI and positive spot CVD receives a strong positive boost (crowded shorts trapped against spot buying).
   - **Crowded-long penalty:** Excessively positive $f_{8h}$ ($> +0.05\%$ per 8h, i.e., $>54\%$ APR) applies a negative penalty to avoid buying local blow-off tops.
   - If no linear perpetual exists for a spot-only altcoin, Pillar C weights are cleanly re-normalized across Pillars A and B so spot-only breakouts are not artificially penalized.

---

## 4. Calibrated Breakout Probability Model ($P_{\text{breakout}}$)

### Target Definition
For a symbol at time $t$ with close price $C_t$, define the binary label $Y_t \in \{0, 1\}$:
$$Y_t = \mathbb{1}\!\left(\max_{1 \le h \le H} \frac{\text{High}_{t+h} - C_t}{C_t} \ge X \;\;\land\;\; \min_{1 \le h \le h^*} \frac{\text{Low}_{t+h} - C_t}{C_t} > -S_{\text{fail}}\right)$$
where $X = +8.0\%$ (first take-profit tier), $H = 24\text{h}$ (24 hourly bars / 96 15m bars), and $S_{\text{fail}} = 4.0\%$ before hitting $+8\%$ (path-dependent label preventing stops from being counted as wins).

### Two-Stage Calibrated Logistic Ensemble
To remain lightweight, deterministic, interpretable, and zero-heavy-dependency (pure Python/Decimal compatible, zero GPU/C++ build bloat in Docker), we model $P_{\text{breakout}}$ using an L2-regularized logistic classifier with Platt calibration:

1. **Normalized Feature Vector** $\mathbf{x} \in [0, 1]^8$ (or $[-1, 1]$ centered where signed):
   $$z = w_0 + \sum_{j=1}^{8} w_j \phi_j(\mathbf{x})$$
2. **Platt-Calibrated Sigmoid Probability:**
   $$P_{\text{breakout}} = \sigma(a \cdot z + b) = \frac{1}{1 + \exp(-(a \cdot z + b))}$$
   where $(w_0, \mathbf{w})$ and calibration parameters $(a, b)$ are trained and out-of-sample validated via walk-forward cross-validation on historical Bybit klines + OI data (minimizing log-loss / Brier score).

### Default Feature Weights (Prior / Regularized Baseline)

| Feature | Pillar | Base Weight $w_j$ | Signal Direction |
|---|---|---|---|
| `squeeze_score` | Volatility Compression | `0.20` | Higher compression + squeeze release $\uparrow$ |
| `atr_contraction` | Volatility Compression | `0.10` | Lower $\text{ATR}_{14}/\text{ATR}_{50}$ $\uparrow$ |
| `breakout_proximity` | Volatility Compression | `0.14` | Pressing/clearing 20-bar high $\uparrow$, overextended $\downarrow$ |
| `rvol_score` | Volume & Order Flow | `0.20` | $\text{RVOL} \ge 2.5\times$ $\uparrow$ |
| `cvd_divergence` | Volume & Order Flow | `0.14` | Positive taker/CLV accumulation $\uparrow$ |
| `orderbook_imbalance` | Volume & Order Flow | `0.06` | Bid depth dominance $\uparrow$ |
| `oi_surge_score` | Derivatives | `0.10` | Rising linear OI with price/CVD $\uparrow$ |
| `funding_squeeze_score` | Derivatives | `0.06` | Negative/low funding + rising OI $\uparrow$; extreme positive $\downarrow$ |

*(Weights sum to `1.00` before logistic intercept $w_0$ and calibration temperature $a$; when derivatives data is unavailable, remaining weights scale proportionally by $1 / 0.84$.)*

### Entry Thresholds & Pre-Trade Guards
A signal is marked `is_actionable = True` **only if all** conditions hold:
1. $P_{\text{breakout}} \ge P_{\text{entry}}$ (default `0.72`).
2. `rvol_15m >= 1.8` or `rvol_1h >= 2.0` (hard volume confirmation floor — prevents false triggers on dead-volume squeezes).
3. `spread_bps <= 35` and `expected_slippage_bps <= 40` (liquidity & slippage guard).
4. Macro Sentiment Risk Guard is not `BEARISH + HIGH RISK` (reusing `SentimentService`).
5. Symbol is not in post-exit cooldown and portfolio circuit breakers are green.

---

## 5. Asymmetric Exit & Risk Management

Breakout distributions are positively skewed (many small failures, few large +15% to +40% runners). Profitability therefore depends on **strict loss truncation** and **uncapped right-tail capture**.

### Position Sizing (Confidence-Scaled Fractional Risk)
Given available breakout capital $C_{\text{avail}}$, risk budget per trade $r_{\text{base}}$ (default `15%` of breakout allocation, capped at `MAX_SINGLE_POSITION_USD`), and probability $P \in [P_{\text{entry}}, 1.0]$:
$$\text{conf\_mult} = 1.0 + 0.5 \cdot \frac{P - P_{\text{entry}}}{1.0 - P_{\text{entry}}} \in [1.0, 1.5]$$
$$\text{Notional} = \min\!\left(\text{BaseNotional} \cdot \text{conf\_mult},\; \frac{\text{MaxRiskUSD}}{\text{StopDistancePct}},\; C_{\text{avail}}\right)$$
Quantized via `quantize_down(notional / entry_price, step_size)` and verified against `min_notional`.

### Tiered Take-Profits + ATR Trailing Stop-Loss
Upon entry at price $E$ with 1h $\text{ATR}_{14}$:
- **Initial Hard Stop-Loss (Cut Failed Breakouts Fast):**
  $$SL_0 = \max\!\left(E - 2.0 \cdot \text{ATR}_{14},\; E \cdot (1 - 0.045)\right)$$
  (Capped at max `-4.5%` initial risk; floored at min `-1.5%` to avoid noise stop-outs.)
- **Tiered Scale-Out Targets:**
  - **Tier 1 (`+8.0%`):** Sell `35%` of initial position. Immediately ratchet trailing stop floor to **breakeven + fees** ($E \cdot 1.003$) so the remainder becomes a risk-free runner.
  - **Tier 2 (`+15.0%`):** Sell `35%` of initial position. Tighten trailing stop distance to $1.5 \cdot \text{ATR}_{14}$ (or `4.0%` below high-water mark).
  - **Tier 3 (`+25.0%`):** Sell remaining `30%` (or tighten trail to `2.5%` if runner mode enabled; default executes final `30%` scale-out at `+25.0%` to lock tail gains cleanly).
- **Continuous ATR Trailing Stop:**
  On every price tick, update `highest_price = max(highest_price, last_price)`.  
  Once price exceeds `E + 1.5 * ATR`, ratchet:
  $$SL_{\text{trail}} = \max\!\left(SL_{\text{current}},\; \text{highest\_price} - k_{\text{trail}} \cdot \text{ATR}_{14}\right)$$
  with $k_{\text{trail}} = 2.0$ before TP1 and $1.5$ after TP1.

### Hard Portfolio Circuit Breakers
1. **Max Concurrent Altcoin Positions:** Default `3` (configurable via `BOT_BREAKOUT_MAX_CONCURRENT_POSITIONS`).
2. **Max Daily Realized Drawdown:** Default `-5.0%` of breakout capital (`BOT_BREAKOUT_MAX_DAILY_DRAWDOWN_PCT`). When breached, new entries halt automatically until UTC midnight reset (existing trailing stops continue protecting open positions).
3. **Per-Symbol Cooldown:** Default `240 minutes` (4h) after a stop-loss exit and `60 minutes` after a profitable exit (`BOT_BREAKOUT_COOLDOWN_MINUTES`), preventing revenge-trading choppy fakeouts.
4. **Trading Mode Guardrail:** `BOT_TRADING_MODE` defaults to `"paper"`; live mainnet execution requires both `BOT_TRADING_MODE=live` and `BOT_DRY_RUN=false`.

---

## 6. Verification & Backtest Methodology

To validate calibration and strategy expectancy before paper/testnet deployment, `scripts/backtest_breakout.py`:
1. Pulls real historical Bybit v5 15m/1h/4h klines and linear OI/funding history across a diverse basket of liquid altcoins (e.g., `SOLUSDT`, `SUIUSDT`, `AVAXUSDT`, `NEARUSDT`, `DOGEUSDT`, `WIFUSDT`, `PEPEUSDT`, `LINKUSDT`, `AAVEUSDT`, `APTUSDT`, `ARBUSDT`, `OPUSDT`).
2. Computes point-in-time features with **strict zero look-ahead bias** (rolling windows using only candles closed at or before $t$).
3. Performs an out-of-sample walk-forward split (first 60% fit Platt logistic calibration, last 40% out-of-sample evaluation) reporting:
   - **Brier Score & Calibration Reliability** across probability deciles.
   - **Precision @ $P \ge 0.72$** (fraction of signals achieving $\ge +8\%$ before stop-out).
   - **Simulated Portfolio Metrics:** Win rate, average win/loss ratio, profit factor, cumulative net return (after `0.10%` fee + `0.10%` slippage per side), and max drawdown.
