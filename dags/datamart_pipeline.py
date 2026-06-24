from airflow import DAG
from airflow.operators.python import PythonOperator
from airflow.hooks.postgres_hook import PostgresHook
from datetime import datetime, timedelta
import pandas as pd
import numpy as np
import logging

default_args = {
    'owner': 'datamart-team',
    'retries': 2,
    'retry_delay': timedelta(minutes=3),
    'email_on_failure': False,
}

DATA_RAW   = '/opt/airflow/data/raw'
DATA_CLEAN = '/opt/airflow/data/clean'

# ================================================
# EXTRACCION
# ================================================

def extraer_ventas(**context):
    logging.info("=== EXTRAYENDO data.csv ===")
    df = pd.read_csv(f'{DATA_RAW}/data.csv', encoding='latin-1')
    logging.info(f"Filas originales: {len(df):,}")
    logging.info(f"Columnas: {list(df.columns)}")
    logging.info(f"Nulos por columna:\n{df.isnull().sum()}")
    df.to_parquet(f'{DATA_CLEAN}/ventas_raw.parquet', index=False)
    return len(df)

def extraer_historial(**context):
    logging.info("=== EXTRAYENDO online_retail_II.xlsx ===")

    # FIX 1: dtype=str evita que pyarrow intente inferir int64
    # en columnas como Invoice que mezcla '489449' y 'C489449'
    hojas = []
    xl = pd.ExcelFile(f'{DATA_RAW}/online_retail_II.xlsx')

    for nombre in xl.sheet_names:
        hoja = xl.parse(nombre, dtype=str)  # todo como string desde el inicio
        logging.info(f"Hoja '{nombre}': {len(hoja):,} filas | columnas: {list(hoja.columns)}")
        hojas.append(hoja)

    df_total = pd.concat(hojas, ignore_index=True)
    logging.info(f"Total filas historial: {len(df_total):,}")
    df_total.to_parquet(f'{DATA_CLEAN}/historial_raw.parquet', index=False)
    return len(df_total)

# ================================================
# TRANSFORMACION CON REGLAS DE NEGOCIO
# ================================================

def transformar_y_validar(**context):
    logging.info("=== TRANSFORMANDO Y APLICANDO REGLAS DE NEGOCIO ===")

    # --- Leer fuentes ---
    ventas    = pd.read_parquet(f'{DATA_CLEAN}/ventas_raw.parquet')
    historial = pd.read_parquet(f'{DATA_CLEAN}/historial_raw.parquet')

    # --- Normalizar nombres de columnas ---
    # data.csv:          InvoiceNo, StockCode, Description, Quantity, InvoiceDate, UnitPrice, CustomerID, Country
    # online_retail_II:  Invoice, StockCode, Description, Quantity, InvoiceDate, Price, Customer ID, Country
    historial = historial.rename(columns={
        'Invoice':     'InvoiceNo',
        'Price':       'UnitPrice',
        'Customer ID': 'CustomerID',
    })

    ventas['fuente']    = 'data_csv'
    historial['fuente'] = 'historial_xlsx'

    # --- Unir fuentes ---
    df = pd.concat([ventas, historial], ignore_index=True)
    logging.info(f"Total combinado: {len(df):,} filas")

    # --- Normalizar tipos ---
    df['InvoiceDate'] = pd.to_datetime(
        df['InvoiceDate'],
        errors='coerce',
        dayfirst=True,
        infer_datetime_format=True,
        utc=True,
    )
    df['Quantity']    = pd.to_numeric(df['Quantity'],    errors='coerce')
    df['UnitPrice']   = pd.to_numeric(df['UnitPrice'],  errors='coerce')
    df['CustomerID']  = df['CustomerID'].astype(str).str.strip().str.replace('.0', '', regex=False)
    df['StockCode']   = df['StockCode'].astype(str).str.upper().str.strip()
    df['InvoiceNo']   = df['InvoiceNo'].astype(str).str.strip()

    # --- DECISION: CustomerID nulo ---
    # Clientes sin ID se marcan como ANONIMO en vez de eliminarlos
    # Justificacion: representan volumen real de ventas y son utiles para analisis
    df['es_anonimo'] = df['CustomerID'].isin(['NAN', '', 'None', 'nan'])
    df.loc[df['es_anonimo'], 'CustomerID'] = 'ANONIMO'

    # --- DECISION: nombre canonico de producto ---
    # Para el mismo StockCode pueden existir variaciones de escritura
    # Usamos la descripcion en MAYUSCULAS mas frecuente como nombre canonico
    df['Description'] = df['Description'].astype(str).str.upper().str.strip()
    nombre_canonico = (
        df[df['Description'].notna() & (df['Description'] != 'NAN')]
        .groupby('StockCode')['Description']
        .agg(lambda x: x.value_counts().index[0] if len(x) > 0 else 'SIN DESCRIPCION')
    )

    # --- Rechazos: precio cero o negativo en ventas ---
    rechazos_precio = df[
        (df['Quantity'] > 0) & (df['UnitPrice'] <= 0)
    ].copy()
    rechazos_precio['motivo'] = 'Precio unitario cero o negativo en venta valida'
    logging.info(f"Rechazos por precio invalido: {len(rechazos_precio):,}")

    # --- Rechazos: fecha nula ---
    rechazos_fecha = df[df['InvoiceDate'].isna()].copy()
    rechazos_fecha['motivo'] = 'Fecha de invoice nula o invalida'
    logging.info(f"Rechazos por fecha nula: {len(rechazos_fecha):,}")

    # --- Rechazos: StockCode con patron invalido ---
    rechazos_codigo = df[
        ~df['StockCode'].str.match(r'^[0-9A-Z]', na=False)
    ].copy()
    rechazos_codigo['motivo'] = 'StockCode con patron invalido'
    logging.info(f"Rechazos por codigo invalido: {len(rechazos_codigo):,}")

    # Unir todos los rechazos para auditoria
    todos_rechazos = pd.concat([rechazos_precio, rechazos_fecha, rechazos_codigo], ignore_index=True)
    todos_rechazos = todos_rechazos.drop_duplicates(subset=['InvoiceNo', 'StockCode', 'Quantity', 'InvoiceDate', 'UnitPrice'])

    # --- Filtrar registros validos ---
    mask_precio = (df['Quantity'] > 0) & (df['UnitPrice'] <= 0)
    mask_fecha = df['InvoiceDate'].isna()
    mask_codigo = ~df['StockCode'].str.match(r'^[0-9A-Z]', na=False)
    mask_valido = ~(mask_precio | mask_fecha | mask_codigo)
    df_valido = df[mask_valido].copy()

    # --- DECISION: duplicados entre fuentes ---
    # Clave compuesta InvoiceNo + StockCode + Quantity para detectar duplicados reales
    # data_csv tiene prioridad sobre historial_xlsx en caso de solapamiento
    df_valido = df_valido.sort_values('fuente')  # data_csv queda primero alfabeticamente
    df_valido = df_valido.drop_duplicates(subset=['InvoiceNo', 'StockCode', 'Quantity'], keep='first')
    logging.info(f"Registros validos tras deduplicacion: {len(df_valido):,}")

    # --- Separar ventas y devoluciones (REGLA PRINCIPAL DEL NEGOCIO) ---
    # Cantidad <= 0 es devolucion o ajuste, nunca venta
    df_ventas       = df_valido[df_valido['Quantity'] > 0].copy()
    df_devoluciones = df_valido[df_valido['Quantity'] <= 0].copy()
    logging.info(f"Ventas: {len(df_ventas):,} | Devoluciones: {len(df_devoluciones):,}")

    # --- Calcular revenue ---
    df_ventas['revenue_bruto']          = (df_ventas['Quantity'] * df_ventas['UnitPrice']).round(2)
    df_devoluciones['monto_devolucion'] = (df_devoluciones['Quantity'].abs() * df_devoluciones['UnitPrice']).round(2)

    # --- Guardar resultados ---
    df_ventas.to_parquet(f'{DATA_CLEAN}/ventas_clean.parquet',             index=False)
    df_devoluciones.to_parquet(f'{DATA_CLEAN}/devoluciones_clean.parquet', index=False)
    todos_rechazos.to_parquet(f'{DATA_CLEAN}/rechazos.parquet',            index=False)
    nombre_canonico.to_frame('nombre_canonico').reset_index().to_parquet(
        f'{DATA_CLEAN}/productos.parquet', index=False)

    logging.info(f"Revenue bruto total: {df_ventas['revenue_bruto'].sum():,.2f}")
    logging.info(f"Total devoluciones:  {df_devoluciones['monto_devolucion'].sum():,.2f}")

# ================================================
# CARGA AL REPOSITORIO ANALITICO
# ================================================

def cargar_dim_fecha(engine):
    ventas = pd.read_parquet(f'{DATA_CLEAN}/ventas_clean.parquet',       columns=['InvoiceDate'])
    devs   = pd.read_parquet(f'{DATA_CLEAN}/devoluciones_clean.parquet', columns=['InvoiceDate'])
    fechas = pd.concat([ventas, devs])
    fechas = pd.to_datetime(fechas['InvoiceDate'], utc=True).dt.normalize().dt.date
    fechas = pd.Series(fechas.unique())

    df = pd.DataFrame({'fecha': fechas})
    df['fecha']         = pd.to_datetime(df['fecha'])
    df['anio']          = df['fecha'].dt.year
    df['mes']           = df['fecha'].dt.month
    df['dia']           = df['fecha'].dt.day
    df['dia_semana']    = df['fecha'].dt.day_name()
    df['es_fin_semana'] = df['fecha'].dt.dayofweek >= 5
    df['trimestre']     = df['fecha'].dt.quarter
    df['mes_nombre']    = df['fecha'].dt.strftime('%B')

    df.to_sql('dim_fecha', engine, if_exists='append', index=False,
              method='multi', chunksize=500)
    logging.info(f"dim_fecha: {len(df):,} fechas cargadas")
    return pd.read_sql("SELECT fecha_sk, fecha FROM dim_fecha", engine)

def cargar_dim_producto(engine):
    productos = pd.read_parquet(f'{DATA_CLEAN}/productos.parquet')
    productos = productos.rename(columns={
        'StockCode':       'stock_code',
        'nombre_canonico': 'nombre_canonico',
    })
    productos['categoria'] = 'Sin categoria'
    productos['activo']    = True
    productos.to_sql('dim_producto', engine, if_exists='append', index=False,
                     method='multi', chunksize=500)
    logging.info(f"dim_producto: {len(productos):,} productos cargados")
    return pd.read_sql("SELECT producto_sk, stock_code FROM dim_producto", engine)

def cargar_dim_cliente(engine):
    ventas = pd.read_parquet(f'{DATA_CLEAN}/ventas_clean.parquet',
                             columns=['CustomerID', 'es_anonimo', 'Country'])
    devs   = pd.read_parquet(f'{DATA_CLEAN}/devoluciones_clean.parquet',
                             columns=['CustomerID', 'es_anonimo', 'Country'])
    clientes = pd.concat([ventas, devs]).drop_duplicates(subset=['CustomerID'])
    clientes = clientes.rename(columns={
        'CustomerID': 'customer_id',
        'es_anonimo': 'es_anonimo',
        'Country':    'pais',
    })
    clientes.to_sql('dim_cliente', engine, if_exists='append', index=False,
                    method='multi', chunksize=500)
    logging.info(f"dim_cliente: {len(clientes):,} clientes cargados")
    return pd.read_sql("SELECT cliente_sk, customer_id FROM dim_cliente", engine)

def cargar_analitico(**context):
    logging.info("=== CARGANDO AL REPOSITORIO ANALITICO ===")
    hook   = PostgresHook(postgres_conn_id='analitico_db')
    engine = hook.get_sqlalchemy_engine()

    # Limpiar tablas para garantizar idempotencia
    # Si el DAG corre dos veces el mismo dia, el resultado es identico
    with engine.begin() as conn:
        conn.execute(__import__('sqlalchemy').text(
            "TRUNCATE TABLE fact_ventas, fact_devoluciones, log_rechazos, "
            "dim_producto, dim_cliente, dim_fecha RESTART IDENTITY CASCADE"
        ))
    logging.info("Tablas limpiadas — carga idempotente garantizada")

    # Cargar dimensiones primero (las facts dependen de sus SKs)
    dim_fecha    = cargar_dim_fecha(engine)
    dim_producto = cargar_dim_producto(engine)
    dim_cliente  = cargar_dim_cliente(engine)

    dim_fecha['fecha'] = pd.to_datetime(dim_fecha['fecha']).dt.date

    # --- Cargar fact_ventas ---
    ventas = pd.read_parquet(f'{DATA_CLEAN}/ventas_clean.parquet')
    ventas['fecha_dt'] = pd.to_datetime(ventas['InvoiceDate'], utc=True).dt.normalize().dt.date
    ventas = ventas.merge(dim_fecha,    left_on='fecha_dt',   right_on='fecha',       how='left')
    ventas = ventas.merge(dim_producto, left_on='StockCode',  right_on='stock_code',  how='left')
    ventas = ventas.merge(dim_cliente,  left_on='CustomerID', right_on='customer_id', how='left')

    fact_v = ventas[[
        'InvoiceNo', 'producto_sk', 'cliente_sk', 'fecha_sk',
        'Quantity', 'UnitPrice', 'revenue_bruto', 'Country', 'fuente'
    ]].rename(columns={
        'InvoiceNo': 'invoice_no',
        'Quantity':  'cantidad',
        'UnitPrice': 'precio_unitario',
        'Country':   'pais',
    })
    fact_v = fact_v.dropna(subset=['producto_sk', 'cliente_sk', 'fecha_sk'])
    fact_v.to_sql('fact_ventas', engine, if_exists='append', index=False,
                  method='multi', chunksize=1000)
    logging.info(f"fact_ventas: {len(fact_v):,} registros cargados")

    # --- Cargar fact_devoluciones ---
    devs = pd.read_parquet(f'{DATA_CLEAN}/devoluciones_clean.parquet')
    devs['fecha_dt'] = pd.to_datetime(devs['InvoiceDate'], utc=True).dt.normalize().dt.date
    devs = devs.merge(dim_fecha,    left_on='fecha_dt',   right_on='fecha',       how='left')
    devs = devs.merge(dim_producto, left_on='StockCode',  right_on='stock_code',  how='left')
    devs = devs.merge(dim_cliente,  left_on='CustomerID', right_on='customer_id', how='left')

    fact_d = devs[[
        'InvoiceNo', 'producto_sk', 'cliente_sk', 'fecha_sk',
        'Quantity', 'UnitPrice', 'monto_devolucion', 'Country', 'fuente'
    ]].rename(columns={
        'InvoiceNo': 'invoice_no',
        'Quantity':  'cantidad',
        'UnitPrice': 'precio_unitario',
        'Country':   'pais',
    })
    fact_d = fact_d.dropna(subset=['producto_sk', 'cliente_sk', 'fecha_sk'])
    fact_d.to_sql('fact_devoluciones', engine, if_exists='append', index=False,
                  method='multi', chunksize=1000)
    logging.info(f"fact_devoluciones: {len(fact_d):,} registros cargados")

    # --- Cargar log_rechazos ---
    rechazos = pd.read_parquet(f'{DATA_CLEAN}/rechazos.parquet')
    log = pd.DataFrame({
        'fuente':         rechazos.get('fuente',    pd.Series(['desconocido'] * len(rechazos))),
        'invoice_no':     rechazos.get('InvoiceNo', pd.Series([''           ] * len(rechazos))),
        'stock_code':     rechazos.get('StockCode', pd.Series([''           ] * len(rechazos))),
        'motivo':         rechazos.get('motivo',    pd.Series([''           ] * len(rechazos))),
        'valor_original': rechazos.apply(
            lambda r: f"Qty={r.get('Quantity', '')} Price={r.get('UnitPrice', '')}", axis=1),
    })
    log.to_sql('log_rechazos', engine, if_exists='append', index=False,
               method='multi', chunksize=1000)
    logging.info(f"log_rechazos: {len(log):,} registros rechazados")

# ================================================
# VALIDACION FINAL
# ================================================

def validar_carga(**context):
    logging.info("=== VALIDANDO CARGA FINAL ===")
    hook   = PostgresHook(postgres_conn_id='analitico_db')
    engine = hook.get_sqlalchemy_engine()

    # Conteo por tabla
    tablas = ['dim_fecha', 'dim_producto', 'dim_cliente',
              'fact_ventas', 'fact_devoluciones', 'log_rechazos']
    for tabla in tablas:
        n = pd.read_sql(f"SELECT COUNT(*) as n FROM {tabla}", engine)['n'].values[0]
        logging.info(f"{tabla}: {n:,} registros")

    # FIX: subqueries independientes evitan el cross join que explotaba antes
    # FIX: float(... or 0) evita el error de formateo cuando el valor es None
    q = """
        SELECT
            (SELECT COALESCE(SUM(revenue_bruto), 0)    FROM fact_ventas)      AS revenue_bruto_total,
            (SELECT COALESCE(SUM(monto_devolucion), 0) FROM fact_devoluciones) AS devoluciones_total,
            (SELECT COALESCE(SUM(revenue_bruto), 0)    FROM fact_ventas)
          - (SELECT COALESCE(SUM(monto_devolucion), 0) FROM fact_devoluciones) AS revenue_neto_total
    """
    res = pd.read_sql(q, engine)

    bruto = float(res['revenue_bruto_total'].values[0]  or 0)
    devs  = float(res['devoluciones_total'].values[0]   or 0)
    neto  = float(res['revenue_neto_total'].values[0]   or 0)

    logging.info(f"Revenue bruto:  {bruto:,.2f}")
    logging.info(f"Devoluciones:   {devs:,.2f}")
    logging.info(f"Revenue neto:   {neto:,.2f}")

    if bruto == 0:
        logging.warning("⚠️  Revenue bruto es 0 — posible problema en carga de fact_ventas")
    if neto < 0:
        logging.warning("⚠️  Revenue neto negativo — devoluciones superan ventas")

    logging.info("=== VALIDACION COMPLETADA EXITOSAMENTE ===")

# ================================================
# DAG
# ================================================

with DAG(
    dag_id='datamart_pipeline',
    default_args=default_args,
    description='Pipeline ETL completo DataMart S.A.S.',
    schedule='@daily',
    start_date=datetime(2024, 1, 1),
    catchup=False,
    tags=['datamart', 'etl', 'riwi'],
) as dag:

    t_extraer_ventas = PythonOperator(
        task_id='extraer_ventas',
        python_callable=extraer_ventas,
    )
    t_extraer_historial = PythonOperator(
        task_id='extraer_historial',
        python_callable=extraer_historial,
    )
    t_transformar = PythonOperator(
        task_id='transformar_y_validar',
        python_callable=transformar_y_validar,
    )
    t_cargar = PythonOperator(
        task_id='cargar_analitico',
        python_callable=cargar_analitico,
    )
    t_validar = PythonOperator(
        task_id='validar_carga',
        python_callable=validar_carga,
    )

    [t_extraer_ventas, t_extraer_historial] >> t_transformar >> t_cargar >> t_validar