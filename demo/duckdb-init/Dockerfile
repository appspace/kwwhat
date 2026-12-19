FROM python:3.12-slim

# ocpp and websockets match demo/logs-generator/requirements.txt; with pyyaml they generate a seed from its scenario.yml
RUN pip install --no-cache-dir duckdb ocpp==2.1.0 websockets==16.0 pyyaml

WORKDIR /app
COPY init.py .

CMD ["python", "init.py"]
