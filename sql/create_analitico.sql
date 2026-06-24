DROP TABLE IF EXISTS log_rechazos      CASCADE;
DROP TABLE IF EXISTS fact_devoluciones CASCADE;
DROP TABLE IF EXISTS fact_ventas       CASCADE;
DROP TABLE IF EXISTS dim_cliente       CASCADE;
DROP TABLE IF EXISTS dim_producto      CASCADE;
DROP TABLE IF EXISTS dim_fecha         CASCADE;

CREATE TABLE dim_fecha (
    fecha_sk        SERIAL PRIMARY KEY,
    fecha           DATE        NOT NULL UNIQUE,
    anio            SMALLINT    NOT NULL,
    mes             SMALLINT    NOT NULL,
    dia             SMALLINT    NOT NULL,
    trimestre       SMALLINT    NOT NULL,
    mes_nombre      VARCHAR(20) NOT NULL,
    dia_semana      VARCHAR(20) NOT NULL,
    es_fin_semana   BOOLEAN     NOT NULL DEFAULT FALSE
);

CREATE TABLE dim_producto (
    producto_sk     SERIAL PRIMARY KEY,
    stock_code      VARCHAR(20)  NOT NULL UNIQUE,
    nombre_canonico VARCHAR(255) NOT NULL DEFAULT 'SIN DESCRIPCION',
    categoria       VARCHAR(50)  NOT NULL DEFAULT 'Sin categoria',
    activo          BOOLEAN      NOT NULL DEFAULT TRUE
);

CREATE TABLE dim_cliente (
    cliente_sk  SERIAL PRIMARY KEY,
    customer_id VARCHAR(20)  NOT NULL UNIQUE,
    pais        VARCHAR(100),
    es_anonimo  BOOLEAN      NOT NULL DEFAULT FALSE
);

CREATE TABLE fact_ventas (
    venta_sk        SERIAL PRIMARY KEY,
    invoice_no      VARCHAR(20)    NOT NULL,
    producto_sk     INT            NOT NULL REFERENCES dim_producto(producto_sk),
    cliente_sk      INT            NOT NULL REFERENCES dim_cliente(cliente_sk),
    fecha_sk        INT            NOT NULL REFERENCES dim_fecha(fecha_sk),
    cantidad        NUMERIC(10,2)  NOT NULL,
    precio_unitario NUMERIC(10,2)  NOT NULL,
    revenue_bruto   NUMERIC(12,2)  NOT NULL,
    pais            VARCHAR(100),
    fuente          VARCHAR(20)    NOT NULL
);

CREATE TABLE fact_devoluciones (
    devolucion_sk    SERIAL PRIMARY KEY,
    invoice_no       VARCHAR(20)    NOT NULL,
    producto_sk      INT            NOT NULL REFERENCES dim_producto(producto_sk),
    cliente_sk       INT            NOT NULL REFERENCES dim_cliente(cliente_sk),
    fecha_sk         INT            NOT NULL REFERENCES dim_fecha(fecha_sk),
    cantidad         NUMERIC(10,2)  NOT NULL,
    precio_unitario  NUMERIC(10,2)  NOT NULL,
    monto_devolucion NUMERIC(12,2)  NOT NULL,
    pais             VARCHAR(100),
    fuente           VARCHAR(20)    NOT NULL
);

CREATE TABLE log_rechazos (
    rechazo_sk      SERIAL PRIMARY KEY,
    fuente          VARCHAR(20),
    invoice_no      VARCHAR(20),
    stock_code      VARCHAR(20),
    motivo          VARCHAR(255),
    valor_original  TEXT,
    fecha_rechazo   TIMESTAMP DEFAULT NOW()
);

CREATE INDEX idx_ventas_producto ON fact_ventas(producto_sk);
CREATE INDEX idx_ventas_cliente  ON fact_ventas(cliente_sk);
CREATE INDEX idx_ventas_fecha    ON fact_ventas(fecha_sk);
CREATE INDEX idx_ventas_pais     ON fact_ventas(pais);
CREATE INDEX idx_devs_producto   ON fact_devoluciones(producto_sk);
CREATE INDEX idx_devs_fecha      ON fact_devoluciones(fecha_sk);
