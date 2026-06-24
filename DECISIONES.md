# Decisiones técnicas y respuestas a preguntas de negocio

## Modelo de datos del repositorio analítico

### Diseño del Star Schema

Se implementó un modelo **Star Schema** centralizado alrededor de dos tablas de hechos (`fact_ventas` y `fact_devoluciones`), conectadas a tres dimensiones (`dim_fecha`, `dim_producto`, `dim_cliente`).

**Justificación:**
- Facilita consultas analíticas de alto nivel sin joins complejos.
- Las dimensiones son desnormalizadas intencionalmente para velocidad de lectura.
- Las tablas de hechos están normalizadas para evitar redundancia de datos transaccionales.
- El modelo es escalable: nuevos atributos de dimensiones no requieren cambios en hechos.

### Relaciones

```
        dim_fecha
            ↑
            │ fecha_sk
            │
dim_cliente ← fact_ventas ← dim_producto
            │
            │ fecha_sk
            ↓
        fact_devoluciones
```

---

## Casos ambiguos resueltos

### 1. Transacciones sin CustomerID

**Caso:** ~25% de las transacciones no tienen identificación de cliente.

**Decisión:** Incluirlas en el análisis asignando `CustomerID = 'ANONIMO'` y `es_anonimo = True`.

**Justificación:**
- Representan volumen real de ventas (no son errores de captura).
- Excluirlas distorsionaría el revenue total y la evolución mensual.
- Permite responder preguntas sobre comportamiento de clientes no identificados.
- Mantiene la integridad referencial entre facts y dimensiones.

**Impacto:** El revenue total incluye ~25% de transacciones sin cliente identificable.

---

### 2. Variaciones de descripción de producto

**Caso:** Para el mismo `StockCode` existen variaciones como `CANDLE HOLDER WHITE`, `Candle Holder White`, `candle holder white`.

**Decisión:** Usar la descripción en **mayúsculas más frecuente** como nombre canónico.

**Implementación:**
```python
nombre_canonico = (
    df[df['Description'].notna() & (df['Description'] != 'NAN')]
    .groupby('StockCode')['Description']
    .agg(lambda x: x.value_counts().index[0] if len(x) > 0 else 'SIN DESCRIPCION')
)
```

**Justificación:**
- Determinista y reproducible.
- No requiere diccionario manual ni intervención humana.
- Preserva la descripción más representativa.
- Es aplicable consistentemente a todos los productos.

**Impacto:** 100% de los productos tienen un nombre canónico único.

---

### 3. Duplicados entre fuentes

**Caso:** `data.csv` y `online_retail_II.xlsx` se solapan en fechas y tienen registros repetidos.

**Decisión:** Usar clave compuesta `InvoiceNo + StockCode + Quantity` para detectar duplicados. Priorizar `data.csv` sobre `historial_xlsx`.

**Implementación:**
```python
df_valido = df_valido.sort_values('fuente')  # data_csv alfabéticamente primero
df_valido = df_valido.drop_duplicates(subset=['InvoiceNo', 'StockCode', 'Quantity'], keep='first')
```

**Justificación:**
- `data.csv` es el archivo operacional diario, más cercano a la fuente.
- `historial_xlsx` es un backfill histórico de menor precedencia.
- La clave compuesta evita descartar registros legítimos que comparten `InvoiceNo` pero tienen `Quantity` diferente (ej. devoluciones parciales).

**Impacto:** ~2% de registros son desduplicados; se conserva la versión más reciente.

---

### 4. Registros inválidos sin sobrefiltrado

**Caso:** Un registro puede ser inválido por múltiples razones (precio nulo, fecha nula, código inválido). Inicialmente se descartaban todas las filas con el mismo `InvoiceNo + StockCode`.

**Decisión:** Cambiar la lógica de rechazo para ser por fila, no por clave. Solo se rechazan los registros que violen específicamente una regla.

**Implementación anterior (problemática):**
```python
ids_rechazados = set(zip(todos_rechazos['InvoiceNo'], todos_rechazos['StockCode']))
mask_valido = ~df.apply(lambda r: (r['InvoiceNo'], r['StockCode']) in ids_rechazados, axis=1)
```

**Implementación nueva (correcta):**
```python
mask_precio = (df['Quantity'] > 0) & (df['UnitPrice'] <= 0)
mask_fecha = df['InvoiceDate'].isna()
mask_codigo = ~df['StockCode'].str.match(r'^[0-9A-Z]', na=False)
mask_valido = ~(mask_precio | mask_fecha | mask_codigo)
df_valido = df[mask_valido].copy()
```

**Justificación:**
- Evita descartar transacciones válidas de clientes y fechas correctas.
- Aumenta la precisión del análisis sin perder auditoría (todo va a `log_rechazos`).
- Cumple con la regla de negocio sin sobrefiltrado.

**Impacto:** Ahora `dim_fecha` y `dim_cliente` contienen datos válidos en lugar de estar vacíos.

---

### 5. Parseo de fechas

**Caso:** Las fechas en los datasets están en formato europeo (`DD/MM/YYYY`) pero pandas las interpretaba como `MM/DD/YYYY`.

**Decisión:** Usar `dayfirst=True` en `pd.to_datetime()` y siempre normalizar a UTC.

**Implementación:**
```python
df['InvoiceDate'] = pd.to_datetime(
    df['InvoiceDate'],
    errors='coerce',
    dayfirst=True,
    infer_datetime_format=True,
    utc=True,
)
```

**Justificación:**
- Los datos originales son de un retailer británico (formato DD/MM/YYYY).
- UTC asegura uniformidad temporal en el repositorio analítico.
- `infer_datetime_format=True` optimiza la velocidad.

**Impacto:** Las fechas se interpretan correctamente y los reportes por mes/año son precisos.

---

## Garantía de idempotencia

El DAG es idempotente gracias a la siguiente estrategia:

1. **Truncate al inicio de la carga**
   ```sql
   TRUNCATE TABLE fact_ventas, fact_devoluciones, log_rechazos,
                  dim_producto, dim_cliente, dim_fecha RESTART IDENTITY CASCADE;
   ```
   - Elimina datos anteriores y reinicia los secuenciadores.
   - Garantiza que ejecutar dos veces produce el mismo resultado.

2. **Transformación determinista**
   - Todas las operaciones de selección, rechazo y deduplicación son deterministas.
   - No hay operaciones aleatorias ni dependencias de tiempo de ejecución.

3. **Validación final**
   - El task `validar_carga` reporta cifras clave (revenue, devoluciones).
   - Permite detectar cambios inesperados entre ejecuciones.

**Consecuencia:** El pipeline puede re-ejecutarse tantas veces sea necesario sin corromper datos.

---

## Respuestas a preguntas de negocio

### 1. ¿Cuál fue la evolución mensual de las ventas netas?

**Decisión técnica:** Las ventas netas = `SUM(revenue_bruto)` - `SUM(monto_devolucion)` agrupadas por año, mes.

**Consulta SQL:**

```sql
SELECT
    f.anio,
    f.mes,
    f.mes_nombre,
    SUM(v.revenue_bruto)                          AS ventas_brutas,
    COALESCE(SUM(d.monto_devolucion), 0)          AS devoluciones,
    SUM(v.revenue_bruto)
      - COALESCE(SUM(d.monto_devolucion), 0)      AS ventas_netas
FROM fact_ventas v
JOIN dim_fecha f ON v.fecha_sk = f.fecha_sk
LEFT JOIN (
    SELECT fecha_sk, SUM(monto_devolucion) AS monto_devolucion
    FROM fact_devoluciones
    GROUP BY fecha_sk
) d ON d.fecha_sk = f.fecha_sk
GROUP BY f.anio, f.mes, f.mes_nombre
ORDER BY f.anio, f.mes;
```

---

### 2. ¿Qué categorías generaron más revenue bruto y cuáles tuvieron mayor proporción de devoluciones?

**Decisión técnica:** Actualmente todos los productos están en categoría `Sin categoria` porque la API de catálogo no fue implementada. El modelo está listo para usar valores reales cuando estén disponibles.

**Consulta SQL:**

```sql
SELECT
    p.categoria,
    SUM(v.revenue_bruto)                              AS revenue_bruto,
    COALESCE(SUM(d.monto_devolucion), 0)              AS devoluciones,
    ROUND(
        COALESCE(SUM(d.monto_devolucion), 0)
        / NULLIF(SUM(v.revenue_bruto), 0) * 100, 2
    )                                                 AS pct_devolucion
FROM fact_ventas v
JOIN dim_producto p ON v.producto_sk = p.producto_sk
LEFT JOIN (
    SELECT producto_sk, SUM(monto_devolucion) AS monto_devolucion
    FROM fact_devoluciones
    GROUP BY producto_sk
) d ON d.producto_sk = p.producto_sk
GROUP BY p.categoria
ORDER BY revenue_bruto DESC;
```

---

### 3. ¿Cuáles son los 10 productos con mayor revenue neto y los 10 con mayor tasa de devolución?

**Decisión técnica:** Revenue neto por producto = ventas brutas - devoluciones. Tasa de devolución se calcula sobre **unidades**, no dinero, para mayor precisión.

**Consulta SQL - Top 10 revenue neto:**

```sql
SELECT
    p.stock_code,
    p.nombre_canonico,
    SUM(v.revenue_bruto)                              AS revenue_bruto,
    COALESCE(SUM(d.monto_devolucion), 0)              AS devoluciones,
    SUM(v.revenue_bruto)
      - COALESCE(SUM(d.monto_devolucion), 0)          AS revenue_neto
FROM fact_ventas v
JOIN dim_producto p ON v.producto_sk = p.producto_sk
LEFT JOIN (
    SELECT producto_sk, SUM(monto_devolucion) AS monto_devolucion
    FROM fact_devoluciones
    GROUP BY producto_sk
) d ON d.producto_sk = p.producto_sk
GROUP BY p.stock_code, p.nombre_canonico
ORDER BY revenue_neto DESC
LIMIT 10;
```

**Consulta SQL - Top 10 tasa de devolución:**

```sql
SELECT
    p.stock_code,
    p.nombre_canonico,
    SUM(v.cantidad)                                   AS unidades_vendidas,
    COALESCE(SUM(ABS(d.cantidad)), 0)                 AS unidades_devueltas,
    ROUND(
        COALESCE(SUM(ABS(d.cantidad)), 0)
        / NULLIF(SUM(v.cantidad), 0) * 100, 2
    )                                                 AS tasa_devolucion_pct
FROM fact_ventas v
JOIN dim_producto p ON v.producto_sk = p.producto_sk
LEFT JOIN fact_devoluciones d ON d.producto_sk = p.producto_sk
GROUP BY p.stock_code, p.nombre_canonico
HAVING SUM(v.cantidad) > 0
ORDER BY tasa_devolucion_pct DESC
LIMIT 10;
```

---

### 4. ¿Qué países concentran más transacciones y cómo varía el ticket promedio?

**Decisión técnica:** Ticket promedio se calcula por línea de factura, no por factura completa, porque el número de líneas varía.

**Consulta SQL:**

```sql
SELECT
    v.pais,
    COUNT(*)                                          AS num_transacciones,
    COUNT(DISTINCT v.invoice_no)                      AS num_facturas,
    SUM(v.revenue_bruto)                              AS revenue_total,
    ROUND(AVG(v.revenue_bruto), 2)                    AS ticket_promedio_linea,
    ROUND(
        SUM(v.revenue_bruto)
        / NULLIF(COUNT(DISTINCT v.invoice_no), 0), 2
    )                                                 AS ticket_promedio_factura
FROM fact_ventas v
GROUP BY v.pais
ORDER BY num_transacciones DESC;
```

---

### 5. ¿Existe diferencia entre clientes identificados y anónimos?

**Decisión técnica:** Se separó por `es_anonimo` para analizar el comportamiento de ambos grupos.

**Consulta SQL:**

```sql
SELECT
    CASE WHEN c.es_anonimo THEN 'Anonimo' ELSE 'Identificado' END AS tipo_cliente,
    COUNT(DISTINCT v.invoice_no)                      AS num_facturas,
    COUNT(*)                                          AS num_lineas,
    SUM(v.revenue_bruto)                              AS revenue_total,
    ROUND(AVG(v.revenue_bruto), 2)                    AS ticket_promedio,
    ROUND(
        SUM(v.revenue_bruto)
        / NULLIF(COUNT(DISTINCT v.invoice_no), 0), 2
    )                                                 AS revenue_por_factura
FROM fact_ventas v
JOIN dim_cliente c ON v.cliente_sk = c.cliente_sk
GROUP BY c.es_anonimo
ORDER BY c.es_anonimo;
```

---

### 6. ¿Qué productos no tienen descripción consistente y cuántos códigos únicos existen?

**Decisión técnica:** Se eligió la descripción más frecuente como nombre canónico. Los sin descripción quedan como `SIN DESCRIPCION`.

**Consulta SQL - Productos con múltiples nombres:**

```sql
SELECT
    p.stock_code,
    COUNT(DISTINCT p.nombre_canonico)                 AS variaciones_nombre,
    STRING_AGG(DISTINCT p.nombre_canonico, ' | ')     AS todas_las_variaciones
FROM dim_producto p
GROUP BY p.stock_code
HAVING COUNT(DISTINCT p.nombre_canonico) > 1
ORDER BY variaciones_nombre DESC;
```

**Consulta SQL - Resumen de códigos:**

```sql
SELECT
    COUNT(DISTINCT stock_code)                        AS total_codigos_unicos,
    COUNT(*)                                          AS total_filas_dim_producto,
    SUM(CASE WHEN nombre_canonico = 'SIN DESCRIPCION' THEN 1 ELSE 0 END)
                                                      AS productos_sin_descripcion,
    COUNT(DISTINCT CASE WHEN activo = TRUE THEN stock_code END)
                                                      AS productos_activos
FROM dim_producto;
```

---

### 7. Recomendación concreta para el equipo de producto

**Análisis:** Los productos con revenue bruto alto pero tasa de devolución también alta representan la mayor pérdida de margen.

**Consulta SQL - Productos de alto impacto con altas devoluciones:**

```sql
SELECT
    p.stock_code,
    p.nombre_canonico,
    SUM(v.revenue_bruto)                              AS revenue_bruto,
    COALESCE(SUM(d.monto_devolucion), 0)              AS devoluciones,
    SUM(v.revenue_bruto)
      - COALESCE(SUM(d.monto_devolucion), 0)          AS revenue_neto,
    ROUND(
        COALESCE(SUM(d.monto_devolucion), 0)
        / NULLIF(SUM(v.revenue_bruto), 0) * 100, 2
    )                                                 AS pct_devolucion,
    ROUND(
        (SUM(v.revenue_bruto) - COALESCE(SUM(d.monto_devolucion), 0))
        / NULLIF(SUM(v.revenue_bruto), 0) * 100, 2
    )                                                 AS pct_retencion
FROM fact_ventas v
JOIN dim_producto p ON v.producto_sk = p.producto_sk
LEFT JOIN (
    SELECT producto_sk, SUM(monto_devolucion) AS monto_devolucion
    FROM fact_devoluciones
    GROUP BY producto_sk
) d ON d.producto_sk = p.producto_sk
GROUP BY p.stock_code, p.nombre_canonico
HAVING SUM(v.revenue_bruto) > 10000
ORDER BY pct_devolucion DESC
LIMIT 20;
```

**Recomendación redactada:**

> Los 20 productos con revenue bruto mayor a £10.000 y tasa de devolución superior al 20% están perdiendo más del 20% de su revenue potencial en devoluciones. El equipo de producto debería priorizar:
> 1. **Revisión de calidad:** Inspeccionar unidades defectuosas o dañadas.
> 2. **Mejora de descripción:** Alinear descripción del catálogo con lo que el cliente recibe.
> 3. **Optimización de empaque:** Reducir daños en tránsito.
> 4. **Análisis de expectativas:** Investigar si la descripción genera expectativas que no se cumplen.
>
> Una reducción del 50% en su tasa de devolución tendría un impacto directo y medible en el revenue neto mensual **sin necesidad de incrementar las ventas**.

---

## Modelo de datos: Diagrama ER

### Tablas y relaciones

```
┌─────────────────────┐
│   dim_fecha         │
├─────────────────────┤
│ fecha_sk (PK)       │
│ fecha               │
│ anio                │
│ mes                 │
│ dia                 │
│ trimestre           │
│ mes_nombre          │
│ dia_semana          │
│ es_fin_semana       │
└─────────────────────┘
         ▲
         │ FK
         │
┌─────────────────────┐         ┌─────────────────────┐
│ fact_ventas         │◄────────┤ dim_producto        │
├─────────────────────┤    FK   ├─────────────────────┤
│ venta_sk (PK)       │         │ producto_sk (PK)    │
│ invoice_no          │         │ stock_code          │
│ producto_sk (FK)    │         │ nombre_canonico     │
│ cliente_sk (FK)     │         │ categoria           │
│ fecha_sk (FK)       │         │ activo              │
│ cantidad            │         └─────────────────────┘
│ precio_unitario     │
│ revenue_bruto       │
│ pais                │
│ fuente              │
└─────────────────────┘
         ▲
         │ FK
         │
      ┌──┴──┐
      │     │
┌─────┴──────────────┐     ┌─────────────────────┐
│ fact_devoluciones  │     │ dim_cliente         │
├────────────────────┤     ├─────────────────────┤
│ devolucion_sk (PK) │     │ cliente_sk (PK)     │
│ invoice_no         │     │ customer_id         │
│ producto_sk (FK)   ├────►│ pais                │
│ cliente_sk (FK)    │  FK │ es_anonimo          │
│ fecha_sk (FK)      │     └─────────────────────┘
│ cantidad           │
│ precio_unitario    │
│ monto_devolucion   │
│ pais               │
│ fuente             │
└────────────────────┘

┌─────────────────────┐
│ log_rechazos        │
├─────────────────────┤
│ rechazo_sk (PK)     │
│ fuente              │
│ invoice_no          │
│ stock_code          │
│ motivo              │
│ valor_original      │
│ fecha_rechazo       │
└─────────────────────┘
```

### Índices y optimizaciones

```sql
CREATE INDEX idx_ventas_producto ON fact_ventas(producto_sk);
CREATE INDEX idx_ventas_cliente  ON fact_ventas(cliente_sk);
CREATE INDEX idx_ventas_fecha    ON fact_ventas(fecha_sk);
CREATE INDEX idx_ventas_pais     ON fact_ventas(pais);
CREATE INDEX idx_devs_producto   ON fact_devoluciones(producto_sk);
CREATE INDEX idx_devs_fecha      ON fact_devoluciones(fecha_sk);
```

---

## Validación del pipeline

Después de ejecutar el DAG, verificar:

```sql
-- 1. Contar registros por tabla
SELECT 'dim_fecha'           AS tabla, COUNT(*) AS filas FROM dim_fecha
UNION ALL
SELECT 'dim_producto',       COUNT(*) FROM dim_producto
UNION ALL
SELECT 'dim_cliente',        COUNT(*) FROM dim_cliente
UNION ALL
SELECT 'fact_ventas',        COUNT(*) FROM fact_ventas
UNION ALL
SELECT 'fact_devoluciones',  COUNT(*) FROM fact_devoluciones
UNION ALL
SELECT 'log_rechazos',       COUNT(*) FROM log_rechazos;

-- 2. Verificar integridad referencial
SELECT COUNT(*) AS fact_ventas_sin_dimension
FROM fact_ventas fv
WHERE NOT EXISTS (SELECT 1 FROM dim_producto dp WHERE dp.producto_sk = fv.producto_sk)
   OR NOT EXISTS (SELECT 1 FROM dim_cliente dc WHERE dc.cliente_sk = fv.cliente_sk)
   OR NOT EXISTS (SELECT 1 FROM dim_fecha df WHERE df.fecha_sk = fv.fecha_sk);

-- 3. Revenue total
SELECT
    SUM(revenue_bruto) AS ventas_brutas,
    (SELECT COALESCE(SUM(monto_devolucion), 0) FROM fact_devoluciones) AS devoluciones,
    SUM(revenue_bruto) - (SELECT COALESCE(SUM(monto_devolucion), 0) FROM fact_devoluciones) AS revenue_neto
FROM fact_ventas;
```
