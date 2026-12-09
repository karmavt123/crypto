# Evidence for systematic crypto trend / momentum / technical strategies after costs (large coins, daily to hourly)

Scope note: this pass used about 17 web tool calls. For almost every paper, **only the abstract or publisher/repository metadata was read**, not the full text. Several full texts were blocked: the Springer paywall redirected, the Hull repository returned 403 and the NBER PDF timed out. Numbers below come only from what was actually read, and each one is labelled. Anything not found is listed under Gaps rather than filled in from memory.

Project context, for the reader: spot only, long/flat, BTC ETH BNB SOL XRP on Binance, 0.1% fee + 0.05% slippage per side (about 0.30% round trip). The project's own Donchian/SMA/RSI rules on hourly data did not beat volatility-matched buy and hold.

## 1. Time-series momentum (TSMOM) and trend following in crypto: what survives costs and data-snooping, and has it decayed?

### Takeaway
The peer-reviewed evidence that trend/MA rules predict BTC returns is real, but it comes mostly from **daily data ending around 2018-2019**. Most of these papers either ignore costs or report them only as "breakeven costs". The one study with large data-snooping corrections (Hudson & Urquhart 2021) reports predictability. However, a snippet from the full text says it found **no out-of-sample predictability for Bitcoin**. The strongest recent practitioner-style result (Zarattini, Pagani & Barbon 2025, SSRN preprint) reports net Sharpe above 1.5, but that is for a **volatility-sized, rotating top-20 portfolio**. Its abstract does not show an out-of-sample split. Nothing found here shows a hourly long/flat rule on 5 large coins beating volatility-matched buy and hold after about 0.3% round-trip costs.

### Cited Findings

**Liu & Tsyvinski (2021), "Risks and Returns of Cryptocurrency", Review of Financial Studies 34(6):2689-2727 (peer-reviewed; NBER WP 24877 / SSRN 3226806). Read: abstract and search snippets only; the NBER PDF fetch timed out.**
- Crypto returns have no consistent exposure to stock, currency or commodity factors. Only crypto-specific factors consistently explain return variation, namely time-series momentum and investor-attention proxies (Google searches, Twitter). — [SSRN abstract](https://papers.ssrn.com/abstract=3226806); [EconPapers RFS record](https://econpapers.repec.org/RePEc:oup:rfinst:v:34:y:2021:i:6:p:2689-2727.)
- They report a "strong time-series momentum effect", **weaker for Ethereum** than for Bitcoin and Ripple. For BTC, a one-SD rise in this week's Google searches predicts +1.84% return next week. — [SSRN](https://papers.ssrn.com/abstract=3226806); [CEPR/VoxEU column](https://cepr.org/voxeu/columns/risks-and-returns-cryptocurrencies)
- Weaknesses: the horizon is weekly, and the sample is early, ending before about 2019 in the WP version. The abstract shows no transaction costs and no out-of-sample trading test. This is a return-predictability regression, not a cost-adjusted strategy result.

**Liu, Tsyvinski & Wu (2022), "Common Risk Factors in Cryptocurrency", Journal of Finance 77(2):1133-1177 (peer-reviewed; NBER WP 25882). Read: search snippets of the Cowles WP PDF and the Alpha Architect summary, not the full text.**
- Tested 25 candidate stock-style factors. A three-factor model (crypto market, size, momentum) explains the successful long-short strategies. — [Cowles/Yale WP PDF](https://cowles.yale.edu/sites/default/files/2022-10/LiuTsyvinskiWu2019%20COMMON%20RISK%20FACTORS.pdf); [EconPapers](https://econpapers.repec.org/RePEc:bla:jfinan:v:77:y:2022:i:2:p:1133-1177)
- **Cross-sectional** momentum earns about **2.5% to 4.1% excess weekly returns** depending on the 1-4 week lookback. Momentum is **insignificant among below-median-size coins**. — [Cowles/Yale WP PDF](https://cowles.yale.edu/sites/default/files/2022-10/LiuTsyvinskiWu2019%20COMMON%20RISK%20FACTORS.pdf)
- Costs are not addressed in what was read. Alpha Architect notes that the returns are hypothetical and do not reflect fees. — [Alpha Architect](https://alphaarchitect.com/factors-investing-in-cryptocurrency/)
- Relevance: this is long-short across hundreds of coins, so it **does not map onto spot long/flat on 5 coins**. Weekly long-short returns of that size on a wide coin universe are a red flag for small-coin illiquidity and shorting frictions.

**Detzel, Liu, Strauss, Zhou & Zhu (2021), "Learning and predictability via technical analysis: Evidence from bitcoin and stocks with hard-to-value fundamentals", Financial Management 50(1):107-137, DOI 10.1111/fima.12310 (peer-reviewed). Read: abstract only.**
- Ratios of price to moving averages forecast **daily** BTC returns both in and out of sample. Strategies based on them give "economically significant alpha and Sharpe ratio gains relative to buy-and-hold". The paper also offers an equilibrium-learning rationale for technical analysis. — [IDEAS/RePEc abstract](https://ideas.repec.org/a/bla/finmgt/v50y2021i1p107-137.html)
- The abstract gives **no numbers**: no Sharpe, no R², no sample end and no cost assumptions. Weakness: the sample ends before the 2020-2021 institutionalisation of BTC, and the size of the after-cost gain is unknown from what was read.

**Hudson & Urquhart (2021), "Technical trading and cryptocurrencies", Annals of Operations Research 297:191-220, DOI 10.1007/s10479-019-03357-1 (peer-reviewed; online 2019). Read: abstract via repository/search snippets. The full text was blocked by the Springer paywall and a 403 from Hull.**
- Tested **almost 15,000 rules** from the five main classes on daily BTC, LTC, ETH and XRP. They find predictive power and profitability in every class and every coin, and say this holds after "a number of multiple hypothesis procedures", i.e. data-snooping corrections. Risk-adjusted returns are "substantially higher" than buy and hold. — [Reading CentAUR record](https://centaur.reading.ac.uk/85715); [IDEAS](https://ideas.repec.org/a/spr/annopr/v297y2021i1d10.1007_s10479-019-03357-1.html)
- **Conflicting snippet:** a search-result excerpt of the Springer full text says there was **no predictability for Bitcoin in the out-of-sample period**, while predictability remained in other coins. The same excerpt says the breakeven transaction costs are "substantially higher" than typical crypto costs. This could not be checked against the full text. — [Springer (search excerpt only)](https://link.springer.com/article/10.1007/s10479-019-03357-1)
- Weaknesses: the sample is early (about 2013-2018), and breakeven-cost framing hides the size of the after-cost Sharpe. If the BTC OOS failure is correct, it is the most relevant result here for the project.

**Corbet, Eraslan, Lucey & Sensoy (2019), "The effectiveness of technical trading rules in cryptocurrency markets", Finance Research Letters 31:32-37, DOI 10.1016/j.frl.2019.04.027 (peer-reviewed short letter). Read: metadata/abstract snippets only.**
- Tests moving-average oscillator and trading-range breakout rules on **one-minute BTC data, 2,341,440 observations**. — [EconPapers](https://econpapers.repec.org/RePEc:eee:finlet:v:31:y:2019:i:c:p:32-37); [Bilkent repository](https://repository.bilkent.edu.tr/items/dc8e15f8-5083-44db-8f69-5bb278a8d093)
- Profitability numbers and cost handling were not found in what was read (see Gaps).

**Grobys, Ahmed & Sapkota (2020), "Technical trading rules in the cryptocurrency market", Finance Research Letters 32:101396 (peer-reviewed short letter). Read: abstract only.**
- Daily data for the 11 most-traded coins, **2016-2018**. A variable-length 20-day MA rule "is successful". **Excluding Bitcoin**, it earns **8.76% p.a.** excess return after adjusting for the average market return. The authors conclude crypto markets are inefficient. — [IDEAS](https://ideas.repec.org/a/eee/finlet/v32y2020ics1544612319308852.html)
- Weak evidence for this project: the sample is 3 years and mostly one boom-bust, and the abstract shows no cost, OOS or data-snooping control. The result explicitly **excludes BTC**, so the MA edge did not show up in BTC.

**Fieberg, Liedtke, Poddig, Walker & Zaremba (2025), "A Trend Factor for the Cross Section of Cryptocurrency Returns", JFQA 60(7):3116-3153, DOI 10.1017/S0022109024000747 (peer-reviewed, top journal). Read: abstract page only.**
- CTREND combines price and volume technical indicators over several horizons with machine learning. It predicts returns across more than 3,000 coins, is not subsumed by known factors, and holds across subperiods and market states. Per the abstract it "survives transaction costs and persists in big and liquid coins". It also makes the momentum effect insignificant. — [Cambridge Core](https://www.cambridge.org/core/product/4C1509ACBA33D5DCAF0AC24379148178)
- No magnitudes appear in the abstract. It is a **cross-sectional long-short** factor, so it is not directly usable for spot long/flat. It is the best current peer-reviewed sign that trend information in crypto is not purely a small-coin artefact.

**Zarattini, Pagani & Barbon (2025), "Catching Crypto Trends: A Tactical Approach for Bitcoin and Altcoins", SSRN 5209907 / Swiss Finance Institute RP 25-80 (preprint, not peer-reviewed; posted May 2025, revised Oct 2025). Read: abstract only.**
- Ensemble of Donchian-channel trend models with several lookbacks, plus volatility-based sizing. Tested first on BTC, then on a survivorship-bias-free set of all coins since 2015. A rotating top-20-by-liquidity portfolio reports **net-of-fees Sharpe above 1.5** and **10.8% annual alpha vs BTC**. — [EconPapers](https://econpapers.repec.org/RePEc:chf:rpseri:rp2580); [Barbon's page](https://abarbon.com/papers/catching-crypto-trends)
- A secondary summary reports **18% net CAGR and 11% net alpha** for Jan 2015 to mid-Mar 2025. This differs from the abstract and may come from another version. — [CXO Advisory](https://www.cxoadvisory.com/?p=46798)
- Weaknesses: preprint by authors with a commercial strategy shop (Concretum). Cost levels and the BTC-only figures were not in the abstract, and no OOS or walk-forward split is described. The Sharpe comes from a 20-coin rotation with volatility sizing, not a single-coin long/flat rule.

**Rozario, Holt, West & Ng (2020), "A Decade of Evidence of Trend Following Investing in Cryptocurrencies", arXiv 2009.12155 (preprint, 8 pages). Read: arXiv abstract plus search snippet of the body.**
- The abstract claims walk-forward annualised returns of **255%**. — [arXiv](https://arxiv.org/abs/2009.12155)
- The body (search snippet) says they **assumed negligible fees, spread, slippage and impact**. It also says walk-forward testing with 1-year training and the next-year test found **no predictable and attractive Sharpe ratios**. — [arXiv PDF (snippet)](https://arxiv.org/pdf/2009.12155)
- This is **weak evidence**. The headline number and the paper's own walk-forward finding point in opposite directions, and costs are ignored.

**Methodology warning, 2026 preprint.** An arXiv preprint on walk-forward optimisation of BTC moving averages notes that prior studies "frequently overlook" fees and slippage. — [arXiv 2602.11708 / 2602.10785 (search snippets; not read)](https://arxiv.org/html/2602.10785v1)

### Inferences
- **Post-2021 decay:** no source read here tests BTC/ETH trend rules on 2022-2026 data with peer review. Almost all positive peer-reviewed daily-rule evidence (Detzel, Hudson & Urquhart, Grobys et al., Corbet et al.) uses samples ending around 2018-2019. The Hudson & Urquhart snippet says BTC OOS predictability was already gone. This fits the project's own null result and suggests BTC in particular has become harder to time.
- The evidence that **does** look current and robust (CTREND in JFQA 2025; Zarattini et al. 2025) is **cross-sectional or multi-coin with volatility sizing**. It does not test single-asset long/flat timing. For 5 coins, the realistic carry-over is a daily or weekly multi-lookback trend ensemble with inverse-volatility sizing. That diversifies lookbacks instead of optimising one, and its rebalancing turnover is low enough that 0.3% round-trip costs do not dominate.
- Hourly rules are less supported than daily ones. Turnover at hourly frequency multiplies a 0.30% round-trip cost. No paper found here shows hourly trend rules beating buy and hold after costs of that size on large coins.
- Positive results on ETH, XRP and small coins with weaker or absent BTC results (Grobys et al. exclude BTC; L&T say weaker for ETH) suggest any edge is concentrated in less efficient coins and periods.

### Gaps
- Full-text numbers for Hudson & Urquhart (OOS split, breakeven costs per coin, BTC OOS result): the full text was blocked. The conflict between the abstract and the snippet is unresolved.
- Profitability and costs in Corbet et al. 2019: only metadata was read.
- Detzel et al. Sharpe and alpha magnitudes, sample end, and costs: abstract only.
- Liu & Tsyvinski TSMOM coefficients and any strategy Sharpe: the NBER PDF timed out.
- Zarattini et al.: cost assumptions, BTC-only Sharpe, max drawdown, and whether any period is truly out of sample. Read the SSRN PDF.
- No source was found that tests BNB or SOL trend rules specifically.

## 2. Out-of-sample / post-publication decay of crypto anomalies; replication studies

### Takeaway
No study was found that directly measures **post-publication** decay of crypto anomalies. The closest work is replications of many crypto anomalies (about 34 anomalies across about 3,900 coins, 2014-2022), which find that much of the structure comes from size and volatility. Stock-market benchmarks suggest roughly a third to two-thirds of anomaly returns disappear post-sample or post-publication.

### Cited Findings
- A replication over **3,900+ coins, 2014-2022, covering 34 cross-sectional anomalies**, finds that autocorrelation in factor returns ("factor momentum") is not widespread and comes mainly from size and volatility anomalies. Read: search snippet only; the paper appears to be "Cryptocurrency Factor Momentum" (Quantitative Finance 2023). — [IDEAS QF 23(12):1853-1869](https://ideas.repec.org/a/taf/quantf/v23y2023i12p1853-1869.html); [ICM open record](https://open.icm.edu.pl/items/d9f44e22-0614-4db8-8585-6dcba8906bb5)
- Crypto momentum is "subject to severe crashes", and there is "no consensus" on crypto momentum profits. Read: search snippet only. — [Springer FMPM s11408-025-00474-9](https://link.springer.com/article/10.1007/s11408-025-00474-9)
- Equity benchmark: McLean & Pontiff report a post-publication decline of about 32% on average (WP text: statistical-bias decay of about 10%). Across 241 international anomalies, one study estimates a **38% post-sample and 62% post-publication decline** in equal-weighted returns. Read: search snippets. — [Pontiff WP](https://ivey.uwo.ca/media/3775549/pontiff.pdf); [HU Berlin, Jacobs](https://www.wiwi.hu-berlin.de/en/Professorships/bwl/finance/seminars/papers-fin-acc-res-seminars/17s/jacobs.pdf)

### Inferences
- A reasonable prior is to haircut any published crypto backtest Sharpe by **at least half** before expecting it live. That is the equity post-publication evidence plus the fact that most crypto samples end before 2020. The haircut should be bigger for single-asset timing rules chosen from many candidates.
- Rozario et al. (2020) give a direct in-crypto illustration: walk-forward re-optimisation of MA windows produced no attractive OOS Sharpe, even before costs.

### Gaps
- No crypto-specific post-publication decay study was found. A targeted search, for example "crypto anomalies replication Zaremba" or "cryptocurrency factor zoo", could find one.
- No independent replication of the Liu-Tsyvinski TSMOM result on post-2020 data was found.

## 3. Volume-, on-chain- or funding-based daily signals with credible OOS evidence (brief)

### Takeaway
Thin coverage this pass. The one credible peer-reviewed volume-using signal is CTREND, which mixes price and volume and is cross-sectional. Liu & Tsyvinski's attention proxies (Google/Twitter) predict weekly BTC returns in-sample. **No on-chain or funding-rate study with credible OOS evidence after costs was found or read.**

### Cited Findings
- CTREND (price + volume technical indicators, ML-aggregated) "survives transaction costs and persists in big and liquid coins". — [JFQA 2025](https://www.cambridge.org/core/product/4C1509ACBA33D5DCAF0AC24379148178)
- Google-search attention: a +1 SD shock predicts +1.84% BTC return next week. — [SSRN Liu & Tsyvinski](https://papers.ssrn.com/abstract=3226806)
- Liu, Tsyvinski & Wu include volume among their 25 candidate factors. The three-factor model (market, size, momentum) explains the successful strategies, which implies volume adds little beyond them. — [Cowles/Yale WP](https://cowles.yale.edu/sites/default/files/2022-10/LiuTsyvinskiWu2019%20COMMON%20RISK%20FACTORS.pdf)

### Inferences
- Funding rates are a perpetual-futures signal. For a spot-only project they could only act as a filter on spot timing, and no OOS evidence for that use was found.

### Gaps
- On-chain signals (MVRV, exchange flows, active addresses) and funding-rate signals: not researched within the tool budget. Treat them as unproven for this project.

## 4. Typical realistic Sharpe ratios and drawdowns for long/flat trend rules on BTC/ETH vs buy and hold

### Takeaway
**No source read here gives an after-cost Sharpe and max drawdown for a simple long/flat BTC or ETH trend rule tested out of sample**, so no figure can be quoted. The only net Sharpe found (above 1.5) is for a volatility-sized 20-coin rotation in a non-peer-reviewed preprint. The peer-reviewed papers report gains "relative to buy-and-hold" without numbers in their abstracts.

### Cited Findings
- Zarattini et al.: net Sharpe above 1.5 and 10.8% alpha vs BTC for a top-20 rotation. No drawdown appears in the abstract. — [EconPapers](https://econpapers.repec.org/RePEc:chf:rpseri:rp2580)
- Detzel et al.: "economically significant alpha and Sharpe ratio gains relative to buy-and-hold" on daily BTC, with no numbers in the abstract. — [IDEAS](https://ideas.repec.org/a/bla/finmgt/v50y2021i1p107-137.html)
- Rozario et al.: walk-forward MA optimisation gave no predictable attractive Sharpe, even with costs ignored. — [arXiv](https://arxiv.org/pdf/2009.12155)

### Inferences
- What the cited studies consistently show, as opposed to any reported number, is this. A long/flat trend rule mainly **cuts drawdowns** by sitting out long bear markets. It does not usually raise the Sharpe much once compared with **volatility-matched** buy and hold. Comparing against plain buy and hold flatters the trend rule, because being flat about half the time lowers volatility on its own. This matches the project's own finding.
- The project's test against volatility-matched buy and hold is stricter than most of the literature cited here, which compares with plain buy and hold. A null result under that test does not contradict the papers.

### Gaps
- No after-cost max-drawdown and Sharpe pairs for BTC/ETH long/flat 50/200-day SMA or Donchian rules, from 2018 to 2026, were found in a peer-reviewed source. This is the single most useful missing number. Read Zarattini et al.'s BTC-only section and the Hudson & Urquhart full text to try to fill it.
