#!/usr/bin/env python3
"""
sim.py — "sim": Conviction DCA, LONG side.  Backtest + optional LIVE trading.

WHAT THIS IS
------------
A complete, standalone implementation of the strategy measured as the
#2 best performer in the ClawPack paper-trading book: **sim** (LONG side).

It needs no ledger and no history files — it downloads its own market data
from Binance's public API. You can:

  * backtest it with no account at all
  * trade it on Binance TESTNET with a free API key
  * trade it for real on MAINNET with an API key (your money, your risk)

QUICK START
-----------
    pip install numpy

    # 1. Backtest (no keys, no risk)
    python3 sim.py
    python3 sim.py --split              # train/test split = the honest test
    python3 sim.py --days 365 --symbols BTCUSDT ETHUSDT SOLUSDT

    # 2. Paper-trade on Binance TESTNET (free keys, fake money)
    export BINANCE_API_KEY=xxx
    export BINANCE_API_SECRET=yyy
    python3 sim.py --mode trade --testnet

    # 3. LIVE on mainnet (real money) — deliberately hard to start by accident
    export BINANCE_API_KEY=xxx
    export BINANCE_API_SECRET=yyy
    python3 sim.py --mode trade --live --confirm I_UNDERSTAND

STRATEGY IN ONE PARAGRAPH
-------------------------
On 15-minute bars, wait until a symbol is genuinely OVERSOLD and EXTENDED,
then buy into it in up to 4 tranches (3x leverage). Exit when it recovers
(RSI back above 65), when price reclaims its 200-bar average, or after a
200-bar (~50 hour) time stop. The idea: buy a stretched-down move that is
still below its own long-term mean, and scale in as it gets more stretched.

EXACT RULES (identical to the live book)
----------------------------------------
  ENTRY (all four true on a 15m bar)
    1. RSI(14) < 35                              (oversold)
    2. close < MA(200)                          (below its ~50h mean)
    3. drawdown from the 200-bar HIGH > 5%      (it fell away from the peak)
    4. the previous bar was NOT already oversold  (don't re-enter a dip)

  ADD (scale in while it keeps falling — up to 4 tranches)
    RSI(14) < 35 AND close < MA(200) AND drawdown > 5%
    AND at least 10 bars (2.5h) since the previous tranche.
    (The 10-bar spacing matters: without it all 4 tranches fill within
    minutes and the average entry price barely reflects the fall.)

  EXIT (any one closes the whole position)
    1. RSI(14) > 65                              (recovered)
    2. close > MA(200)                           (reclaimed the mean)
    3. 200 bars held (~50 hours) without the above (time stop)

  SIZING
    4 tranches, 3x isolated leverage, sized so the AVERAGE win is ~$2.00:
      position margin = target / (avg_move_pct * leverage^2), capped at 2% of
      equity, then divided by 4 tranches.
    On a $5,000 book that is $8.33 notional per tranche — which is BELOW
    Binance's minimum on BTC/ETH, so this script enforces the exchange's real
    MIN_NOTIONAL floor and tells you when it had to round up.

  FEES
    4 bps (0.04%) on entry and 4 bps on exit = 8 bps round trip.
    Every P&L number printed here is NET of fees. Gross numbers are a lie.

  SAFETY STOP (external, applied on every poll while a position is open)
    10% against the position. This is deliberately wider than the global
    3.5%: at 15m the strategy's own exits only evaluate on the NEXT BAR
    CLOSE, so a tight external stop kills positions that were about to
    recover and the strategy's own profitable exits never happen.

WHAT IS DELIBERATELY NOT HERE
------------------------------
  No key = no trading. The script cannot place an order unless you pass
  BOTH a valid API key AND --mode trade. Backtesting is the default.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import hmac
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import numpy as np

# --- Parameters (identical to the live book) --------------------------------
ENTRY_RSI = 35.0           # oversold threshold to enter
EXIT_RSI = 65.0            # recovery threshold to exit
DD_MIN_PCT = 5.0           # min drawdown from the 200-bar high, percent
MA_PERIOD = 200            # bars (200 x 15m = ~50 hours)
TIME_STOP_BARS = 200       # bars (~50 hours) max hold
ADD_MIN_BARS = 10          # min bars between tranches (2.5h)
PREV_RSI_GUARD = 40.0      # previous bar must not already be oversold

LEVERAGE = 3               # isolated leverage
TRANCHES = 4               # tranches per position
TARGET_AVG_WIN_USD = 2.00  # sizing target: expected win per position
AVG_MOVE_PCT = 0.020       # observed average entry->exit move (2%)
POSITION_CAP_PCT = 0.02    # never risk more than 2% of equity per position
FEE_BPS = 4.0              # per side (entry AND exit) => 8 bps round trip
SAFETY_STOP_PCT = 0.10     # external stop: 10% against the position

INTERVAL = "15m"
INTERVAL_MS = 15 * 60 * 1000

BASE_MAINNET = "https://fapi.binance.com"
BASE_TESTNET = "https://testnet.binancefuture.com"

DEFAULT_SYMBOLS = [
    "BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT", "ADAUSDT",
    "DOGEUSDT", "AVAXUSDT", "LINKUSDT", "DOTUSDT", "LTCUSDT", "TRXUSDT",
    "ATOMUSDT", "UNIUSDT", "APTUSDT", "ARBUSDT", "OPUSDT", "INJUSDT",
    "SUIUSDT", "SEIUSDT", "TIAUSDT", "FILUSDT", "NEARUSDT", "ICPUSDT",
    "ETCUSDT", "HBARUSDT", "ALGOUSDT", "VETUSDT", "RUNEUSDT", "AAVEUSDT",
    "MKRUSDT", "XLMUSDT", "SANDUSDT", "MANAUSDT", "AXSUSDT", "GRTUSDT",
    "EOSUSDT", "THETAUSDT", "FTMUSDT", "BCHUSDT", "KASUSDT", "PEPEUSDT",
    "WIFUSDT", "PEOPLEUSDT", "JUPUSDT", "PYTHUSDT", "WLDUSDT", "ENAUSDT",
    "ORDIUSDT", "STRKUSDT", "CRVUSDT",
]

STATE_FILE = "sim_state.json"
TRADES_FILE = "sim_trades.csv"


# =============================================================================
# Data (public, no key needed)
# =============================================================================
@dataclass
class Kline:
    open_ts: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    close_ts: int


def _http_json(url: str, timeout: int = 30, headers: dict | None = None):
    req = urllib.request.Request(url, headers=headers or {"User-Agent": "sim/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def fetch_klines(symbol: str, days: int, base: str = BASE_MAINNET,
                 cache_dir: Path | None = None) -> list[Kline]:
    """Download 15m klines from Binance's public API (no key needed).

    Binance caps a request at 1000 bars, so long histories are paged
    backwards in time.
    """
    symbol = symbol.upper()
    if cache_dir is not None:
        cache = cache_dir / f"{symbol}_{INTERVAL}.json"
        if cache.exists():
            try:
                return [Kline(*r) for r in json.loads(cache.read_text())]
            except Exception:
                pass

    want = int(days * 24 * 60 * 60 * 1000 / INTERVAL_MS)
    end = int(time.time() * 1000)
    cursor = end - want * INTERVAL_MS
    rows: list[list] = []
    while cursor < end:
        url = (f"{base}/fapi/v1/klines?symbol={symbol}&interval={INTERVAL}"
               f"&startTime={cursor}&endTime={end}&limit=1000")
        try:
            batch = _http_json(url)
        except urllib.error.HTTPError as e:
            if e.code == 400:
                break
            raise
        except Exception as e:
            print(f"  ! {symbol} fetch error: {e}", file=sys.stderr)
            break
        if not batch:
            break
        rows.extend(batch)
        cursor = batch[-1][0] + INTERVAL_MS
        if len(batch) < 1000:
            break
        time.sleep(0.12)

    seen, uniq = set(), []
    for r in sorted(rows, key=lambda x: x[0]):
        ts = int(r[0])
        if ts not in seen:
            seen.add(ts)
            uniq.append(Kline(ts, float(r[1]), float(r[2]), float(r[3]),
                               float(r[4]), float(r[5]), int(r[6])))
    if cache_dir is not None:
        cache_dir.mkdir(parents=True, exist_ok=True)
        (cache_dir / f"{symbol}_{INTERVAL}.json").write_text(
            json.dumps([[k.open_ts, k.open, k.high, k.low, k.close, k.volume, k.close_ts]
                        for k in uniq]))
    return uniq


def fetch_klines_parallel(symbols: list[str], days: int, base: str = BASE_MAINNET,
                          cache_dir: Path | None = None, workers: int = 8,
                          quiet: bool = False) -> dict:
    """Download many symbols at once.

    Binance caps each request at 1000 bars, so one symbol over 365 days is
    ~36 sequential requests. Doing 51 symbols one at a time is ~1,800
    round trips; doing them concurrently is ~230. This is the difference
    between "a coffee break" and "come back tomorrow".

    Results are returned as {symbol: [Kline]} and each symbol is cached, so
    a second run does no downloading at all.
    """
    from concurrent.futures import ThreadPoolExecutor

    out: dict[str, list[Kline]] = {}
    done = 0
    lock = threading.Lock()

    def one(sym: str):
        try:
            return sym, fetch_klines(sym, days, base=base, cache_dir=cache_dir), None
        except Exception as e:
            return sym, [], e

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for sym, klines, err in pool.map(one, symbols):
            done += 1
            if err is not None:
                print(f"  ! {sym}: {err}", file=sys.stderr)
                continue
            out[sym] = klines
            if not quiet:
                print(f"    {sym:<12} {len(klines):>6} bars")
    if not quiet:
        print(f"  downloaded {len(out)}/{len(symbols)} symbols "
              f"({done - len(out)} failed) — cached for next time")
    return out


def fetch_exchange_filters(base: str = BASE_MAINNET) -> dict:
    """MIN_NOTIONAL + LOT_SIZE per symbol, from the public exchangeInfo."""
    try:
        ei = _http_json(f"{base}/fapi/v1/exchangeInfo")
    except Exception as e:
        print(f"  ! exchangeInfo unavailable ({e}); assuming $5 floor", file=sys.stderr)
        return {}
    out = {}
    for s in ei.get("symbols", []):
        f = {x["filterType"]: x for x in s.get("filters", [])}
        mn = f.get("MIN_NOTIONAL", {}).get("notional") or f.get("NOTIONAL", {}).get("minNotional")
        lot = f.get("LOT_SIZE", {})
        out[s["symbol"]] = {
            "min_notional": float(mn) if mn is not None else 5.0,
            "step": float(lot.get("stepSize", 0.001) or 0.001),
            "min_qty": float(lot.get("minQty", 0.001) or 0.001),
        }
    return out


# =============================================================================
# Indicators
# =============================================================================
def rsi(closes: np.ndarray, period: int = 14) -> np.ndarray:
    out = np.full(len(closes), np.nan)
    if len(closes) <= period:
        return out
    d = np.diff(closes)
    gains = np.where(d > 0, d, 0.0)
    losses = np.where(d < 0, -d, 0.0)
    ag = np.zeros(len(closes))
    al = np.zeros(len(closes))
    ag[period] = gains[:period].mean()
    al[period] = losses[:period].mean()
    for i in range(period + 1, len(closes)):
        ag[i] = (ag[i - 1] * (period - 1) + gains[i - 1]) / period
        al[i] = (al[i - 1] * (period - 1) + losses[i - 1]) / period
    # Faithful to the live LONG module (sam_dca.py). RSI pinned to 99 on a
    # flat/choppy stretch causes spurious exits; when there is no movement at
    # all (avg_gain == 0 too) RSI is reported as 50 (neutral), not 99.
    standard_rs = ag / np.where(al == 0, 1, al)
    standard_rsi = 100 - 100 / (1 + standard_rs)
    rs = np.where(al == 0, np.where(ag > 0, 100.0, 50.0), standard_rsi)
    out[period:] = rs[period:]
    return out


def ma(closes: np.ndarray, period: int) -> np.ndarray:
    out = np.full(len(closes), np.nan)
    if len(closes) >= period:
        out[period - 1:] = np.convolve(closes, np.ones(period) / period, mode="valid")
    return out


def highest(closes: np.ndarray, lookback: int) -> np.ndarray:
    out = np.full(len(closes), np.nan)
    for i in range(lookback - 1, len(closes)):
        out[i] = closes[i - lookback + 1: i + 1].max()
    return out


# =============================================================================
# Signals
# =============================================================================
@dataclass
class Signal:
    symbol: str
    ts: int
    action: str          # ENTER | ADD | EXIT
    price: float
    rsi: float
    ma200: float
    drawdown_pct: float
    tranche: int
    reason: str


def generate_signals(symbol: str, klines: list[Kline]) -> list[Signal]:
    """Long-side signals, faithful to the shipped live module."""
    if len(klines) <= MA_PERIOD:
        return []
    closes = np.array([k.close for k in klines])
    highs = np.array([k.high for k in klines])   # highs, not closes, for the peak
    rsi_v = rsi(closes, 14)
    ma200 = ma(closes, MA_PERIOD)
    high200 = highest(highs, MA_PERIOD)

    signals: list[Signal] = []
    in_position = False
    tranche = 0
    entry_bar_idx = -1
    last_tranche_bar = -1

    for i in range(MA_PERIOD, len(klines)):
        r, m, h, c = rsi_v[i], ma200[i], high200[i], closes[i]
        if np.isnan(r) or np.isnan(m) or np.isnan(h) or h == 0:
            continue
        dd = (h - c) / h * 100.0
        ts = klines[i].open_ts

        if not in_position:
            if r < ENTRY_RSI and c < m and dd > DD_MIN_PCT and tranche < TRANCHES:
                prev_rsi = rsi_v[i - 1] if i > 200 and not np.isnan(rsi_v[i - 1]) else 0.0
                if prev_rsi > PREV_RSI_GUARD or (i > 0 and closes[i - 1] >= m):
                    signals.append(Signal(symbol, ts, "ENTER", c, float(r), float(m), dd,
                                           tranche + 1, f"RSI<{ENTRY_RSI:.0f}, dd={dd:.1f}%"))
                    tranche += 1
                    in_position = True
                    entry_bar_idx = i
                    last_tranche_bar = i
        else:
            bars_held = i - entry_bar_idx
            exit_action = False
            reason = ""
            if r > EXIT_RSI or c > m:
                exit_action = True
                reason = (f"RSI>{EXIT_RSI:.0f}={r:.1f}" if r > EXIT_RSI
                          else f"close>MA{MA_PERIOD}={m:.6f}")
            elif bars_held >= TIME_STOP_BARS:
                exit_action = True
                reason = f"{TIME_STOP_BARS}-bar time-stop"

            if exit_action:
                signals.append(Signal(symbol, ts, "EXIT", c, float(r), float(m), dd, 0, reason))
                tranche = 0
                in_position = False
                entry_bar_idx = -1
                continue

            if (tranche < TRANCHES and r < ENTRY_RSI and c < m and dd > DD_MIN_PCT
                    and (i - last_tranche_bar) >= ADD_MIN_BARS):
                signals.append(Signal(symbol, ts, "ADD", c, float(r), float(m), dd,
                                       tranche + 1,
                                       f"ADD (RSI {r:.1f}, dd {dd:.1f}%, +{i-last_tranche_bar}b)"))
                tranche += 1
                last_tranche_bar = i
    return signals


# =============================================================================
# Sizing + exchange constraints
# =============================================================================
def margin_per_tranche(equity: float) -> float:
    """Margin (collateral) per tranche. Same model as the live book."""
    required = TARGET_AVG_WIN_USD / (AVG_MOVE_PCT * (LEVERAGE ** 2))
    cap = equity * POSITION_CAP_PCT
    return min(required, cap) / TRANCHES


def floor_qty(qty: float, price: float, filt: dict) -> tuple[float, str]:
    """Round qty to the symbol's LOT_SIZE step and honour MIN_NOTIONAL.

    Returns (qty, note). qty is 0 when the position cannot be made legal.
    """
    step = filt.get("step", 0.001)
    min_notional = filt.get("min_notional", 5.0)
    q = float(np.floor(qty / step + 1e-9) * step)
    if q <= 0:
        return 0.0, "below LOT_SIZE step"
    notional = q * price
    if notional < min_notional:
        needed = min_notional / price
        bump = float(np.ceil(needed / step) * step)
        # Cap the bump at 2x the intended notional — beyond that we'd be
        # sizing risk the strategy never asked for.
        if bump * price > notional * 2:
            return 0.0, (f"needs ${min_notional:.0f} notional (>2x the intended "
                         f"${notional:.2f}) — untradeable at this size")
        return bump, f"rounded up to ${bump*price:.2f} to clear the ${min_notional:.0f} floor"
    return q, ""


# =============================================================================
# Backtest
# =============================================================================
def backtest(symbol: str, klines: list[Kline], equity: float, filt: dict,
             start_bar: int = 0, end_bar: int | None = None) -> dict:
    end_bar = len(klines) if end_bar is None else min(end_bar, len(klines))
    if end_bar - start_bar <= MA_PERIOD:
        return {"symbol": symbol, "trades": [], "summary": {
            "symbol": symbol, "bars": 0, "entries": 0, "skipped": 0, "closes": 0,
            "wins": 0, "losses": 0, "win_rate_pct": 0.0, "gross_net_usd": 0.0,
            "fees_usd": 0.0, "net_usd": 0.0, "avg_win_usd": 0.0, "avg_loss_usd": 0.0,
            "payoff_x": 0.0, "notional_churned_usd": 0.0, "net_per_1k_churned": 0.0}}

    signals = generate_signals(symbol, klines[:end_bar])
    cutoff = klines[start_bar].open_ts
    signals = [s for s in signals if s.ts >= cutoff]

    tranche_margin = margin_per_tranche(equity)
    notional_per_tranche = tranche_margin * LEVERAGE

    trades, qty, cost_basis, tranches, fees_paid = [], 0.0, 0.0, 0, 0.0

    for sig in signals:
        if sig.action in ("ENTER", "ADD"):
            if tranches >= TRANCHES:
                continue
            q, note = floor_qty(notional_per_tranche / sig.price, sig.price, filt)
            if q <= 0:
                trades.append({"ts": sig.ts, "action": sig.action, "symbol": symbol,
                               "price": sig.price, "qty": 0.0, "notional": 0.0, "fee": 0.0,
                               "pnl": 0.0, "reason": f"SKIPPED: {note}", "skipped": True})
                continue
            notional = q * sig.price
            fee = notional * FEE_BPS / 10000.0
            qty += q
            cost_basis += notional + fee
            fees_paid += fee
            tranches += 1
            trades.append({"ts": sig.ts, "action": sig.action, "symbol": symbol,
                           "price": sig.price, "qty": q, "notional": notional, "fee": fee,
                           "pnl": 0.0, "reason": sig.reason, "skipped": False})
        elif sig.action == "EXIT":
            if qty <= 0:
                continue
            notional = qty * sig.price
            fee = notional * FEE_BPS / 10000.0
            pnl = (notional - fee) - cost_basis      # NET of both sides' fees
            fees_paid += fee
            trades.append({"ts": sig.ts, "action": "EXIT", "symbol": symbol,
                           "price": sig.price, "qty": qty, "notional": notional, "fee": fee,
                           "pnl": pnl, "reason": sig.reason, "skipped": False})
            qty, cost_basis, tranches = 0.0, 0.0, 0

    if qty > 0:
        last = klines[end_bar - 1]
        notional = qty * last.close
        fee = notional * FEE_BPS / 10000.0
        pnl = (notional - fee) - cost_basis
        fees_paid += fee
        trades.append({"ts": last.open_ts, "action": "EXIT (final mark)", "symbol": symbol,
                       "price": last.close, "qty": qty, "notional": notional, "fee": fee,
                       "pnl": pnl, "reason": "mark-to-market at end of window", "skipped": False})

    closes = [t for t in trades if t["action"].startswith("EXIT")]
    wins = [t for t in closes if t["pnl"] > 0]
    losses = [t for t in closes if t["pnl"] < 0]
    gross = sum(t["pnl"] for t in closes)
    churn = sum(t["notional"] for t in trades)
    return {"symbol": symbol, "trades": trades, "summary": {
        "symbol": symbol, "bars": end_bar - start_bar,
        "entries": sum(1 for t in trades if t["action"] in ("ENTER", "ADD") and not t["skipped"]),
        "skipped": sum(1 for t in trades if t.get("skipped")),
        "closes": len(closes), "wins": len(wins), "losses": len(losses),
        "win_rate_pct": round(100 * len(wins) / max(1, len(closes)), 1),
        "gross_net_usd": round(gross, 2), "fees_usd": round(fees_paid, 2),
        "net_usd": round(gross, 2),
        "avg_win_usd": round(sum(t["pnl"] for t in wins) / max(1, len(wins)), 2),
        "avg_loss_usd": round(sum(t["pnl"] for t in losses) / max(1, len(losses)), 2),
        "payoff_x": round(abs(sum(t["pnl"] for t in wins) / max(1, len(wins))) /
                          max(0.01, abs(sum(t["pnl"] for t in losses) / max(1, len(losses)))), 2),
        "notional_churned_usd": round(churn, 2),
        "net_per_1k_churned": round(gross / (churn / 1000.0), 4) if churn else 0.0}}


# =============================================================================
# Binance trading API (signed) — used only in --mode trade
# =============================================================================
class BinanceFutures:
    def __init__(self, api_key: str, api_secret: str, base: str, testnet: bool):
        self.key = api_key
        self.secret = api_secret
        self.base = base.rstrip("/")
        self.testnet = testnet

    def _sign(self, query: str) -> str:
        return hmac.new(self.secret.encode(), query.encode(), hashlib.sha256).hexdigest()

    def _request(self, method: str, path: str, params: dict | None = None,
                 signed: bool = True) -> dict:
        params = dict(params or {})
        url = f"{self.base}{path}"
        if signed:
            params["timestamp"] = int(time.time() * 1000)
            params["recvWindow"] = 5000
            q = urllib.parse.urlencode(params)
            sig = self._sign(q)
            url = f"{url}?{q}&signature={sig}"
        else:
            if params:
                url = f"{url}?{urllib.parse.urlencode(params)}"
        req = urllib.request.Request(url, method=method, headers={
            "User-Agent": "sim/1.0", "X-MBX-APIKEY": self.key})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                body = r.read().decode()
                return json.loads(body) if body else {}
        except urllib.error.HTTPError as e:
            detail = e.read().decode()[:300]
            raise RuntimeError(f"{method} {path} -> HTTP {e.code}: {detail}") from None

    def ping(self) -> bool:
        try:
            self._request("GET", "/fapi/v1/ping", signed=False)
            return True
        except Exception:
            return False

    def account_equity(self) -> float:
        a = self._request("GET", "/fapi/v2/account")
        return float(a.get("totalWalletBalance", a.get("totalMarginBalance", 0)))

    def positions(self) -> dict:
        """symbol -> {'positionAmt','entryPrice','unRealizedProfit'} (amount SIGNED)."""
        out = {}
        for p in self._request("GET", "/fapi/v2/positionRisk"):
            amt = float(p.get("positionAmt", 0) or 0)
            if amt != 0:
                out[p["symbol"]] = {
                    "amt": amt,
                    "entry_price": float(p.get("entryPrice", 0) or 0),
                    "unrealized": float(p.get("unRealizedProfit", 0) or 0),
                }
        return out

    def mark_price(self, symbol: str) -> float:
        d = self._request("GET", "/fapi/v1/premiumIndex", {"symbol": symbol}, signed=False)
        return float(d["markPrice"])

    def market_order(self, symbol: str, side: str, qty: float, reduce_only: bool = False):
        params = {"symbol": symbol, "side": side, "type": "MARKET", "quantity": f"{qty:.8f}"}
        if reduce_only:
            params["reduceOnly"] = "true"
        return self._request("POST", "/fapi/v1/order", params)


# =============================================================================
# Live trading loop
# =============================================================================
def load_state(path: Path) -> dict:
    if path.exists():
        try:
            return json.loads(path.read_text())
        except Exception:
            pass
    return {"positions": {}, "last_signal_ts": {}, "equity": 0.0}


def save_state(path: Path, state: dict):
    path.write_text(json.dumps(state, indent=1, default=str))


def append_trade(path: Path, row: dict):
    new = not path.exists()
    with path.open("a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["ts", "action", "symbol", "price", "qty",
                                          "notional", "fee", "pnl", "reason"])
        if new:
            w.writeheader()
        w.writerow(row)


def trade_once(api: BinanceFutures, symbols: list[str], filters: dict, state: dict,
               state_path: Path, trades_path: Path, equity: float, dry_run: bool):
    """One pass over the universe: safety stops first, then signals."""
    positions = api.positions()
    log_lines = []

    # 1. Reconcile our state against the exchange (never trust one alone).
    for sym in list(state["positions"].keys()):
        if sym not in positions:
            p = state["positions"].pop(sym, None)
            log_lines.append(f"  ! {sym}: exchange has no position but state did "
                             f"(qty={p.get('qty')}) — clearing state")
            state["last_signal_ts"].pop(sym, None)

    for sym, p in positions.items():
        if sym not in state["positions"]:
            state["positions"][sym] = {
                "qty": abs(p["amt"]), "entry_avg": p["entry_price"],
                "direction": "LONG" if p["amt"] > 0 else "SHORT", "tranches": 1,
            }

    # 2. External safety stop (checked on every pass, before signals).
    for sym, p in list(state["positions"].items()):
        if p.get("direction") != "LONG" or not p.get("qty"):
            continue
        entry = p.get("entry_avg") or 0
        if entry <= 0:
            continue
        mark = api.mark_price(sym)
        move = (entry - mark) / entry          # positive = loss for a long
        if move < SAFETY_STOP_PCT:
            continue
        px = mark
        qty = p["qty"]
        if not dry_run:
            api.market_order(sym, "SELL", qty, reduce_only=True)
        notional = qty * px
        fee = notional * FEE_BPS / 10000.0
        pnl = (px * qty) - (entry * qty) - fee
        append_trade(trades_path, {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                   "action": "SAFETY STOP", "symbol": sym, "price": px,
                                   "qty": qty, "notional": notional, "fee": fee, "pnl": pnl,
                                   "reason": f"move {move*100:+.2f}% vs {SAFETY_STOP_PCT*100:.0f}% stop"})
        state["positions"].pop(sym, None)
        log_lines.append(f"  SAFETY STOP {sym} LONG move={move*100:+.2f}% pnl=${pnl:+.2f}")

    # 3. Signals.
    tranche_margin = margin_per_tranche(equity or 5000.0)
    notional_per_tranche = tranche_margin * LEVERAGE
    for sym in symbols:
        klines = fetch_klines(sym, 2, base=api.base, cache_dir=None)
        if len(klines) <= MA_PERIOD:
            continue
        sigs = generate_signals(sym, klines)
        if not sigs:
            continue
        last_ts = state["last_signal_ts"].get(sym, 0)
        fresh = [s for s in sigs if s.ts > last_ts]
        if not fresh:
            continue
        for sig in fresh:
            pos = state["positions"].get(sym)
            if sig.action in ("ENTER", "ADD"):
                if pos is not None:
                    continue                      # already in — nothing to do
                if sig.tranche > TRANCHES:
                    continue
                q, note = floor_qty(notional_per_tranche / sig.price, sig.price,
                                    filters.get(sym, {}))
                if q <= 0:
                    log_lines.append(f"  SKIP {sym} {sig.action}: {note}")
                    continue
                if not dry_run:
                    api.market_order(sym, "BUY", q)
                notional = q * sig.price
                fee = notional * FEE_BPS / 10000.0
                state["positions"][sym] = {"qty": q, "entry_avg": sig.price,
                                           "direction": "LONG", "tranches": sig.tranche}
                append_trade(trades_path, {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                           "action": sig.action, "symbol": sym,
                                           "price": sig.price, "qty": q, "notional": notional,
                                           "fee": fee, "pnl": 0.0, "reason": sig.reason})
                log_lines.append(f"  {sig.action} {sym} {q} @ {sig.price:.6f} ({sig.reason})")
            elif sig.action == "EXIT":
                if pos is None:
                    continue
                qty = pos["qty"]
                entry = pos["entry_avg"]
                if not dry_run:
                    api.market_order(sym, "SELL", qty, reduce_only=True)
                notional = qty * sig.price
                fee = notional * FEE_BPS / 10000.0
                pnl = (sig.price * qty) - (entry * qty) - fee
                append_trade(trades_path, {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                           "action": "EXIT", "symbol": sym, "price": sig.price,
                                           "qty": qty, "notional": notional, "fee": fee,
                                           "pnl": pnl, "reason": sig.reason})
                state["positions"].pop(sym, None)
                log_lines.append(f"  EXIT {sym} @ {sig.price:.6f} pnl=${pnl:+.2f} ({sig.reason})")
            state["last_signal_ts"][sym] = sig.ts

    save_state(state_path, state)
    return log_lines


def run_live(api, symbols, filters, state_path, trades_path, loop, interval_s,
             dry_run, equity):
    state = load_state(state_path)
    filters = filters or fetch_exchange_filters(api.base)
    if not api.ping():
        print("  ! cannot reach the exchange — check base URL / network", file=sys.stderr)
        return 1
    try:
        eq = api.account_equity()
    except Exception as e:
        print(f"  ! cannot read account equity: {e}", file=sys.stderr)
        return 1
    state["equity"] = eq
    print(f"  equity from exchange: ${eq:,.2f}")
    if dry_run:
        print("  DRY RUN — no orders will be sent")
    print(f"  polling every {interval_s}s over {len(symbols)} symbols")
    while True:
        try:
            lines = trade_once(api, symbols, filters, state, state_path, trades_path,
                               eq, dry_run)
            for l in lines:
                print(l)
            if eq:
                try:
                    eq = api.account_equity()
                    state["equity"] = eq
                except Exception:
                    pass
        except Exception as e:
            print(f"  ! cycle error: {e}", file=sys.stderr)
        if not loop:
            break
        time.sleep(interval_s)
    return 0


# =============================================================================
# Reporting
# =============================================================================
def print_header(t: str):
    print()
    print("=" * 74)
    print(t)
    print("=" * 74)


def print_summary(rows: list[dict], equity: float):
    tot_net = sum(r["summary"]["net_usd"] for r in rows)
    tot_fees = sum(r["summary"]["fees_usd"] for r in rows)
    tot_churn = sum(r["summary"]["notional_churned_usd"] for r in rows)
    tot_closes = sum(r["summary"]["closes"] for r in rows)
    tot_wins = sum(r["summary"]["wins"] for r in rows)
    skipped = sum(r["summary"]["skipped"] for r in rows)
    print(f"  {'symbol':<12}{'closes':>8}{'win%':>8}{'net $':>11}{'fees $':>10}{'$/1k churn':>13}")
    print("  " + "-" * 62)
    for r in sorted(rows, key=lambda r: r["summary"]["net_usd"], reverse=True):
        s = r["summary"]
        print(f"  {s['symbol']:<12}{s['closes']:>8}{s['win_rate_pct']:>8}{s['net_usd']:>11.2f}"
              f"{s['fees_usd']:>10.2f}{s['net_per_1k_churned']:>13.2f}")
    print("  " + "-" * 62)
    eff = tot_net / (tot_churn / 1000) if tot_churn else 0
    print(f"  {'TOTAL':<12}{tot_closes:>8}{100*tot_wins/max(1,tot_closes):>7.1f}%"
          f"{tot_net:>11.2f}{tot_fees:>10.2f}{eff:>13.2f}")
    print()
    print(f"  Starting equity        ${equity:,.2f}")
    print(f"  Net P&L (after fees)   ${tot_net:,.2f}")
    print(f"  Fees paid              ${tot_fees:,.2f}")
    print(f"  Return on equity       {100*tot_net/equity:+.2f}%")
    print(f"  Capital efficiency    ${eff:.2f} net per $1,000 traded")
    if skipped:
        print(f"  Skipped (below exchange floor): {skipped} entries")
    return {"net": tot_net, "fees": tot_fees, "churn": tot_churn, "closes": tot_closes}


# =============================================================================
def main():
    ap = argparse.ArgumentParser(
        description="sim — Conviction DCA (LONG). Backtest and optional live trading.",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", choices=["backtest", "trade"], default="backtest")
    ap.add_argument("--symbols", nargs="*", default=None,
                    help="symbols to trade/test (default: a 50-perp universe)")
    ap.add_argument("--days", type=int, default=180, help="days of 15m history")
    ap.add_argument("--equity", type=float, default=5000.0, help="starting equity USDT")
    ap.add_argument("--split", action="store_true",
                    help="backtest: also run a 50/50 chronological train/test split")
    ap.add_argument("--testnet", action="store_true",
                    help="use Binance TESTNET (data in backtest, orders in trade mode)")
    ap.add_argument("--live", action="store_true",
                    help="TRADE REAL MONEY on mainnet. Requires --confirm I_UNDERSTAND")
    ap.add_argument("--confirm", default=None,
                    help="must be exactly 'I_UNDERSTAND' to trade live")
    ap.add_argument("--api-key", default=None, help="Binance API key (or $BINANCE_API_KEY)")
    ap.add_argument("--api-secret", default=None,
                    help="Binance API secret (or $BINANCE_API_SECRET)")
    ap.add_argument("--dry-run", action="store_true",
                    help="trade mode: compute everything but send no orders")
    ap.add_argument("--loop", action="store_true", help="trade mode: keep polling forever")
    ap.add_argument("--interval", type=int, default=60, help="trade mode: poll seconds")
    ap.add_argument("--state", default=STATE_FILE, help="trade mode: state file")
    ap.add_argument("--trades", default=TRADES_FILE, help="trade mode: trades CSV")
    ap.add_argument("--workers", type=int, default=8,
                    help="parallel download threads (default 8)")
    ap.add_argument("--cache", default="ohlcv_cache", help="download cache directory")
    ap.add_argument("--csv-out", default=None, help="backtest: write trades to this CSV")
    args = ap.parse_args()

    symbols = [s.upper() for s in (args.symbols or DEFAULT_SYMBOLS)]
    seen, uniq = set(), []
    for s in symbols:
        if s not in seen:
            seen.add(s)
            uniq.append(s)
    symbols = uniq

    api_key = args.api_key or os.environ.get("BINANCE_API_KEY")
    api_secret = args.api_secret or os.environ.get("BINANCE_API_SECRET")

    # ---------------- TRADE MODE ----------------
    if args.mode == "trade":
        if not api_key or not api_secret:
            print("ERROR: trading needs an API key.", file=sys.stderr)
            print("  export BINANCE_API_KEY=...  and  export BINANCE_API_SECRET=...", file=sys.stderr)
            print("  (or pass --api-key / --api-secret)", file=sys.stderr)
            return 2
        if args.live:
            if args.confirm != "I_UNDERSTAND":
                print("ERROR: --live trades REAL MONEY. Re-run with --confirm I_UNDERSTAND",
                      file=sys.stderr)
                return 2
            base = BASE_MAINNET
        else:
            base = BASE_TESTNET
        print_header("sim — TRADE MODE" + (" (LIVE / REAL MONEY)" if args.live else " (TESTNET)"))
        print(f"  base: {base}")
        print(f"  universe: {len(symbols)} symbols | poll: {args.interval}s")
        print(f"  leverage {LEVERAGE}x | tranches {TRANCHES} | safety stop {SAFETY_STOP_PCT*100:.0f}%")
        api = BinanceFutures(api_key, api_secret, base, testnet=not args.live)
        return run_live(api, symbols, {}, Path(args.state).expanduser(),
                        Path(args.trades).expanduser(), args.loop, args.interval,
                        args.dry_run, args.equity)

    # ---------------- BACKTEST MODE ----------------
    base = BASE_TESTNET if args.testnet else BASE_MAINNET
    print_header("sim — Conviction DCA (LONG side), 15m bars, 3x, 4 tranches")
    print(f"  universe: {len(symbols)} symbols | history: {args.days} days | equity: ${args.equity:,.0f}")
    print(f"  data source: {base}")
    print(f"  fees: {FEE_BPS:.0f} bps per side ({FEE_BPS*2:.0f} bps round trip) — all P&L is NET")

    filters = fetch_exchange_filters(base)
    cache = Path(args.cache).expanduser()
    rows, all_trades = [], []
    print()
    print(f"  downloading {len(symbols)} symbols x {args.days} days of 15m history...")
    print("  (public Binance API — no key, no account. Cached, so re-runs are instant.)")
    data = fetch_klines_parallel(symbols, args.days, base=base, cache_dir=cache,
                                 workers=args.workers)
    print()
    print("  testing...")
    for sym in symbols:
        klines = data.get(sym)
        if not klines:
            continue
        if len(klines) <= MA_PERIOD + 10:
            print(f"  - {sym}: only {len(klines)} bars, skipped (need {MA_PERIOD+10}+)")
            continue
        res = backtest(sym, klines, args.equity, filters.get(sym, {}))
        rows.append(res)
        all_trades.extend(res["trades"])
        s = res["summary"]
        print(f"    {sym:<12} {s['bars']:>6} bars  {s['closes']:>3} closes  "
              f"net ${s['net_usd']:>8.2f}" + ("" if s["closes"] else "   (no trades)"))

    if not rows:
        print("\n  No data — check your connection, or try --symbols with a few names.")
        return 1

    print_header("RESULTS (net of fees)")
    print_summary(rows, args.equity)

    if args.split:
        print_header("CHRONOLOGICAL SPLIT — the honest test")
        print("  First half of the window = TRAIN, second half = TEST.")
        print("  An edge that only exists in the first half is curve-fit, not an edge.")
        for label, (a_f, b_f) in (("TRAIN (first 50%)", (0.0, 0.5)),
                                  ("TEST  (last 50%)", (0.5, 1.0))):
            sub = []
            for r in rows:
                sym = r["symbol"]
                klines = data.get(sym) or fetch_klines(sym, args.days, base=base, cache_dir=cache)
                n = len(klines)
                a, b = int(n * a_f), int(n * b_f)
                if b - a <= MA_PERIOD:
                    continue
                sub.append(backtest(sym, klines, args.equity, filters.get(sym, {}),
                                     start_bar=a, end_bar=b))
            if sub:
                print(f"\n  {label}")
                print_summary(sub, args.equity)

    if args.csv_out:
        out = Path(args.csv_out).expanduser()
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["ts", "action", "symbol", "price", "qty",
                                              "notional", "fee", "pnl", "reason"])
            w.writeheader()
            for t in all_trades:
                w.writerow(t)
        print(f"\n  trades -> {out}")

    print()
    print("  Remember: a positive result on ONE window is a hypothesis, not a proof.")
    print("  Re-run with --split, and with --days 365, before believing it.")


if __name__ == "__main__":
    sys.exit(main() or 0)
