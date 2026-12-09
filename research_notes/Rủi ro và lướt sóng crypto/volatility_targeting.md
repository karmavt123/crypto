# Volatility targeting / volatility-managed portfolios (focus: crypto, long/flat, no leverage)

Scope note: written for a spot-only, long/flat project on 5 large coins (BTC ETH BNB SOL XRP), Binance, 0.1% fee + 0.05% slippage per side, hourly data. Already covered elsewhere and NOT repeated here: Bailey/López de Prado PBO and DSR, Deprez & Frömmel 2024, Bysik & Ślepaczuk 2026, Grobys survivor momentum 2026.

Reading-depth legend: [FULL] = full text read (via PDF text extraction); [PARTIAL] = abstract plus search-engine summaries of the body; [ABSTRACT] = abstract or secondary summary only; [MEMORY] = from prior knowledge, not re-verified in this session.

## Q1. Moreira & Muir (2017) and the critiques: do the gains survive out-of-sample, costs, and a leverage cap of 1?

### Takeaway
In-sample, scaling exposure by 1/lagged variance gives positive alphas for the equity market and most factors, and the result replicates. But out-of-sample, real-time versions do not beat buy-and-hold on Sharpe or certainty-equivalent return for most strategies (Cederburg et al. 2020). After costs, only the volatility-managed market portfolio survives (Barroso & Detzel 2021). The one robust exception across all critiques is momentum: volatility-scaling improved all 9 momentum strategies in Cederburg et al. The robust, assumption-light benefit is thinner tails and lower vol-of-vol, not a higher Sharpe (Harvey et al. 2018).

### Cited Findings
**Moreira, A. & Muir, T. (2017), "Volatility-Managed Portfolios", Journal of Finance 72(4), 1611-1644. Peer-reviewed. [MEMORY + secondary]**
- Claim: managed portfolios that cut risk when variance is high produce large alphas, higher Sharpe ratios and large utility gains for mean-variance investors. This holds for the market, value, momentum, profitability, ROE, investment and BAB factors, and the currency carry trade. Weight = c / lagged realised variance (previous month's daily returns); c is set so that the managed and unmanaged series have the same full-sample volatility. That constant uses look-ahead information. — summarised in [Cederburg et al. 2020](https://www.lehigh.edu/~xuy219/research/COWY.pdf) and [Harvey et al. 2018](https://people.duke.edu/~charvey/Research/Published_Papers/P135_The_impact_of.pdf)
- Replicated in-sample numbers (Cederburg et al.'s extended sample, Table 3): volatility-managed market alpha 4.63%/yr, appraisal ratio 0.32. The ex post optimal mix (72% scaled MKT + 28% raw MKT) has Sharpe 0.53 vs 0.42 for the market. Volatility-managed momentum alpha 12.39%/yr. — [Cederburg et al. 2020, FULL](https://www.lehigh.edu/~xuy219/research/COWY.pdf)
- Harvey et al. note that Moreira & Muir scale by variance in the main analysis but show in a robustness check that scaling by volatility works equally well. Volatility scaling has lower turnover than variance scaling. — [Harvey et al. 2018, FULL](https://people.duke.edu/~charvey/Research/Published_Papers/P135_The_impact_of.pdf)

**Cederburg, S., O'Doherty, M.S., Wang, F. & Yan, X.S. (2020), "On the performance of volatility-managed portfolios", Journal of Financial Economics 138(1), 95-117. Peer-reviewed. [FULL, text extracted from the authors' PDF]**
- 103 equity strategies (9 factors + 94 anomalies). Direct head-to-head comparisons: 53 positive and 50 negative Sharpe differences, few significant (8 significantly positive, 4 significantly negative). — [COWY](https://www.lehigh.edu/~xuy219/research/COWY.pdf)
- **Momentum is the exception**: volatility management improves Sharpe for all 9 momentum strategies, 5 of them significantly at 5%. Outside momentum, only ROE, BAB and the enterprise multiple improve significantly. It significantly hurts 4 strategies, including long-term reversal and 1/price. — [COWY](https://www.lehigh.edu/~xuy219/research/COWY.pdf)
- Mechanism: volatility management works if volatility is persistent and the risk-return relation is flat (or negative). A bootstrap under "persistent volatility, no risk-return relation" would give about 66/103 positive differences. The observed 53 rejects that null (p = 0.01), implying risk-return relations tend to be positive. — [COWY](https://www.lehigh.edu/~xuy219/research/COWY.pdf)
- Leverage: the 99th percentile of required leverage exceeds 400% for every scaled factor and reaches 864% for momentum. Median exposure is about 1. — [COWY](https://www.lehigh.edu/~xuy219/research/COWY.pdf)
- Real-time combination strategies (expanding window, 120-month initial training, γ=5, leverage |y| ≤ 5) earn lower CER than the original portfolio in 72 of 103 cases. The market factor out-of-sample: Sharpe 0.42 (managed combo) vs 0.46 (raw), CER 1.56% vs 1.75%/yr. The in-sample market gain is concentrated around the Great Depression. — [COWY](https://www.lehigh.edu/~xuy219/research/COWY.pdf)
- **Leverage cap of 1**: the authors state their conclusions are "robust to imposing leverage constraints as low as one" and that the cap does not systematically improve performance. My reading of the extracted Table 7 (the column layout was scrambled, so treat this as uncertain): with |y| ≤ 1.0, about 49 positive / 54 negative Sharpe differences and about 38 / 65 CER differences. Important caveat: their "leverage" caps the sum of absolute weights in a mean-variance mix of the scaled and raw factor. That is not the same as "scale-down-only" volatility targeting on a long-only asset. — [COWY](https://www.lehigh.edu/~xuy219/research/COWY.pdf)
- I found no transaction-cost analysis in the extracted text. Costs are not the focus of COWY. — [COWY](https://www.lehigh.edu/~xuy219/research/COWY.pdf)

**Liu, F., Tang, X. & Zhou, G. (2019), "Volatility-Managed Portfolio: Does It Really Work?", Journal of Portfolio Management 46(1). Peer-reviewed (practitioner journal). [ABSTRACT via secondary]**
- Argues that Moreira & Muir's market strategy has look-ahead bias, because the scaling constant uses full-sample volatility. With real-time constants (fixed or rolling windows), the maximum drawdown is 68%-93% in almost all cases, and the strategy beats the market only around the financial crisis. — [WUSTL profile](https://profiles.wustl.edu/en/publications/volatility-managed-portfolio-does-it-really-work/); [ProQuest](https://www.proquest.com/docview/2310945816)
- Grobys et al. (2025) cite Liu et al. (2019) as saying the Barroso & Santa-Clara (2015) risk-managed momentum (targeting a fixed vol) is NOT subject to this look-ahead bias. — [Grobys et al. 2025 record](https://osuva.uwasa.fi/handle/10024/20018)
- Weakness: I did not read the full text. The 68-93% MDD figure comes from the abstract and refers to the leveraged, uncapped market strategy.

**Barroso, P. & Detzel, A. (2021), "Do limits to arbitrage explain the benefits of volatility-managed portfolios?", Journal of Financial Economics 140(3), 744-767. Peer-reviewed. [ABSTRACT]**
- After transaction costs, even with six cost-mitigation strategies, volatility management of factors other than the market gives zero abnormal returns and significantly lower Sharpe ratios. The managed market portfolio survives costs, and its gains are concentrated in easy-to-arbitrage stocks and in high-sentiment periods. — [RePEc](https://econpapers.repec.org/RePEc:eee:jfinec:v:140:y:2021:i:3:p:744-767); [SUFE summary](https://academicnewsletter.sufe.edu.cn/info/355328)

**Harvey, C.R., Hoyle, E., Korgaonkar, R., Rattray, S., Sargaison, M. & Van Hemert, O. (2018), "The Impact of Volatility Targeting", Journal of Portfolio Management 45(1), 14-33. Peer-reviewed (practitioner journal; Man AHL authors). [FULL, text extracted]**
- More than 60 assets, daily data from 1926. Volatility targeting raises Sharpe only for "risk assets" (equities, credit) and portfolios heavy in them (60/40, risk parity). The effect on bonds, FX and commodities is negligible, and bonds 1963-2017 show a decrease. — [Harvey et al.](https://people.duke.edu/~charvey/Research/Published_Papers/P135_The_impact_of.pdf)
- US equities 1927-2017: Sharpe 0.40 unscaled vs 0.48-0.51 scaled. The result is not very sensitive to the EWMA half-life. Vol-of-vol fell from 4.6% to 1.8% (per secondary summaries). — [Harvey et al.](https://people.duke.edu/~charvey/Research/Published_Papers/P135_The_impact_of.pdf); [Alpha Architect](https://alphaarchitect.com/volatility-targeting-improves-risk-adjusted-returns/)
- The robust effect across all assets: lower probability of extreme returns, lower vol-of-vol, and lower maximum drawdown for balanced and risk-parity portfolios. Both tails are cut. — [Harvey et al.](https://people.duke.edu/~charvey/Research/Published_Papers/P135_The_impact_of.pdf)
- Explanation: the Sharpe gain comes from the leverage effect (negative return/volatility correlation). Because of it, 1/vol sizing acts as a short-term time-series momentum overlay. Across assets, the "momentumness" of 1/vol (its correlation with past 21-day returns) explains R² = 45% (20-day half-life) to 60% (90-day half-life) of the cross-sectional Sharpe improvement. — [Harvey et al.](https://people.duke.edu/~charvey/Research/Published_Papers/P135_The_impact_of.pdf)
- Weaknesses: results are shown at 10% full-sample realised volatility, so the normalising constant uses ex post information. Leverage is not capped. Costs are tiny (1 bp per unit traded for equities) and irrelevant to crypto. Harvey et al. are cited among the studies with look-ahead bias in the scaling factor. — [Harvey et al.](https://people.duke.edu/~charvey/Research/Published_Papers/P135_The_impact_of.pdf); [core.ac.uk paper citing look-ahead bias](https://core.ac.uk/download/328853217.pdf)

**Later work (background, not read in full)**
- Wang & Yan (2021, Journal of Banking & Finance): downside-volatility-managed portfolios beat total-volatility-managed ones out-of-sample across 9 factors and 94 anomalies. [ABSTRACT] — [Wang & Yan PDF](https://www.lehigh.edu/~xuy219/research/Downside.pdf)
- DeMiguel, Martín-Utrera & Uppal (2024, Journal of Finance 79(6), 3859-3891): a conditional multifactor volatility-managed portfolio beats its unconditional counterpart out-of-sample and net of costs. They cite Barroso & Detzel for the failure of single-factor scaling after costs. [ABSTRACT] — [LBS repository](https://lbsresearch.london.edu/id/eprint/3716)

### Inferences
- For a long-only asset that is not an equity factor, the evidence for a Sharpe gain is weak. The evidence for tail and drawdown reduction is strong. Expect "same or slightly better Sharpe, lower MDD, lower vol-of-vol", not alpha.
- A leverage cap of 1 (scale-down only) removes the upside half of the Moreira-Muir bet, which was to lever up in calm periods. What remains is a de-risking rule. No paper I found tests the exact "min(1, target/σ)" long-only rule with costs on equities. The COWY |y| ≤ 1 test is a different construction, though its result (no systematic improvement) points the same way.
- Momentum and trend strategies are where volatility scaling has the strongest out-of-sample support (COWY's 9/9). This matters here, since the project's strategy is trend/momentum-like.
- The Harvey mechanism (leverage effect → implicit momentum) may be absent in crypto (see Q4). If so, part of the equity-style Sharpe gain should not be expected for BTC.

### Gaps
- I did not read the full text of Moreira & Muir 2017, Liu-Tang-Zhou 2019 or Barroso-Detzel 2021. Specific numbers for those are abstract-level or from memory.
- The exact mapping of COWY Table 7 leverage rows is uncertain (PDF columns scrambled).
- I found no equity study of a capped (≤ 100%) long-only volatility target with realistic costs and a real-time constant.

## Q2. Crypto-specific evidence (volatility-scaled crypto momentum, BTC volatility targeting)

### Takeaway
Peer-reviewed crypto evidence is thin. The best item is Grobys et al. (2025, FMPM): Barroso & Santa-Clara-style volatility scaling raises the average weekly payoff of cross-sectional crypto momentum by more than 200% and makes factor alphas significant, but it does NOT reduce tail risk or crash risk. That paper is long-short, not long/flat. I found no peer-reviewed paper that tests long/flat BTC/ETH volatility targeting with realistic costs. The preprints that report high Sharpe ratios (1.8-5.7) should be treated as weak evidence.

### Cited Findings
**Grobys, K., Kolari, J.W., Sandretto, D., Shahzad, S.J.H. & Äijö, J. (2025), "Cryptocurrency momentum has (not) its moments", Financial Markets and Portfolio Management, DOI 10.1007/s11408-025-00474-9. Peer-reviewed. [ABSTRACT + search summaries; the full text was paywalled or bot-blocked]**
- Tests Barroso & Santa-Clara (2015) risk-managed momentum (scaling to a constant target vol using lagged realised vol) on cryptocurrencies. Plain crypto momentum: insignificant average raw payoff of 0.90% per week (full sample). Most risk-managed variants raise the weekly average raw return by more than 200%. Factor-adjusted intercepts are significant at 5%. — [Springer](https://link.springer.com/article/10.1007/s11408-025-00474-9); [Osuva record](https://osuva.uwasa.fi/handle/10024/20018)
- Risk management "does not significantly change the tail risk" of crypto momentum, and crypto momentum is subject to severe crashes. — [Osuva record](https://osuva.uwasa.fi/handle/10024/20018)
- Not found: Sharpe, MDD, turnover, cost assumptions, sample period, number of coins, lookback. Weakness: weekly long-short cross-sectional design. It is not directly transferable to a long/flat 5-coin portfolio.

**Han, Kang & Ryu, "Time-Series and Cross-Sectional Momentum in the Cryptocurrency Market" (possibly Journal of Financial Markets 2024; venue UNCONFIRMED). [ABSTRACT/snippet]**
- Net of costs, many momentum portfolios lose profitability. Time-series momentum is better supported than cross-sectional momentum. A long-only-when-bullish rule defends well in downturns, and the gains are concentrated in bull markets. — [AUT conference PDF](https://acfr.aut.ac.nz/__data/assets/pdf_file/0009/918729/Time_Series_and_Cross_Sectional_Momentum_in_the_Cryptocurrency_Market_with_IA.pdf)
- Not verified whether that paper volatility-scales positions.

**Preprints and working papers (WEAK evidence, not peer-reviewed)**
- arXiv 2602.11708 (2026), "Systematic Trend-Following with Adaptive Portfolio Construction ... Cryptocurrency Markets": a volatility-scaled TSMOM benchmark reports Sharpe 1.83 vs buy-and-hold BTC 0.17, Jan 2022-Dec 2024. Costs are 4 bp taker fee + slippage + funding, which means a perpetual-futures setting, not spot. The test window is short (3 years) and starts in a bear market. — [arXiv](https://arxiv.org/pdf/2602.11708)
- Zenodo working paper: volatility-scaled TSMOM (Moskowitz-Ooi-Pedersen style, monthly rebalancing) on BTC/ETH. It reports underperformance vs buy-and-hold of 7.67% pre-spot-ETF and outperformance of 20.95% post-ETF. Unreviewed, and the units are unclear from the snippet. — [Zenodo](https://zenodo.org/records/19671502)
- Karassavidis (SSRN 5821842): an RSI momentum filter plus ATR volatility sizing on BTC/ETH reports "significant excess returns" with regime-adaptive optimisation. This is a parameter-optimised SSRN paper with a high risk of overfitting. — [SSRN](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=5821842)
- Nottingham Trent working paper (2020): a volatility-scaled TSMOM predictor (TSMSV) outperforms raw TSMOM for next-day BTC return prediction. This is a predictability test, not a cost-inclusive portfolio. — [NTU PDF](https://irep.ntu.ac.uk/id/eprint/41292/1/1374791_Cheah.pdf)
- arXiv 2511.13239 ("Talyxion"): risk-managed crypto allocation reports Sharpe up to 5.72. This is implausibly high, so treat it as an in-sample artefact until checked. — [arXiv](https://arxiv.org/pdf/2511.13239)
- A Medium post reports volatility-managed crypto portfolios with more than 3x the Sharpe and 1/3 the drawdown of equal weight. The author notes a small sample. Not research-grade. — [Medium](https://medium.com/coinmonks/whats-vol-got-to-do-with-it-886b57c2d762)

**Adjacent crypto findings (low-vol sorting, not scaling)**
- Pyo & Jang (2026, Finance Research Letters 97): a significant low-volatility premium in the cross-section of coins after 2017. — [RePEc](https://ideas.repec.org/a/eee/finlet/v97y2026ics1544612326003818.html)
- Finance Research Letters (2021), low-vol strategies for liquid coins: concentrated low-vol portfolios with 6-12 month lookback and holding period earn significant excess returns, and a stop-loss cuts downside markedly. — [ScienceDirect](https://www.sciencedirect.com/science/article/pii/S1544612321004116)

### Inferences
- The only peer-reviewed crypto volatility-scaling evidence (Grobys et al. 2025) says scaling raises the mean but does not fix crash risk. For a long/flat book, a separate trend or stop filter is still needed for crashes. Volatility scaling is not a substitute.
- Cost arithmetic for this project (my calculation, not from a source): a round trip costs 0.30% (2 × (0.10% + 0.05%)). Harvey et al. measure turnover in round trips of the mean exposure per year. At, say, 5-10 round trips/yr from continuous re-scaling, drag would be 1.5-3%/yr. Hourly re-scaling with a short estimator could be far higher. A no-trade band (rebalance only when the target weight moves more than X%) is essential.

### Gaps
- I found no peer-reviewed paper with long/flat, unlevered volatility targeting on BTC/ETH/BNB/SOL/XRP spot with explicit costs, out-of-sample design, Sharpe and MDD. This is the main gap. The project would have to test it directly.
- Grobys et al. 2025: sample, lookback, Sharpe, MDD and cost numbers not retrieved (paywall and bot block).
- Han, Kang & Ryu: venue and whether they volatility-scale, both unconfirmed.

## Q3. Which estimator, lookback and rebalancing frequency; how much turnover and cost

### Takeaway
Results are not very sensitive to the estimator. In equities, EWMA half-lives of about 10-90 days give similar Sharpe. Intraday (5-minute) realised vol gives a slight improvement at similar turnover. Volatility scaling has lower turnover than variance scaling. Shorter half-lives trade more. In Barroso & Santa-Clara, momentum's benefit is robust to 1-, 3- and 6-month vol windows. Crypto-specific estimator comparisons with costs were not found.

### Cited Findings
- Harvey et al.: EWMA of squared returns (zero mean assumed), half-lives from short to 90 days. 270 days of warm-up (three half-lives of the slowest estimator). The Sharpe for US equities is 0.48-0.51 across half-lives, i.e. "not very sensitive". — [Harvey et al.](https://people.duke.edu/~charvey/Research/Published_Papers/P135_The_impact_of.pdf)
- Harvey et al. cost example: with a 10-day half-life, cost ≈ 2 × 1 bp × 71% mean exposure × 4.66 round trips/yr = 0.066%/yr, and the net Sharpe is 0.4766 vs gross 0.4831. A 4.66 round-trip turnover is the figure to scale against crypto costs: at 0.30% per round trip, the same turnover would cost about 2 × 0.15% × exposure × 4.66 ≈ 1-1.4%/yr (my extrapolation). — [Harvey et al.](https://people.duke.edu/~charvey/Research/Published_Papers/P135_The_impact_of.pdf)
- Intraday data: for S&P 500 and 10-year Treasury futures, 5-minute-bar vol estimates slightly improve Sharpe, vol-of-vol and left tail compared at similar turnover. — [Harvey et al.](https://people.duke.edu/~charvey/Research/Published_Papers/P135_The_impact_of.pdf)
- Volatility scaling (not variance) has lower turnover. Moreira & Muir show volatility scaling performs equally well. — [Harvey et al.](https://people.duke.edu/~charvey/Research/Published_Papers/P135_The_impact_of.pdf)
- Barroso & Santa-Clara's momentum risk management is robust to 1-, 3- or 6-month realised-vol windows. — cited in [COWY](https://www.lehigh.edu/~xuy219/research/COWY.pdf)
- A slower estimator (90-day half-life) gave a higher R² (60%) linking Sharpe gain to momentumness than a 20-day half-life (45%). This is not a performance ranking. — [Harvey et al.](https://people.duke.edu/~charvey/Research/Published_Papers/P135_The_impact_of.pdf)

### Inferences
- For hourly crypto data: compute realised vol from hourly returns (the intraday-RV analogue), smooth with an EWMA half-life of about 10-30 days, rebalance daily or on a band, and cap the weight at 1. Robustness across half-lives should be tested and reported, not optimised.

### Gaps
- No crypto paper found that compares EWMA, rolling-window, GARCH and intraday RV estimators for volatility targeting net of costs.

## Q4. When volatility targeting fails; the volatility-return relation in crypto

### Takeaway
Volatility targeting fails when the risk-return relation is positive (high vol is paid for), when volatility is not persistent, or when the leverage effect is absent. In that last case 1/vol sizing does not add momentum. BTC has shown an inverted asymmetry (volatility rises more after positive shocks), which has shrunk over time. Evidence for a classic leverage effect in crypto is mostly absent at daily frequency. So the equity mechanism behind the Sharpe gain is weak or reversed in crypto. In bull-run rallies, volatility targeting cuts exposure exactly when returns are highest.

### Cited Findings
- Volatility management needs persistent volatility and a flat or negative risk-return relation. Across 103 equity strategies, the data imply positive risk-return relations, which degrade volatility management. — [COWY](https://www.lehigh.edu/~xuy219/research/COWY.pdf)
- The Sharpe gain comes from the leverage effect, which is confined to risk assets. Where it is absent (bonds, FX, commodities), the Sharpe effect is negligible. — [Harvey et al.](https://people.duke.edu/~charvey/Research/Published_Papers/P135_The_impact_of.pdf)
- Takaishi (2021, PLoS ONE 16(2): e0246209; arXiv 2102.07425), peer-reviewed [ABSTRACT]: BTC shows an inverted volatility asymmetry whose magnitude varies over time and "recently, it has become small". The pattern also appears in higher-frequency returns, and it weakens as the market becomes more efficient. — [arXiv](https://arxiv.org/abs/2102.07425)
- Mixed evidence [secondary summaries]: some EGARCH studies find no significant asymmetry for BTC (Chi & Hao 2020). Kakinaka & Umeno (2022) find an inverse asymmetric volatility effect in minor coins at larger scales. A 2024 study finds no significant daily leverage effect across the crypto market. — [PMC article](https://pmc.ncbi.nlm.nih.gov/articles/PMC7850481); [Kyoto repository](https://repository.kulib.kyoto-u.ac.jp/dspace/bitstream/2433/277453/1/j.ribaf.2022.101754.pdf); [arXiv 2404.04962](https://arxiv.org/html/2404.04962v1)
- Crypto momentum crashes are not mitigated by volatility scaling (tail risk unchanged). — [Grobys et al. 2025](https://osuva.uwasa.fi/handle/10024/20018)
- Out-of-sample failures in equities are caused by structural instability: the in-sample market gain was concentrated around the Great Depression. — [COWY](https://www.lehigh.edu/~xuy219/research/COWY.pdf)

### Inferences
- In crypto, an inverted asymmetry means that a fixed volatility target will tend to cut exposure after strong up-moves, such as the 2017, 2020-21 and 2024 bull legs. That works against a trend strategy's main profit source. This is a concrete reason to expect lower CAGR, and possibly lower Sharpe, for capped long/flat volatility targeting on BTC. Drawdown reduction is still plausible. It should be tested, not assumed.
- Alternatives worth testing: a downside-volatility estimator (Wang & Yan 2021 found it beats total vol out-of-sample in equities), or scaling only when the trend signal is off or weak.

### Gaps
- Whether the inverted asymmetry holds for ETH, BNB, SOL and XRP after 2021 at hourly frequency was not established by any source I read.
- No paper found that directly links the crypto volatility-return relation to volatility-targeting performance.
