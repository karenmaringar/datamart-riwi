# DataMart S.A.S. – ETL Pipeline with Apache Airflow

## Project Overview

This project implements an end-to-end ETL pipeline for processing e-commerce transactions using Apache Airflow, PostgreSQL, Docker, and Python.

The pipeline extracts sales data from CSV and Excel files, applies validation and transformation rules, and loads the results into an analytical Data Warehouse designed with a Star Schema model.

### Main Features

* Automated ETL orchestration with Airflow
* Data validation and cleansing
* Sales and returns separation
* Duplicate detection across sources
* Analytical PostgreSQL repository
* Idempotent pipeline execution
* Business-ready dimensional model

---

## Architecture

```text
Raw Files
│
├── data.csv
└── online_retail_II.xlsx
│
▼
Apache Airflow
│
├── Extract
├── Transform
├── Validate
├── Load
└── Quality Checks
│
▼
PostgreSQL Data Warehouse
│
├── dim_fecha
├── dim_producto
├── dim_cliente
├── fact_ventas
├── fact_devoluciones
└── log_rechazos
```

---

## Tech Stack

| Technology              | Purpose                 |
| ----------------------- | ----------------------- |
| Apache Airflow 2.8      | Workflow orchestration  |
| PostgreSQL 15           | Analytical database     |
| Python 3.8+             | Data processing         |
| Pandas                  | Data transformations    |
| PyArrow                 | Parquet generation      |
| OpenPyXL                | Excel processing        |
| Docker & Docker Compose | Containerization        |
| pgAdmin                 | Database administration |

---

## Project Structure

```text
datamart-riwi/

├── dags/
│   └── datamart_pipeline.py

├── data/
│   ├── raw/
│   └── clean/

├── sql/
│   └── create_analitico.sql

├── logs/
├── plugins/
├── scripts/

├── docker-compose.yml
├── .env.example
├── README.md
├── README_CASES.md
└── DECISIONES.md
```

---

## Quick Start

### 1. Clone the Repository

```bash
git clone <repository-url>
cd datamart-riwi
```

### 2. Create Environment File

```bash
cp .env.example .env
```

### 3. Download Source Data

Create indide of data-riwi
mkdir -p data/raw
makdir -p data/clean


data/raw/


Download the files and place inside of the folder:

```text
data/raw/data.csv
https://www.kaggle.com/datasets/carrie1/ecommerce-data
data/raw/online_retail_II.xlsx
https://www.kaggle.com/datasets/lakshmi25npathi/online-retail-dataset
```

Sources:

* Ecommerce Data (Kaggle)
* Online Retail Transaction Dataset (Kaggle)

### 4. Start Services

```bash
docker compose up
```

Wait until:

```text
airflow-init exited with code 0
```

---

## Access Services

### Airflow

```text
http://localhost:8081
```

Credentials:

```text
Username: admin
Password: admin
```

### pgAdmin

```text
http://localhost:5051
```

Credentials:

```text
Email: admin@datamart.com
Password: admin
```

---

## Run the Pipeline

1. Open Airflow.
2. Enable `datamart_pipeline`.
3. Click **Trigger DAG**.
4. Wait until all tasks are green.

Pipeline stages:

* extraer_ventas
* extraer_historial
* transformar_y_validar
* cargar_analitico
* validar_carga

---

## Validate Results

Connect to PostgreSQL and execute:

```sql
SELECT 'dim_fecha', COUNT(*) FROM dim_fecha
UNION ALL
SELECT 'dim_producto', COUNT(*) FROM dim_producto
UNION ALL
SELECT 'dim_cliente', COUNT(*) FROM dim_cliente
UNION ALL
SELECT 'fact_ventas', COUNT(*) FROM fact_ventas
UNION ALL
SELECT 'fact_devoluciones', COUNT(*) FROM fact_devoluciones
UNION ALL
SELECT 'log_rechazos', COUNT(*) FROM log_rechazos;
```

All tables should contain records.

---

## Business Rules

Key business rules implemented:

* Quantity <= 0 → Return
* UnitPrice <= 0 → Rejected record
* Missing CustomerID → Anonymous customer
* Duplicate transactions removed
* Revenue = Quantity × UnitPrice
* Daily source has priority over historical source

Detailed explanations are available in:

* README_CASES.md
* DECISIONES.md

---

## Documentation

| Document                  | Description                                  |
| ------------------------- | -------------------------------------------- |
| README.md                 | Installation and execution guide             |
| README_CASES.md           | Business rules and ambiguity resolutions     |
| DECISIONES.md             | Technical decisions and business SQL answers |
| sql/create_analitico.sql  | Database schema                              |
| dags/datamart_pipeline.py | Airflow DAG implementation                   |

---

## Author

Karen Marin Garcia

Data Analyst | Python | SQL | Airflow | PostgreSQL | Power BI
