"""Generate a seed folder from its scenario.yml with kwwhat's logs-generator.

Writes chargers.csv, connectors.csv, ports.csv and ocpp_1_6_synthetic_logs.csv (the name duckdb-init
loads) to the output folder. Driver pools, the auth list and per-charger series go to the work folder.
Every run of a charger has a fixed seed, so the output is the same on every machine.

Usage:
    python generate_seed.py --scenario seeds_confirmatory/scenario.yml --generator ../logs-generator \\
        --out seeds_confirmatory --work <tmp dir> [--python <Python with ocpp and websockets>]
"""

import argparse
import csv
import hashlib
import random
import socket
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import yaml

LOGS_FILE = "ocpp_1_6_synthetic_logs.csv"
PORT = 9000


@dataclass
class Run:
    start: datetime
    days: float
    params: dict[str, float] = field(default_factory=dict)


class Scenario:
    def __init__(self, spec: dict):
        self.spec = spec
        self.data_start = timestamp(spec["data_start"])
        self.data_end = timestamp(spec["data_end"])
        self.locations = {name: location["chargers"] for name, location in spec["locations"].items()}
        self.pools_by_location = {name: location["pool"] for name, location in spec["locations"].items()}
        self.chargers = [charger for chargers in self.locations.values() for charger in chargers]
        self.commissioned = {charger: self.data_start for charger in self.chargers}
        self.commissioned |= {charger: timestamp(ts) for charger, ts in (spec.get("commissioned") or {}).items()}
        self.decommissioned = {charger: timestamp(ts) for charger, ts in (spec.get("decommissioned") or {}).items()}

    def location_of(self, charger: str) -> str:
        return next(location for location, chargers in self.locations.items() if charger in chargers)

    def pool_of(self, charger: str) -> str:
        return self.pools_by_location[self.location_of(charger)]

    def week(self, n: int) -> date:
        return self.data_start.date() + timedelta(weeks=n - 1)

    def day_params(self, charger: str, day: date) -> dict[str, float]:
        params = dict(self.spec["base"])
        for rule in self.spec.get("rules") or []:
            if self.targets(rule, charger) and self.applies_on(rule, day):
                params |= rule["set"]
        return params

    def targets(self, rule: dict, charger: str) -> bool:
        return charger in rule.get("chargers", []) or self.location_of(charger) in rule.get("locations", [])

    def applies_on(self, rule: dict, day: date) -> bool:
        if "week" in rule:
            first = self.week(rule["week"])
            return first <= day <= first + timedelta(days=6)
        if "from_week" in rule:
            return day >= self.week(rule["from_week"])
        if "date" in rule:
            return day == date.fromisoformat(rule["date"])
        return True

    def offline_windows(self, charger: str) -> list[tuple[datetime, datetime]]:
        windows = []
        for outage in self.spec.get("offline") or []:
            if charger not in outage["chargers"]:
                continue
            if "daily" in outage:
                windows += self.daily_windows(**outage["daily"])
            else:
                windows.append((timestamp(outage["from"]), timestamp(outage["to"])))
        return sorted(windows)

    def daily_windows(self, week: int, from_hour: int, to_hour: int) -> list[tuple[datetime, datetime]]:
        first = self.week(week)
        midnights = [datetime.combine(first + timedelta(days=offset), datetime.min.time(), timezone.utc) for offset in range(7)]
        return [(midnight + timedelta(hours=from_hour), midnight + timedelta(hours=to_hour)) for midnight in midnights]

    def runs_for(self, charger: str) -> list[Run]:
        """Consecutive days with the same flags become one appended run."""
        runs: list[Run] = []
        # A run before commissioning writes nothing, not even the append state, so the series starts on the
        # commissioning day and the generator cuts that run to the commissioning time.
        day = max(self.data_start, self.commissioned[charger]).date()
        while datetime.combine(day, datetime.min.time(), timezone.utc) < self.data_end:
            start = datetime.combine(day, datetime.min.time(), timezone.utc)
            length = min(1.0, (self.data_end - start).total_seconds() / 86400)
            params = self.day_params(charger, day)
            if runs and runs[-1].params == params:
                runs[-1].days += length
            else:
                runs.append(Run(start, length, params))
            day += timedelta(days=1)
        return runs

    def driver_pools(self) -> dict[str, list[str]]:
        spec = self.spec["driver_pools"]
        sizes = spec["sizes"]
        rng = random.Random(spec["seed"])
        tags = [f"{rng.getrandbits(32):08X}" for _ in range(sum(sizes.values()))]
        assert len(set(tags)) == len(tags)
        pools, offset = {}, 0
        for name, size in sizes.items():
            pools[name] = tags[offset : offset + size]
            offset += size
        return pools


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--scenario", type=Path, required=True)
    parser.add_argument("--generator", type=Path, required=True, help="kwwhat's demo/logs-generator folder.")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--python", default=sys.executable, help="Python with the generator's requirements.")
    args = parser.parse_args()
    scenario = Scenario(yaml.safe_load(args.scenario.read_text()))
    write_reference_files(scenario, args.out, args.work)
    server = subprocess.Popen(
        [args.python, "server.py", "--auth-list", str(args.work / "auth_list.csv")],
        cwd=args.generator, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        wait_for_port(PORT)
        series = []
        for charger in scenario.chargers:
            print(f"generating {charger}", flush=True)
            series.append(generate_charger(scenario, args.python, args.generator, args.out, args.work, charger))
    finally:
        server.terminate()
        server.wait()
    print(merge(series, args.out / LOGS_FILE))


def write_reference_files(scenario: Scenario, out: Path, work: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    iso = lambda ts: ts.strftime("%Y-%m-%dT%H:%M:%S.000Z") if ts else ""
    connectors = scenario.spec["connectors"]
    with (out / "chargers.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["charge_point_id", "location_id", "commissioned_ts", "decommissioned_ts"])
        for location, chargers in scenario.locations.items():
            for charger in chargers:
                w.writerow([charger, location, iso(scenario.commissioned[charger]), iso(scenario.decommissioned.get(charger))])
    with (out / "connectors.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["charge_point_id", "port_id", "connector_id", "connector_type", "max_power_kw"])
        for charger in scenario.chargers:
            for port, connector, kind, kw in connectors:
                w.writerow([charger, port, connector, kind, kw])
    with (out / "ports.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["charge_point_id", "port_id", "max_power_kw"])
        for charger in scenario.chargers:
            for port, kw in sorted({(port, kw) for port, _, _, kw in connectors}):
                w.writerow([charger, port, kw])
    pools = scenario.driver_pools()
    for name, tags in pools.items():
        (work / f"id_tags_{name}.csv").write_text("id_tag\n" + "\n".join(tags) + "\n")
    with (work / "auth_list.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id_tag", "status", "from_ts", "expiry_date"])
        for entry in scenario.spec.get("auth_list") or []:
            for tag in pools[entry["pool"]][: entry["first"]]:
                w.writerow([tag, entry["status"], entry["from_ts"], entry["expiry_date"]])


def generate_charger(scenario: Scenario, python: str, generator: Path, out: Path, work: Path, charger: str) -> Path:
    series = work / f"{charger}.csv"
    for stale in (series, series.with_name(series.name + ".state.json")):
        stale.unlink(missing_ok=True)
    windows = [f"{a.strftime('%Y-%m-%dT%H:%M:%SZ')}/{b.strftime('%Y-%m-%dT%H:%M:%SZ')}" for a, b in scenario.offline_windows(charger)]
    for index, run in enumerate(scenario.runs_for(charger)):
        command = [
            python, "client.py", "--append", "--charge-point-id", charger, "--days", f"{run.days:g}",
            "--output", str(series), "--chargers-file", str(out / "chargers.csv"),
            "--connectors-file", str(out / "connectors.csv"),
            "--id-tags-file", str(work / f"id_tags_{scenario.pool_of(charger)}.csv"),
            "--seed", str(run_seed(charger, run.start)), "--heartbeat-interval", str(scenario.spec["heartbeat_interval"]),
        ]
        if index == 0:
            command += ["--start", run.start.strftime("%Y-%m-%dT%H:%M:%SZ")]
        for name, value in run.params.items():
            command += [f"--{name}", f"{value:g}"]
        for window in windows:
            command += ["--offline", window]
        result = subprocess.run(command, cwd=generator, capture_output=True, text=True)
        if result.returncode != 0:
            sys.exit(f"{charger} run {index} failed:\n{result.stdout}\n{result.stderr}")
    return series


def merge(series: list[Path], target: Path) -> str:
    rows = []
    for path in series:
        with path.open(newline="") as f:
            rows += list(csv.DictReader(f))
    rows.sort(key=lambda row: row["timestamp"])
    with target.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["timestamp", "id", "action", "msg"])
        w.writeheader()
        w.writerows(rows)
    return hashlib.sha256(target.read_bytes()).hexdigest()


def run_seed(charger: str, run_start: datetime) -> int:
    return int(hashlib.sha256(f"{charger}|{run_start.isoformat()}".encode()).hexdigest()[:8], 16)


def timestamp(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)


def wait_for_port(port: int, timeout_s: float = 20) -> None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        with socket.socket() as s:
            if s.connect_ex(("localhost", port)) == 0:
                return
        time.sleep(0.2)
    sys.exit(f"the central system did not start on port {port}")


if __name__ == "__main__":
    main()
