# Answer key (don't peek until you've tried)

Every number below comes from `saturation_design.ipynb` or from the same data and model specs, so it matches the notebook exactly.

## True data-generating process
- First-attempt success: **0.90 treated, 0.80 control**, plus a small charger offset (SD 0.02)
- Arrivals: Poisson per charger-day, with a site-level mean ~ Gamma(shape 4, scale 2), so **average 8 a day but large differences between sites**
- After a failed first attempt (not during an outage), the driver **redirects with probability 0.6** to a random other charger at the site, which succeeds at that charger's own rate. A second failure means the driver leaves.
- Site outage days: probability 2% per site-day. Every attempt fails and nobody redirects.
- Pre-period: everyone on control

## True effects (from the counterfactual simulation of all-treated vs all-control)
| | Sessions per charger-day, total effect |
|---|---|
| All chargers | **+0.54** |
| 1-charger sites | **+0.85** (≈ 8 × 0.10) |
| Multi-charger sites | **+0.39 to +0.47** |

**Why it's smaller at multi-charger sites:** in an all-control world, a neighbour rescues control failures. So the policy matters less where drivers have a fallback.
- All-control: 8 × (0.80 + 0.20 × 0.6 × 0.80) = 7.17
- All-treated: 8 × (0.90 + 0.10 × 0.6 × 0.90) = 7.63
- Difference: +0.46

## Estimates you should roughly get
All standard errors are clustered by site.

1. **Naive count:** overall **+0.49 (SE 0.40)** (Model 1). 1-charger sites, plain treated vs control: **−0.32** (noise: arrivals vary a lot between sites). Multi-charger sites, plain treated vs control: +0.76. Fitting a size interaction instead (Model 2) puts the single-charger effect at −0.39 and the slope at +0.42 per extra charger: significant, and the wrong way round.
2. **CUPED:** the pre/post correlation is **0.96**. Model 3 puts the 1-charger effect at **+0.61 (SE 0.14)**, with a CI of +0.34 to +0.88 that covers the true +0.85. The SE drops about **4×** (0.57 to 0.14), and the misleading size slope disappears (+0.02). Treated single-charger sites started 1.0 sessions a day lower in the pre-period, which is the chance imbalance CUPED corrects.
3. **Rate per attempt:** **+0.099**. **First-attempt rate:** **+0.099** (CI +0.091 to +0.108). Neither moves with saturation (β_nbr ≈ 0.002).
4. **Redirects:** about **6%** of attempts are a second attempt by the same id_tag.
5. **Interference:**
   - Partly treated sites, treated vs control (with CUPED): **+0.92 (SE 0.12)**. That's **about 2× the true multi-charger effect (+0.43)**: treated chargers collect control's failures.
   - 100% vs 0% multi-charger sites (CUPED): **+0.33 (SE 0.20)**, which is unbiased but noisy (53 sites).
6. **Exposure model** (Model 4: `treated + site_size_m1 + treated:site_size_m1 + pre_c + nbr_share`):
   - β_treated ≈ **+0.69 (SE 0.13)**, the direct effect at a single-charger site
   - β_nbr_share ≈ **−0.45 (SE 0.14)**, the spillover: treated neighbours send you fewer failed drivers
   - The size terms are near 0 (−0.02 and +0.04)
   - Total effect at full rollout: **+0.69** at 1-charger sites, **+0.28 to +0.44** at multi-charger sites, **+0.44 fleet-wide (CI +0.19 to +0.69)**. Every CI covers the truth.
   - For first_rate: β_treated ≈ 0.10, β_nbr ≈ 0. The rate metric doesn't see interference from redirects.
7. **Heterogeneity:** yes. Single-charger sites have no fallback, so reliability translates one-for-one into visits. In Model 4 the difference shows up in `nbr_share`, not in the size interaction: at full rollout, multi-charger sites get `nbr_share = 1` and single-charger sites get 0.
8. **Outages:** there are **111** true outage site-days during the experiment (221 including the pre-period). "All attempts failed" catches the ones with enough traffic: **99** with ≥5 attempts. Outages hit both arms the same way in expectation, so dropping them barely changes the estimate. Keeping them adds noise, and dropping them is fine **if the outage definition doesn't depend on treatment.** Careful: a reboot policy could itself *cause* "every attempt failed" days, so define outages from site-level signals (all chargers at once, external data), not from one charger's failures.
9. **Memo sketch:** *Ship the heuristic reboot. First-attempt success +10 pts (CI about 9 to 11). Sessions +0.44 per charger-day fleet-wide (CI 0.19 to 0.69): about +0.7 at single-charger sites (CI 0.43 to 0.95) and +0.3 to +0.4 at multi-charger sites. Mixed-site comparisons overstate the gain about 2× because drivers move to the better charger. Next: confirm with a sites-only rollout, and monitor interrupted sessions.*
