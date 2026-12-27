"""
Full-refresh vs. incremental parity test, on DuckDB.

Builds every model twice from the same raw data (one full refresh, then an empty start followed
by incremental passes) and compares each incremental model row by row.

Run it in the demo's dbt container, from the repo root:

    docker compose -f demo/docker-compose.yml run --rm --entrypoint python dbt /kwwhat/qa/parity_test.py

Everything is written to --work-dir, so the demo's analytics.duckdb is never touched.

Exit codes:
    0  all incremental models match and all tests pass
    1  models diverge, or dbt tests fail
    2  the check could not finish: a dbt command broke, or the incremental passes never caught up
"""

import argparse
import json
import shutil
import subprocess
import sys
from graphlib import TopologicalSorter
from pathlib import Path

import duckdb

PROJECT_DIR = Path(__file__).resolve().parent.parent

# Dense model whose watermark is the processing clock for the sparse outage models.
CLOCK_MODEL = "int_status_changes"
# Outputs may legitimately be empty or behind the source, so they are not reported as lagging.
SPARSE_MODELS = {"int_faulted_outages", "int_offline_outages", "fact_downtime_daily"}
# The window end: a full refresh and incremental passes never stamp the same value.
IGNORED_COLUMNS = {"_incremental_ts"}

SAMPLE_ROWS = 5


class CheckError(Exception):
    """The check could not finish."""


def log(message):
    print(f"[parity] {message}", flush=True)


class Dbt:
    def __init__(self, executable, work_dir):
        self.executable = executable
        self.work_dir = work_dir
        self.target_path = work_dir / "target"

    def run(self, *args, allowed_exit_codes=(0,)):
        command = [
            self.executable, *args,
            "--project-dir", str(PROJECT_DIR),
        ]
        if args[0] != "deps":
            command += [
                "--profiles-dir", str(self.work_dir),
                "--target", "duckdb",
                "--target-path", str(self.target_path),
            ]
        command += ["--log-path", str(self.work_dir / "logs")]
        result = subprocess.run(command, capture_output=True, text=True, cwd=PROJECT_DIR)
        if result.returncode not in allowed_exit_codes:
            tail = "\n".join((result.stdout + result.stderr).strip().splitlines()[-30:])
            raise CheckError(f"dbt {' '.join(args)} exited with {result.returncode}:\n{tail}")
        return result.stdout

    def models(self):
        """Every model in the project, keyed by unique_id."""
        output = self.run(
            "ls", "--quiet", "--resource-type", "model", "--output", "json",
            "--output-keys", "unique_id", "name", "alias", "schema", "config", "depends_on",
        )
        nodes = [json.loads(line) for line in output.splitlines() if line.startswith("{")]
        return {node["unique_id"]: node for node in nodes}

    def test(self):
        """Run all data and unit tests; return the ones that did not pass."""
        run_results = self.target_path / "run_results.json"
        run_results.unlink(missing_ok=True)
        # Exit code 1 means some tests failed, which is a finding and not a broken check.
        self.run("test", allowed_exit_codes=(0, 1))
        if not run_results.exists():
            raise CheckError("dbt test wrote no run_results.json")
        return [
            {"test": r["unique_id"], "status": r["status"], "message": r["message"]}
            for r in json.loads(run_results.read_text())["results"]
            if r["status"] != "pass"
        ]


class Warehouse:
    """Short-lived connections: DuckDB locks the file, so none may stay open while dbt runs."""

    def __init__(self, database, raw_database):
        self.database = database
        self.raw_database = raw_database

    def query(self, sql):
        with duckdb.connect(str(self.database)) as connection:
            # Staging models are views over the RAW catalog.
            connection.execute(f"attach '{self.raw_database}' as RAW (read_only)")
            cursor = connection.execute(sql)
            if cursor.description is None:
                return [], []
            return [column[0] for column in cursor.description], cursor.fetchall()

    def scalar(self, sql):
        return self.query(sql)[1][0][0]

    def column_types(self, relation):
        return {row[0]: row[1] for row in self.query(f"describe {relation}")[1]}


def relation(model):
    return f'"{model["schema"]}"."{model["alias"]}"'


def incremental_models_in_dag_order(models):
    graph = {
        unique_id: [parent for parent in model["depends_on"]["nodes"] if parent in models]
        for unique_id, model in models.items()
    }
    return [
        models[unique_id]
        for unique_id in TopologicalSorter(graph).static_order()
        if models[unique_id]["config"]["materialized"] == "incremental"
    ]


def snapshot(warehouse, models, schema):
    warehouse.query(f"create schema if not exists {schema}")
    for model in models:
        warehouse.query(
            f'create or replace table {schema}."{model["name"]}" as select * from {relation(model)}'
        )


def model_state(warehouse, model):
    """Watermark, row count and content fingerprint, to tell whether a pass changed anything."""
    _, rows = warehouse.query(
        "select cast(max(_incremental_ts) as varchar), count(*), "
        "cast(coalesce(sum(cast(hash(t) as hugeint)), 0) as varchar) "
        f"from {relation(model)} as t"
    )
    watermark, row_count, fingerprint = rows[0]
    return {"watermark": watermark, "rows": row_count, "fingerprint": fingerprint}


def vars_for_window(length):
    return json.dumps({"incremental_window": {"unit": "day", "length": length}})


def catch_up(dbt, warehouse, incremental, source_max, window_days, max_passes, report):
    """Run incremental passes until the clock reaches the source maximum and nothing changes."""
    previous = None
    for number in range(1, max_passes + 1):
        dbt.run("run", "--vars", vars_for_window(window_days))
        state = {model["name"]: model_state(warehouse, model) for model in incremental}
        clock = state[CLOCK_MODEL]["watermark"]
        report["passes"].append(
            {"pass": number, "watermarks": {name: s["watermark"] for name, s in state.items()}}
        )
        log(f"pass {number}: {CLOCK_MODEL} at {clock}, source maximum {source_max}")

        if clock == source_max and state == previous:
            return state
        if previous and clock != source_max and clock == previous[CLOCK_MODEL]["watermark"]:
            raise CheckError(
                f"{CLOCK_MODEL} stalled at {clock}, source maximum is {source_max}. A gap in the "
                "raw data longer than the window does this; see --window-days."
            )
        previous = state

    raise CheckError(f"not caught up after {max_passes} passes")


def compare(warehouse, model):
    """Row-level diff of the two snapshots; `except all` also catches duplicate-count differences."""
    name = model["name"]
    full = f'qa_full."{name}"'
    incremental = f'qa_incremental."{name}"'
    full_columns = warehouse.column_types(full)
    incremental_columns = warehouse.column_types(incremental)

    result = {
        "model": name,
        "full_rows": warehouse.scalar(f"select count(*) from {full}"),
        "incremental_rows": warehouse.scalar(f"select count(*) from {incremental}"),
    }
    if set(full_columns) != set(incremental_columns):
        result["column_mismatch"] = sorted(set(full_columns) ^ set(incremental_columns))
        result["matches"] = False
        return result

    # Arrays are built by distinct aggregates, so their element order carries no meaning.
    columns = ", ".join(
        f'list_sort("{name}") as "{name}"' if data_type.endswith("[]") else f'"{name}"'
        for name, data_type in full_columns.items()
        if name not in IGNORED_COLUMNS
    )
    for key, left, right in (
        ("only_in_full", full, incremental),
        ("only_in_incremental", incremental, full),
    ):
        diff = f"select {columns} from {left} except all select {columns} from {right}"
        count = warehouse.scalar(f"select count(*) from ({diff})")
        result[key] = {"rows": count, "sample": []}
        if count:
            names, rows = warehouse.query(f"{diff} limit {SAMPLE_ROWS}")
            result[key]["sample"] = [dict(zip(names, row)) for row in rows]

    result["matches"] = not (result["only_in_full"]["rows"] or result["only_in_incremental"]["rows"])
    return result


def check(args, work_dir, database, report):
    dbt = Dbt(args.dbt, work_dir)
    warehouse = Warehouse(database, args.raw_db)

    log("installing packages")
    dbt.run("deps")

    models = dbt.models()
    incremental = incremental_models_in_dag_order(models)
    by_name = {model["name"]: model for model in models.values()}
    if CLOCK_MODEL not in {model["name"] for model in incremental}:
        raise CheckError(f"{CLOCK_MODEL} is not an incremental model any more; update this script")

    log(f"full-refresh baseline ({len(incremental)} incremental models)")
    dbt.run("seed")
    dbt.run("run", "--full-refresh")
    log("testing the baseline")
    report["failed_tests"]["full_refresh"] = dbt.test()
    snapshot(warehouse, incremental, "qa_full")

    source_max = warehouse.scalar(
        "select cast(max(ingested_timestamp) as varchar) "
        f"from {relation(by_name['stg_ocpp_logs'])}"
    )
    report["source_max"] = source_max

    log("empty start")
    dbt.run("run", "--full-refresh", "--vars", vars_for_window(0))
    state = catch_up(
        dbt, warehouse, incremental, source_max, args.window_days, args.max_passes, report
    )

    # Informational only: a stall that loses rows shows up in the comparison.
    report["lagging_models"] = {
        name: s["watermark"]
        for name, s in state.items()
        if name not in SPARSE_MODELS and s["watermark"] != source_max
    }

    log("testing the incremental build")
    report["failed_tests"]["incremental"] = dbt.test()
    snapshot(warehouse, incremental, "qa_incremental")

    log("comparing")
    for model in incremental:
        result = compare(warehouse, model)
        report["models"].append(result)
        log(f"  {'match ' if result['matches'] else 'DIFFER'} {model['name']}")
        if result["matches"]:
            for schema in ("qa_full", "qa_incremental"):
                warehouse.query(f'drop table {schema}."{model["name"]}"')


def positive_int(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def main():
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("--raw-db", default="/data/raw.duckdb", type=Path,
                        help="DuckDB file holding the raw SEED schema (default: %(default)s)")
    parser.add_argument("--work-dir", default="/data/parity", type=Path,
                        help="database, report and dbt artifacts go here (default: %(default)s)")
    parser.add_argument("--dbt", default="dbt", help="dbt executable (default: %(default)s)")
    parser.add_argument("--window-days", default=7, type=positive_int,
                        help="incremental window per pass, longer than any gap in the raw data (default: %(default)s)")
    parser.add_argument("--max-passes", default=30, type=positive_int,
                        help="give up if not caught up by then (default: %(default)s)")
    args = parser.parse_args()

    if not args.raw_db.is_file():
        parser.error(f"raw database not found: {args.raw_db}")
    args.raw_db = args.raw_db.resolve()
    args.dbt = shutil.which(args.dbt) or parser.error(f"dbt executable not found: {args.dbt}")
    args.dbt = str(Path(args.dbt).absolute())

    work_dir = args.work_dir.resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    database = work_dir / "parity.duckdb"
    report_path = work_dir / "report.json"
    for stale in (database, report_path):
        stale.unlink(missing_ok=True)

    # JSON is valid YAML. A generated profile keeps the demo's analytics.duckdb out of reach.
    profile = {
        "type": "duckdb",
        "path": str(database),
        "attach": [{"path": str(args.raw_db), "alias": "RAW", "read_only": True}],
        "schema": "MARTS",
        "threads": 4,
    }
    (work_dir / "profiles.yml").write_text(
        json.dumps({"kwwhat": {"target": "duckdb", "outputs": {"duckdb": profile}}}, indent=2)
    )

    report = {
        "status": "error",
        "database": str(database),
        "window_days": args.window_days,
        "source_max": None,
        "first_diverging_model": None,
        "failed_tests": {},
        "lagging_models": {},
        "models": [],
        "passes": [],
    }
    exit_code = 2
    try:
        check(args, work_dir, database, report)
        diverging = [m["model"] for m in report["models"] if not m["matches"]]
        report["first_diverging_model"] = diverging[0] if diverging else None
        failed = any(
            test["status"] != "warn"
            for tests in report["failed_tests"].values()
            for test in tests
        )
        exit_code = 1 if diverging or failed else 0
        report["status"] = "fail" if exit_code else "pass"
    except (CheckError, duckdb.Error) as error:
        report["error"] = str(error)
        log(f"ERROR: {error}")
    finally:
        report_path.write_text(json.dumps(report, indent=2, default=str))

    log(f"{report['status'].upper()} - report written to {report_path}")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
