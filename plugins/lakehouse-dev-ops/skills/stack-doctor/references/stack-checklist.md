# Stack Doctor Reference Checklist

Quick reference for verifying a `spark-lakehouse-starter` environment.

## 1. Expected Landing Zone Datasets (`./data/landing/`)

All 10 directories must exist and contain downloaded batch/full-load files:

1. `clients`
2. `projects`
3. `survey_questions`
4. `employees`
5. `timesheets`
6. `fx_rates`
7. `invoices`
8. `expenses`
9. `crm_events`
10. `employee_surveys`

Re-verify checksums and folders without re-downloading:
- macOS / Linux / Git Bash: `./scripts/download_data.sh --verify-only`
- Windows PowerShell: `.\scripts\download_data.ps1 -VerifyOnly`

## 2. Core Docker Compose Services & UI Endpoints

| Service | Container Role | Local URL | Default Login |
| :--- | :--- | :--- | :--- |
| `postgres` | Airflow metadata database | — | — |
| `spark-master` | Spark 3.5.5 master + Delta JARs | http://localhost:8081 | — |
| `spark-worker` | Spark worker executor | http://localhost:8082 | — |
| `spark-history` | Spark History Server | http://localhost:18080 | — |
| `airflow-webserver` | Airflow 2.10.5 UI | http://localhost:8080 | `admin` / `admin` |
| `airflow-scheduler` | Airflow `LocalExecutor` scheduler | — | — |
| `reporting` | Streamlit + DuckDB UI | http://localhost:8501 | — |
| `minio` *(optional `--profile minio`)* | Local S3-compatible object store | http://localhost:9001 | `minioadmin` / `minioadmin` |

## 3. Common Failure Modes

- **Windows PySpark / `winutils.exe` error:** Always run Spark jobs and `pytest` inside the `spark-master` container rather than directly on Windows.
- **Airflow `webserver` waiting on `airflow-init`:** Wait ~30–60s after `docker compose up -d` for Postgres healthcheck and DB migration (`airflow-init`) to complete.
- **Spark History Server empty:** Ensure `/opt/workspace/lakehouse/spark-events` exists and Spark jobs ran with event logging enabled in `spark_jobs/common/spark_session.py`.
