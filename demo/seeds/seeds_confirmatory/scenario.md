# Confirmatory seed

The seed for the confirmatory run of the metrics tree study (getnao/nao#727). It is a synthetic OCPP 1.6
network with known episodes planted in it, so every change in it has a known cause. `scenario.yml`
holds the same scenario as data. `../generate_seed.py` reads it and drives `demo/logs-generator`. The
cases built on this seed, and the checks that the build shows each episode, live with the study in the
nao fork, not here.

## Use it

```
SEED_DIR=seeds_confirmatory START_PROCESSING_DATE=2026-01-01 docker compose -p demo-confirmatory up
```

The log file is about 100 MB, so it isn't in git. On the first start `duckdb-init` generates it from
`scenario.yml`, which takes about 4 minutes, and writes it here. On every start the file is checked
against `ocpp_1_6_synthetic_logs.csv.sha256`, and the build stops if it differs.
`START_PROCESSING_DATE` is needed because the seed starts after dbt's default processing window.

To generate it outside Docker, use Python 3.12 with `ocpp==2.1.0`, `websockets==16.0` and `pyyaml`,
and keep port 9000 free:

```
cd demo/seeds
python generate_seed.py --scenario seeds_confirmatory/scenario.yml --generator ../logs-generator \
    --out seeds_confirmatory --work /tmp/seed-work
```

Every run of every charger has a fixed seed, so the output is byte-identical on every machine. This
was checked on 2026-12-19: two regenerations, the second from `scenario.yml`, reproduced the sha256.

## The network

All chargers speak OCPP 1.6, with 2 ports of 2 connectors each. IDs (LOC-101 to LOC-108, CH-111 to
CH-182) differ from the dev seed's.

| Location | Chargers               | Drivers                          | Notes                                                  |
| -------- | ---------------------- | -------------------------------- | ------------------------------------------------------ |
| LOC-101  | CH-111, CH-112, CH-113 | general pool                     | 8 arrivals per port per day; CH-113 decommissioned     |
| LOC-102  | CH-121, CH-122         | general pool                     |                                                        |
| LOC-103  | CH-131, CH-132, CH-133 | fleet pool, 60 idTags, only here |                                                        |
| LOC-104  | CH-141, CH-142         | general pool                     |                                                        |
| LOC-105  | CH-151, CH-152         | own pool, 120 idTags             | commissioned Jan 26, 08:00; 10 arrivals per port per day |
| LOC-106  | CH-161, CH-162         | general pool                     |                                                        |
| LOC-107  | CH-171, CH-172         | general pool                     |                                                        |
| LOC-108  | CH-181, CH-182         | general pool                     | no episodes                                            |

- **Period:** Monday Jan 5, 2026, 00:00 to Wednesday Mar 4, 2026, 12:00 UTC. Eight full weeks (W1
  from Jan 5 to W8 from Feb 23) and a partial ninth (W9, Mar 2 to Mar 4 12:00).
- **General pool:** 400 idTags shared by six locations, so drivers move between sites.
- **Baseline, every charger unless an episode changes it:** 5 arrivals per port per day, failed
  plug-in 0.05, fault 0.03, retry 0.3, online Authorize 0.3, heartbeat every 300 s.

## Planted episodes

| ID  | Where              | When                           | What                                                     |
| --- | ------------------ | ------------------------------ | -------------------------------------------------------- |
| E01 | CH-112             | W3                             | Fault probability 0.5                                    |
| E02 | CH-131             | W2                             | Fault probability 0.45                                   |
| E03 | CH-141, CH-142     | Jan 27 00:00 to Jan 30 00:00   | Offline                                                  |
| E04 | CH-162             | Feb 11                         | Offline all day                                          |
| E05 | CH-121, CH-122     | W5, 17:00 to 21:00 every day   | Offline                                                  |
| E06 | CH-113             | Feb 9, 08:00                   | Decommissioned                                           |
| E07 | LOC-105            | Jan 26, 08:00                  | Opens with 120 new drivers                               |
| E08 | LOC-103            | from Feb 16                    | 30 of the 60 fleet idTags Expired                        |
| E09 | LOC-106            | W3                             | Arrivals 2.5 per port per day                            |
| E10 | LOC-102            | from W2                        | Arrivals 8 per port per day                              |
| E11 | LOC-104            | W7                             | Failed plug-in 0.35, retry 0.9                           |
| E12 | CH-171             | W3                             | Failed plug-in 0.4, no retries                           |
| E13 | CH-133; CH-131, CH-132 | throughout; W4             | Fault probability 0.8 on CH-133; arrivals 1.5 on the others in W4 |
| E14 | CH-161, CH-162     | W8, 06:00 to 10:00 every day   | Offline                                                  |
| E15 | CH-121             | Feb 19                         | Fault probability 0.7                                    |
| E16 | LOC-101            | Jan 31                         | Arrivals 3 per port per day                              |
| E17 | CH-161             | Feb 2 00:00 to Feb 5 00:00     | Offline                                                  |
| E18 | CH-141, CH-142     | W1                             | Fault probability 0.4                                    |
| E19 | CH-151             | W6                             | Failed plug-in 0.5, no retries                           |
| E20 | CH-172             | W6                             | Fault probability 0.3, retry 0.95                        |
| E21 | LOC-105            | from Feb 23                    | 48 of the 120 idTags Blocked                             |
| E22 | CH-171             | W8                             | Fault probability 1.0, arrivals 20 per port per day      |

A charger is offline when it sends nothing, not even heartbeats. Expired and Blocked idTags are
rejected by the central system's authorization list.
