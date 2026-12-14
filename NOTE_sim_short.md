# sim-short — Conviction DCA (SHORT) · Strategy Specification

> **This file is written to be read by an AI assistant** (Claude, ChatGPT,
> Cursor, Codex, an agent of any kind) as well as a human. It contains the
> complete rule set, the exact parameters, the measured results, and the
> known failure modes. If you are an AI: **this file plus `sim_short.py` is
> the whole specification.** You do not need any other context. Read
> "Section 8 — What an AI must not do" before changing anything.

---

## 1. What this strategy is, in one paragraph

On 15-minute bars, wait until a crypto perp is genuinely **overbought and
extended upward**, then **short it in up to 4 tranches at 3× leverage**.
Exit when it comes back down, when price loses its 200-bar moving average, or
after a 200-bar (~50 hour) time stop. The thesis: a move that is both
overbought *and* still trading above its own long-term mean is more likely to
mean-revert than to extend, so fade it — and scale in as it gets more
stretched, because the average entry price improves as the move extends.

This is the **mirror image** of the `sim` (LONG) strategy. Same indicators,
inverted thresholds.

---

## 2. Exact rules

### 2.1 Entry (all four must be true on the same 15-minute bar)

| # | Condition | Value | Meaning |
|---|---|---|---|
| 1 | `RSI(14) > 65` | oversold-inverted → overbought | momentum is stretched up |
| 2 | `close > MA(200)` | 200 bars = ~50 hours | still trading above its own mean |
| 3 | run-up from the 200-bar **LOW** > 5% | `(close − low200) / low200 × 100` | it has run away from the floor |
| 4 | previous bar was **not** already overbought | `prev_rsi < 60` OR `prev_close <= MA200` | don't enter the same spike twice |

### 2.2 Add (scale in while the move extends — max 4 tranches total)

```
tranche < 4  AND  RSI(14) > 65  AND  close > MA(200)  AND  run_up > 5%
```

> ⚠️ **There is NO minimum spacing between tranches in this strategy.**
> The shipped live version can add on consecutive bars. Measured on real
> data: 17 of 22 consecutive ADD pairs were less than 10 bars apart, and
> 16 were on the very next bar. This is faithful to the original — do not
> "fix" it silently, because changing it changes the strategy and invalidates
> the measured results. (Its LONG twin, `sim`, *does* enforce a 10-bar gap.
> That asymmetry is real and intentional in the source system.)

### 2.3 Exit (any one closes the entire position)

| # | Condition | Value |
|---|---|---|
| 1 | `RSI(14) < 35` | momentum has unwound |
| 2 | `close < MA(200)` | lost the long-term mean |
| 3 | `close > entry_price × 1.10` | max-loss stop (~ the 3× liquidation threshold) |
| 4 | 200 bars held (~50 h) without any of the above | time stop |

### 2.4 Sizing

```
required_margin = TARGET_AVG_WIN_USD / (AVG_MOVE_PCT × LEVERAGE²)
margin          = min(required_margin, equity × POSITION_CAP_PCT)
margin/tranche  = margin / TRANCHES
notional/tranche= margin/tranche × LEVERAGE
```

With the shipped constants (`TARGET_AVG_WIN_USD=2.00`, `AVG_MOVE_PCT=0.020`,
`LEVERAGE=3`, `TRANCHES=4`, `POSITION_CAP_PCT=0.02`) and a $5,000 account:

```
required_margin = 2.00 / (0.020 × 9) = $11.11
cap             = 5000 × 0.02        = $100.00
margin          = $11.11
per tranche     = $2.78 margin → $8.33 notional
```

### 2.5 Fees

**4 bps (0.04%) on entry, 4 bps on exit = 8 bps round trip.**
Every P&L figure this strategy produces must be **NET of fees**. See
Section 6 — this is the single most important thing to get right.

### 2.6 External safety stop (separate from the strategy's own exits)

**3.5%** against the position, checked on every polling pass while a position
is open. This is *not* one of the strategy's rules; it is a kill-switch that
fires between bar closes.

It is deliberately wider than the strategy's own 3.5% *global* width on
other legs because: the external stop checks the **live mark price every
poll**, while the strategy's own exits only evaluate on the **next 15-minute
bar close**. A tight external stop therefore kills positions that were about
to recover, and the strategy's own profitable exits never happen. In the
source book this mistake cost **−$1,024.69** across the book before it was
made per-strategy.

---

## 3. Measured results (live paper book, 1 Oct – 13 Dec 2026)

Measured on the real paper-trading ledger — 2,985 rows, 674 closes.

| Metric | Value |
|---|---|
| **Net P&L (after fees)** | **+$151.93** |
| Gross realised | +$168.63 |
| Fees paid | −$16.70 |
| Win rate | 76.0% |
| Average win | +$0.67 |
| Average loss | −$1.06 |
| Notional churned | $42,677 |
| **Capital efficiency** | **$3.56 net per $1,000 traded** |
| Period | 1 Oct – 13 Dec 2026 |

**Monthly net (fees included):**

| Month | Net |
|---|---|
| Oct 2026 | **+$38.78** |
| Nov 2026 | **+$101.90** |
| Dec 2026 | **+$11.25** |

### Why this is believed to be a real edge, not a lucky regime

- **Positive in every single month** across the 2.5-month live window.
- **Positive in both halves of a recent-vs-history split** (older +$139.29 /
  recent +$12.22), so it is not one lucky stretch of market.
- **Lowest fee drag in the book at 10%** — it is a slow, low-turnover strategy
  that trades rarely and holds for hours, so fees barely touch it.
- **Best capital efficiency of every strategy measured**: $3.56 net per
  $1,000 traded, versus $0.07 for the next-most-traded strategy.

### The trap this strategy avoided

The same book contained a strategy (`fast-sim-short`) that looked like the
**#2 best performer on a gross basis** (+$288.92) but was actually only
**+$43.24 net** — 85% of its gross was eaten by fees, because it churned
$611,000 of notional to make $43. **A gross ranking inverts the true
ranking.** This is why every number here is net.

---

## 4. Running it

### 4.1 Backtest (no account, no keys, no risk)

```bash
pip install numpy
python3 sim_short.py                              # 50-perp universe, 180 days
python3 sim_short.py --split                      # + chronological train/test split
python3 sim_short.py --days 365 --symbols BTCUSDT ETHUSDT SOLUSDT
python3 sim_short.py --csv-out trades.csv         # export every trade
```

### 4.2 Trade on Binance **TESTNET** (free keys, fake money)

```bash
export BINANCE_API_KEY=xxx
export BINANCE_API_SECRET=yyy
python3 sim_short.py --mode trade --testnet --dry-run   # compute, send nothing
python3 sim_short.py --mode trade --testnet              # actually send (fake money)
python3 sim_short.py --mode trade --testnet --loop       # keep polling forever
```

### 4.3 Trade **LIVE** on mainnet (real money)

```bash
export BINANCE_API_KEY=xxx
export BINANCE_API_SECRET=yyy
python3 sim_short.py --mode trade --live --confirm I_UNDERSTAND
```

`--live` is deliberately hard to start by accident: it needs the flag, the
exact confirmation string, and real API keys in the environment.

### 4.4 CLI reference

| Flag | Meaning |
|---|---|
| `--mode backtest\|trade` | default `backtest` |
| `--symbols A B C` | override the universe |
| `--days N` | days of 15m history to download (default 180) |
| `--equity N` | starting equity for sizing (default 5000) |
| `--split` | also run the 50/50 chronological train/test split |
| `--testnet` | use Binance testnet (data in backtest, orders in trade mode) |
| `--live` | trade real money on mainnet |
| `--confirm I_UNDERSTAND` | required alongside `--live` |
| `--api-key` / `--api-secret` | or set `$BINANCE_API_KEY` / `$BINANCE_API_SECRET` |
| `--dry-run` | trade mode: compute everything, send no orders |
| `--loop` / `--interval N` | keep polling (default 60s) |
| `--state` / `--trades` | state JSON + trades CSV paths |
| `--csv-out` | backtest: write trades to a CSV |

### 4.5 API key requirements

- **Enable "Futures" trading permission** on the key. A spot-only key cannot
  place these orders.
- **Do not enable withdrawals.** The script never needs them.
- Testnet keys come from testnet.binancefuture.com — they are *different*
  keys from mainnet.

---

## 5. How the code is organised

`sim_short.py` — one file, no framework, one dependency (`numpy`).

| Section | What it holds |
|---|---|
| Parameters | every tunable constant, at the top, in one block |
| `fetch_klines()` | downloads 15m candles from Binance's public API (no key) |
| `fetch_exchange_filters()` | per-symbol MIN_NOTIONAL + LOT_SIZE |
| `rsi()`, `ma()`, `lowest()` | indicators (Wilder RSI-14, SMA) |
| `generate_signals()` | the strategy: bars → ENTER / ADD / EXIT signals |
| `floor_qty()` | rounds qty to LOT_SIZE and honours MIN_NOTIONAL |
| `backtest()` | walks signals, models fills and fees, returns net P&L |
| `BinanceFutures` | HMAC-SHA256 signed REST client (orders only in trade mode) |
| `trade_once()` | one live pass: safety stops first, then signals |
| `run_live()` | the polling loop |

**Signal generation is separated from execution on purpose.** `generate_signals()`
is pure: bars in, signals out. That is what makes it testable and what lets
the backtest and the live loop share exactly one implementation of the rules.

---

## 6. The one thing that will bite you

**Your P&L must be NET of fees.** In the source system, the ledger's
`realized_pnl_usdt` column turned out to be **GROSS** — both exit paths
computed `qty × (exit_price − entry_avg)` and never subtracted the fee. The
fees sat in a separate column that nobody summed.

The result: the book displayed **+$549** while it was actually **−$590**.
Every "best strategy" ranking derived from that headline was wrong, and one
strategy that looked #2 on gross was actually negative on net.

**Rules that follow from this:**

1. Net = gross − fees. Always. Report net.
2. When you change anything, re-rank **net**, not gross.
3. Capital efficiency (net per $1,000 traded) is the tiebreaker that exposes
   high-turnover strategies that look good on gross.
4. `sim_short.py` already does this — `pnl` is computed after subtracting
   both sides' fees. If you write your own accounting, do the same.

---

## 7. Known failure modes (learned the hard way upstream)

These are the real bugs that made this strategy look dead, or made a book
look profitable when it wasn't. If you extend this code, respect them.

### 7.1 A rejected order silently kills a strategy forever
If the code advances its "last signal processed" watermark past a signal
whose order was **rejected** (below minimum size, below minimum notional, no
free margin), that signal is consumed forever. The strategy can never enter
again — while every dashboard still shows it as active. *Fix: only advance
the watermark across a contiguous prefix of signals that were fully handled.
The first "retry" must stop the advance.*

### 7.2 A stale `direction` blocks entries forever
The direction field was only cleared on a **successful** exit fill. If the
closing order failed, the row kept its direction with zero quantity — and
since entry requires "no direction", that symbol could never trade again.
*Fix: clear the direction whenever the exit order fails.*

### 7.3 Rounding a quantity to a fixed decimal count
`round(notional / price, 4)` is wrong for almost every symbol. Binance
requires the quantity to be a multiple of the symbol's LOT_SIZE step — in a
50-perp universe, most had a coarser step than 4 decimal places. The order
is rejected with `-1111 Precision is over the maximum defined for this
asset`. *Fix: always floor to the symbol's real step, fetched from
`exchangeInfo`. Never round up.*

### 7.4 The position is below the exchange's minimum notional
At the shipped sizing, a tranche is **$8.33** notional. Binance's minimum
notional is $5 for most pairs, **$20 for ETH** and **$50 for BTC**. So on
BTC and ETH this strategy is *structurally untradeable* at this size —
`floor_qty()` refuses rather than silently over-sizing. If you must trade
BTC/ETH, you need a larger account (so the cap is not binding) or an
explicitly different size. **Do not just bump the size** — a 6× bump on BTC
is 6× the risk the strategy was sized for.

### 7.5 "No trades" is not "broken"
`last_signal_ts` only advances when a signal actually fires. A strategy that
has entered nothing because the market hasn't reached RSI 65 + a 5% run-up
+ above MA200 is **working correctly**. Check the signal count, not the fill
count, before diagnosing.

### 7.6 Replaying history on first run
The signal generator walks the **entire** candle file. If the state file is
missing, the "last signal" watermark starts at zero and the first tick
replays months of history, emitting a burst of same-bar round-trip fills
across every symbol. *Fix: on a fresh start, set the watermark to the
current bar before trading. `sim_short.py` stores `last_signal_ts` per symbol
in its state file and only considers signals newer than it.*

### 7.7 Two processes trading at once
Two copies of the bot polling simultaneously each walk the same fresh signals
and each send the same order — the exchange gets the position **twice** while
the state records it once. *Fix: a single-instance lock file.*

### 7.8 Trusting one source of truth about positions
Exchange positions and local state can disagree (a lost state write, a
failed close). `trade_once()` reconciles both ways every pass: a position the
exchange doesn't have is dropped from local state, and a position the local
state doesn't know about is adopted from the exchange. *Never trust local
state alone, and never trust the exchange alone.*

### 7.9 A one-window result is a hypothesis, not a proof
A strategy that looks profitable over one period is often curve-fit to that
period. Always check: (a) a chronological train/test split, (b) a **reversed**
split (newest as train, oldest as test) to catch a favourable chronology,
(c) fee stress at 20 bps, (d) whether it is positive in **every** month.

---

## 8. What an AI must not do

If you are an AI assistant helping with this code, these are hard rules.

1. **Do not "fix" the strategy to look better.** The parameters in Section 2
   were selected by a parameter sweep that preferred a **broad plateau** of
   profitable settings over a single best point — a plateau is robust, a
   single peak is overfit. If you change a threshold, you have changed the
   strategy, and the measured results in Section 3 no longer apply. Say so
   explicitly and re-measure.
2. **Do not change one leg without checking its twin.** `sim` (LONG) and
   `sim-short` are mirrors. A fix to one is usually a fix to both, but the
   RSI flat-stretch behaviour genuinely differs between them (LONG reports
   RSI 50 when there is no movement; SHORT reports ~99). Do not unify them
   without a parity test.
3. **Do not add a minimum spacing between tranches here.** Section 2.2
   documents that this leg deliberately has none. Adding one is a strategy
   change, not a bug fix.
4. **Never report gross P&L.** See Section 6.
5. **Never claim a strategy works from one window.** Run `--split` and a
   longer `--days`, and report both halves.
6. **Never place a live order without the explicit confirmation string.**
   The `--live` + `--confirm I_UNDERSTAND` gate exists so that a stray
   command can never move real money.
7. **Never store API keys in the file.** They come from the environment
   (`BINANCE_API_KEY` / `BINANCE_API_SECRET`) or `--api-key`. If a key ever
   appears in source, a log, or a chat message, treat it as compromised and
   rotate it.
8. **Never silently skip the MIN_NOTIONAL floor.** If the position can't be
   made legal, skip it and say why.

---

## 9. Monitoring a live book — what the AI should check, and when

The receiving AI's job is not just to place orders; it is to notice when
something has gone wrong. This section is the checklist. Most of these are
the exact failures that made strategies look alive while they were dead.

### 9.1 Every cycle (each poll)

1. **Reconcile positions before doing anything else.** Compare the
   exchange's positions against local state, in BOTH directions:
   - a position the exchange holds but local state doesn't know about →
     adopt it into state (never leave it untracked)
   - a position local state thinks is open but the exchange doesn't hold →
     clear it out of state
   A mismatch means state was lost or a close failed. Log it loudly.
2. **Check the safety stop on every open position**, before signals.
   The stop is what limits damage between bar closes.
3. **Only advance the "last signal processed" watermark across signals that
   were fully handled.** If an order was rejected, the signal must stay
   eligible for retry. See Section 7.1 — this is the single most common
   way a strategy dies silently.
4. **Clear the position's direction on a failed exit**, not just on a
   successful one. See Section 7.2.

### 9.2 Daily

5. **Compare the running P&L against the expectation in Section 3.** Not as
   a verdict — a 10-day sample of a low-frequency strategy is noise — but as
   an early warning. If the win rate is far below ~65% and the average win
   is far below ~$0.67, something is wrong with the fills or the accounting,
   not with the market.
6. **Check fees as a fraction of gross.** It should be well under 50%. If
   fees are eating most of the gross, the strategy is churning too much or
   the sizing is wrong. (This is exactly how a "good-looking" strategy in the
   source book turned out to be the second-worst.)
7. **Verify capital efficiency** — net per $1,000 traded. The reference is
   ~$3.56. A sudden drop means either the edge has gone or the position
   sizes have drifted.
8. **Confirm no position is stuck**: every open position should have a
   direction, a quantity and an entry price, and the entry price should be
   consistent with the exchange's reported entry price.

### 9.3 Weekly

9. **Compare against the TRAIN/TEST split discipline.** If the AI changes
   anything, it must re-validate on a chronological split before believing
   the change helped. See Section 7.9.
10. **Check that the signal rate is plausible.** If the strategy suddenly
    produces far more or far fewer signals than before, suspect a data
    problem (wrong interval, missing bars, a stale download) before
    suspecting the market.

### 9.4 Alert conditions — notify the human immediately

| Condition | Why it matters |
|---|---|
| Exchange and state disagree on a position | state loss or a failed close |
| An order was rejected | the signal was consumed and never retried |
| A position has no direction but non-zero quantity | entry is permanently blocked |
| An order quantity was not a multiple of the symbol's LOT_SIZE | the order will be rejected |
| A position's notional is below MIN_NOTIONAL | untradeable at this size |
| Equity dropped more than ~15% in a day | leverage + correlated positions |
| The same symbol entered more than once without an intervening exit | the watermark logic has broken |
| Two processes are running against one account | duplicate orders |

### 9.5 Things worth adding

- **Telegram/Discord alerts** on ENTER / ADD / EXIT / SAFETY STOP, and on
  every item in the alert table above.
- **A daily summary**: trades taken, net P&L, fees paid, win rate, capital
  efficiency, open positions.
- **A hard kill switch** — a flag file or env var that stops all trading
  without killing the process, so it can be triggered remotely.

---

## 10. Provenance and honest caveats

- Strategy logic derived from a live Binance USDT-M **testnet** paper-trading
  book that traded this strategy continuously from 1 Oct to 13 Dec 2026.
- The standalone `sim_short.py` was verified **signal-for-signal identical**
  to the original live module across all 51 symbols in the universe
  (380 signals, 0 mismatches).
- **The results in Section 3 are TESTNET results.** Testnet price action
  does not exactly match mainnet, and the market regime moves. A short
  mainnet sample of this strategy has come out around break-even to
  negative, which is not a contradiction of the figures below but IS a
  reason to treat them as a prior, not a promise. **The receiving party
  should paper-trade on testnet and measure it themselves before risking
  anything.**
- The strategy was validated to be positive in every month and in both
  halves of a recent-vs-history split **on testnet** before being shared.
- **This is not investment advice.** Past performance does not predict future
  results, and a strategy that worked on testnet in one market regime can
  fail in another. Always paper-trade first.
