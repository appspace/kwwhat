FROM python:3.12-slim

# ocpp and websockets match demo/logs-generator/requirements.txt; with pyyaml they generate a seed from its scenario.yml
# duckdb matches demo/dbt/Dockerfile: dbt must open the raw.duckdb written here
RUN pip install --no-cache-dir duckdb==1.5.5 ocpp==2.1.0 websockets==16.0 pyyaml

WORKDIR /app
COPY init.py .

CMD ["python", "init.py"]
