"""Generate the synthetic data for the randomized saturation write-up.

Usage: python make_data.py
Writes data/attempts.csv, data/chargers.csv and, for checking answers,
data/truth/ (counterfactual sessions per charger, site parameters, outage days).

Synthetic randomized-saturation experiment: overnight reboot (control) vs
heuristic-triggered reboot (treatment) across EV charging sites.

Data-generating process
- Sites of size 1..6 chargers. Each site randomized to a number of treated
  chargers k_t uniform on {0..k}; chargers within site then randomized.
- 28 days. Each charger gets Poisson(lambda_site) first-choice driver arrivals/day.
- First attempt succeeds with p = 0.90 (treated) / 0.80 (control), plus a small
  charger-level offset.
- Site outage days (utility/internet/weather): every attempt fails, nobody redirects.
- On a failed first attempt (non-outage), driver redirects with prob R to a
  uniformly random OTHER charger at the site (if any); that attempt succeeds with
  the neighbour's p. A second failure means the driver leaves.
- Counterfactual worlds (all treated / all control) are simulated with the SAME
  random draws, so the answer key has the true total effect.
"""
import numpy as np
import pandas as pd
from pathlib import Path

SEED = 20261216
P_T, P_C = 0.90, 0.80
R = 0.60            # redirect probability after a failed first attempt
DAYS = 28          # experiment days
PRE = 28           # pre-period days, everyone on overnight reboot
OUTAGE_P = 0.02     # site-day outage probability
START = pd.Timestamp("2026-11-02")   # experiment start
PRE_START = START - pd.Timedelta(days=PRE)
SIZE_COUNTS = {1: 110, 2: 36, 3: 24, 4: 15, 5: 10, 6: 10}

rng = np.random.default_rng(SEED)
out = Path(__file__).resolve().parent / "data"
truth_dir = out / "truth"
truth_dir.mkdir(parents=True, exist_ok=True)

# ---- sites and assignment -------------------------------------------------
sites, chargers = [], []
sid = 0
for size, n in SIZE_COUNTS.items():
    for _ in range(n):
        sid += 1
        lam = rng.gamma(shape=4.0, scale=2.0)          # mean 8 arrivals/charger/day
        k_t = rng.integers(0, size + 1)                # saturation draw
        treat = np.zeros(size, dtype=int)
        treat[rng.choice(size, k_t, replace=False)] = 1
        sites.append(dict(site_id=f"S{sid:03d}", site_size=size, lam=lam,
                          n_treated=int(k_t)))
        for j in range(size):
            chargers.append(dict(charger_id=f"S{sid:03d}-C{j+1}", site_id=f"S{sid:03d}",
                                 site_size=size, treated=int(treat[j]),
                                 offset=rng.normal(0, 0.02)))
sites = pd.DataFrame(sites)
chargers = pd.DataFrame(chargers)

# ---- pre-draw all randomness so counterfactual worlds share it -------------
by_site = {s: g.reset_index(drop=True) for s, g in chargers.groupby("site_id")}
draws = {}   # keyed by (site, day): dict of arrays
for s in sites.itertuples():
    ch = by_site[s.site_id]
    for d in range(-PRE, DAYS):
        n_arr = rng.poisson(s.lam, size=len(ch))
        tot = n_arr.sum()
        draws[(s.site_id, d)] = dict(
            outage=rng.random() < OUTAGE_P,
            n_arr=n_arr,
            u1=rng.random(tot), ured=rng.random(tot), uchoice=rng.random(tot),
            u2=rng.random(tot),
            t1=rng.uniform(6 * 60, 23 * 60, tot),       # minutes after midnight
            gap=rng.uniform(2, 15, tot),
            tag=rng.integers(0, 10**8, tot),
        )

def p_of(treat_flag, offset):
    return np.clip(np.where(treat_flag == 1, P_T, P_C) + offset, 0.5, 0.99)

def simulate(world):
    """world: 'actual' | 'all_t' | 'all_c'. Returns attempt-level rows."""
    rows = []
    for s in sites.itertuples():
        ch = by_site[s.site_id]
        if world == "actual":
            tr = ch["treated"].to_numpy()
        else:
            tr = np.full(len(ch), 1 if world == "all_t" else 0)
        p_exp = p_of(tr, ch["offset"].to_numpy())
        p_pre = p_of(np.zeros(len(ch), dtype=int), ch["offset"].to_numpy())
        for d in range(-PRE, DAYS):
            p = p_pre if d < 0 else p_exp
            dr = draws[(s.site_id, d)]
            idx = np.repeat(np.arange(len(ch)), dr["n_arr"])
            day0 = START + pd.Timedelta(days=d)
            for a, c in enumerate(idx):
                tag = f"T{dr['tag'][a]:08d}"
                t1 = day0 + pd.Timedelta(minutes=float(dr["t1"][a]))
                ok1 = (not dr["outage"]) and dr["u1"][a] < p[c]
                rows.append((s.site_id, ch.at[c, "charger_id"], tag, t1, int(ok1)))
                if ok1 or dr["outage"] or len(ch) == 1 or dr["ured"][a] >= R:
                    continue
                others = [k for k in range(len(ch)) if k != c]
                c2 = others[int(dr["uchoice"][a] * len(others))]
                ok2 = dr["u2"][a] < p[c2]
                t2 = t1 + pd.Timedelta(minutes=float(dr["gap"][a]))
                rows.append((s.site_id, ch.at[c2, "charger_id"], tag, t2, int(ok2)))
    return pd.DataFrame(rows, columns=["site_id", "charger_id", "id_tag",
                                       "attempted_at", "success"])

worlds = {w: simulate(w) for w in ["actual", "all_t", "all_c"]}

# ---- outputs for the learner ----------------------------------------------
att = worlds["actual"].sort_values("attempted_at").reset_index(drop=True)
att.insert(0, "attempt_id", [f"A{i:07d}" for i in range(1, len(att) + 1)])
att["attempted_at"] = att["attempted_at"].dt.floor("s")
att.to_csv(out / "attempts.csv", index=False)

chargers[["charger_id", "site_id", "site_size", "treated"]].to_csv(
    out / "chargers.csv", index=False)

# ---- truth for the answer key ---------------------------------------------
def sessions_per_charger_day(df):
    df = df[df["attempted_at"] >= START]
    s = df.groupby("charger_id")["success"].sum() / DAYS
    return s

truth = {}
for w in ["all_t", "all_c"]:
    s = sessions_per_charger_day(worlds[w]).reindex(chargers["charger_id"]).fillna(0)
    truth[w] = s.to_numpy()
chargers["sess_all_t"] = truth["all_t"]
chargers["sess_all_c"] = truth["all_c"]
chargers.to_csv(truth_dir / "truth_chargers.csv", index=False)
sites.to_csv(truth_dir / "truth_sites.csv", index=False)
outages = [(s, START + pd.Timedelta(days=d)) for (s, d), v in draws.items() if v["outage"]]
pd.DataFrame(outages, columns=["site_id", "date"]).to_csv(
    truth_dir / "truth_outages.csv", index=False)
print("attempts:", len(att), "chargers:", len(chargers), "sites:", len(sites))
print("true total effect, sessions/charger-day:",
      round((chargers.sess_all_t - chargers.sess_all_c).mean(), 3))
