# When drivers switch to a co-located charger: accounting for interference in charger-level experiments

*A worked example of recovering the true treatment effect under interference, using randomized exposure in a saturation design.*

## TL;DR

Chargers at a site serve a shared demand pool. When one charger fails, the driver often switches to a co-located charger. If an A/B test measures a naive difference in successful sessions, this spillover makes whichever arm is better look far better than it is: its chargers take over the sessions that failed at co-located chargers in the other arm.

This article walks you through how to recover the true treatment effect:

- A **randomized saturation design** randomizes *how many* chargers at each site are treated (0% to 100%), then which ones. That variation separates the **direct effect** of a charger's own policy from the **spillover** from its neighbours.
- On synthetic data with known truth, a naive comparison at partly treated sites overstates the effect at multi-charger sites by **about 2×**. The saturation model recovers the true pattern.
- Metrics that measure a charger's own reliability, like **success rate per attempt**, are largely hedged from this interference. They pay for it with blind spots: they miss volume, and they can't see a charger that drivers skip because it's offline.

  <img width="848" height="693" alt="Screenshot 2026-12-18 at 10 23 14 AM" src="https://github.com/user-attachments/assets/1473cd15-8225-4e6c-ab6a-c1458af97c5a" />


---

## 1. The question

A charging network keeps a set of chargers running with a **scheduled overnight reboot**. We want to test whether a **heuristic rule** that detects problematic behaviour and triggers a reboot does better. "Better" ultimately means chargers that are up and serving successful visits.

The natural design is a charger-level A/B test: randomize chargers to the two policies and compare successful sessions per charger-day.

## 2. Why the charger-level A/B test is biased

Chargers at the same site are not independent. A driver who fails at one charger often tries the one next to it. Here is a toy site with two chargers, 10 driver arrivals each per day, and a failed driver who always tries the neighbour once:

- **Control** (overnight reboot): 80% of attempts succeed
- **Treated** (heuristic reboot): 90% of attempts succeed

**Mixed site: one charger in each arm** (what the A/B test measures)

| | Own successes | Redirected in | Sessions |
|---|---|---|---|
| Treated | 9 | 2 failed control drivers × 0.9 | **10.8** |
| Control | 8 | 1 failed treated driver × 0.8 | **8.8** |
| **Difference** | | | **+2.0** |

**Whole site on one policy** (what a rollout delivers)

| | Sessions per charger |
|---|---|
| All treated | 9 + 1 × 0.9 = **9.9** |
| All control | 8 + 2 × 0.8 = **9.6** |
| **Difference** | **+0.3** |

The test measures +2.0 and the rollout delivers +0.3. The better charger collects the worse one's failures and gives back very few, so the gap is counted twice. Formally, the stable unit treatment value assumption (SUTVA) is violated: a charger's outcome depends on its neighbour's assignment.

Two things are worth noticing:

1. **The direction is usually preserved, but the size is inflated.** Substitution makes the better arm look better still.
2. **The success rate per attempt is unaffected.** Treated is still 90% and control 80% in both setups. Interference travels through *where drivers go*, so it contaminates counts, not each charger's own reliability.

## 3. The design: randomized saturation

Randomizing whole sites (cluster randomization) removes the interference, but it costs a lot. Sites are far fewer than chargers, and a site-level shock such as a utility outage or a storm then lands on one arm only.

A **randomized saturation design** (Baird et al., 2018; Hudgens & Halloran, 2008) randomizes in two stages:

1. **Site level:** draw the number of treated chargers, uniformly from 0 to the site's size. A 3-charger site can be 0, 1, 2 or 3 treated.
2. **Charger level:** randomly pick which chargers get the treatment.

Single-charger sites are, by construction, either fully treated or fully control, so they have no within-site interference at all. Multi-charger sites span every saturation level. That gives three kinds of comparison:

- **0% vs 100% sites:** the total effect directly, with no substitution but few units
- **Mixed sites:** the direct effect plus spillover
- **Single-charger sites:** a clean benchmark where direct = total

## 4. The synthetic data

The data-generating process is deliberately simple, so every estimate can be checked against a known truth.

| Component | Setting |
|---|---|
| Sites | 205 sites, 1 to 6 chargers (424 chargers); 110 single-charger sites |
| Assignment | Treated count per site uniform on 0…size, then chargers randomized |
| Arrivals | Poisson per charger-day, site mean ~ Gamma(4, 2): average 8, varying a lot |
| First attempt | Succeeds with **0.90 treated, 0.80 control**, plus a small charger offset |
| Redirect | After a failure, 60% of drivers try a random neighbour once |
| Outages | 2% of site-days: every attempt fails, nobody redirects |
| Pre-period | 4 weeks with every charger on the overnight reboot |
| Experiment | 28 days |

Because the same random draws can be replayed with every charger treated or every charger on control, the true total effect is known:

| | True total effect (sessions per charger-day) |
|---|---|
| Single-charger sites | **+0.85** (≈ 8 arrivals × 0.10) |
| Multi-charger sites | **+0.39 to +0.47** |
| Fleet-wide | **+0.54** |

The effect is smaller at multi-charger sites because, in an all-control world, a working neighbour already rescues many failures:

- All control: 8 × (0.80 + 0.20 × 0.6 × 0.80) = 7.17 visits succeed
- All treated: 8 × (0.90 + 0.10 × 0.6 × 0.90) = 7.63
- Difference: **+0.46**

## 5. Analysis, one model at a time

The outcome is successful sessions per charger-day. All standard errors are **clustered by site**, since chargers at one site share demand and outages.

### Model 1: naive

```python
smf.ols("sess_day ~ treated", data=d).fit(cov_type="cluster", cov_kwds={"groups": d["site_id"]})
```

| Term | Estimate | 95% CI |
|---|---|---|
| treated | +0.49 | −0.29 to +1.27 |

This lands near the truth (+0.54) by luck: two errors partly cancel. At single-charger sites, noisy demand pulls the estimate down, because the treated chargers there happened to be quieter. At partly treated multi-charger sites, substitution pushes it up. The CI is wide because demand varies enormously between chargers.

### Model 2: let the effect vary with site size

The mechanism says multi-charger sites should benefit less. Testing that takes an interaction, with **both main effects kept** (the hierarchy principle). `site_size_m1 = site_size − 1`, so `treated` is the effect at a single-charger site.

```python
"sess_day ~ treated + site_size_m1 + treated:site_size_m1"
```

| Term | Estimate | 95% CI |
|---|---|---|
| treated | −0.39 | −1.51 to +0.73 |
| site_size_m1 | −0.26 | −0.58 to +0.05 |
| treated:site_size_m1 | **+0.42** | +0.03 to +0.80 |

This is significant and **wrong**: it says the heuristic hurts single-charger sites and helps large ones, the reverse of the truth. Two problems combine:

- **Chance imbalance:** the treated single-charger sites happened to have quieter chargers.
- **Substitution:** at mixed sites, treated chargers collect their neighbours' failed drivers, and bigger sites have more neighbours to collect from.

A p-value guards against noise. It says nothing about bias.

### Model 3: add CUPED

Each charger's pre-period sessions per day, centred, enter as a covariate. The pre/post correlation is about 0.96.

```python
"sess_day ~ treated + site_size_m1 + treated:site_size_m1 + pre_c"
```

| Term | Estimate | 95% CI |
|---|---|---|
| treated | **+0.61** | +0.34 to +0.88 |
| site_size_m1 | −0.04 | −0.11 to +0.03 |
| treated:site_size_m1 | +0.02 | −0.08 to +0.11 |
| pre_c | 0.99 | 0.96 to 1.02 |

CUPED changed the **estimates**, not just the SEs. Covariate adjustment is unbiased on average across experiments, but in any one experiment it also corrects chance imbalance. The single-charger effect moved by about +1.0, which tells us the treated single-charger sites started about one session a day lower. SEs fell about 4×.

### Model 4: separate direct and spillover effects

The **exposure mapping** summarises the whole site's assignment into what each charger experiences: its own treatment, and `nbr_share`, the share of the *other* chargers at its site that are treated (0 at single-charger sites).

```python
d["nbr_share"] = np.where(d.n > 1, (d.n_treated - d.treated) / (d.n - 1), 0.0)
"sess_day ~ treated + site_size_m1 + treated:site_size_m1 + pre_c + nbr_share"
```

| Term | Estimate | 95% CI | Meaning |
|---|---|---|---|
| treated | +0.69 | +0.43 to +0.95 | Direct effect at a single-charger site |
| site_size_m1 | −0.02 | −0.08 to +0.05 | Baseline barely varies with size |
| treated:site_size_m1 | +0.04 | −0.05 to +0.13 | Direct effect barely varies with size |
| pre_c | 0.99 | 0.96 to 1.02 | CUPED |
| nbr_share | **−0.45** | −0.73 to −0.17 | **Spillover** |

Going from no treated neighbours to all treated costs a charger about 0.45 sessions a day: working neighbours stop sending it their failed drivers. Because the design randomized `nbr_share` from 0 to 1, independently of site characteristics, this coefficient is causal.

The "bigger sites benefit less" story shows up in `nbr_share`, not in the interaction. At full rollout every multi-charger site has `nbr_share = 1` and single-charger sites have 0, so the spillover applies exactly where drivers have a fallback.

## 6. From coefficients to the rollout decision

Full rollout moves every charger from (`treated = 0`, `nbr_share = 0`) to (`treated = 1`, `nbr_share = 1` at multi-charger sites). For a site with k chargers:

- k = 1: total = `treated`
- k ≥ 2: total = `treated + (k − 1) × treated:site_size_m1 + nbr_share`

`m4.t_test(...)` returns each combination with its own SE:

| Site size | Chargers | Estimated total effect | 95% CI | Truth |
|---|---|---|---|---|
| 1 | 110 | +0.69 | +0.43 to +0.95 | +0.85 |
| 2 | 72 | +0.28 | −0.04 to +0.60 | +0.43 |
| 3 | 72 | +0.32 | +0.02 to +0.62 | +0.47 |
| 4 | 60 | +0.36 | +0.05 to +0.67 | +0.39 |
| 5 | 50 | +0.40 | +0.05 to +0.75 | +0.41 |
| 6 | 60 | +0.44 | +0.04 to +0.84 | +0.42 |
| **Fleet-wide** | 424 | **+0.44** | **+0.19 to +0.69** | **+0.54** |

Every interval covers the truth. Compare that with the naive comparison at partly treated sites, **+0.97** (+0.92 after CUPED): roughly twice the true multi-charger effect.

**How to report it:** lead with the total effect at full rollout, by site type, and use the direct effect to explain the gap:

> Rolling out heuristic reboots should add about +0.44 sessions per charger-day fleet-wide: about +0.7 at single-charger sites and +0.3 to +0.4 at multi-charger sites. Comparing individual chargers suggests a bigger gain, but part of that is drivers moving from a failing control charger to a treated co-located charger. At full rollout there's nobody to take sessions from.

The rollout also suggests a priority: the heuristic matters most where drivers have no fallback.

## 7. Metrics hedged from spillover, and what they miss

Session counts move with where drivers go. Some metrics measure only a charger's own behaviour, so neighbours can't contaminate them. Each one has a blind spot, though, and none of them is a full replacement for "successful visits".

### Success rate per attempt

Successful sessions ÷ all attempts at the charger.

- **Hedged:** a redirected driver's failure counts at the charger where it happened, and their success at the neighbour where it happened. Each charger's rate reflects its own reliability. In the toy example it stays at 90% vs 80% whether the site is mixed or not.
- **Misses volume.** Improving performance should mean more sessions, not just a better ratio. A charger that stays up more hours serves more drivers, and a rate doesn't show that. Two chargers at 90% can deliver very different numbers of sessions.

### First-attempt success rate

A driver's **first attempt** is the first charger they try on a visit, found by tracing drivers: the earliest attempt per `id_tag` per day. A driver who fails and switches to a co-located charger shows up as a second attempt, which is excluded. About 6% of attempts in this data are redirects.

```python
smf.wls("first_rate ~ treated + nbr_share + C(site_size)", data=r, weights=r.first_attempts)
```

| Term | Estimate | 95% CI |
|---|---|---|
| treated | **+0.099** | +0.091 to +0.108 |
| nbr_share | +0.002 | −0.012 to +0.016 |

Ten points, with no measurable spillover.

- **Hedged:** redirected attempts no longer inflate the neighbour's numbers.
- **Only partly hedged.** If a charger is offline, or shows as faulted in the app, drivers skip it and go straight to the neighbour. That visit never registers as an attempt at the broken charger, so its rate can look fine while it serves nobody. The interference has moved from *after* the attempt to *before* it, and the rate can't see it. Neighbours' first-attempt counts also still shift for the same reason.
- **Also misses volume,** like any rate.

### Covering the gaps

No single hedged metric captures "more successful visits". A practical set:

- **Availability** (the share of time a charger reports Available or Charging) for the offline case that first-attempt rates miss. Its blind spot is the opposite one: a charger can report Available and still fail when a driver plugs in.
- **First-attempt success rate** for reliability when tried
- **Session counts** for volume, reported with the saturation-design correction from section 6, or flagged as inflated when only a mixed-site comparison is available

Combined as **expected visits ≈ site demand × availability × first-attempt success rate**, the first two give a volume estimate that neighbours can't contaminate, at a common demand level.

The general rule: **metrics that are a unit's own response to what it was given are safe from spillover. Metrics that depend on a shared pool (counts, earnings, wait times) are contaminated. The safe ones usually trade away part of what you actually care about.**

## 8. Practical notes

- **Cluster by site.** Chargers at one site share demand, outages and drivers.
- **Use a pre-period.** With demand this variable, CUPED is what makes the experiment readable. Without it, a chance imbalance flipped the sign of the single-charger effect.
- **Check the exposure mapping.** `nbr_share` assumes only the share of treated neighbours matters. Alternatives: any neighbour treated, the count of treated neighbours, or distance-weighted neighbours. If the total effect holds up across them, the conclusion is robust.
- **The cost of pure sites.** A fully treated or fully control site loses the within-site hedge against outages. Outages there add variance, not bias. Blocking the saturation draw by region, flagging outages from signals that don't depend on treatment, and putting most multi-charger sites at mixed saturations all help.
- **Power.** Baird et al. show that the power to detect the average effect falls as more of the design is spent identifying spillovers. Decide which estimand drives the decision before choosing the saturation menu.
- **Where else this applies.** Any setting where treated and control units compete for a shared resource: drivers and riders in rideshare, sellers on a marketplace, ad budgets in an auction. Treating the side in surplus creates competition for the scarce side. Here, chargers are in surplus and drivers are scarce.

## References

- Baird, S., Bohren, J. A., McIntosh, C., & Özler, B. (2018). [Optimal design of experiments in the presence of interference](https://economics.sas.upenn.edu/sites/default/files/filevault/SSRN%2016_025%20version%202.pdf). *Review of Economics and Statistics*, 100(5), 844–860.
- Hudgens, M. G., & Halloran, M. E. (2008). [Toward causal inference with interference](https://pmc.ncbi.nlm.nih.gov/articles/PMC2600548). *Journal of the American Statistical Association*, 103(482), 832–842.
- Aronow, P. M., & Samii, C. (2017). [Estimating average causal effects under general interference](https://arxiv.org/abs/1305.6156). *Annals of Applied Statistics*, 11(4), 1912–1947.
- Chamandy, N. (2016). [Experimentation in a ridesharing marketplace, Part 1: Interference across a network](https://eng.lyft.com/experimentation-in-a-ridesharing-marketplace-b39db027a66e). Lyft Engineering blog. A practitioner's view of the same problem: riders compete for shared driver supply, so user-level A/B tests overstate effects, and randomizing by time or space trades that bias for variance.
- Basse, G., Feller, A., & Toulis, P. (2019). [Randomization tests of causal effects under interference](https://arxiv.org/pdf/1709.08036v1). *Biometrika*, 106(2), 487–494.

## Reproduce it

```bash
pip install -r requirements.txt
jupyter notebook saturation_design.ipynb
```

The data is already in `data/`. To regenerate it, run `python make_data.py`: it uses a fixed seed, so the data, and every number in this article, come out the same on every run. `data/truth/` holds what a real experiment never gives you: each charger's sessions with every charger treated and with every charger on control. The notebook's "Check against the truth" section uses it to verify the estimates.

Want to try the analysis yourself first? Load the data, fit the models, then check your numbers against the [answer key](answer_key.md).
