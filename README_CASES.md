# Reglas de negocio y decisiones de ambigüedad

Este documento describe las reglas de negocio implementadas en el pipeline ETL y las decisiones que se tomaron para resolver casos ambiguos en los datos.

## 1. Reglas definidas por el negocio

- **Transacciones con cantidad menor o igual a cero**
  - Se tratan como devoluciones o ajustes, no como ventas.
  - El pipeline las separa en `fact_devoluciones` y calcula su monto como `monto_devolucion = abs(Quantity) * UnitPrice`.

- **Precio unitario no puede ser cero ni negativo en una venta válida**
  - Cualquier registro con `Quantity > 0` y `UnitPrice <= 0` se registra en el log de rechazos.
  - El motivo de rechazo es: `Precio unitario cero o negativo en venta valida`.

- **Fechas estandarizadas a UTC**
  - Todas las fechas se convierten con `pd.to_datetime(..., utc=True)` y se normalizan a la fecha sin hora para las dimensiones.
  - Esto garantiza que las cargas al repositorio analítico usen un tiempo uniforme.

- **Códigos de producto normalizados**
  - `StockCode` se convierte a mayúsculas y se eliminan espacios al inicio y final.
  - Esto facilita los cruces con catálogos y evita discrepancias por formato.

- **Revenue bruto y neto**
  - Se calcula `revenue_bruto` para ventas como `Quantity * UnitPrice`.
  - Se valida el revenue neto en la carga final con `SUM(revenue_bruto) - SUM(monto_devolucion)`.

## 2. Casos ambiguos resueltos

### 2.1 Transacciones sin customer ID

- Decisión: incluirlas en el análisis en vez de descartarlas.
- Se usan con `customer_id = ANONIMO` y `es_anonimo = True`.
- Justificación: representan volumen real de transacciones y aportan al análisis, aunque no se pueda identificar al cliente.
- Impacto: el repositorio conserva más registros y reduce el sesgo que causaría eliminar transacciones sin ID.

### 2.2 Variaciones de descripción de producto

- Decisión: elegir como nombre canónico la descripción más frecuente para cada `StockCode`.
- El pipeline convierte las descripciones a mayúsculas y luego agrupa por `StockCode`.
- Para cada código, se usa la descripción con mayor frecuencia observada.
- Justificación: con esto se unifica el catálogo, se reduce la variación semántica y se mantiene la descripción más representativa.

### 2.3 Duplicados entre fuentes

- Decisión: priorizar registros de `data_csv` sobre `historial_xlsx` cuando hay duplicados.
- Criterio de duplicado: `InvoiceNo`, `StockCode` y `Quantity`.
- Se ordena por `fuente` antes de eliminar duplicados, de modo que `data_csv` quede primero.
- Justificación: al decidir una fuente primaria, la carga es consistente y evita registros repetidos en los hechos.

## 3. Observaciones de implementación

- El pipeline genera tres archivos principales en `data/clean`:
  - `ventas_clean.parquet`
  - `devoluciones_clean.parquet`
  - `rechazos.parquet`
- Los rechazos se mantienen para auditoría y análisis de calidad de datos.
- El pipeline es idempotente: la tarea de carga limpia las tablas antes de insertar los datos.

## 4. Relación con el código actual

- La lógica de transformación y validación está en `dags/datamart_pipeline.py`.
- Los rechazos ahora se filtran por fila inválida, sin descartar otras filas válidas del mismo `InvoiceNo`/`StockCode`.
- Esta decisión evita que se pierdan fechas y clientes válidos debido a un sobrefiltrado.

## 5. Resultado esperado

- Las tablas de dimensiones (`dim_fecha`, `dim_producto`, `dim_cliente`) deben llenarse con los registros válidos.
- Las tablas de hechos (`fact_ventas`, `fact_devoluciones`) deben reflejar ventas y devoluciones separadas.
- El `log_rechazos` debe contener los registros inválidos con su motivo.
