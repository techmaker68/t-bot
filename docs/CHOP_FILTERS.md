# Chop Filters (per-strategy trend-quality entry gate)

**Status:** built 2026-12-17 · **default OFF** · demo / forward-test only — do not scale lots.
**Code:** [`strategies/chop_filter.py`](../strategies/chop_filter.py) · gate wired in [`strategies/base.py`](../strategies/base.py) `decide()`.

---

## What they are

A *chop filter* is an optional **entry gate**: when it's ON for a strategy, that strategy may
open a new trade **only while gold is genuinely trending**, and sits out when the market is
choppy/ranging. **Exits are never gated** — an open position is always allowed to close
normally (stop, lock, flip, target). On warm-up / insufficient history the gate **fails open**
(entry allowed), so it can never be stricter than "off".

The filters are faithful ports of two LuxAlgo indicators, measured on **completed M5 bars**
(no look-ahead → same maths live and in backtest). Each strategy is hard-wired to the ONE
gauge that helped it in research — the dashboard switch is a simple **ON / OFF**.

| Strategy (dashboard name) | Gauge used | Config flag | Turn on with |
|---|---|---|---|
| AI Channels Clustering (flip) | **RWI** | `CHOP_AICHAN` | "AI Channels — chop filter (RWI)" → ON |
| Elder Ratchet Ride (flip + lock) | **RWI** | `CHOP_ELDER` | "Elder — chop filter (RWI)" → ON |
| Mamba 1-min Breakout (5m bias) | **TQC** | `CHOP_MAMBA` | "Mamba — chop filter (TQC)" → ON |
| Basket Scalp — EMA Pullback SLOW (15m/5m) | **RWI** | `CHOP_PULLBACK_SLOW` | "EMA Pullback SLOW — chop filter (RWI)" → ON |

> **EMA Pullback SLOW caveat:** its +edge only appeared in a **single-leg** test (one trade per
> basket). To match it, also set **Basket legs = 1** (`max_trades`); as the default 4-leg basket it
> is untested with the gate.

Not wired: **ST-AI v3, ST-AI v2, Signal Forge** (already have their own trend/quality filters — the
gate *hurt* them) and the **FAST EMA-pullback** (the gate gave no benefit — still a loser under RWI
and TQC).

---

## Gauge 1 — RWI (Random Walk Index)

**Idea:** measure whether price has moved further over a lookback than a *random walk* of the
same volatility would be expected to. If it has, the market is trending; if not, it's noise.

**How it's computed** (at each M5 bar): for every lookback `n` from 8 to 64 bars,

```
highLeg(n) = (High_now − Low_n_ago)  / (ATR(n) · √n)
lowLeg(n)  = (High_n_ago − Low_now)  / (ATR(n) · √n)
```

`ATR(n)·√n` is the displacement a random walk of that volatility would produce. The filter
keeps the **maximum** leg across the whole 8–64 scan (the horizon where the move looks least
random) and compares it to the threshold:

```
trending  ⇔  max(RWI_high, RWI_low) ≥ CHOP_RWI_MIN      (default 1.0)
```

- **1.0** is the indicator's own default — "displaced further than a same-volatility random walk."
- **Higher** = stricter (fewer, cleaner trends).

## Gauge 2 — TQC (Trend-quality Composite)

**Idea:** blend five independent trend measures into one 0–100 score — any single one is
noisy, but the vote of five is robust. Used for Mamba because breakouts only pay off in a
genuine trend.

**The five components** (each scored 0–100, then averaged and EMA(3)-smoothed):

1. **RAVI** — MA-spread (SMA7 vs SMA65), percentile-ranked → trend *strength*.
2. **Efficiency Ratio (Kaufman, 14)** — net move ÷ total bar-to-bar travel → *noise* (1 = straight line).
3. **Directional consistency (14)** — how one-sided the up/down closes are → *direction*.
4. **R² (14)** — squared correlation of price vs time → *smoothness* of the trendline.
5. **Vol-adjusted slope** — regression slope ÷ ATR, percentile-ranked → *drift above the noise floor*.

```
trending  ⇔  composite score ≥ CHOP_TQC_MIN            (default 55, the "high-quality tier")
```

- **55** is the validated high-quality cutoff for gold M5.
- **Higher** = stricter.

> Note: R² *on its own* is a poor gate (≈ coin-flip at the proper 95% statistical cutoff). It's
> only useful as one of TQC's five ingredients — which is why we use the composite, not raw R².

---

## Settings

Per-strategy on/off (Config tab, default **OFF** / `False`):

| Flag | Meaning |
|---|---|
| `CHOP_AICHAN` | AI Channels chop filter (RWI) on/off |
| `CHOP_ELDER` | Elder chop filter (RWI) on/off |
| `CHOP_MAMBA` | Mamba chop filter (TQC) on/off |

Shared thresholds (apply to whichever strategies are ON):

| Knob | Default | Range | Effect |
|---|---|---|---|
| `CHOP_RWI_MIN` | 1.0 | 0.1–5.0 | RWI trend cutoff; higher = stricter |
| `CHOP_TQC_MIN` | 55 | 0–100 | TQC score cutoff; higher = stricter |

All five are live-editable from the dashboard (no restart needed to change a value once the
module is loaded). When a gate blocks an entry, the instance's **Last action** shows
`chop filter (RWI): ranging` (or `TQC`).

---

## Why these pairings (120-day real-tick research)

Per-strategy test over ~120 days of real Exness ticks, each strategy run no-gate vs gated:

| Strategy | No gate | With its gauge | Result |
|---|---|---|---|
| **AI Channels + RWI** | +$468 · PF 1.12 · DD −$508 | +$441 · PF 1.16 · DD −$228 | keeps ~94% of profit, **~½ the drawdown**, fixes the Oct chop |
| **Mamba + TQC** | −$77 · PF 0.95 · DD −$305 | +$89 · PF 1.28 · DD −$88 | **net loser → net winner** |
| **Elder + RWI** | +$708 · PF 1.12 · DD −$333 | +$548 · PF 1.16 · DD −$173 | risk-adjusted: PF up, **DD ~½**, costs ~23% of profit |
| **EMA Pullback SLOW + RWI** *(single-leg)* | −$55 · PF 0.97 · DD −$201 | +$82 · PF 1.06 · DD −$133 | **near-breakeven → +**, both halves positive (thin: ~$0.68/day) |

**The pattern:** the gate helps strategies that have *no* built-in regime filter (raw SAR flips,
raw breakout) and hurts those that already filter. It is a **quality filter, not an edge-creator**
— it trades some profit for much lower drawdown (which matters mainly if you ever scale lot size).

### Caveats
- The 120-day window is **largely in-sample** for AI Channels / Elder (they were tuned on it);
  read the gate-vs-no-gate *delta*, not the absolute dollars.
- **Mamba + TQC** is the most promising but thinnest result (167 trades, back-loaded) — forward-test.
- Everything here is demo / 0.01-lot only.

---

## How it works under the hood

- A strategy opts in with two class attributes: `chop_key` (its on/off config flag) and
  `chop_gauge` (`"RWI"` or `"TQC"`).
- `Strategy.decide()` runs the strategy's `evaluate()`, then — only for a **new OPEN/ADD** — calls
  `chop_filter.allows(ctx, gauge, config)`. If the gate says "ranging", the decision becomes a
  `hold`; otherwise it passes through. Exits/holds are never touched.
- The gauge reads the last 240 completed M5 bars via `ctx.bars_at("M5", 240)`. It's computed only
  at the moment of a candidate entry (rare), so it's cheap on the ~1s loop.

## Related: AI Channels NRTR trailing-stop exit (not a chop filter)

A separate, optional tool on the same strategy — an **exit**, not an entry gate. AI Channels normally
only exits on the opposite cluster flip (no stop). Two config knobs give it an **NRTR-style ratcheting
ATR trailing stop**:

| Flag | Default | Meaning |
|---|---|---|
| `AICHAN_NRTR` | OFF | trailing-stop exit on/off ("AI Channels — NRTR trailing stop") |
| `AICHAN_NRTR_MULT` | 3.5 | trail distance = this × ATR14 (at entry); wider = more room |

When ON, the ride also exits if price crosses `running-extreme −/+ ATR14 × MULT`, whichever comes
before the flip. 120d real-tick: ~halves drawdown. **RWI alone was slightly better on net** and the two
are partly redundant (both cut drawdown) — RWI+NRTR ×3.5 gives the highest PF (~1.18) but a bit less net
than RWI alone. Use it as a standalone stop (when RWI is off) or stacked for a smoother curve. Demo only.

## Deploying
The gate lives in a **new module**, so enabling the feature needs a **full process restart**
(supervisor redeploy / "Deploy now"), not just dashboard STOP/START. Flipping a flag ON/OFF or
changing a threshold once loaded is live (no restart).
