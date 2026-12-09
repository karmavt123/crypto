# Intraday crypto return predictability and intraday strategies (5-min to 1-h bars), after costs

Context for the reader: spot only, long/flat, no leverage, BTC ETH BNB SOL XRP on Binance, taker costs about 0.15% per side (0.1% fee + 0.05% slippage), about 0.3% round trip. Already covered elsewhere and not re-researched here: Wu & Pinsky 2026, Sobreiro et al. 2026, Bysik & Slepaczuk 2026, Deprez & Frommel 2024.

How these notes were made: about 20 web searches and fetches. Many publisher pages (ScienceDirect, Springer, Reading CentAUR, the Wen et al. record) blocked the fetch, so several key papers were seen only as an abstract or a search snippet. Each entry says what was actually read. No number below was typed from memory; if a number is not here, it was not found.

## Q1. Intraday momentum (first half-hour predicts last half-hour, Gao-Han-Li-Zhou style) in crypto: does it survive costs?

### Takeaway
There is published evidence that Bitcoin shows intraday time-series momentum out of sample (Shen, Urquhart & Wang 2022). But I could not find any net-of-cost numbers for it in crypto, and neither paper's full text could be read. Treat it as an unproven, gross-only effect. One trade per day at 0.3% round trip costs about 0.3% per day, which is far more than typical half-hour predictive edges.

### Cited Findings
- **Shen, D., Urquhart, A., & Wang, P. (2022). "Bitcoin intraday time-series momentum." *Financial Review* 57(2), 319-344. Peer-reviewed.** What I read: the abstract and repository snippets only. The full-text PDF on the Reading repository would not resolve, and CentAUR blocked the fetch. Bitcoin trades 24/7, so the authors use trading volume as a proxy for "market trading time". They report that the first half-hour return positively predicts the last half-hour return, both in sample and out of sample. Predictability is greatest in sessions with the highest volume or volatility. They attribute the effect to liquidity provision rather than late-informed trading. Data: trades from Bitfinex, Bitstamp, CEX.IO, Coinbase and Kraken. The abstract says momentum-based market timing and asset allocation are profitable, especially in Bitcoin downturns, but I saw no magnitudes and no cost assumption. — [Birmingham research portal](https://research.birmingham.ac.uk/en/publications/bitcoin-intraday-time-series-momentum/); [CentAUR record](https://centaur.reading.ac.uk/100181); [EconBiz record](https://econbiz.de/Record/bitcoin-intraday-time-series-momentum-shen-dehua/10012809617)
- **Wen, Z., Bouri, E., Xu, Y., & Zhao, Y. (2022). "Intraday return predictability in the cryptocurrency markets: Momentum, reversal, or both." *North American Journal of Economics and Finance*, 101733. DOI 10.1016/j.najef.2022.101733. Peer-reviewed.** What I read: the bibliographic record and keywords only. ScienceDirect and the OUCI record returned 403. The keywords list Bitcoin, economic value, intraday return predictability, market timing strategy, momentum and reversal. I could not see the results or any cost treatment. — [EconBiz record](https://www.econbiz.de/Record/intraday-return-predictability-in-the-cryptocurrency-markets-momentum-reversal-or-both/10013534113); [OUCI record](https://ouci.dntb.gov.ua/works/42oXYwwl)
- **Benchmark: Gao, Han, Li & Zhou (equities, S&P 500 ETF, 1993-2013).** The search snippet says the first half-hour predicts the last half-hour and that the effect "persists after accounting for reasonable transaction costs". That cost claim is for a US ETF with spreads far below 0.3% round trip, so it does not carry over to Binance taker execution. — [Gao et al. PDF mirror](https://c.mql5.com/forextsd/forum/173/intraday_momentum_-_the_first_half-hour_return_predicts_the_last_half-hour_return.pdf)
- A later MDPI study using hourly Kraken data is described in a search snippet as finding conditional reversal in both sessions for BTC, and overnight drift with daytime reversal for ETH. The page returned HTTP 500, so this is unverified, and costs are unknown. — [MDPI JRFM 19(9) 692](https://www.mdpi.com/1911-8074/19/9/692)

### Inferences
- Crypto has no exchange open or close. The "first/last half-hour" is therefore a construction: a volume-defined session in Shen et al. The rule is ambiguous to port to 15-minute Binance bars and needs its own definition, which adds a researcher degree of freedom.
- The rule trades at most once a day. At about 0.3% round trip, it needs an average gross capture above 0.3% per trade just to break even. Unless the last-half-hour move is conditionally large (high-volatility days, which Shen et al. say are the most predictable), costs probably eat the edge. This is an inference, not a published number.
- There is a long/flat constraint, and Shen et al. say the gains are concentrated in downturns. That suggests much of the value may come from the short side or from avoiding losses, which a long/flat spot book captures only partly.

### Gaps
- No net-of-cost figure for crypto intraday momentum was found. Both key papers' full texts were inaccessible.
- Wen et al.'s actual findings (momentum vs reversal, out-of-sample R2, utility gains) are unknown.

## Q2. Intraday reversal and overreaction after large moves or jumps; time-of-day, day-of-week, funding-time and weekend effects

### Takeaway
The strong, repeatedly documented intraday seasonality in crypto concerns volatility, volume and liquidity, not return direction. Activity peaks around 16-17 UTC. There are spikes at 00/08/16 UTC funding times and bursts at minutes 0/15/30/45. Evidence for tradeable return seasonality is weak, small, or seen only in snippets. Short-horizon negative autocorrelation and jump effects exist, but I found no cost-adjusted, multiple-testing-corrected trading result for them.

### Cited Findings
- **Hansen, P. R., Kim, C., & Kimbrough, W. (2021). "Periodicity in Cryptocurrency Volatility and Liquidity." arXiv:2109.12142. Preprint.** What I read: the full text via ar5iv. Data: BTC and ETH on Binance, Coinbase Pro and Uniswap V2, Oct 2020 to May/June 2021, plus a 2019-2021 extension. The paper does not study the direction of returns; it uses absolute returns as a volatility measure. Volatility is high around 16 UTC and lowest near 5 UTC. Volume and volatility are lower on weekends, most of all on Saturdays. There are spikes in volume and volatility at 0h and 16h, with smaller ones at 8h. The authors conjecture a link to Binance perpetual funding at 00/08/16 UTC but do not test it. The first minute of each hour has the largest volatility burst, with peaks every 15 minutes, which they attribute to algorithmic trading. Binance relative illiquidity is about 30% higher during the East Asian night. There is no trading strategy and no cost analysis. — [ar5iv HTML](https://ar5iv.labs.arxiv.org/html/2109.12142)
- **Brauneis, A., Mestel, R., & Theissen, E. (2025). "The crypto world trades at tea time: intraday evidence from centralized exchanges across the globe." *Review of Quantitative Finance and Accounting* 64(1), 275-304. Peer-reviewed.** What I read: the abstract only. Data: 1,940 pairs on 38 exchanges. Trading activity, volatility and illiquidity all peak at 16:00-17:00 UTC across exchanges and time zones. The abstract reports no return-by-hour, session-open or weekend findings. — [IDEAS/RePEc](https://ideas.repec.org/a/kap/rqfnac/v64y2025i1d10.1007_s11156-024-01304-1.html)
- **Kim & Hansen (quarter-hour pulse), as reported by the press only.** Six Binance futures markets, Jan 2021 to Oct 2024. There is a volume and volatility burst at minutes 0/15/30/45, mostly in the first ~10 seconds. The effect stays significant after excluding the 00/08/16 UTC funding windows. A rolling model picked the direction correctly 56.6% of the time, but the predicted moves were described as too small to trade. This is secondary news coverage; I did not find the primary paper. — [CryptoSlate](https://cryptoslate.com/the-invisible-opening-bell-inside-cryptos-endless-trading-day/)
- A 2026 study of funding-rate spreads across 26 exchanges reports significant intraday spread patterns tied to settlement, with spreads peaking about 2 hours after standard settlement times. That is a spread effect, not a spot-return effect. Search snippet only. — [MDPI IJFS 14(5) 103](https://www.mdpi.com/2227-7072/14/5/103)
- **Day of week:** Caporale & Plastun (2019) are cited as finding abnormal returns only for BTC and only on Mondays. This is second-hand, via a search snippet, and has no cost or out-of-sample check. — [HU Berlin IRTG discussion paper](https://www.wiwi.hu-berlin.de/de/forschung/irtg/results/discussion-papers/discussion-papers-2017-1/irtg1792dp2019-020.pdf)
- **Reversal and autocorrelation:** De Nicola (2021, *Ledger*, peer-reviewed open access) reports unusual negative first-order autocorrelation in high- and medium-frequency Bitcoin returns. It argues that jumps raise price predictability. Search snippet only; I saw no strategy or costs. — [Ledger](https://ledger.pitt.edu/ojs/ledger/article/view/213)
- A 2024 Springer paper (Digital Finance, s42521-024-00116-1) reports jumps on up to 58% of trading days, with negative jumps dominating. Intraday jump dummies significantly affect end-of-day returns. Snippet only; no costs. — [Springer](https://link.springer.com/article/10.1007/s42521-024-00116-1)
- An asymmetric mean reversion paper (Sheffield Hallam) reports Bitcoin reverting at minutely, hourly, daily and weekly horizons, more strongly after negative returns. Snippet only. — [SHURA PDF](https://shura.shu.ac.uk/23470/1/Asymmetric_Mean_Reversion_of_Bitcoin_Price_Returns.pdf)
- Caporale & Plastun (Brunel 2019) test hourly Bitcoin behaviour after one-day abnormal returns (overreaction or momentum). I saw only the title and summary. — [Brunel working paper](https://www.brunel.ac.uk/economics-finance-and-accounting/research/pdf/1917-Oct-GMC-Momentum-effect-in-the-Cryptocurrency-Market-after-One-day-Abnormal-Returns.pdf)

### Inferences
- Funding-time and session-open effects are firmly documented as volatility and volume clustering. That is useful for execution timing (avoid trading into the 00/16 UTC spikes, or expect more slippage then) and for volatility scaling. It is not evidence of a directional edge.
- The "buy after a sharp drop" idea fits the asymmetric reversion and negative autocorrelation evidence. On 15-minute bars, though, a reversal trade must capture more than 0.3% per round trip. That probably only happens after large shocks, which are rare, so any test needs out-of-sample event counts and a multiple-testing correction.
- I found no study applying a multiple-testing correction (White's Reality Check, Hansen's SPA, Romano-Wolf) to hour-of-day or day-of-week return effects in crypto net of costs. With 24 hours × 7 days × 5 coins = 840 cells, raw "significant hours" should be presumed to be data-mining.

### Gaps
- No primary source found on directional returns around 00/08/16 UTC funding settlements on spot.
- No cost-adjusted test of Asia/Europe/US open return effects was found.
- The weekend return effect after costs was not found. The only finding is that weekend volume and volatility are lower.

## Q3. Volatility-breakout and opening-range-breakout rules on crypto intraday data

### Takeaway
I found no peer-reviewed or preprint study of opening-range or volatility breakouts on intraday crypto data. The ORB literature found is for US equities and futures. The closest crypto evidence is general technical-rule studies at intraday frequency, which show gross profitability that is unstable and decays.

### Cited Findings
- Equity ORB: Zarattini, Barbon & Aziz (2024) test a 5-minute ORB on over 7,000 US stocks. A QuantConnect replication reports a Sharpe of 2.396 vs 0.836 for SPY buy-and-hold. This is not crypto and was not read in full. — [QuantConnect research](https://www.quantconnect.com/research/18444/opening-range-breakout-for-stocks-in-play/)
- A QuantInsti review of an SSRN ORB paper on QQQ/TQQQ notes the results rest heavily on a single period: remove one Monday and the classic version loses money. This is an equity fragility warning. — [QuantInsti](https://www.quantinsti.com/articles/opening-range-breakout-strategy/)
- Crypto "Timed Range Breakout" exists only as a TradingView community script, with no validation. — [TradingView script](https://in.tradingview.com/script/YprUT6ix-TRB-Timed-Range-Breakout-Strategy/)
- **Bakker (2018), Erasmus University MSc thesis, not peer-reviewed.** 3,312 intraday rules on 5-minute BTC/USD. Numerous rules are reported as significantly profitable after data-snooping correction and transaction costs, but "profitability is highly unstable and declines over time." Snippet only; I did not see the cost level. — [Erasmus thesis](https://thesis.eur.nl/pub/41546/Bakker.pdf)
- **Hudson & Urquhart (2019/2021), *Annals of Operations Research*, peer-reviewed.** About 15,000 technical rules on daily data. Break-even costs are substantially higher than typical crypto costs, but there is no out-of-sample predictability for Bitcoin; some remains in other coins. Daily data, snippet only. — [Springer](https://link.springer.com/article/10.1007/s10479-019-03357-1)

### Inferences
- In crypto there is no natural "open", so an ORB must anchor to a chosen UTC time (for example 00:00 UTC, or the 13:30 UTC US equity open). That choice is a free parameter and must be fixed before testing.
- The volume and volatility peaks at 16-17 UTC (Q2) are a natural candidate anchor for a volatility breakout. That is an untested idea, not evidence.

### Gaps
- No academic crypto ORB or volatility-breakout result, gross or net, was found.

## Q4. Short-horizon ML (minutes to hours) on crypto: evidence after costs

### Takeaway
The cleanest evidence (Jaquart, Dann & Weinhardt 2021) shows ML predicts Bitcoin direction at 1-60 minute horizons better than chance. Gross returns of up to 39% per month turned negative after costs because holding periods were so short. Papers claiming intraday ML or indicator profits often do not report costs. Where frequencies are compared, 60-120 minute bars beat 5-15 minute bars.

### Cited Findings
- **Jaquart, P., Dann, D., & Weinhardt, C. (2021). "Short-term bitcoin market prediction via machine learning." *Journal of Finance and Data Science*. Peer-reviewed, open access.** What I read: the abstract and snippets. Horizons are 1 to 60 minutes. All models beat a random classifier; RNNs and gradient boosting work best. Technical features matter most, followed by blockchain and sentiment features. Predictability rises with horizon. A quantile long-short strategy earns "monthly returns of up to 39% before transaction costs" but negative returns after costs, so the authors say the results do not violate market efficiency. — [DOAJ](https://doaj.org/article/cfc09801314441198e3e1c92a3914e54); [KIT repository](https://publikationen.bibliothek.kit.edu/1000150665)
- **Cohen, G. (2023). "Intraday algorithmic trading strategies for cryptocurrencies." *Review of Quantitative Finance and Accounting* 61(1), 395-409. Peer-reviewed.** What I read: the abstract only. Data: BTC, ETH, BNB, ADA, XRP on timeframes from 5 to 180 minutes. The RSI-based ML system beat buy-and-hold for all five coins; MACD and Keltner beat it for BTC, BNB and XRP only. 60 and 120 minute timeframes beat 5 and 15 minute ones. The abstract does not mention transaction costs, so this is flagged as possibly gross-only and weak. — [IDEAS/RePEc](https://ideas.repec.org/a/kap/rqfnac/v61y2023i1d10.1007_s11156-023-01139-2.html)
- **Akyildirim, Goncu & Sensoy (2021). "Prediction of cryptocurrency returns using machine learning." *Annals of Operations Research*. DOI 10.1007/s10479-020-03575-y. Peer-reviewed.** Covers the 12 most liquid coins at daily and minute frequencies, with about 55-65% average classification accuracy (daily level, per snippet). I saw no cost or net-return numbers; the PDF could not be parsed. — [Bilkent repository](https://repository.bilkent.edu.tr/bitstream/11693/77044/1/Prediction_of_cryptocurrency_returns_using_machine_learning.pdf)
- **Akyildirim et al. (2023), *Annals of Operations Research*, Bitcoin futures mid-price, 5 to 60 minute frequencies.** Five of six ML algorithms are consistently above benchmark accuracy. Snippet only; this is accuracy, not net returns. — [CBS accepted version](https://research-api.cbs.dk/ws/files/77072641/akyildirim_et_al_forecasting_mid_price_movement_acceptedversion.pdf)
- Contrast at daily horizon: Jaquart, Kopke & Weinhardt (2022) report an out-of-sample Sharpe after costs of 3.23 (LSTM) and 3.12 (GRU) for a long-short portfolio of the 100 largest coins. That is daily, long-short and cross-sectional, so it is not comparable to long/flat 15-minute trading. Snippet only. — [search result summary via KIT](https://publikationen.bibliothek.kit.edu/1000153546/149798497)

### Inferences
- The pattern across sources: accuracy of 55-65% or a 56.6% hit rate is common at short horizons, but the expected move per bar is small relative to 0.3% round trip. Edges that survive tend to come from longer holding periods (hourly or more) or lower turnover, not from 5-15 minute churn.
- For a 15-minute long/flat design, the practical lever is to predict at 15 minutes but trade rarely. Use high-confidence thresholds and minimum holding periods, and gate on expected move > cost. This is an inference.

### Gaps
- No study found of 15-minute ML on BTC/ETH/BNB/SOL/XRP with Binance taker costs and walk-forward validation, apart from the already-covered Bysik & Slepaczuk 2026.
- Cohen 2023's cost treatment is unknown.

## Q5. Turnover and break-even costs; maker vs taker assumptions in papers

### Takeaway
The one intraday crypto paper with an explicit cost sweep (Mroziewicz & Slepaczuk 2026) finds that a 60-minute EMA strategy breaks even at about 0.3-0.4% per transaction. Its Sharpe roughly halves when costs go from 0.05% to 0.20% per transaction. Net of 0.1% fees, it still underperformed BTC, ETH and BNB buy-and-hold out of sample on return, and on Sharpe in most configurations. Most papers assume a flat 0.1% fee, which matches Binance taker without discount, and ignore slippage. I found no paper that explicitly models maker execution.

### Cited Findings
- **Mroziewicz & Slepaczuk (2026). "A novel approach to trading strategy parameter optimization, using double out-of-sample data and walk-forward techniques." arXiv:2602.10785. Preprint.** What I read: the full text up to about 100k of 133k characters. It is an EMA crossover, long when fast ≥ slow and otherwise short (so not long/flat). Data: BTC, with ETH and BNB used only for transfer. Bars: 1 to 60 minutes tested, with 60-minute bars in the headline results. Training: Feb 2018 to Sep 2019. Unseen period: Nov 2019 to Aug 2021. Fee: 0.1% per transaction, so a flip costs 0.2%; no slippage. — [arXiv HTML](https://arxiv.org/html/2602.10785v1)
  - Unseen period, net of fees. BTC buy-and-hold: annual return 92.67%, Sharpe 1.128, max drawdown 62.3%. BTC WF 14/10: 90.91%, Sharpe 1.106, max drawdown 52.4%. BTC WF 7/28: 68.28%, Sharpe 0.831.
  - ETH. Buy-and-hold: Sharpe 1.537. Strategies: 1.209 and 1.337.
  - BNB. Buy-and-hold: Sharpe 1.464. Strategies: 1.100 and 1.198. So the strategy did not beat buy-and-hold on Sharpe anywhere out of sample; it did lower drawdown in some cases. — [arXiv HTML](https://arxiv.org/html/2602.10785v1)
  - Cost sensitivity (BTC, 7/28, training period): Sharpe is 1.462 at 0.05%, 0.817 at 0.20% and -0.039 at 0.40%. The break-even cost is stated inconsistently in the paper: about 0.36% in one place, 0.3-0.4% in another, and about 0.4% in the abstract. — [arXiv HTML](https://arxiv.org/html/2602.10785v1)
  - Weaknesses: no trade counts or turnover reported, no gross results, a subjective choice of window and an edge-of-grid parameter, and a single unseen split. Bootstrap tests on the training period: 8.0% and 13.7% of random EMA picks beat the original Sharpe. — [arXiv HTML](https://arxiv.org/html/2602.10785v1)
- Jaquart et al. (2021) is the canonical example of turnover killing an intraday edge: up to 39% monthly gross became negative net. I could not see their exact cost assumption. — [DOAJ](https://doaj.org/article/cfc09801314441198e3e1c92a3914e54)
- Hudson & Urquhart: break-even costs for most daily rules are well above crypto costs. This is daily, so turnover is low. — [Springer](https://link.springer.com/article/10.1007/s10479-019-03357-1)
- Hansen et al. found that Binance illiquidity is about 30% higher in the East Asian night. Slippage assumptions should therefore depend on time of day. — [ar5iv](https://ar5iv.labs.arxiv.org/html/2109.12142)
- A snippet-only result says that with a 4% transaction fee, no strategy is profitable for a 15-length trading period on BTC. That fee is unrealistic, and "15" may mean a 15-period window, not 15-minute bars. Weak evidence. — [search result, thesis.dial.uclouvain.be](https://thesis.dial.uclouvain.be/bitstreams/f4ca3a0d-0584-4805-982c-05aa525ca120/download)

### Inferences
- Rough arithmetic, not from a paper: at 0.3% round trip, a strategy with N round trips per year pays about 0.3% × N per year. One round trip per day is about 110% a year. One per week is about 16%. With buy-and-hold BTC Sharpe near 1 and volatility of 60-80%, a 15-minute long/flat strategy probably needs to trade at most a few times a week to have a chance.
- The Mroziewicz & Slepaczuk break-even of about 0.3-0.4% per transaction was found at 0.1% fee and 60-minute bars. Our 0.15% per side is above their base case. Expect their Sharpe to sit between their 0.10% and 0.20% points, roughly 1.0-0.8 in training, by interpolation; this is not reported directly.
- Maker execution, about 0.02-0.1% per side depending on tier and no spread cost, could roughly halve costs. No paper found tests fill probability or adverse selection for maker fills on crypto intraday rules. Any maker-based backtest would need fill modelling.

### Gaps
- No paper found models maker fills or queue position for intraday crypto strategies.
- Turnover statistics (trades per year) are rarely reported. Mroziewicz & Slepaczuk omit them.
