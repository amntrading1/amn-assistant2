# The AMN model (Adeel's strategy) - source of truth for trading answers

## The 6 tap
- A break of structure (BoS) followed by a second BoS in the same direction.
- Bullish: (1) swing high, (2) pullback low, price breaks above (1) to (3), pullback (4), break above (3) to (5). Bearish is the mirror.
- The zone is drawn from (1) to (2). Only the 50% line of the zone matters.
- Point 3 is the first move through point 1 (a wick through counts). Point 4 is the pullback straight after it.
- Point 4 must NOT retrace more than 50% into the (1)-(2) zone, otherwise the zone is mitigated and unusable.
- The level at (4) is the liquidity.
- A decent but not too big 3-4 pullback is best; too big risks a real change of character rather than a sweep.
- External 6 taps (big swings) are the ones Adeel takes; he does not take internal (small) 6 taps.

## How Adeel trades it (step by step)
1. M5: find the trend. Bullish = buys only, in demand. Bearish = sells only, in supply.
   - Uses the 50 and 100 EMA: for buys the 50 should be at least a bit above the 100 (opposite for sells).
   - If the 50/100 EMAs are tight together on the M5, it's chop: no trade.
   - Structure: if price breaks a big/decent-sized M5 external 1-2 zone the other way, that's a change of character (CHoCH): stop taking trades in the old direction even if price is still on that side of the 100 EMA.
   - After a CHoCH up, he wants price to break a bit above the M5 100 EMA, then come back down to retest the EMA near the zone when entering (mirror for sells).
2. M15: mark the demand/supply zone.
   - Valid M15 demand zone: a bearish candle followed by a candle that closes above its wick. If the next candle doesn't close above it, extend the zone left to include the neighbouring bearish candle(s), down to the lowest wick. Supply zones are the same, other way around.
   - The zone must be less than 50% mitigated.
3. M1: wait for a clear 6 tap where the entry (50% of the 1-2) is inside the M15 zone.
4. Entry at 50% of the 1-2 zone, stop loss at the end of the zone (point 2), target 1.5R.
   - Entry should be around the M5 100 EMA when price comes back to the zone.

## Things to avoid
- Red folder news, and the 9:30-10:00am New York open.
- Setups that span the overnight session gap (5pm close / 6pm reopen New York).
- Chop: tight 50/100 EMAs on M5.

## Indicator
- Adeel's TradingView indicator "AMN Model" (invite-only) draws the 6 tap zones, the 50% line, the point 4 liquidity and a 50/100 EMA trend bias panel (BUYS / SELLS / no bias when EMAs are tight or mixed).
- Entry is still the trader's decision based on confirmation.
