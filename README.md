# Nick 2 Strategies

Two Binance USDT-M futures strategies, shipped as **standalone scripts** plus
**AI-readable strategy specifications**.

Both scripts are self-contained: they download their own market data from
Binance's public API, so there is **no ledger, no history files and no
account required** to test them. Give them an API key and they can trade
(there is no separate "bot" to assemble).

| File | What it is |
|---|---|
| `sim_short.py` | **sim-short** — Conviction DCA, SHORT side. The #1 strategy. |
| `sim.py` | **sim** — Conviction DCA, LONG side. The #2 strategy. |
| `NOTE_sim_short.md` | Full strategy spec for the SHORT leg — **written to be read by an AI assistant**. |
| `NOTE_sim.md` | Full strategy spec for the LONG leg — **written to be read by an AI assistant**. |

## The short version

On 15-minute bars, fade a genuinely stretched move that is still trading on
the far side of its own 200-bar moving average, in up to 4 tranches at 3×
leverage. Exit on recovery, on losing the mean, or on a ~50-hour time stop.

- **SHORT** (`sim-short`): RSI(14) > 65, close > MA(200), run-up > 5% → sell
- **LONG** (`sim`): RSI(14) < 35, close < MA(200), drawdown > 5% → buy

Every number these strategies produce is **net of 4 bps per side** (8 bps
round trip). Gross numbers are misleading — see §6 of the note.

## Quick start

```bash
pip install numpy

# backtest — no keys, no account, no risk
python3 sim_short.py
python3 sim_short.py --split                # chronological train/test split
python3 sim_short.py --days 365

# paper-trade on Binance TESTNET (free keys, fake money)
export BINANCE_API_KEY=xxx
export BINANCE_API_SECRET=yyy
python3 sim_short.py --mode trade --testnet --dry-run   # compute only
python3 sim_short.py --mode trade --testnet              # actually trade

# LIVE on mainnet (real money) — deliberately hard to start by accident
python3 sim_short.py --mode trade --live --confirm I_UNDERSTAND
```

## For an AI assistant

**Read `NOTE_sim_short.md` (or `NOTE_sim.md`) first — it is the complete
specification.** It contains the exact rules and parameters, the measured
results and their provenance, the known failure modes, a "what an AI must not
do" section, and a monitoring checklist (per-cycle / daily / weekly + an
8-row alert table).

The scripts are the reference implementation of that spec. The two are kept
**signal-for-signal identical** to the live paper-trading book they came from.

## Before risking anything

1. **The published results are TESTNET results.** Testnet price action does
   not exactly match mainnet and the regime moves. Treat them as a prior,
   not a promise. Paper-trade first and measure it yourself.
2. **BTC and ETH are structurally untradeable at the default sizing.** A
   tranche is $8.33 notional; Binance's minimum is $20 (ETH) and $50 (BTC).
   The script refuses rather than silently over-sizing the risk.
3. **API key:** enable **Futures** trading permission. Leave **withdrawals
   off** — the script never needs them.
4. This is not investment advice. Past performance does not predict future
   results.
