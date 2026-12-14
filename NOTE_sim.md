# sim — Conviction DCA (LONG) · Strategy Specification

> **This file is written to be read by an AI assistant** (Claude, ChatGPT,
> Cursor, Codex, an agent of any kind) as well as a human. It contains the
> complete rule set, the exact parameters, the measured results, and the
> known failure modes. If you are an AI: **this file plus `sim.py` is the
> whole specification.** You do not need any other context. Read
> "Section 8 — What an AI must not do" before changing anything.

---

## 1. What this strategy is, in one paragraph

On 15-minute bars, wait until a crypto perp is genuinely **oversold and
extended downward**, then **buy it in up to 4 tranches at 3× leverage**. Exit
when it recovers, when price reclaims its 200-bar moving average, or after a
200-bar (~50 hour) time stop. The thesis: a move that is both oversold *and*
still trading below its own long-term mean is more likely to mean-revert
than to keep falling, so buy it — and scale in as it keeps falling, because
the average entry price improves as the move extends.

This is the **mirror image** of the `sim-short` strategy. Same indicators,
inverted thresholds.

---

## 2. Exact rules

### 2.1 Entry (all four must be true on the same 15-minute bar)

| # | Condition | Value | Meaning |
|---|---|---|---|
| 1 | `RSI(14) < 35` | oversold | momentum is stretched down |
| 2 | `close < MA(200)` | 200 bars = ~50 hours | still trading below its own mean |
| 3 | drawdown from the 200-bar **HIGH** > 5% | `(high200 − close) / high200 × 100` | it has fallen away from the peak |
| 4 | previous bar was **not** already oversold | `prev_rsi > 40` OR `prev_close >= MA200` | don't enter the same dip twice |

> Note on #3: the 200-bar peak is computed from **highs**, not closes. Using
> closes understates the drawdown and misses tall upper wicks — which is
> exactly where a real top was made.

### 2.2 Add (scale in while the move extends — max 4 tranches total)

```
tranche < 4
  AND  RSI(14) < 35
  AND  close < MA(200)
  AND  drawdown > 5%
  AND  (current_bar − previous_tranche_bar) >= 10        ← 10 bars = 2.5 hours
```

> ✅ **The 10-bar spacing guard is real and load-bearing on this leg.**
> Without it, all four tranches fill within a couple of minutes and the
> average entry price barely reflects the fall at all — the position becomes
> one bet at one price instead of a scaled average. It was added to the live
> system as an explicit fix.
>
> ⚠️ **Its SHORT twin, `sim-short`, has NO such guard** and can add on
> consecutive bars. That asymmetry is real in the source system. Do not
> "harmonise" the two without a parity test — it changes the strategy.

### 2.3 Exit (any one closes the entire position)

| # | Condition | Value |
|---|---|---|
| 1 | `RSI(14) > 65` | momentum has recovered |
| 2 | `close > MA(200)` | reclaimed the long-term mean |
| 3 | 200 bars held (~50 h) without any of the above | time stop |

> The LONG leg has **no internal max-loss stop** — it relies on the external
> safety stop in Section 2.6. (The SHORT leg has an internal one at
> `entry × 1.10`.) That asymmetry is also faithful to the source system.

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

**10%** against the position, checked on every polling pass while a position
is open. This is *not* one of the strategy's rules; it is a kill-switch that
fires between bar closes.

**10% is deliberately much wider than the global 3.5%** used by other legs,
and that width was earned the hard way. The external stop checks the **live
mark price every poll**; the strategy's own exits only evaluate on the **next
15-minute bar close**. A tight external stop therefore kills positions that
were about to recover, and the strategy's own profitable exits never happen.

Evidence from the source book: this leg's own exits produced **+540** exits
while its external safety stops produced **172** stop-outs. A parameter
study on the sister strategy found the safety-stop width **alone** moved the
result from −$17.40 to **+$67.45** — the stop width was the single biggest
lever, and it must be tuned per strategy, never globally.

---

## 3. Measured results (live paper book, 1 Oct – 13 Dec 2026)

Measured on the real paper-trading ledger — 2,429 rows, 712 closes.

| Metric | Value |
|---|---|
| **Net P&L (after fees)** | **+$52.24** |
| Gross realised | +$63.49 |
| Fees paid | −$11.24 |
| Win rate | 67.8% |
| Average win | +$0.52 |
| Average loss | −$0.82 |
| Notional churned | $30,269 |
| **Capital efficiency** | **$1.73 net per $1,000 traded** |
| Period | 1 Oct – 13 Dec 2026 |

**Monthly net (fees included):**

| Month | Net |
|---|---|
| Oct 2026 | −$1.65 |
| Nov 2026 | **+$47.45** |
| Dec 2026 | **+$6.44** |

### Honest reading of these numbers

This leg is the **#2 strategy** in the book, not the best. Compared with its
SHORT twin it has:

- **Lower net P&L** (+$52.24 vs +$151.93)
- **Lower capital efficiency** ($1.73 vs $3.56 per $1,000 traded)
- **A negative first month** (Oct −$1.65), where the SHORT twin was +$38.78

That October dip is worth being precise about: it is **one month of one
regime**, not proof the leg is fragile. Over the same period the SHORT twin
was positive in all three months and in both halves of a recent-vs-history
split; this leg was positive in two of three months. The conclusion is that
the edge here is **weaker and more regime-dependent** than the SHORT leg's,
not that it is fake.

### How the two legs rank against the rest of the book (net of fees)

| Strategy | Net P&L | Capital efficiency |
|---|---|---|
| **sim-short** | **+$151.51** | **$3.55** |
| **sim** (this one) | **+$52.24** | **$1.73** |
| fast-sim-short | +$43.24 | $0.07 |
| threetouch | +$9.81 | $0.35 |
| connors | −$233.13 | — |
| fast-sim | −$223.51 | — |
| kelly | −$69.92 | — |

**A gross ranking inverts this table.** `fast-sim-short` shows the
second-biggest gross (+$288.92) but is only +$43.24 net — 85% of its gross
was eaten by fees. This is why every number in this document is net.

---

## 4. Running it

### 4.1 Backtest (no account, no keys, no risk)

```bash
pip install numpy
python3 sim.py                                  # 50-perp universe, 180 days
python3 sim.py --split                          # + chronological train/test split
python3 sim.py --days 365 --symbols BTCUSDT ETHUSDT SOLUSDT
python3 sim.py --csv-out trades.csv             # export every trade
```

### 4.2 Trade on Binance **TESTNET** (free keys, fake money)

```bash
export BINANCE_API_KEY=xxx
export BINANCE_API_SECRET=yyy
python3 sim.py --mode trade --testnet --dry-run   # compute, send nothing
python3 sim.py --mode trade --testnet              # actually send (fake money)
python3 sim.py --mode trade --testnet --loop       # keep polling forever
```

### 4.3 Trade **LIVE** on mainnet (real money)

```bash
export BINANCE_API_KEY=xxx
export BINANCE_API_SECRET=yyy
python3 sim.py --mode trade --live --confirm I_UNDERSTAND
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

`sim.py` — one file, no framework, one dependency (`numpy`).

| Section | What it holds |
|---|---|
| Parameters | every tunable constant, at the top, in one block |
| `fetch_klines()` | downloads 15m candles from Binance's public API (no key) |
| `fetch_exchange_filters()` | per-symbol MIN_NOTIONAL + LOT_SIZE |
| `rsi()`, `ma()`, `highest()` | indicators (Wilder RSI-14, SMA) |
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
4. `sim.py` already does this — `pnl` is computed after subtracting both
   sides' fees. If you write your own accounting, do the same.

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

> This was **not** hypothetical: 42 of 51 rows on one leg were dead this way
> for 13 days, and the strategy still showed as active on every dashboard.

### 7.2 A stale `direction` blocks entries forever
The direction field was only cleared on a **successful** exit fill. If the
closing order failed, the row kept its direction with zero quantity — and
since entry requires "no direction", that symbol could never trade again.
186 rows across the book were affected. *Fix: clear the direction whenever
the exit order fails.*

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
has entered nothing because the market hasn't reached RSI 35 + a 5%
drawdown + below MA200 is **working correctly**. Check the signal count, not
the fill count, before diagnosing.

### 7.6 Replaying history on first run
The signal generator walks the **entire** candle file. If the state file is
missing, the "last signal" watermark starts at zero and the first tick
replays months of history, emitting a burst of same-bar round-trip fills
across every symbol. *Fix: on a fresh start, set the watermark to the
current bar before trading. `sim.py` stores `last_signal_ts` per symbol in
its state file and only considers signals newer than it.*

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

> This leg's own October loss is a live example of (d). Report it, don't
> average it away.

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
   `sim-short` are mirrors. A fix to one is usually a fix to both, but three
   things genuinely differ between them and must stay different unless
   deliberately re-parameterised:
   - the 10-bar ADD spacing guard (LONG has it, SHORT does not)
   - the internal max-loss stop (SHORT has one, LONG does not)
   - the RSI flat-stretch value (LONG reports 50, SHORT reports ~99)
   Do not unify them without a parity test.
3. **Never report gross P&L.** See Section 6.
4. **Never claim a strategy works from one window.** Run `--split` and a
   longer `--days`, and report both halves.
5. **Never place a live order without the explicit confirmation string.**
   The `--live` + `--confirm I_UNDERSTAND` gate exists so that a stray
   command can never move real money.
6. **Never store API keys in the file.** They come from the environment
   (`BINANCE_API_KEY` / `BINANCE_API_SECRET`) or `--api-key`. If a key ever
   appears in source, a log, or a chat message, treat it as compromised and
   rotate it.
7. **Never silently skip the MIN_NOTIONAL floor.** If the position can't be
   made legal, skip it and say why.
8. **Do not narrow the 10% safety stop without evidence.** It was the single
   biggest lever on this strategy family. Any change must be validated on a
   calendar split, not on a full-period sweep.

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
   eligible for retry. See Section 7.1 — on this leg's family, 42 of 51
   rows died this way for 13 days while still showing as active.
4. **Clear the position's direction on a failed exit**, not just on a
   successful one. See Section 7.2.

### 9.2 Daily

5. **Compare the running P&L against the expectation in Section 3.** Not as
   a verdict — a 10-day sample of a low-frequency strategy is noise — but as
   an early warning. If the win rate is far below ~68% and the average win
   is far below ~$0.52, something is wrong with the fills or the accounting,
   not with the market.
6. **Check fees as a fraction of gross.** It should be well under 50%. If
   fees are eating most of the gross, the strategy is churning too much or
   the sizing is wrong.
7. **Verify capital efficiency** — net per $1,000 traded. The reference is
   ~$1.73. A sudden drop means either the edge has gone or the position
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
- The standalone `sim.py` was verified **signal-for-signal identical** to
  the original live module across all 51 symbols in the universe
  (249 signals, 0 mismatches).
- **The results in Section 3 are TESTNET results.** Testnet price action
  does not exactly match mainnet, and the market regime moves. A short
  mainnet sample of this strategy has come out around break-even to
  negative, which is not a contradiction of the figures below but IS a
  reason to treat them as a prior, not a promise. **The receiving party
  should paper-trade on testnet and measure it themselves before risking
  anything.**
- This leg is the **#2** strategy in that book by net P&L. Its SHORT twin
  (`sim-short`) is #1 — both are shared here.
- **This is not investment advice.** Past performance does not predict future
  results, and a strategy that worked on testnet in one market regime can
  fail in another. Always paper-trade first.
