# OCPP Log Simulator

Simple OCPP server/client simulator for generating synthetic charger logs.

One server and one client speak both OCPP 1.6 and OCPP 2.0.1. The client picks the version with `--ocpp-version`, and the server follows whatever the client asks for in the websocket handshake.

| File | Role |
|---|---|
| `server.py` | Central system on port 9000, serves both versions |
| `client.py` | Charge point simulator, `--ocpp-version 1.6` (default) or `2.0.1` |
| `common.py` | Code shared by both versions (simulation, CLI, CSV writer) |
| `auth_list.py` | The idTag statuses the central system answers with, read from `--auth-list` |
| `central_system_v16.py`, `central_system_v201.py` | Server side message handlers per version |
| `charge_point_v16.py`, `charge_point_v201.py` | Client side messages per version |

## Installation

```bash
pip install -r requirements.txt
```

## Run tests

```bash
pip install -r requirements-dev.txt
python -m pytest
```

The tests need Python 3.10 or newer and no running server. They connect the real client to the real central system classes through an in-memory pipe that stands in for the websocket, so every message still goes through the `ocpp` library and its schema validation. They check what downstream dbt relies on: one driver per port, a fault taking only its own connector out of service, retries joining their failed attempt's visit, silence during a loss of connection, closed transactions, increasing transaction ids, meters that never go backwards, even heartbeats, the commissioned period, `--append` continuing a series without a visible join, and the authorization of drivers' idTags.

## Run server

```bash
python server.py
```

By default the server accepts every idTag. With `--auth-list`, it answers OCPP 1.6 Authorize and StartTransaction with the statuses in a CSV, see Authorization below:

```bash
python server.py --auth-list auth_list.csv
```

## Run client

OCPP 1.6 (default):

```bash
python client.py --charge-point-id CH-002 --days 7 --start 2025-11-01T00:00:00Z --seed 42 --output ocpp_client_generated_logs.csv
```

OCPP 2.0.1:

```bash
python client.py --ocpp-version 2.0.1 --charge-point-id CH-002 --days 7 --start 2025-11-01T00:00:00Z --seed 42 --output ocpp_client_generated_logs.csv
```

## What a run simulates

One client run simulates one charger over `--days` of simulated time. The websocket traffic runs as fast as possible and every timestamp comes from a simulated clock, so a week of activity takes a few seconds to generate.

- **Startup:** BootNotification, then an Available StatusNotification for every connector of the charger.
- **Charger identity:** the BootNotification carries a vendor, model, serial number and firmware version picked from a small built-in catalog (`VENDOR_CATALOG` in `common.py`). The pick depends only on `--charge-point-id`, so a charger is always the same make, even across runs and regardless of `--seed`.
- **Heartbeats:** one every `--heartbeat-interval` seconds for the whole period.
- **Driver arrivals:** every port gets about `--sessions-per-port-per-day` arrivals per day, spread over the day with quiet nights and morning, lunch and evening peaks.
- **One driver per port:** a port never serves two drivers at once, and each arrival picks a random connector of the port. Different ports charge at the same time.
- **Charging session:** Preparing, start transaction, Charging, MeterValues every `--meter-interval` seconds, stop transaction, Finishing, Available. Session length varies (median about 35 minutes) and the energy delivered depends on the connector's `max_power_kw`.
- **Failed attempt:** with `--failed-attempt-probability`, the driver plugs in (Preparing) and leaves a minute or two later (Available) without a transaction.
- **Drivers:** every charging session picks a driver's idTag at random. Without `--id-tags-file`, each run draws 25 idTags of its own, so no driver uses two chargers. With it, every run that uses the same file draws from the same drivers.
- **Authorization (OCPP 1.6):** with `--authorize-probability`, the charger sends Authorize a few seconds after Preparing. Otherwise it starts the transaction from its local authorization cache, as every session did before. See Authorization below.
- **Retry:** with `--retry-probability`, a driver whose plug-in failed or whose session faulted plugs in again on the same port, 10 to 90 seconds after the port is free. After a failed plug-in the retry comes within the 2 minutes in which dbt joins an attempt without an idTag to its driver's visit; after a fault the driver retries with the same idTag on another connector of the port, within dbt's 30 minutes for authenticated visits. Either way dbt counts one troubled visit. A driver retries only once, and a rejected idTag is never retried, since plugging in again can't fix it. A retry that would not fit before a decommissioning, the end of an appended run or a loss of connection is skipped.
- **Loss of connection:** each `--offline FROM/TO` is a period in which the charger has no connection. It sends nothing, not even heartbeats, so dbt sees an offline outage (a gap between charger messages longer than its heartbeat interval). Drivers who arrive then leave no record. Sessions and repairs that would not finish before the connection is lost are not started, so every port is free when it goes silent. The charger sends a Heartbeat as it reconnects, at the end of the window, and then keeps to its usual schedule. Windows apply to appended runs too, including one that spans the join between two runs.
- **Fault:** with `--fault-probability`, a session ends early with stop reason `Other`, the connector goes Faulted and returns to Available after 10 minutes to 4 hours of repair. Only the faulted connector is out of service. The driver leaves and the port keeps serving drivers on its other connectors, so a repair can finish in the middle of another session on the same port. The port is down only while all its connectors are faulted, which is also when dbt counts port downtime. A driver who arrives then leaves without plugging in. A session is not started if its repair could not finish before a decommissioning or the end of an appended run. In OCPP 1.6 the Faulted StatusNotification carries an `errorCode`, and with `--vendor-error-code-probability` it also carries `vendorId` and `vendorErrorCode` taken from `--vendor-codes-file` (ChargeX codes such as `CX003`). Codes without a standard OCPP 1.6 equivalent are sent with `errorCode` `OtherError`. OCPP 2.0.1 StatusNotification has no error fields, so 2.0.1 faults only show the Faulted status.

All ports and the heartbeat run concurrently against the simulated clock, and requests reach the server in timestamp order. That is why the OCPP 1.6 transaction ids assigned by the server increase with time, as they would on a real central system.

## Authorization

The central system decides whether an idTag is accepted. `--auth-list` on the server points to a CSV with the columns `id_tag`, `status` (`Accepted`, `Blocked`, `Expired`, `Invalid` or `ConcurrentTx`), and optionally `from_ts` and `expiry_date`:

```csv
id_tag,status,from_ts,expiry_date
DRV-0007,Blocked,,
DRV-0012,Expired,2025-11-10T00:00:00Z,2025-11-09T23:59:59Z
```

A row applies from its `from_ts` (always, when blank), and the latest row that applies wins, so an idTag can be accepted at first and expire later. An idTag with no row that applies is Accepted. `expiry_date` is sent as `idTagInfo.expiryDate`. The central system has no simulated clock: it takes the time from the latest timestamp the charger sent (StatusNotification, StartTransaction, StopTransaction), so a status applies within a few seconds of its `from_ts`.

A rejected idTag ends the session in one of two ways:

- **Online authorization** (`--authorize-probability`): Authorize is rejected, no transaction starts, and the driver unplugs 20 to 90 seconds later (Preparing, then Available).
- **Local authorization cache:** the charger starts the transaction and StartTransaction.conf rejects the idTag. The charger stops the transaction 1 to 3 seconds later with reason `DeAuthorized`, before any energy flows (`meterStop` equals `meterStart`), and the driver leaves (Preparing, Finishing, Available).

In kwwhat's dbt models, Authorize carries no `connectorId` and doesn't join to a charge attempt, so a rejected Authorize shows as a failed attempt with no idTag. A rejection in StartTransaction.conf keeps the driver's idTag and its status.

When every idTag is accepted, runs give the same log for the same seed as before authorization was added. The timings of a rejection are drawn only when it happens.

## Lifecycle

The client reads `commissioned_ts` and `decommissioned_ts` of the charger from `--chargers-file` (default `../seeds/seeds_dev/chargers.csv`) and only generates traffic inside that period, so the logs agree with the reference data dbt reads.

- The period is cut to the commissioned period. A run that starts before `commissioned_ts` starts at the commissioning time with a BootNotification.
- Nothing is sent after `decommissioned_ts` (a 1 second margin keeps the response rows inside too). A session that could not finish before the decommissioning is not started, so no transaction is ever left open.
- If the requested period has no overlap with the commissioned period, no connection is made and the output file has only the header. This is what a default run (last `--days` days, up to now) does for a charger decommissioned in the past.
- A blank `decommissioned_ts` means the charger is still in commission. A charger missing from the file has no limits.
- `--ignore-lifecycle` turns all of this off.

To see which chargers exist and when they are in commission, look at `demo/seeds/seeds_dev/chargers.csv`, and at `demo/seeds/seeds_dev/connectors.csv` for their layout.

- **Live charger:** pick one with a blank `decommissioned_ts` and a `--start` after its `commissioned_ts`.
- **Decommissioning:** pick one with a `decommissioned_ts` and a `--start` before it, with enough `--days` to reach it. The series stops at the decommissioning.
- **New charger:** add it to `chargers.csv` and `connectors.csv` (and `ports.csv` for dbt) first. A charger in the seeds that has no logs shows in dbt as offline for its whole commissioned period, so load its generated logs too.

## Appending

Without `--append`, every run overwrites `--output`. With `--append`, a run continues the series in the output file, so several runs give the same kind of log as one long run. Use `--append` on the first run too: it creates the file, and a state file next to it.

```bash
python client.py --append --charge-point-id CH-003 --start 2025-11-01T00:00:00Z --days 7 --output ch003.csv
python client.py --append --charge-point-id CH-003 --days 7 --output ch003.csv   # continues at 2025-11-08
```

Each continued run starts where the previous one ended and simulates `--days` more. To keep the join between runs invisible:

- **Time:** sessions never run past the end of an appended run. A session that could not finish before it is not started, so every port is free and Available at the boundary and the file stays sorted by timestamp.
- **Heartbeats:** they continue on the same interval, with no gap or double beat at the boundary.
- **No reboot:** a continued run sends no BootNotification and no initial StatusNotifications. Only the first run boots the charger.
- **Message ids and meter readings:** they continue, so ids are never repeated and a meter never goes backwards.
- **OCPP 1.6 transaction ids:** they continue even if the server was restarted in between. The server numbers transactions from 5001 on every start, and the client shifts the logged ids to keep them increasing.

The state is kept in `<output>.state.json` (end of the previous run, next heartbeat, last message ids, meter readings, last transaction id, size of the output file). Keep the two files together. The run refuses to continue, with an explanation, when:

- `--start` is given. The start is always the end of the previous run.
- the output exists but the state file does not, or the output was changed since the last run (its size differs);
- the series belongs to another charger or OCPP version. A series is one charger and one OCPP version, so use one `--output` per charger.

A failed appended run (for example the server is not running) writes nothing, so a rerun is safe. A run without `--append` over an existing series overwrites the file, and the next `--append` then reports the stale state. The lifecycle limits still apply: the series stops at the charger's decommissioning, and a further `--append` prints that nothing was generated and leaves both files unchanged.

Use a different `--seed` for each run, or none. The same seed in every run repeats the same random pattern.

The output is a CSV with columns `timestamp,id,action,msg`, sorted by timestamp. Every exchange is one request row and one response row, and the response row is stamped `--response-delay-ms` plus jitter after the request. Message ids are sequential per message type and start with the charge point id (`CH-003-hb-00001`, `CH-003-notif-00001`). dbt matches a response to its request by message id alone, so ids have to be unique across chargers that share a log file. The limit is 36 characters per id (OCPP), so a charge point id can have at most 23 characters. The `currentTime` in server responses is rewritten to the simulated time.

Use `--seed` together with `--start` for reproducible output. The OCPP 2.0.1 transaction ids are random UUID fragments, so those differ between runs.

## Client options

| Option | Default | Description |
|---|---|---|
| `--ocpp-version` | `1.6` | OCPP version to speak, `1.6` or `2.0.1`. |
| `--charge-point-id` | `CH-002` | Charge point id, used in the websocket URL and in the output `id` column. |
| `--connectors-file` | `../seeds/seeds_dev/connectors.csv` | Connectors CSV, see below. |
| `--chargers-file` | `../seeds/seeds_dev/chargers.csv` | Chargers CSV with commissioned and decommissioned dates, see Lifecycle below. |
| `--ignore-lifecycle` | off | Do not limit traffic to the charger's commissioned and decommissioned dates. |
| `--output` | `ocpp_client_generated_logs.csv` | Output CSV path. |
| `--start` | now minus `--days` | Simulated start time, ISO 8601. UTC if no zone is given. Not allowed when `--append` continues an existing file. |
| `--append` | off | Continue the series in `--output` instead of overwriting it, see Appending below. |
| `--days` | `1` | Days of charger activity to simulate. |
| `--sessions-per-port-per-day` | `6` | Average driver arrivals per port per day. `0` disables sessions. |
| `--failed-attempt-probability` | `0.1` | Chance that an arrival never starts a transaction. |
| `--id-tags-file` | 25 random idTags per run | CSV with an `id_tag` column: the drivers who arrive. Runs that use the same file share the drivers. |
| `--authorize-probability` | `0` | Chance that the charger authorizes a driver online with Authorize before the transaction, otherwise it starts from its local authorization cache. OCPP 1.6 only. |
| `--retry-probability` | `0` | Chance that a driver whose plug-in failed or whose session faulted plugs in again on the same port, which dbt counts as one troubled visit. |
| `--offline` | none | A period without connection, `FROM/TO` as two ISO 8601 timestamps. Repeat for several periods. |
| `--fault-probability` | `0.05` | Chance that a charging session ends in a fault. |
| `--vendor-codes-file` | `../../seeds/chargex_mrec_codes.csv` | Vendor fault codes CSV (`taxonomy`, `fault_code`, `ocpp_1_6_error_code`). Used by OCPP 1.6 only. If the file is missing, faults carry no vendor code. |
| `--vendor-error-code-probability` | `0.8` | Chance that a fault also reports `vendorId` and `vendorErrorCode`. Otherwise only a plain `errorCode`. OCPP 1.6 only. |
| `--meter-interval` | `300` | Seconds between MeterValues during a session. |
| `--heartbeat-interval` | `300` | Seconds between Heartbeats. |
| `--response-delay-ms` | `40` | Base spacing between request and response timestamps. |
| `--response-delay-jitter-ms` | `10` | Random extra delay (0 to N ms) added to the response timestamp. |
| `--seed` | random | Random seed for reproducible logs. |

### Connectors file

`--connectors-file` points to a CSV like `demo/seeds/seeds_dev/connectors.csv` with the columns `charge_point_id`, `port_id`, `connector_id` and `max_power_kw`. Rows are filtered by `--charge-point-id`.

- Connectors of the same `port_id` share one port, so only one of them is in use at a time.
- `port_id` is used as the EVSE id in 2.0.1. OCPP 1.6 has no EVSE concept, so only `connector_id` is sent.
- `max_power_kw` drives the energy delivered per session. It defaults to 50 if missing.
- If the file does not exist, or no row matches the charger, the client falls back to a single connector 1 on port 1.
