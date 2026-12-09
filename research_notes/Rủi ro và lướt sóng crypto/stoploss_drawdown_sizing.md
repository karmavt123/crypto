# Stop-loss rules, drawdown control, circuit breakers and position sizing for long/flat crypto strategies

Context: spot only, long/flat, no leverage, BTC ETH BNB SOL XRP on Binance, cost 0.1% fee + 0.05% slippage per side (0.3% round trip). Research budget: about 17 tool calls. Full text was read only for Bailey & López de Prado (2015), pages 1-12 (sections 1-9). Everything else is abstract, publisher-page or secondary-summary level, as flagged on each item.

Source evidence levels used below:
- [PR-full] peer reviewed, full text read
- [PR-abs] peer reviewed, abstract or index page only
- [PP-abs] preprint or working paper, abstract or summary only
- [2nd] secondary summary (blog or practitioner), weak

---

## 1. Kaminski & Lo (2014) and Han, Zhou & Zhu (2016): when do stop-losses add value?

### Takeaway
Theory: a simple 0/1 stop-loss (go to cash or bonds after a loss threshold, re-enter later) always lowers expected return if prices follow a random walk. It can raise expected return only if returns have momentum (positive serial correlation) or regime switches. On mean-reverting returns it hurts. Empirical gains exist for US equities (monthly data) and for stock momentum portfolios, but the momentum result is gross of costs and probably overfitted to a few crashes.

### Cited Findings
- **Kaminski, K. M. & Lo, A. W. (2014). "When do stop-loss rules stop losses?" *Journal of Financial Markets* 18, 234-254. Working paper version: SIFR Research Report 63 (2008).** [PR-abs] I read the abstract and the IDEAS/RePEc page only. The MIT PDF returned HTTP 429. — [IDEAS](https://ideas.repec.org/p/hhs/sifrwp/0063.html); [RePEc journal record](https://econpapers.repec.org/RePEc:eee:finmar:v:18:y:2014:i:c:p:234-254); [MIT DSpace](https://dspace.mit.edu/handle/1721.1/114876)
  - They define a "stopping premium": the change in expected return caused by the stop-loss rule. — [IDEAS](https://ideas.repec.org/p/hhs/sifrwp/0063.html)
  - Under the Random Walk Hypothesis, simple 0/1 stop-loss rules always reduce expected return. With momentum they can add value. — [IDEAS](https://ideas.repec.org/p/hhs/sifrwp/0063.html)
  - They also test a regime-switching model with periodic "flights to quality" as a possible explanation for the empirical results. — [IDEAS](https://ideas.repec.org/p/hhs/sifrwp/0063.html)
  - Empirical test (working paper): buy-and-hold US equities, with long-term US government bonds as the stop-out asset, monthly data from Jan 1950 to Dec 2004. Some rules add 50-100 bp per month **during stop-out periods**. This is a conditional figure, not an unconditional annual alpha. — [IDEAS](https://ideas.repec.org/p/hhs/sifrwp/0063.html)
  - A search summary of the journal version says it used daily futures data, and that at longer sampling frequencies some stop-loss policies raise expected return while cutting volatility substantially. I could not verify this against the PDF. — [MIT DSpace](https://dspace.mit.edu/handle/1721.1/114876)
  - Not verified: the cost assumptions and exact thresholds. The rules hold a safe asset (bonds) in the stop-out state, which earns a return. A crypto bot that goes flat in USDT earns nothing, so the bond leg of their premium does not transfer.
- **Han, Y., Zhou, G. & Zhu, Y. (2014-2016). "Taming momentum crashes: A simple stop-loss strategy." SSRN working paper (first draft Jan 2014, updated 2016).** [PP-abs / 2nd] I did not read the full text, and I did not confirm the journal venue. — [CXO Advisory summary](https://www.cxoadvisory.com/technical-trading/stop-losses-to-avoid-stock-momentum-crashes/); [Alpha Architect summary](https://alphaarchitect.com/2016/08/taming-the-momentum-roller-coaster-fact-or-fiction/); [EconBiz record](https://www.econbiz.de/Record/taming-momentum-crashes-a-simple-stop-loss-strategy-han-yufeng/10013006637/Errorreport)
  - Rule: within the month, sell an individual stock in the momentum portfolio when it falls a threshold (e.g. 15%) below its formation price. The 2016 version adds a next-day limit order at 1.5 times the threshold, so a 15% stop becomes 22.5%. — [CXO](https://www.cxoadvisory.com/technical-trading/stop-losses-to-avoid-stock-momentum-crashes/)
  - Reported results for equal-weighted US stock momentum with a 15% stop, as given by CXO: average monthly return 0.99% rises to 1.93%, Sharpe 0.17 rises to 0.40, and the worst month improves from -49.8% to -17.4%. **These are gross of trading costs.** — [CXO](https://www.cxoadvisory.com/technical-trading/stop-losses-to-avoid-stock-momentum-crashes/)
  - Weaknesses CXO flags: costs could be extreme for illiquid stocks that are being stopped out, the thresholds and multipliers may be data-snooped, and the benefit may depend on a handful of crashes (for example 2009). — [CXO](https://www.cxoadvisory.com/technical-trading/stop-losses-to-avoid-stock-momentum-crashes/)
  - The paper also includes an equilibrium model in which stop-loss traders change prices by the value of a barrier option. — [Alpha Architect](https://alphaarchitect.com/2016/08/taming-the-momentum-roller-coaster-fact-or-fiction/)

### Inferences
- Whether a stop-loss adds value is an empirical question about the return process of the **strategy's own P&L**, not of the coin. A stop added on top of a trend-following long/flat signal adds value only if that strategy's returns stay autocorrelated after the signal has already used the trend. This is testable: measure the autocorrelation of the strategy's daily returns, and the stopping premium from Kaminski-Lo style 0/1 rules, out of sample.
- With 0.3% round-trip cost, each stop-out and re-entry costs about 0.3% plus the gap on fills. A stop that fires often on noise turns a small positive stopping premium into a negative one.

### Gaps
- I did not obtain the journal version's exact propositions (AR(1) formula for the stopping premium), the futures sample, or the cost treatment, because the MIT PDF returned 429. Re-fetch from [MIT DSpace](https://dspace.mit.edu/bitstream/handle/1721.1/114876/Lo_When%20Do%20Stop-Loss.pdf).
- I did not confirm Han-Zhou-Zhu's final publication venue or net-of-cost figures.

---

## 2. Crypto evidence on stop-loss, trailing stop and take-profit rules

### Takeaway
The crypto evidence is thin and mostly weak. One peer-reviewed paper (Sadaqat & Butt 2023) reports that stop-losses improve cross-sectional crypto momentum, but its abstract gives no thresholds or cost treatment. The other sources are 2026 arXiv preprints from a commercial group (perpetual futures with leverage and shorts, so not our setting) with internal inconsistencies, and blogs. I found no rigorous, net-of-cost study of stop rules on spot long/flat large-cap crypto.

### Cited Findings
- **Sadaqat, M. & Butt, H. A. (2023). "Stop-loss rules and momentum payoffs in cryptocurrencies." *Journal of Behavioral and Experimental Finance* 39, 100833. DOI 10.1016/j.jbef.2023.100833.** [PR-abs] Abstract only.
  - Sample: 147 cryptocurrencies, Jan 2015 to Jun 2022. Stop-loss momentum gives higher returns, Sharpe and alphas than benchmark momentum strategies "in all market states". The authors explain this through prospect theory and the disposition effect.
  - The abstract reports no thresholds, no numbers and no cost assumptions. Cross-sectional momentum on 147 coins (many illiquid) is far from a 5-coin long/flat setup.
  - — [IDEAS](https://ideas.repec.org/a/eee/beexfi/v39y2023ics2214635023000473.html)
- **Grobys, K., Kolari, J. W., Sandretto, D., Shahzad, S. J. H. & Äijö, J. (2025). "Cryptocurrency momentum has (not) its moments." *Financial Markets and Portfolio Management*. DOI 10.1007/s11408-025-00474-9.** [PR-abs] Abstract and excerpts via search.
  - Large-cap crypto momentum, equal-weighted, is prone to severe crashes.
  - Volatility management in the style of Barroso & Santa-Clara (2015) raises the weekly average raw return by more than 200% versus plain momentum.
  - However, risk management "does not significantly change the tail risk": power-law tail exponents are statistically the same.
  - Cost treatment not verified.
  - — [Springer](https://link.springer.com/article/10.1007/s11408-025-00474-9); [open access, Univ. Vaasa](https://osuva.uwasa.fi/handle/10024/20018)
- **Bui, D. & Nguyen, T. (2026). "Systematic Trend-Following with Adaptive Portfolio Construction: Enhancing Risk-Adjusted Alpha in Cryptocurrency Markets." arXiv:2602.11708 (Talyxion Research).** [PP-abs, HTML body read via summary] **Weak evidence.**
  - Setup: Binance perpetuals, 6-hour bars, long/short with a 70/30 split, monthly re-optimised parameters, ATR trailing stop `stop = max(prior stop, price - α·ATR)`, plateau α ∈ [2.0, 3.5], optimum near 2.5.
  - Costs: 4 bp taker fee, volume-linked slippage and funding. Sharpe falls from 2.87 at 0 bp to 2.41 at 4 bp, 2.01 at 8 bp and 1.62 at 12 bp.
  - Out of sample, 2022-2024: Sharpe 2.41, max drawdown -12.7%.
  - Ablation: without the trailing stop, Sharpe 1.68 and max drawdown -22.4%. The authors say the stop contributes the most to performance.
  - Red flags: the reported Sharpe does not match the table inputs ((40.5-4.5)/16.8 ≈ 2.14), and the evaluation period conflicts between Jan 2022-Dec 2024 and Jan 2022-Oct 2025. It is from a commercial vendor and is not comparable to spot long/flat: it uses shorts and its cost is about 4 bp versus our 15 bp per side.
  - — [arXiv](https://arxiv.org/html/2602.11708v1)
- **arXiv:2602.10785 (2026), intraday crypto momentum crossover with walk-forward optimisation.** Uses a 0.1% fee per trade and breaks even at about 0.4% per transaction. It is not a stop-loss study. [PP-abs, via search snippet] — [arXiv](https://arxiv.org/html/2602.10785v1)
- **QFX Research (Medium), "Optimal Stop-Loss for Crypto Trading."** Uses XBTUSD (BitMEX) data and compares fixed and trailing stops in % and in rolling-standard-deviation units. Finds no strong relation between stop performance and autocorrelation at entry. [2nd, not peer reviewed] — [Medium](https://medium.com/qfx-research/optimal-stop-loss-for-crypto-trading-6180343f10f5)

### Inferences
- The Grobys et al. result is the most decision-relevant: volatility scaling improves average and risk-adjusted returns but **does not remove crash tails**. A separate hard kill-switch or exposure cap is still needed for tail events. Vol scaling is not a substitute for one.
- The trailing-stop gain in Bui & Nguyen is cost-sensitive: Sharpe loses about 0.1 per 1 bp of cost in their sensitivity table. At our 15 bp per side, a rule that trades as often as theirs would likely lose most of its edge. This is an extrapolation and was not tested.
- Gap risk and 24/7 trading (not sourced; reasoning only): crypto has no exchange-wide session close, so there are no overnight gaps like in stocks. But on a daily-bar bot, a stop evaluated only at the bar close is in effect a gap stop: intraday crashes are filled at the close. Live stop-market orders fill through thin books during liquidation cascades, so slippage on stop fills should be modelled at several times the normal 0.05%. Exchange outages and API limits during crashes are a separate operational risk.

### Gaps
- I found no peer-reviewed study of fixed, trailing or take-profit stops on **spot, long/flat, large-cap** crypto with costs at about 0.1-0.15% per side.
- I found no source on crypto stop-fill slippage during cascades, for example the 2021-05-19 or 2022-06 crashes. A dedicated search on Binance order-book depth is needed.
- I did not read the Sadaqat & Butt full text for thresholds and costs.

---

## 3. Drawdown control theory and calibrating a kill-switch

### Takeaway
Bailey & López de Prado (2015) give closed-form, Sharpe-based stop-out limits: a maximum quantile loss `MaxQL_α = (Z_α σ)² / (4μ)` and a quantile time under water `TuW_α = (Z_α σ/μ)²`, with a recovery time three times the drawdown time (the "triple penance rule"). Positive serial correlation makes both limits substantially larger. Grossman-Zhou / CPPI-type rules give an alternative: scale exposure down smoothly as the drawdown approaches a floor, instead of a binary kill. Calibrate kill thresholds to the **live strategy's expected Sharpe and volatility** at a low α. Do not use the backtest's observed maximum drawdown, because a single realised path understates the tail.

### Cited Findings
- **Bailey, D. H. & López de Prado, M. (2015). "Stop-outs under serial correlation and the 'triple penance' rule." *Journal of Risk* 18(2). DOI 10.21314/JOR.2015.317. The earlier working paper title was "Drawdown-based stop-outs and the triple penance rule" (first version Dec 2012).** [PR-full, sections 1-9 read; sections 10-11 on AR(1) results and HFR data not read]
  - Setup: IID normal per-bet P&L with mean μ > 0 and standard deviation σ. The loss is measured from the evaluation start (the reset point), not peak to trough.
  - Proposition 1: `MaxQL_α = (Z_α σ)² / (4μ)`, reached at `t*_α = (Z_α σ / 2μ)²`.
  - Proposition 2: quantile time under water `TuW_α = (Z_α σ / μ)²`.
  - Theorem 1 (triple penance): after the maximum quantile loss at t*, the strategy stays under water for an additional 3t* at confidence 1-α, regardless of the Sharpe ratio, under IID normal returns.
  - Proposition 3, implied time under water: for a realised loss π̃_t < 0 after t bets, `ITuW = π̃_t²/(μ² t) - 2π̃_t/μ + t`. The authors recommend communicating stop-outs as ITuW: stop when ITuW > TuW_α, even before the loss limit is hit, because how long the loss lasted matters as well as its size.
  - Worked example: monthly bets, α = 5%, expected P&L $10m per year, σ $10m (SR 1). Stop-out at a cumulative loss of $6.76m or more than 2.706 years under water. With SR 1.5 and the same risk: $4.51m or 1.2 years. A loss of $5m after 2 years implies ITuW = 3.125 years > 2.706, so stop out.
  - In annual terms: `TuW_α / T = (Z_α / SR)²`, so a higher Sharpe gives a **tighter** limit at the same confidence level.
  - Serial correlation, AR(1) with coefficient φ: with positive φ, MaxQL, t* and TuW "tend to be substantially greater" and penance falls below 3. The abstract says ignoring serial correlation underestimates hedge funds' downside potential "by as much as 70%", and that firms may fire more than three times as many skilful managers as intended when using Sharpe-based metrics.
  - Weaknesses: normal returns with constant μ and σ. Crypto returns have fat tails and volatility clustering, so the normal quantile understates tail losses. The limits also depend heavily on μ, which is the parameter estimated worst.
  - — [eScholarship full text](https://escholarship.org/uc/item/758637dr); [Journal of Risk](https://www.risk.net/journal-of-risk/2435335/stop-outs-under-serial-correlation-and-the-triple-penance-rule)
- **Grossman, S. J. & Zhou, Z. (1993). "Optimal investment strategies for controlling drawdowns." *Mathematical Finance* 3(3), 241-276.** [PR-abs]
  - Constraint: wealth W_t ≥ α·M_t, where M_t is the running maximum of wealth.
  - Optimal CRRA policy: invest in risky assets in proportion to the surplus W_t − αM_t. This is CPPI with a floor that ratchets up with the peak, sometimes called CPDI or drawdown insurance.
  - Klass & Nowicki (2005) show the strategy loses its long-run growth optimality in discrete time.
  - — [IDEAS](https://ideas.repec.org/a/bla/mathfi/v3y1993i3p241-276.html); [Klass & Nowicki 2005](https://econpapers.repec.org/RePEc:eee:stapro:v:74:y:2005:i:3:p:245-252)
- **Magdon-Ismail, M., Atiya, A. F., Pratap, A. & Abu-Mostafa, Y. S. (2004). "On the maximum drawdown of a Brownian motion." *Journal of Applied Probability* 41(1), 147-161.** [PR-abs]
  - Gives the distribution of maximum drawdown as an infinite series, an analytic expected maximum drawdown for zero drift, and a series for nonzero drift.
  - Implemented as MATLAB `emaxdrawdown`. MathWorks notes the expected maximum drawdown is an average, not an upper bound.
  - Known result, not re-verified here: for positive drift, the expected maximum drawdown grows roughly with log T over long horizons. The related Calmar-ratio work comes from the same authors.
  - — [Cambridge](https://www.cambridge.org/core/journals/journal-of-applied-probability/article/on-the-maximum-drawdown-of-a-brownian-motion/F9E3B8A454B020DDEBF0AC3390EF7807); [MathWorks](https://ch.mathworks.com/help/finance/emaxdrawdown.html)
- Survey: Goldberg & Mahmoud, "Drawdown: from practice to theory and back again" (arXiv 1404.7493). Not read. — [arXiv](https://arxiv.org/pdf/1404.7493)

### Inferences (my arithmetic from the Bailey & López de Prado formulas; not in the paper)
- In annual units, MaxQL_α = Z_α² · σ_ann / (4·SR). With α = 5% (Z² ≈ 2.706):
  - σ 60%, SR 1.0 → about 41% loss from start.
  - σ 60%, SR 0.5 → about 81%.
  - σ 30% (a long/flat strategy invested about half the time), SR 1.0 → about 20%.
  - σ 30%, SR 0.5 → about 41%.
  - Check: these reproduce the paper's $6.76m example.
- In years, TuW_α = Z_α² / SR²: about 2.7 years at SR 1 and about 10.8 years at SR 0.5. A time-under-water kill-switch is therefore uninformative over months for strategies with modest Sharpe. A forward test of a few months cannot statistically separate "broken" from "unlucky" unless the loss is very large.
- Kill-switch design implied by the paper:
  1. Use the forward-expected Sharpe, shrunk toward zero (backtest Sharpe overstates it; see the PBO work covered elsewhere), not the backtest Sharpe.
  2. Pick α ≤ 1-5% so the switch fires on noise rarely.
  3. Express the threshold as ITuW > TuW_α so it tracks both size and duration.
  4. Since crypto returns are fat-tailed and autocorrelated (volatility clustering, trend), calibrate by block-bootstrap or Monte Carlo of the backtest's own daily strategy returns rather than the normal formula. The normal formula gives a floor, and the bootstrap 95-99th percentile of maximum drawdown over the planned horizon gives the threshold.
- A soft rule (Grossman-Zhou style: cut exposure in proportion to the distance from a drawdown floor) avoids the all-or-nothing cost of a binary kill, but it ratchets exposure down after losses. In a trending long/flat strategy this can lock in the drawdown and miss the recovery. That trade-off was not tested here.

### Gaps
- I did not read the AR(1) closed form (Proposition 4) or the HFR results (sections 9-10).
- I found no peer-reviewed study that backtests a drawdown kill-switch on crypto strategies, or that compares a binary kill against CPPI/CPDI scaling net of costs.
- I did not verify the Magdon-Ismail expected-maximum-drawdown series formula.

---

## 4. Position sizing: Kelly, fractional Kelly, inverse volatility and equal weight in crypto

### Takeaway
I found no peer-reviewed crypto Kelly study. Evidence for inverse-volatility or volatility targeting in crypto comes from one peer-reviewed momentum paper (Grobys et al. 2025; vol management helps the mean, not the tails), one academic CRIX study (liquidity constraints kill out-of-sample gains), and practitioner backtests showing small Sharpe differences between equal weight (0.79) and inverse volatility (0.85). With five highly correlated coins, the choice between equal and inverse-vol weighting is second-order compared with the decision to be in or out.

### Cited Findings
- **Kelly:** the Kelly criterion assumes known probabilities, which investing lacks. Fractional Kelly trades growth for lower volatility and drawdown. — [Wikipedia](https://en.wikipedia.org/wiki/Kelly_criterion) [2nd]
- Crypto-specific Kelly material found:
  - Blog posts by Perrenod (Substack) and a Seeking Alpha article. [2nd, weak] — [Substack](https://stephenperrenod.substack.com/p/kelly-criterion-for-bitcoin); [Seeking Alpha](https://seekingalpha.com/article/4757359-using-kelly-criterion-safer-way-to-invest-in-bitcoin)
  - An arXiv preprint, "Asymptotic Invariance of Kelly Allocation Under Power-Law Asset Dynamics: Evidence from Bitcoin" (arXiv 2609.22612). Content not verified. — [arXiv](https://arxiv.org/pdf/2609.22612)
- **Petukhina, A., Trimborn, S., Härdle, W. K. & Elendner, H., "Investing with cryptocurrencies – evaluating their potential for portfolio allocation strategies" (arXiv 2009.04461; later published in *Quantitative Finance* 2021, venue not re-verified here).** [PP-abs]
  - Compares out-of-sample mean-variance, risk-parity, maximum-diversification and other allocation methods with crypto included.
  - Out-of-sample performance drops considerably once liquidity restrictions are imposed, while diversification benefits persist.
  - — [arXiv](https://arxiv.org/pdf/2009.04461v2.pdf)
- **QuantConnect backtest ("digital asset stockpile").** Sharpe 0.794 for equal weight, 0.853 for inverse volatility and 0.922 for HRP. All of them underperform holding BTC alone. [2nd, single in-sample backtest] — [QuantConnect](https://www.quantconnect.com/research/18784/digital-asset-stockpile-portfolio-construction-techniques/)
- **Grobys et al. (2025):** volatility scaling of crypto momentum raises mean return by more than 200% per week, but the tails are unchanged. — [Springer](https://link.springer.com/article/10.1007/s11408-025-00474-9)
- A Medium post using five random coins claims volatility-managed portfolios reach more than 3 times the Sharpe and one third of the drawdowns of equal weight. The author flags the small sample. [2nd, anecdotal] — [Medium](https://medium.com/coinmonks/whats-vol-got-to-do-with-it-886b57c2d762)

### Inferences
- Full Kelly needs μ, which is unreliable in crypto. Given the μ-sensitivity seen in Section 3, a fractional Kelly of at most about 0.25-0.5 or a fixed volatility target is the defensible choice. This is reasoning, not a sourced result.
- Inverse-vol weighting across BTC, ETH, BNB, SOL and XRP mainly underweights SOL and XRP relative to BTC. Because the coins are highly correlated in sell-offs, it lowers portfolio volatility modestly but cannot prevent joint crashes. That is consistent with Grobys et al.'s finding that tails are unchanged.
- Under no-leverage spot, volatility targeting can only scale down. It reduces exposure in high-volatility regimes, which in crypto often coincide with both crashes and strong rallies. Each rebalance costs 0.15% per side, so the rebalance bands should be wide.

### Gaps
- I found no peer-reviewed, net-of-cost comparison of equal weight, inverse volatility and volatility targeting on a small set of large-cap spot coins.
- I found no peer-reviewed crypto fractional-Kelly study.

---

## 5. Regime filters as risk control (moving-average filters, volatility regimes, turbulence)

### Takeaway
Moving-average rules on crypto show in-sample and out-of-sample predictive power in some academic work (Detzel et al.), but the findings are mixed: another study finds no out-of-sample predictability for Bitcoin. Practitioner tests of the 200-day moving-average filter show frequent whipsaws. The best-documented benefit of trend and moving-average filters is drawdown reduction, not higher return. Treat that as plausible but weakly sourced for crypto.

### Cited Findings
- **Detzel, A., Liu, H., Strauss, J., Zhou, G. & Zhu, Y., "Learning and predictability via technical analysis: evidence from bitcoin and stocks with hard-to-value fundamentals."** The search snippet cites it as "Detzel et al., 2018". I believe it was later published in *Financial Management* (2021), but I did not verify the venue. Reported finding: 5- to 100-day moving-average rules show predictive power in and out of sample on daily data. [PR?-abs, via a secondary citing paper] — [arXiv 2602.10785 citing it](https://arxiv.org/html/2602.10785v1)
- A paper cited in the same search found **no out-of-sample predictability for Bitcoin**, but some in other crypto markets, with breakeven costs well above typical crypto costs. I did not pin down which paper this is (one of the Hull repository or EUR thesis results). [weak] — [Hull repository](https://hull-repository.worktribe.com/OutputFile/2639834)
- **CoinPaprika (2026) blog backtest of the BTC 200-day moving-average rule, 0.1% per switch:** in 25 of 36 upward crosses, BTC fell back below the line within 30 days. For most following months, a cross did no better than buying on a random day. [2nd, not peer reviewed, out-of-sample design unclear] — [CoinPaprika](https://coinpaprika.com/education/bitcoin-200-day-moving-average-backtest)
- Methodological warning: crypto technical-analysis studies often re-optimise on the "out-of-sample" data or skip the out-of-sample phase, and often ignore fees and slippage. — [arXiv 2602.10785](https://arxiv.org/html/2602.10785v1)
- Bui & Nguyen (2026) use a BTC 60-day return regime (bull above +15%, bear below -15%) **only for reporting**. Their trend strategy has Sharpe 3.42 in bull, 1.87 sideways and -0.31 in bear regimes. This is weak evidence and in-strategy only. — [arXiv](https://arxiv.org/html/2602.11708v1)

### Inferences
- For a long/flat bot that is already a trend follower, an extra moving-average regime filter is largely redundant with the signal. It adds whipsaw cost (25 of 36 false upward crosses in the CoinPaprika example), and its value must be shown by ablation on out-of-sample data with full costs.
- A turbulence or volatility-regime switch (Gort et al. style, covered elsewhere) is a form of circuit breaker. The Grobys et al. "tails unchanged" result suggests regime and volatility overlays reduce average exposure in bad periods but do not protect against a single-bar crash.

### Gaps
- I did not verify the Detzel et al. venue and numbers, or the identity of the "no out-of-sample predictability for BTC" paper.
- I found no peer-reviewed out-of-sample study of a volatility-regime filter on spot crypto with costs.

---

Not done within the budget:
- Full texts of Kaminski-Lo (MIT PDF returned 429), Han-Zhou-Zhu, Sadaqat-Butt and Grobys et al.
- Bailey & López de Prado sections 9-11 (the AR(1) formula and the HFR results).
- Any source on stop-fill slippage during crypto liquidation cascades.
