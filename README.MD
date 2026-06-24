ESPAÑOL
---

## Decisiones técnicas

### 1. Clientes sin CustomerID
Las transacciones sin CustomerID se incluyen en el análisis marcadas como `ANONIMO`.
**Justificación:** representan volumen real de ventas. Excluirlas distorsionaría el revenue total
y no permitiría responder la pregunta de negocio sobre comportamiento de clientes anónimos.

### 2. Nombre canónico de producto
Para el mismo StockCode existen variaciones de escritura
(`CANDLE HOLDER WHITE`, `Candle Holder White`, `candle holder white`).
Se elige la descripción en **mayúsculas más frecuente** como nombre canónico.
**Justificación:** es determinista, reproducible y no requiere intervención manual.

### 3. Duplicados entre fuentes
Se usa clave compuesta `InvoiceNo + StockCode + Quantity` para detectar duplicados reales.
Cuando hay solapamiento de fechas entre fuentes, `data_csv` tiene prioridad sobre `historial_xlsx`.
**Justificación:** `data.csv` es el archivo operacional diario y se considera más confiable.

### 4. Devoluciones
Las transacciones con `Quantity <= 0` o con `Invoice` que empieza con `C` se tratan como
devoluciones y se cargan en `fact_devoluciones`, nunca en `fact_ventas`.
**Justificación:** regla explícita del negocio definida en el enunciado.

### 5. Idempotencia del DAG
Al inicio de `cargar_analitico` se ejecuta `TRUNCATE ... RESTART IDENTITY CASCADE` sobre
todas las tablas. Esto garantiza que ejecutar el DAG dos veces el mismo día con los mismos
datos produce exactamente el mismo resultado.

### 6. Lectura del archivo Excel
El archivo `online_retail_II.xlsx` se lee con `dtype=str` para evitar que pyarrow intente
inferir `int64` en la columna `Invoice`, que mezcla valores numéricos (`489449`) con
prefijos de cancelación (`C489449`). Los tipos se convierten explícitamente después
en la fase de transformación.

---

## Consultas SQL de negocio

### 1. Evolución mensual de ventas netas

```sql
SELECT
    f.anio,
    f.mes,
    f.mes_nombre,
    SUM(v.revenue_bruto)                              AS ventas_brutas,
    COALESCE(SUM(d.monto_devolucion), 0)              AS devoluciones,
    SUM(v.revenue_bruto)
      - COALESCE(SUM(d.monto_devolucion), 0)          AS ventas_netas
FROM fact_ventas v
JOIN dim_fecha f ON v.fecha_sk = f.fecha_sk
LEFT JOIN fact_devoluciones d ON d.fecha_sk = f.fecha_sk
GROUP BY f.anio, f.mes, f.mes_nombre
ORDER BY f.anio, f.mes;
```

### 2. Revenue bruto y proporción de devoluciones por categoría

```sql
SELECT
    p.categoria,
    SUM(v.revenue_bruto)                                        AS revenue_bruto,
    COALESCE(SUM(d.monto_devolucion), 0)                        AS devoluciones,
    ROUND(
        COALESCE(SUM(d.monto_devolucion), 0)
        / NULLIF(SUM(v.revenue_bruto), 0) * 100, 2
    )                                                           AS pct_devolucion
FROM fact_ventas v
JOIN dim_producto p ON v.producto_sk = p.producto_sk
LEFT JOIN fact_devoluciones d ON d.producto_sk = p.producto_sk
GROUP BY p.categoria
ORDER BY revenue_bruto DESC;
```

### 3. Top 10 productos por revenue neto y top 10 por tasa de devolución

```sql
-- Top 10 por revenue neto
SELECT
    p.stock_code,
    p.nombre_canonico,
    SUM(v.revenue_bruto)                              AS revenue_bruto,
    COALESCE(SUM(d.monto_devolucion), 0)              AS devoluciones,
    SUM(v.revenue_bruto)
      - COALESCE(SUM(d.monto_devolucion), 0)          AS revenue_neto
FROM fact_ventas v
JOIN dim_producto p ON v.producto_sk = p.producto_sk
LEFT JOIN fact_devoluciones d ON d.producto_sk = p.producto_sk
GROUP BY p.stock_code, p.nombre_canonico
ORDER BY revenue_neto DESC
LIMIT 10;

-- Top 10 por tasa de devolución
SELECT
    p.stock_code,
    p.nombre_canonico,
    SUM(v.cantidad)                                   AS unidades_vendidas,
    COALESCE(SUM(d.cantidad), 0)                      AS unidades_devueltas,
    ROUND(
        COALESCE(SUM(d.cantidad), 0)
        / NULLIF(SUM(v.cantidad), 0) * 100, 2
    )                                                 AS tasa_devolucion_pct
FROM fact_ventas v
JOIN dim_producto p ON v.producto_sk = p.producto_sk
LEFT JOIN fact_devoluciones d ON d.producto_sk = p.producto_sk
GROUP BY p.stock_code, p.nombre_canonico
ORDER BY tasa_devolucion_pct DESC
LIMIT 10;
```

### 4. Países con más transacciones y ticket promedio

```sql
SELECT
    v.pais,
    COUNT(*)                                          AS num_transacciones,
    SUM(v.revenue_bruto)                              AS revenue_total,
    ROUND(AVG(v.revenue_bruto), 2)                    AS ticket_promedio
FROM fact_ventas v
GROUP BY v.pais
ORDER BY num_transacciones DESC;
```

### 5. Comportamiento clientes identificados vs anónimos

```sql
SELECT
    c.es_anonimo,
    COUNT(DISTINCT v.invoice_no)                      AS num_facturas,
    COUNT(*)                                          AS num_lineas,
    SUM(v.revenue_bruto)                              AS revenue_total,
    ROUND(AVG(v.revenue_bruto), 2)                    AS ticket_promedio_linea
FROM fact_ventas v
JOIN dim_cliente c ON v.cliente_sk = c.cliente_sk
GROUP BY c.es_anonimo;
```

### 6. Productos sin descripción consistente y total de códigos únicos

```sql
-- Productos con más de una descripción distinta
SELECT
    stock_code,
    COUNT(DISTINCT nombre_canonico)                   AS variaciones,
    MIN(nombre_canonico)                              AS ejemplo
FROM dim_producto
GROUP BY stock_code
HAVING COUNT(DISTINCT nombre_canonico) > 1
ORDER BY variaciones DESC;

-- Total de códigos únicos
SELECT COUNT(DISTINCT stock_code) AS total_productos
FROM dim_producto;
```

### 7. Recomendación concreta al equipo de producto

```sql
-- Productos con alto revenue pero también alta tasa de devolución
-- Estos son candidatos prioritarios de revisión de calidad
SELECT
    p.stock_code,
    p.nombre_canonico,
    SUM(v.revenue_bruto)                              AS revenue_bruto,
    COALESCE(SUM(d.monto_devolucion), 0)              AS devoluciones,
    ROUND(
        COALESCE(SUM(d.monto_devolucion), 0)
        / NULLIF(SUM(v.revenue_bruto), 0) * 100, 2
    )                                                 AS pct_devolucion,
    SUM(v.revenue_bruto)
      - COALESCE(SUM(d.monto_devolucion), 0)          AS revenue_neto
FROM fact_ventas v
JOIN dim_producto p ON v.producto_sk = p.producto_sk
LEFT JOIN fact_devoluciones d ON d.producto_sk = p.producto_sk
GROUP BY p.stock_code, p.nombre_canonico
HAVING SUM(v.revenue_bruto) > 10000
ORDER BY pct_devolucion DESC
LIMIT 20;
```

---

## Validación del pipeline

Para verificar que todo quedó cargado correctamente ejecuta esto en tu BD analítica:

```sql
SELECT 'dim_fecha'        AS tabla, COUNT(*) AS registros FROM dim_fecha
UNION ALL
SELECT 'dim_producto',               COUNT(*)             FROM dim_producto
UNION ALL
SELECT 'dim_cliente',                COUNT(*)             FROM dim_cliente
UNION ALL
SELECT 'fact_ventas',                COUNT(*)             FROM fact_ventas
UNION ALL
SELECT 'fact_devoluciones',          COUNT(*)             FROM fact_devoluciones
UNION ALL
SELECT 'log_rechazos',               COUNT(*)             FROM log_rechazos;
```

Deberías ver registros en todas las tablas. Si alguna tiene 0 revisa los logs
de la tarea correspondiente en Airflow.

---

## Conexiones y Variables de Airflow

Configuradas automáticamente al levantar el entorno:

| Tipo | Nombre | Valor |
|---|---|---|
| Connection | `analitico_db` | PostgreSQL → postgres-analitico:5432/datamart_analitico |
| Variable | `BATCH_SIZE` | 10000 |
| Variable | `LOG_LEVEL` | INFO |
| Variable | `PIPELINE_ENV` | development |

Para verificarlas en la UI de Airflow:
- Connections: **Admin → Connections**
- Variables: **Admin → Variables**

ENGLISH
# DataMart S.A.S. — ETL Pipeline with Apache Airflow

End-to-end ETL pipeline built with Apache Airflow, PostgreSQL, and Docker.
Processes e-commerce sales data from flat files into an analytical repository
ready for business queries.

---

## Table of Contents

1. [Entregables](#entregables)
2. [Architecture](#architecture)
3. [Prerequisites](#prerequisites)
4. [Installation and Setup](#installation-and-setup)
5. [Project Structure](#project-structure)
6. [Data Sources](#data-sources)
7. [Data Model](#data-model)
8. [Pipeline Step-by-Step](#pipeline-step-by-step)
9. [Business Rules and Technical Decisions](#business-rules-and-technical-decisions)
10. [Business SQL Queries](#business-sql-queries)
11. [How to Validate Everything Works](#how-to-validate-everything-works)
12. [Documentation Links](#documentation-links)

---

## Entregables

Este repositorio contiene todos los entregables requeridos para el proyecto:

✅ **[Repositorio Git](.)** — Bien organizado con separación de responsabilidades, sin binarios innecesarios.

✅ **[README.MD](README.MD)** — Permite levantar el entorno en < 10 minutos desde clonar hasta validar datos.

✅ **[DECISIONES.md](DECISIONES.md)** — Documento técnico completo con diseño de Star Schema, solución de 5 casos ambiguos, garantía de idempotencia, y respuestas a 7 preguntas de negocio con consultas SQL ejecutables.

✅ **[README_CASES.md](README_CASES.md)** — Descripción de reglas de negocio y decisiones técnicas de ambigüedad.

✅ **[sql/create_analitico.sql](sql/create_analitico.sql)** — DDL completo para crear todas las tablas y índices del repositorio analítico.

✅ **[dags/datamart_pipeline.py](dags/datamart_pipeline.py)** — DAG de Apache Airflow con 5 tasks (extracción, transformación, carga, validación).

✅ **docker-compose.yml** — Orquestación de todos los servicios (Airflow, PostgreSQL, pgAdmin).

✅ **Datos de prueba** — `data/raw/data.csv` y `data/raw/online_retail_II.xlsx` listos para descargar.

✅ **Diagrama del modelo de datos** — En [DECISIONES.md → Modelo de datos](DECISIONES.md#modelo-de-datos-diagrama-er).

✅ **Consultas SQL de validación** — En [DECISIONES.md → Respuestas a preguntas de negocio](DECISIONES.md#respuestas-a-preguntas-de-negocio).

---

## Architecture
Data Sources

│

├── data.csv                   (daily transactions)

└── online_retail_II.xlsx      (extended history)

│

▼

Apache Airflow (Docker)

│

├── extraer_ventas        → reads data.csv

├── extraer_historial     → reads online_retail_II.xlsx

├── transformar_y_validar → cleans, validates, separates

├── cargar_analitico      → loads to PostgreSQL

└── validar_carga         → verifies results

│

▼

PostgreSQL (Analytical Repository)

│

├── dim_fecha

├── dim_producto

├── dim_cliente

├── fact_ventas

├── fact_devoluciones

└── log_rechazos

---

## Prerequisites

Make sure you have installed:

- [Docker Desktop](https://www.docker.com/products/docker-desktop/) (version 20+)
- [Docker Compose](https://docs.docker.com/compose/) (included with Docker Desktop)
- At least **4GB of RAM** assigned to Docker
- Ports **8081**, **5435**, and **5051** available

---

## Installation and Setup

### 1. Clone the repository

```bash
git clone <your-repository-url>
cd datamart-riwi
```

### 2. Create the environment file

```bash
cp .env.example .env
```

The default `.env` works out of the box — no changes needed for local development.

### 3. Add the data files

Place the following files inside `data/raw/`:
data/raw/data.csv

data/raw/online_retail_II.xlsx

Download them from:
- `data.csv` → https://www.kaggle.com/datasets/carrie1/ecommerce-data
- `online_retail_II.xlsx` → https://www.kaggle.com/datasets/thedevastator/online-retail-transaction-dataset

### 4. Start all services

```bash
docker compose up
```

This single command will automatically:
- Start the Airflow webserver at http://localhost:8081
- Start the Airflow scheduler
- Create the PostgreSQL database for Airflow metadata
- Create the PostgreSQL analytical repository with all tables
- Create the `analitico_db` Airflow Connection
- Initialize the Airflow Variables (`BATCH_SIZE`, `LOG_LEVEL`, `PIPELINE_ENV`)
- Create the admin user

Wait until you see this in the terminal:
airflow-init-1 exited with code 0

### 5. Access Airflow

Open your browser at **http://localhost:8081**
Username: admin

Password: admin

### 6. Run the pipeline

1. Find the DAG `datamart_pipeline`
2. Toggle it ON (top left switch)
3. Click **Trigger DAG** (▶ button)
4. Watch all 5 tasks turn green

---

## Project Structure
datamart-riwi/

├── dags/

│   └── datamart_pipeline.py     # Main DAG — full ETL pipeline

├── data/

│   ├── raw/                     # Source files (CSV and XLSX)

│   └── clean/                   # Intermediate parquet files

├── sql/

│   └── create_analitico.sql     # DDL — creates all analytical tables

├── logs/                        # Airflow task logs

├── plugins/                     # Airflow plugins (empty)

├── scripts/                     # Utility scripts

├── docker-compose.yml           # All services definition

├── .env                         # Real credentials (excluded from Git)

├── .env.example                 # Credentials template

└── .gitignore                   # Excludes .env and generated files

---

## Data Sources

### Source 1 — Daily Sales Transactions (`data.csv`)
- **Origin:** Kaggle — UK-based online retail store
- **Format:** CSV with latin-1 encoding
- **Columns:** InvoiceNo, StockCode, Description, Quantity, InvoiceDate, UnitPrice, CustomerID, Country
- **Represents:** Daily dump of orders from the operational system

### Source 2 — Extended Transaction History (`online_retail_II.xlsx`)
- **Origin:** Kaggle — same business type, two additional years
- **Format:** Excel with two sheets (Year 2009-2010, Year 2010-2011)
- **Columns:** Invoice, StockCode, Description, Quantity, InvoiceDate, Price, Customer ID, Country
- **Represents:** Historical backfill before activating the daily pipeline

---

## Data Model

The analytical repository follows a **Star Schema** design:
                dim_fecha
                    │
dim_cliente ──── fact_ventas ──── dim_producto

│

fact_devoluciones

│

log_rechazos

### Tables

| Table | Type | Description |
|---|---|---|
| `dim_fecha` | Dimension | One row per unique date with year, month, quarter, weekday |
| `dim_producto` | Dimension | One row per unique StockCode with canonical name and category |
| `dim_cliente` | Dimension | One row per unique CustomerID including anonymous customers |
| `fact_ventas` | Fact | Valid sales transactions (Quantity > 0, UnitPrice > 0) |
| `fact_devoluciones` | Fact | Returns and adjustments (Quantity <= 0) |
| `log_rechazos` | Log | Rejected records with reason and original values |

---

## Pipeline Step-by-Step

1. `extraer_ventas`
   - Lee `data/raw/data.csv` con encoding `latin-1`.
   - Guarda el resultado en `data/clean/ventas_raw.parquet`.

2. `extraer_historial`
   - Lee `data/raw/online_retail_II.xlsx` con `dtype=str` para evitar conversión errónea de `Invoice`.
   - Concatena todas las hojas del Excel y guarda `data/clean/historial_raw.parquet`.

3. `transformar_y_validar`
   - Normaliza columnas y tipos.
   - Convierte fechas a UTC y normaliza al día.
   - Marca transacciones sin `CustomerID` como `ANONIMO`.
   - Detecta rechazos por precio inválido, fecha nula o código de producto inválido.
   - Separa ventas (`Quantity > 0`) de devoluciones (`Quantity <= 0`).
   - Elimina duplicados entre fuentes priorizando `data_csv` sobre `historial_xlsx`.
   - Guarda:
     - `data/clean/ventas_clean.parquet`
     - `data/clean/devoluciones_clean.parquet`
     - `data/clean/rechazos.parquet`
     - `data/clean/productos.parquet`

4. `cargar_analitico`
   - Obtiene la conexión `analitico_db` desde Airflow.
   - Trunca las tablas del repositorio analítico para garantizar idempotencia.
   - Carga las dimensiones `dim_fecha`, `dim_producto` y `dim_cliente`.
   - Construye y carga las tablas de hechos `fact_ventas` y `fact_devoluciones`.
   - Registra los rechazos en `log_rechazos`.

5. `validar_carga`
   - Cuenta filas por tabla.
   - Calcula revenue bruto, devoluciones y revenue neto.
   - Reporta alertas si el revenue bruto es 0 o si el neto es negativo.

Para más detalles sobre las decisiones de negocio y los casos ambiguos, ver `README_CASES.md`.

---

## Business Rules and Technical Decisions

### Defined Business Rules

| Rule | Implementation |
|---|---|
| Quantity <= 0 is a return, not a sale | Separated into `fact_devoluciones` |
| UnitPrice = 0 or negative in a sale is invalid | Stored in `log_rechazos` with reason |
| Invalid rows are rejected without invalidating other rows with the same key | Reject logic is applied per row, not per `InvoiceNo + StockCode` |
| All dates standardized to UTC | `pd.to_datetime(..., utc=True)` with `dayfirst=True` |
| StockCode normalized to uppercase, no spaces | `.str.upper().str.strip()` |
| Revenue calculated and stored | `revenue_bruto = Quantity × UnitPrice` |
| Duplicate source conflict | `data_csv` has priority over `historial_xlsx` when same `InvoiceNo + StockCode + Quantity` |

### Ambiguous Cases Resolved

**Transactions without CustomerID**
Decision: kept in the analysis, assigned `CustomerID = 'ANONIMO'` and flagged with `es_anonimo = True`.
Reason: they represent real sales volume and preserve useful transaction data.

**Product description variations**
Decision: the most frequent uppercase description for each StockCode is used as the canonical name.
Reason: deterministic, reproducible, and avoids manual cleanup.

**Duplicate records between sources**
Decision: duplicates detected using composite key `InvoiceNo + StockCode + Quantity`. When both sources contain the same record, `data_csv` takes priority over `historial_xlsx`.
Reason: the daily file is treated as the operational source, while the historical file es un backfill.

### Implementation notes

- The reject log now guarda solo las filas inválidas y conserva las filas válidas que comparten `InvoiceNo` y `StockCode`.
- Fechas se parsean con `dayfirst=True` para manejar el formato europeo correctamente.
- El proceso es idempotente: se truncan las tablas antes de recargar los datos.
- Para más contexto y justificación completa, ver `README_CASES.md`.

### DAG Idempotency

Every run starts with a `TRUNCATE ... RESTART IDENTITY CASCADE` on all tables before loading. Running the pipeline twice on the same day with the same data produces exactly the same result in the analytical repository.

---

## Business SQL Queries

**Todas las consultas SQL de validación y respuesta a preguntas de negocio están documentadas en [DECISIONES.md](DECISIONES.md).**

### Resumen de respuestas a preguntas de negocio

1. **¿Cuál fue la evolución mensual de las ventas netas?** → [DECISIONES.md#1-cuál-fue-la-evolución-mensual-de-las-ventas-netas](DECISIONES.md#1-cuál-fue-la-evolución-mensual-de-las-ventas-netas)
2. **¿Qué categorías generaron más revenue bruto y cuáles tuvieron mayor proporción de devoluciones?** → [DECISIONES.md#2-qué-categorías-generaron-más-revenue-bruto-y-cuáles-tuvieron-mayor-proporción-de-devoluciones](DECISIONES.md#2-qué-categorías-generaron-más-revenue-bruto-y-cuáles-tuvieron-mayor-proporción-de-devoluciones)
3. **¿Cuáles son los 10 productos con mayor revenue neto y los 10 con mayor tasa de devolución?** → [DECISIONES.md#3-cuáles-son-los-10-productos-con-mayor-revenue-neto-y-los-10-con-mayor-tasa-de-devolución](DECISIONES.md#3-cuáles-son-los-10-productos-con-mayor-revenue-neto-y-los-10-con-mayor-tasa-de-devolución)
4. **¿Qué países concentran más transacciones y cómo varía el ticket promedio?** → [DECISIONES.md#4-qué-países-concentran-más-transacciones-y-cómo-varía-el-ticket-promedio](DECISIONES.md#4-qué-países-concentran-más-transacciones-y-cómo-varía-el-ticket-promedio)
5. **¿Existe diferencia entre clientes identificados y anónimos?** → [DECISIONES.md#5-existe-diferencia-entre-clientes-identificados-y-anónimos](DECISIONES.md#5-existe-diferencia-entre-clientes-identificados-y-anónimos)
6. **¿Qué productos no tienen descripción consistente y cuántos códigos únicos existen?** → [DECISIONES.md#6-qué-productos-no-tienen-descripción-consistente-y-cuántos-códigos-únicos-existen](DECISIONES.md#6-qué-productos-no-tienen-descripción-consistente-y-cuántos-códigos-únicos-existen)
7. **¿Qué recomendación concreta le harías al equipo de producto?** → [DECISIONES.md#7-recomendación-concreta-para-el-equipo-de-producto](DECISIONES.md#7-recomendación-concreta-para-el-equipo-de-producto)
        / NULLIF(SUM(fv.cantidad), 0) * 100, 2
    )                                              AS tasa_devolucion_pct
FROM fact_ventas fv
JOIN dim_producto dp ON fv.producto_sk = dp.producto_sk
LEFT JOIN fact_devoluciones fd ON fd.producto_sk = fv.producto_sk
GROUP BY dp.stock_code, dp.nombre_canonico
ORDER BY tasa_devolucion_pct DESC
LIMIT 10;
```

### 5. Transactions and average ticket by country

```sql
SELECT
    pais,
    COUNT(*)                            AS total_transacciones,
    SUM(revenue_bruto)                  AS revenue_total,
    ROUND(AVG(revenue_bruto), 2)        AS ticket_promedio
FROM fact_ventas
GROUP BY pais
ORDER BY total_transacciones DESC;
```

### 6. Anonymous vs identified customers

```sql
SELECT
    dc.es_anonimo,
    COUNT(DISTINCT fv.cliente_sk)       AS total_clientes,
    COUNT(*)                            AS total_transacciones,
    ROUND(AVG(fv.revenue_bruto), 2)     AS ticket_promedio,
    SUM(fv.revenue_bruto)               AS revenue_total
FROM fact_ventas fv
JOIN dim_cliente dc ON fv.cliente_sk = dc.cliente_sk
GROUP BY dc.es_anonimo;
```

### 7. Products with inconsistent descriptions

```sql
SELECT
    stock_code,
    COUNT(DISTINCT nombre_canonico)     AS variaciones,
    MIN(nombre_canonico)                AS descripcion_ejemplo
FROM dim_producto
GROUP BY stock_code
HAVING COUNT(DISTINCT nombre_canonico) > 1
ORDER BY variaciones DESC;

-- Total unique product codes
SELECT COUNT(DISTINCT stock_code) AS total_codigos_unicos
FROM dim_producto;
```

7. **¿Qué recomendación concreta le harías al equipo de producto?** → [DECISIONES.md#7-recomendación-concreta-para-el-equipo-de-producto](DECISIONES.md#7-recomendación-concreta-para-el-equipo-de-producto)

---

## Documentation Links

Para profundizar en los detalles técnicos:

- **[DECISIONES.md](DECISIONES.md)** — Documento maestro con todos los casos de uso resueltos, respuestas a preguntas de negocio, y consultas SQL ejecutables.
- **[README_CASES.md](README_CASES.md)** — Reglas de negocio y decisiones de ambigüedad.
- **[sql/create_analitico.sql](sql/create_analitico.sql)** — DDL de todas las tablas.
- **[dags/datamart_pipeline.py](dags/datamart_pipeline.py)** — Código del DAG con logging detallado.

---

## How to Validate Everything Works

### 1. Verify Airflow Connection

In Airflow UI → **Admin** → **Connections** → look for `analitico_db`

### 2. Verify Airflow Variables

In Airflow UI → **Admin** → **Variables** → you should see:
BATCH_SIZE      = 10000

LOG_LEVEL       = INFO

PIPELINE_ENV    = development

### 3. Verify data in PostgreSQL

Connect to the analytical repository using pgAdmin at **http://localhost:5051**
Email:    admin@datamart.com

Password: admin

Host:     postgres-analitico

Port:     5435

User:     analitico_user

Password: analitico_pass

Database: datamart_analitico

Run this query to confirm data loaded correctly:

```sql
SELECT 'dim_fecha'        AS tabla, COUNT(*) AS registros FROM dim_fecha
UNION ALL
SELECT 'dim_producto',    COUNT(*) FROM dim_producto
UNION ALL
SELECT 'dim_cliente',     COUNT(*) FROM dim_cliente
UNION ALL
SELECT 'fact_ventas',     COUNT(*) FROM fact_ventas
UNION ALL
SELECT 'fact_devoluciones', COUNT(*) FROM fact_devoluciones
UNION ALL
SELECT 'log_rechazos',    COUNT(*) FROM log_rechazos;
```

### 4. Stop all services

```bash
docker compose down
```

To also remove all data volumes:

```bash
docker compose down -v
```

---

## Tech Stack

| Tool | Version | Purpose |
|---|---|---|
| Apache Airflow | 2.8.1 | Pipeline orchestration |
| PostgreSQL | 15 | Metadata + analytical repository |
| Python | 3.8+ | Transformation logic |
| pandas | latest | Data processing |
| pyarrow | latest | Parquet file format |
| openpyxl | latest | Excel file reading |
| Docker | 20+ | Containerization |
| pgAdmin 4 | latest | Database administration |

KAREN MARIN GARCIA 
ANALITICA DE DATOS 