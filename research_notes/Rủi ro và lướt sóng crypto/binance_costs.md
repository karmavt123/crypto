# Realistic trading costs for small retail orders on Binance spot (BTC, ETH, BNB, SOL, XRP vs USDT), and how to model them in a 15-minute backtest

Research date: 2026-12-09. Every figure carries its own date, because fees and liquidity change.
"Own measurement" means a read-only query of Binance's public market-data endpoint (`https://data-api.binance.vision/api/v3/`, no account, no login), run by this researcher on 2026-12-09 at about 01:50 UTC. The script is a one-off and is not part of the repo. A single snapshot is weak evidence, so the weaknesses are noted wherever these numbers are used.

## 1. Binance spot fee schedule (VIP 0 / Regular, BNB discount, zero-fee pairs)

### Takeaway
A regular (VIP 0) user pays 0.100% maker and 0.100% taker on spot USDT pairs, or 0.075% for both when fees are paid in BNB (the 25% discount). None of the five USDT pairs is currently fee-free. Past zero-fee promotions covered BTC pairs (Jul 2022 to Mar 2023 on many pairs, then TUSD/FDUSD pairs) and ended. So a 0.10% fee per side equals the actual list price. It is not a conservative choice.

### Cited Findings
- Binance fee page, read 2026-12-09, page footer "Binance© 2026", no effective date shown. **Regular User** tier (<1,000,000 USD 30-day volume, 0 BNB): Spot Maker/Taker **0.100% / 0.100%**; with BNB 25% discount **0.0750% / 0.0750%**. USDC pairs at the same tier: taker 0.095% (0.07125% with BNB); maker shown as "Standard", which the page does not define. The page lists no zero-fee pairs. The tier is named "Regular User", not "VIP 0". — [Binance Fee Schedule](https://www.binance.com/en/fee/schedule)
- The BNB 25% spot fee discount applies "until further notice". You must enable BNB fee deduction and hold BNB in the Spot wallet. FAQ last updated 2025-12-08 (per search snippet). VIPs get the 25% on top of their VIP discount. — [Binance FAQ: How to Use BNB to Pay for Fees and Earn 25% Discount](https://www.binance.com/en/support/faq/115000583311)
- Zero-fee history, from secondary news sources:
  - **8 Jul 2022:** Binance launched zero-fee trading on 13 BTC spot pairs, including BTC/USDT.
  - **22 Mar 2023 00:00 UTC:** the program narrowed to BTC/TUSD only. — [FXStreet 2023-03-23](https://www.fxstreet.com/cryptocurrencies/news/binance-market-share-could-drop-after-abolishing-most-zero-fee-trading-boosts-trueusd-stablecoin-202303230217); [Cryptonomist 2023-03-28](https://en.cryptonomist.ch/2023/03/28/binance-reinstates-bitcoin-fees/)
  - Kaiko reported BTC-USDT volume on Binance fell about 90% on average after the fees came back. — [Kaiko research](https://research.kaiko.com/insights/binance-volume-plummets-after-end-of-zero-fee-trading)
  - Reports differ on whether the TUSD exemption lasted.
- BTC/FDUSD and ETH/FDUSD zero-fee pairs: BTC/FDUSD zero maker and taker from 4 Aug (2023 per the article timeline). — [The Block](https://www.theblock.co/amp/post/242909/binance-btc-fdusd-fee-launch); [Cointelegraph](https://cointelegraph.com/news/binance-starts-btc-fdusd-and-eth-fdusd-trading-pairs-with-zero-fees)
- The FDUSD zero-fee promotion ended on 25 Apr (2024 per The Block headline/URL id 300748). — [The Block](https://www.theblock.co/amp/post/300748/fdusd-trading-dominance-persists-despite-binance-ending-zero-fee-promotion)
- A Nov 2025 announcement (via search snippet) set zero fees on USDT/USD and USDC/USD spot pairs "until further notice". These are stablecoin pairs and do not affect the five study pairs. — search snippet of a Binance announcement, not opened; treat as unverified.
- Binance.US is a separate platform with a different schedule. In Sep 2025 it charged 0% maker / 0.01% taker on Tier 0 pairs. This does not apply to Binance global spot. — [The Block 2025-09-10](https://www.theblock.co/news/markets/2025-09-10-crypto-exchange-binance-us-cuts-fees-as-trading-volumes-remain-abysmal-370097)

### Inferences
- In a backtest covering 8 Jul 2022 to 22 Mar 2023, real BTC/USDT fees were 0%. A flat 0.10% fee overstates cost for BTC in that window only. This is harmless if the aim is to be conservative.
- Using maker (limit) orders does not lower the fee at VIP 0, because maker = taker = 0.10%. The only maker advantage is avoiding the spread and slippage, which (section 3) are already tiny for these pairs. In practice, maker execution buys little here and adds fill risk (section 4).
- The FAQ makes the BNB discount look reliable, but it requires holding a BNB balance, which is itself an exposure. A base case of 0.10% with a sensitivity case of 0.075% is defensible.

### Gaps
- The fee page shows no effective date and no archived history. I did not retrieve a dated Binance announcement of the current Regular-tier rates. 0.10% has been the long-standing standard rate, but I have no primary source for when it was set.
- I did not open the exact year of the FDUSD start and end announcements on binance.com. Years are inferred from article context and IDs.

## 2. Quoted spreads and top-of-book depth on Binance (level, time of day, stress)

### Takeaway
All five pairs normally trade at a one-tick spread, so the spread is set by the tick-to-price ratio:
- BTCUSDT: about 0.002 bps
- ETHUSDT: about 0.07 bps
- BNBUSDT: about 0.2 bps
- XRPUSDT: about 1.3 bps
- SOLUSDT: about 1.7 bps (all measured 2026-12-09)

For a 10 to 1000 USDT order, the half-spread costs 0.001 to about 0.9 bps. Liquidity is thinner during East-Asian night hours, about 30% higher illiquidity in a 2019 to 2021 study. In crashes, depth near the mid can almost vanish (10 Oct 2025).

### Cited Findings
- **Own measurement, 2026-12-09 about 01:50 UTC, one `depth?limit=100` snapshot per pair:**

  | Pair | Quoted spread | Best bid size | Best ask size | Cost of a 1,000 USDT market buy vs mid | Cost of a 100,000 USDT market buy vs mid | Tick |
  |---|---|---|---|---|---|---|
  | BTCUSDT | 0.002 bps | ~$68k | ~$1.0k | 0.001 bps | 1.6 bps | 0.01 |
  | ETHUSDT | 0.070 bps | ~$54k | ~$26k | 0.035 bps | 1.15 bps | 0.01 |
  | BNBUSDT | 0.224 bps | ~$11k | ~$21 | 0.86 bps | 2.8 bps | 0.01 |
  | SOLUSDT | 1.668 bps | ~$28k | ~$6k | 0.83 bps | 3.3 bps | 0.01 |
  | XRPUSDT | 1.265 bps | ~$21k | ~$10k | 0.63 bps | 2.5 bps | 0.0001 |

  - Every spread equals exactly one tick.
  - The BNB 1,000 USDT cost exceeds its half-spread because the best ask held only about $21 at that moment, so the order walked into level 2.
  - Weakness: one snapshot, at a quiet hour (Asian morning, Wed), on 2026-12-09. Not representative of stress.
  - Source: Binance public API `/api/v3/depth` via [data-api.binance.vision](https://developers.binance.com/legacy-docs/binance-spot-api-docs/faqs/market_data_only)
- **Own measurement, ~60 s of `bookTicker` sampling (40 snapshots), 2026-12-09 ~01:50 UTC:** median and max spread were identical to one tick for every pair:
  - BTC: 0.002 / 0.002 bps
  - ETH: 0.070 / 0.070 bps
  - BNB: 0.223 / 0.224 bps
  - SOL: 1.666 / 1.667 bps
  - XRP: 1.263 / 1.264 bps
  - Weakness: one quiet minute; it says nothing about busy hours or stress.
  - Source: Binance public API
- One-tick spreads are the norm on Binance. A 2024 live experiment on the Binance BTC perpetual reports the spread is "virtually always one tick wide, except fleetingly after price changes". That is the perpetual market, not spot. — [Albers et al., "The Market Maker's Dilemma", arXiv 2502.18625v2](https://arxiv.org/html/2502.18625v2)
- **Kaiko, Dec 2025:**
  - BTC-USDT and ETH-USDT spreads were "at or near one tick most hours" (2020 to 2021 discussion).
  - Binance BTC-USDT on 1 Dec 2025: about $16M bids and $26M asks within 1% of mid.
  - Binance 1% market depth "eclipsed $600 million" around BTC's Oct 2025 record high. That figure appears to be aggregate, scope not fully clear.
  - Binance BTC-USDT vs Coinbase BTC-USD basis was generally within about 1 bp in normal conditions.
  - Weakness: chart data is images, so not all numbers could be read, and the document has an internal price inconsistency on 1 Dec 2025.
  - Source: [Kaiko, "Liquidity Flywheel Drives Binance to 300 Million Users" (PDF, Dec 2025)](https://resources.kaiko.com/hubfs/Liquidity%20Flywheel%20Drives%20Binance%20to%20300%20Million%20Users.pdf)
- **Kaiko, ~1 Jun 2023:**
  - "Binance leads the way with the best BTC and ETH spreads, each occurring in a tight range."
  - SOL-USDT had the widest interquartile range and the most outliers among Binance's pairs.
  - "During price volatility, spreads typically widen as market makers hedge their positions."
  - No bps values were given.
  - Source: [Kaiko, "A cheatsheet for bid-ask spreads"](https://www.kaiko.com/resources/a-cheatsheet-for-bid-ask-spreads)
- **Time of day:** For Binance BTC and ETH (Jan 2019 to May 2021), relative illiquidity is largest during East-Asian night time, about 30% larger. Hour-of-day and within-hour periodicity grew stronger over the years and is linked to algorithmic trading and futures funding times. — ["Periodicity in Cryptocurrency Volatility and Liquidity", arXiv 2109.12142](https://arxiv.org/pdf/2109.12142)
  - The authors were not checked for this note, so cite it by its arXiv id.
- **Time of day, earlier evidence:** Earlier work finds crypto liquidity peaks when US and London equity markets overlap (Aleti & Mizrach 2021), and the lowest spreads coincide with US trading hours on US exchanges (Dyhrberg et al. 2018). These are cited via arXiv 2109.12142 above.
- **Stress, 10 Oct 2025:**
  - Kaiko (via CryptoSlate) found almost no depth near mid on several venues including Binance. Meaningful bids appeared about 4% to 10% from mid.
  - BTC fell more than 14% over 10 to 11 Oct, and more than $19B of leveraged positions were liquidated.
  - Spot top-of-book depth was still "well below early October levels" in December (no numbers given).
  - Source: [CryptoSlate](https://cryptoslate.com/crypto-traders-say-something-broke-after-in-october-the-data-says-the-market-really-did-change/)
  - Binance's USDe order book showed spreads up to about 22% and depth almost vanished around 21:54 UTC (a stablecoin pair, not the study pairs). — [Cointelegraph research](https://cointelegraph.com/research/exclusively-obtained-orderbook-data-reveals-details-about-usde-crash)
  - Weakness: secondary reconstructions, not exchange data.
- **Academic levels (older, not Binance):** Dyhrberg, Foley & Svec (2018) find Bitcoin quoted and effective spreads on major (US) exchanges are lower than on major equity exchanges, so "highly investible for retail size". I could not see their bps values. — [Economics Letters 171:140-143](https://ideas.repec.org/a/eee/ecolet/v171y2018icp140-143.html)
- **Methods paper:** Brauneis, Mestel, Riordan & Theissen (2021) cover BTC and ETH on Bitfinex, Bitstamp and Coinbase Pro (not Binance).
  - Corwin-Schultz and Abdi-Ranaldo estimators track liquidity best over time.
  - Kyle-Obizhaeva and Amihud estimate levels best.
  - This matters if you want to estimate historical spreads from OHLC bars instead of quote data.
  - Source: [J. Banking & Finance 124 (2021)](https://ideas.repec.org/a/eee/jbfina/v124y2021ics0378426620303022.html); [open PDF](https://madoc.bib.uni-mannheim.de/62108/1/1-s2.0-S0378426620303022-main.pdf)

### Inferences
- In normal times, for these pairs and orders up to about 1000 USDT, the spread cost is set by the tick size. BTC and ETH are effectively zero. SOL and XRP cost about 0.6 to 0.85 bps per side, which is half of a one-tick spread. This depends on price: when SOL or XRP prices were lower, one tick was a larger share of price. Example: XRP at $0.30 means a 0.0001 tick is about 3.3 bps, so the half-spread is about 1.7 bps.
- Earlier tick sizes may have differed (Binance changes tick sizes occasionally). Historical spreads for SOL and XRP in 2020 to 2022 were probably a few bps, not sub-bp. This is unverified.

### Gaps
- I found no published 2024 to 2026 bps spread time series for BNB, SOL or XRP on Binance spot. Kaiko and Amberdata data are paywalled, and the Amberdata blog link now redirects to a Kaiko acquisition news page.
- No intraday spread profile for 2024 to 2026 for these pairs. The periodicity paper stops at May 2021.
- No quantified spread during 10 Oct 2025 for BTC/ETH/BNB/SOL/XRP-USDT specifically.

## 3. Slippage and market impact for small market orders; slippage in fast moves

### Takeaway
For 10 to 1000 USDT, mechanical market impact is near zero. Snapshot costs ran from 0.001 bps (BTC) to about 0.9 bps (BNB, SOL) vs mid. The relevant "slippage" for a 15-minute bar backtest is not impact but two things:
1. Latency and adverse price drift between the signal (bar close) and the fill.
2. Spread blowouts in crashes.

Both are worst exactly when stop and breakout signals fire. Live experiments confirm a systematic adverse selection for taker orders, but I could not get their bps magnitudes.

### Cited Findings
- **Own snapshot (table above, 2026-12-09):** a 1,000 USDT market buy costs 0.001 to 0.86 bps vs mid, and even 100,000 USDT costs only 1.2 to 3.3 bps. So for ≤1000 USDT, book-walking impact is negligible in normal conditions. — Binance public API
- **Albers, Cucuringu, Howison & Shestopaloff, "The good, the bad, and latency" (Quantitative Finance 25(6), 2025):**
  - A live experiment with millions of high-frequency market orders on Binance and Bybit.
  - Actual fills were consistently worse than expected from the last order-book snapshot: "a consistent disadvantage to the trader, pointing to an adverse selection effect for taker orders".
  - The size of the gap depends on volatility, latency and order-book liquidity.
  - Marketable limit orders have "a substantial probability of failing-to-fill-immediately".
  - Numeric magnitudes were not in the abstract, and the full PDF was not read.
  - Source: [ORA Oxford record](https://ora.ox.ac.uk/objects/uuid:cdab1de2-7576-42e2-abae-ab12371eba76); [RePEc](https://ideas.repec.org/a/taf/quantf/v25y2025i6p919-947.html)
- **Kaiko, ~Jun 2023:** spreads widen during price volatility as market makers hedge. — [Kaiko](https://www.kaiko.com/resources/a-cheatsheet-for-bid-ask-spreads)
- **10 Oct 2025:** market makers pulled quotes, depth near mid nearly vanished, and meaningful bids were about 4% to 10% away. — [CryptoSlate citing Kaiko/Coin Metrics](https://cryptoslate.com/crypto-traders-say-something-broke-after-in-october-the-data-says-the-market-really-did-change/); [Galaxy Research](https://www.galaxy.com/insights/research/cryptos-flash-crash-liquidation-binance-adl-auto-deleveraging)

### Inferences
- A stop-market sell triggered during a cascade like 10 Oct 2025 can fill percent-level away from the trigger, not bps-level. A flat bps slippage cannot represent this tail.
- In a 15-minute bar backtest, the dominant "slippage" is the gap between the price the signal assumes (bar close, or a stop level inside the bar) and the real fill.
  - Filling at the next bar's open after the close-based signal removes most look-ahead.
  - Filling stops at the stop price is optimistic in gaps. Use max(stop, open) adverse logic: if the bar opens beyond the stop, fill at the open.
- Suggested slippage model, based on the evidence:
  - Normal regime: half-spread (≤1 bp) plus 1 to 3 bps of latency drift.
  - Stress add-on: k × the bar's (high−low)/close for stop and breakout fills, or a fixed 20 to 50 bps for bars whose range is above, say, the 99th percentile.
  - These are modelling choices, not sourced numbers.

### Gaps
- No public bps estimate of realized retail slippage on Binance spot for these pairs in 2024 to 2026.
- The magnitude of adverse selection from Albers et al. (2025) for taker orders was not obtained, because the full text was not read.
- No pair-level quantitative spread or slippage for BTC/ETH/BNB/SOL/XRP-USDT on 10 Oct 2025.

## 4. Maker (limit-order) execution: fill probability, adverse selection, does it rescue short-horizon strategies?

### Takeaway
The best direct evidence is a live 2024 experiment on Binance's BTC perpetual, with best-tier fees (taker 1.5 bp, maker −0.5 bp rebate). Maker orders fill only about 50% of the time at a balanced one-tick book. When they fill, the price has on average moved against them (about −0.8 bp after 5 s). No maker or taker strategy tested was profitable after fees.

At Binance spot VIP 0, maker = taker = 10 bp, so maker orders save only the half-spread (≤1 bp here) while adding non-fill risk. Maker execution does not rescue a strategy whose edge is marginal.

### Cited Findings
- **Albers et al., "The Market Maker's Dilemma" (arXiv 2502.18625v2, 2025):**
  - Data: Binance USDT-margined BTC perpetual; Feb 12–19, 2024 and Aug 21–31, 2024.
  - Orders: 232,897 minimum-size maker orders in the first run (127,051 filled), and 172,800 in the second (95,998 filled).
  - Tick: 0.1 USD, about 0.03 bp.
  - Fill probability: about 50% with a one-tick spread and balanced queues; "as low as 30%" with a large near-side queue; above 90% when the near-side queue is tiny.
  - Expected 5-second return after a fill: about −0.8 bp (about −0.3 bp net of the rebate).
  - "Fill and be killed": orders likely to fill tend to have negative subsequent returns.
  - Strategy results, mean net bp per trade: taker imbalance strategy −1.96 (about +1 bp before fees); naive maker −0.43.
  - Naive two-sided market making lost almost 60% in about 3.3 days.
  - Source: [arXiv](https://arxiv.org/html/2502.18625v2)
  - Weaknesses: perpetual, not spot; seconds horizon, not 15 minutes; minimum size.
- **"Interpretable ML for High-Frequency Execution" (arXiv 2307.04863):** only about 2% of posted limit orders were observed to execute for crypto pairs, vs about 4% for equities. This was a market-wide statistic including orders that were cancelled. — [arXiv 2307.04863](https://arxiv.org/pdf/2307.04863) (search snippet; full text not read)
- **Albers et al. (2025, QF):** marketable limit orders, a common "limit at touch" substitute for market orders, often fail to fill immediately. — [ORA](https://ora.ox.ac.uk/objects/uuid:cdab1de2-7576-42e2-abae-ab12371eba76)

### Inferences
- For a 15-minute strategy, the maker trade-off is the same as in the paper but on a larger scale.
  - Breakout and momentum signals: a resting limit order fills mainly when price comes back, which is when the breakout is failing. It misses the moves that run, which are the winners. That makes maker execution biased against momentum strategies.
  - Mean-reversion entries: maker fills fit the strategy more naturally.
- A backtest that assumes every limit order fills at the limit price overstates returns. At minimum, require price to trade through the limit by at least one tick (low < limit for a buy) and record missed trades. Missed winners should be counted as missed, not filled.
- Saving 10 bp in fees needs a fee schedule with maker < taker. That is not the case at Binance spot VIP 0, which is maker = taker = 0.10%.

### Gaps
- No study found that tests maker vs taker execution for 15-minute-to-hours strategies on crypto spot.
- Fill-probability numbers for orders resting several ticks from mid over 15-minute horizons are not available.

## 5. Binance data facts for 15-minute backtests (klines, history start, gaps, order filters)

### Takeaway
15-minute spot klines are available free from data.binance.vision (zip files) and the public REST API. The first 15m bars are:
- BTCUSDT and ETHUSDT: 2017-08-17 04:00 UTC
- BNBUSDT: 2017-11-06 03:45
- XRPUSDT: 2018-05-04 08:00
- SOLUSDT: 2020-08-11 06:00

The history has gaps from exchange outages, listed below. All five pairs currently use NOTIONAL minNotional = 5 USDT, which also applies to market orders.

### Cited Findings
- **Own query, `/api/v3/exchangeInfo`, 2026-12-09:**

  | Pair | tickSize | LOT_SIZE stepSize |
  |---|---|---|
  | BTCUSDT | 0.01 | 0.00001 |
  | ETHUSDT | 0.01 | 0.0001 |
  | BNBUSDT | 0.01 | 0.001 |
  | SOLUSDT | 0.01 | 0.001 |
  | XRPUSDT | 0.0001 | 0.1 |

  - All five use `NOTIONAL` minNotional = 5 USDT (applyMinToMarket = true), maxNotional = 9,000,000 (applyMaxToMarket = false), avgPriceMins = 5.
  - Source: Binance public API
- **Filter semantics:**
  - PRICE_FILTER: the price must be a multiple of tickSize.
  - LOT_SIZE: quantity within min/max and a multiple of stepSize.
  - NOTIONAL: price × qty between min and max. For MARKET orders, the price used is the symbol reference price or the average price over `avgPriceMins` (5 min).
  - MARKET_LOT_SIZE: applies only to market orders.
  - Source: [Binance Spot API docs: Filters](https://developers.binance.com/docs/binance-spot-api-docs/filters)
- **Own query, first 15m kline (`klines?startTime=0&limit=1`), 2026-12-09:** BTCUSDT and ETHUSDT 2017-08-17 04:00 UTC; BNBUSDT 2017-11-06 03:45; XRPUSDT 2018-05-04 08:00; SOLUSDT 2020-08-11 06:00. — Binance public API
- **Own scan of the full 15m history for gaps (timestamp jumps ≠ 15 min), REST `/api/v3/klines`, start to 2026-12-09:**

  | Pair | Bars | Gaps | Missing bars | Zero-volume bars |
  |---|---|---|---|---|
  | BTCUSDT | 325,924 | 33 | 565 (~141 h) | 56 |
  | ETHUSDT | 325,924 | 33 | 565 | 150 |
  | BNBUSDT | 318,177 | 32 | 538 | 156 |
  | XRPUSDT | 301,126 | 26 | 389 | 15 |
  | SOLUSDT | 221,748 | 10 | 94 | 10 |

  - Largest gaps are exchange-wide, the same timestamps across pairs:
    - 2018-02-08 00:15 → 2018-02-09 10:00 (33.8 h)
    - 2018-06-26 01:45 → 12:00 (10.2 h)
    - 2019-05-15 02:45 → 13:00 (10.2 h)
    - 2019-08-15 01:45 → 10:00 (8.2 h)
    - 2018-07-04 00:15 → 08:00 (7.8 h)
    - 2018-11-14 01:45 → 09:00 (7.2 h)
    - 2019-03-12 01:45 → 08:00 (6.2 h)
  - SOL's largest gaps are 2020 to 2021, up to 4.8 h (2021-04-25, 2021-08-13).
  - The scan reported only the top 6 gaps per pair, so it is not a full list of where post-2021 gaps fall. I did not cross-check against the data.binance.vision zip files, which should be the same source.
  - Source: Binance public API
- Bulk files follow `https://data.binance.vision/data/spot/monthly/klines/{SYMBOL}/{interval}/{SYMBOL}-{interval}-{YYYY-MM}.zip`, with daily files under `/daily/`. — [binance/binance-public-data (GitHub)](https://github.com/binance/binance-public-data/)
- Users report missing kline ranges, for example BNXUSDT (not one of the study pairs) 1d 2023-02-16 to 02-22, present in both the API and data.binance.vision. Also short daily 1m files on listing days. — [Binance dev forum](https://dev.binance.vision/t/missing-data-in-binances-bnxusdt-1d-klines/15877); [dev forum](https://dev.binance.vision/t/why-do-some-historical-1m-kline-spot-data-files-not-have-1440-entries-for-non-listing-days/30491)
- The market-data-only base URL `data-api.binance.vision` serves public endpoints without an account. — [Binance docs](https://developers.binance.com/legacy-docs/binance-spot-api-docs/faqs/market_data_only)

### Inferences
- A 10 USDT order clears the 5 USDT minimum, but rounding the quantity down to stepSize can push a tiny order below 5 USDT. Example: BTC step 0.00001 is about $0.7 at $68k, which is fine. Exit sizing after fees and partial fills must also stay at or above 5 USDT, or the dust becomes unsellable.
- Gaps (exchange outages) must not be forward-filled into fake flat bars that trigger signals. Treat them as missing, and do not assume a stop could be executed during an outage.
- The SOL series starts in Aug 2020, so any 5-pair panel before that date is unbalanced. BTC/ETH cover the 2017 to 2018 cycle, SOL does not.

### Gaps
- Historical tickSize and minNotional changes are not published as a time series. Older filters (for example MIN_NOTIONAL 10 USDT in earlier years) are recalled but not verified here.

## 6. Is "0.1% fee + 0.05% slippage per side" conservative, realistic or optimistic?

### Takeaway
For small orders (10 to 1000 USDT) in normal conditions, the assumption is **conservative**.
- The fee is exactly Binance's list taker/maker rate (0.075% with BNB).
- 5 bps slippage is about 5 to 5000 times the measured half-spread plus book-walking cost (0.001 to 0.9 bps on 2026-12-09).

The total of 0.15% per side (0.30% round trip) versus a realistic ~0.10 to 0.11% per side leaves room for latency drift. It is **optimistic only for stop and breakout fills during crashes**, where fills can be percent-level away (10 Oct 2025). A flat bps model cannot capture that.

### Cited Findings
- Fee: Regular tier 0.100%/0.100%, 0.075% with BNB. — [Binance Fee Schedule](https://www.binance.com/en/fee/schedule)
- Normal-time half-spread plus impact for 1,000 USDT: 0.001 bps (BTC), 0.035 (ETH), 0.86 (BNB), 0.83 (SOL), 0.63 (XRP), measured 2026-12-09. — Binance public API, own measurement
- Taker fills are systematically worse than the last snapshot implies, by an amount that depends on volatility and latency. — [Albers et al. 2025](https://ora.ox.ac.uk/objects/uuid:cdab1de2-7576-42e2-abae-ab12371eba76)
- Crash conditions: depth near mid nearly vanished on 10 Oct 2025, with bids about 4% to 10% away. — [CryptoSlate](https://cryptoslate.com/crypto-traders-say-something-broke-after-in-october-the-data-says-the-market-really-did-change/)

### Inferences
- Suggested cost tiers for the backtest:
  - **Base:** fee 10 bp + slippage 5 bp per side. Keep it; it is a defensible conservative default.
  - **Realistic sensitivity:** 7.5 to 10 bp fee + 1 to 2 bp slippage.
  - **Stress test:** 10 bp fee + 10 to 20 bp slippage. Separately, fill stop exits at the worse of the stop price and the next print or open. Add a penalty proportional to bar range on high-range bars.
- If a strategy only survives at the "realistic" tier and fails at 15 bp per side, its edge is under about 5 bp per side. Given the unmeasured latency and adverse-selection costs, that is too thin to trust.
- Cost per side is almost the same for all five pairs at these sizes. Fees dominate, so a pair-specific spread model adds little except for SOL and XRP in their low-price years.

### Gaps
- No primary dataset of realized retail fills on Binance spot to validate the 5 bp slippage directly.
- Spread levels for SOL and XRP during 2020 to 2023, when prices and tick sizes differed, were not measured.
