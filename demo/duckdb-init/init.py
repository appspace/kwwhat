"""
Service 1: DuckDB initializer.

Loads the kwwhat seed CSVs into a persistent DuckDB file at /data/raw.duckdb,
creating the RAW catalog with a SEED schema — matching kwwhat's dbt_project.yml vars:
  raw_database: RAW
  raw_schema:   SEED

A seed folder may hold a scenario.yml instead of a log file too large for git. The log file is then
generated on the first start by demo/seeds/generate_seed.py, written back to the seed folder, and checked
against <log file>.sha256.
"""

import duckdb
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile

RAW_DB_PATH = "/data/raw.duckdb"
SEEDS_DIR = "/seeds"
GENERATOR_DIR = "/kwwhat/demo/logs-generator"
SEED_SCRIPT = "/kwwhat/demo/seeds/generate_seed.py"
LOGS_FILE = "ocpp_1_6_synthetic_logs.csv"

SEEDS = {
    "ocpp_1_6_synthetic_logs_14d": LOGS_FILE,
    "chargers": "chargers.csv",
    "ports": "ports.csv",
    "connectors": "connectors.csv",
}


def main():
    print("=== DuckDB init: loading seed data ===")

    generate_missing_logs()
    verify_logs_checksum()

    # Verify seed files are present before starting
    for table, filename in SEEDS.items():
        path = os.path.join(SEEDS_DIR, filename)
        if not os.path.exists(path):
            print(f"ERROR: seed file not found: {path}")
            sys.exit(1)
        print(f"  found {filename}")

    os.makedirs("/data", exist_ok=True)

    con = duckdb.connect(RAW_DB_PATH)

    con.execute("CREATE SCHEMA IF NOT EXISTS SEED")

    for table, filename in SEEDS.items():
        path = os.path.join(SEEDS_DIR, filename)
        con.execute(f"""
            CREATE OR REPLACE TABLE SEED.{table} AS
            SELECT * FROM read_csv_auto('{path}', header=true)
        """)
        count = con.execute(f"SELECT COUNT(*) FROM SEED.{table}").fetchone()[0]
        print(f"  loaded SEED.{table}: {count:,} rows")

    con.close()
    print(f"=== Done. Database written to {RAW_DB_PATH} ===")


def generate_missing_logs():
    scenario = os.path.join(SEEDS_DIR, "scenario.yml")
    target = os.path.join(SEEDS_DIR, LOGS_FILE)
    if os.path.exists(target) or not os.path.exists(scenario):
        return
    print(f"  {LOGS_FILE} not found; generating it from scenario.yml (a few minutes)")
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "out")
        command = [
            sys.executable, SEED_SCRIPT, "--scenario", scenario, "--generator", GENERATOR_DIR,
            "--out", out, "--work", os.path.join(tmp, "work"),
        ]
        if subprocess.run(command).returncode != 0:
            print("ERROR: seed generation failed")
            sys.exit(1)
        generated = os.path.join(out, LOGS_FILE)
        check_against_expected(generated)
        shutil.copyfile(generated, target)


def verify_logs_checksum():
    target = os.path.join(SEEDS_DIR, LOGS_FILE)
    if os.path.exists(target):
        check_against_expected(target)


def check_against_expected(path):
    expected_file = os.path.join(SEEDS_DIR, LOGS_FILE + ".sha256")
    if not os.path.exists(expected_file):
        return
    with open(expected_file) as f:
        expected = f.read().split()[0]
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    if digest.hexdigest() != expected:
        print(f"ERROR: {LOGS_FILE} sha256 {digest.hexdigest()} does not match the expected {expected}")
        sys.exit(1)
    print(f"  {LOGS_FILE} matches its sha256")


if __name__ == "__main__":
    main()
