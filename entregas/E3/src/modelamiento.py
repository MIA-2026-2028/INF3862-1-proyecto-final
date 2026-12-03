"""Tabla de modelamiento y modelo base, sobre silver y gold.

Una fila por usuario y día d: variables de los 7 días que terminan en d, con
lo recibido antes de las 00:00 locales de d + 1, y como objetivo la frecuencia
cardíaca en reposo de d + 1.
"""

import hashlib
import json
from pathlib import Path

import duckdb
import pandas as pd
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score

DIAS_VENTANA = 7          # días de historia de cada fila
FRACCION_TRAIN = 0.8      # fechas objetivo más antiguas que van a entrenamiento
DIAS_SEPARACION = 2       # días entre entrenamiento y prueba
DECIMALES = 6             # redondeo de la tabla
VARIABLES = ["pasos_7d", "minutos_sesion_7d", "comidas_7d", "porciones_7d", "calorias_7d",
             "sodio_7d", "grasa_saturada_7d", "azucar_7d", "fibra_7d", "proteina_7d"]

# pasos: solo mediciones recibidas antes del corte (fecha local de recepción <= d);
# sesiones y comidas no traen fecha de recepción y se toman de hecho_usuario_dia
CONSULTA_TABLA = """
WITH med AS (
  SELECT m.usuario_key,
         CAST(timezone(u.zona_horaria, m.ts_medicion) AS DATE) AS dia,
         CAST(timezone(u.zona_horaria, m.ts_recepcion) AS DATE) AS dia_recepcion,
         m.pasos
  FROM {silver_mediciones} m JOIN {dim_usuario} u USING (usuario_key)),
filas AS (
  SELECT usuario_key, fecha_key - 1 AS hasta, fc_reposo AS objetivo_fc_reposo
  FROM {hecho} WHERE fc_reposo IS NOT NULL),
pasos AS (
  SELECT f.usuario_key, f.hasta, m.dia, SUM(m.pasos) AS pasos
  FROM filas f JOIN med m ON m.usuario_key = f.usuario_key
   AND m.dia BETWEEN f.hasta - {dias} + 1 AND f.hasta AND m.dia_recepcion <= f.hasta
  GROUP BY ALL),
ventana_pasos AS (
  SELECT usuario_key, hasta, SUM(pasos) / {dias} AS pasos_7d, COUNT(*) AS dias_con_pasos
  FROM pasos GROUP BY ALL),
-- comidas con receta fuera del catálogo: silver no las guarda, se leen de bronze
sin_receta AS (
  SELECT c.AuthorId AS usuario_key, CAST(timezone(u.zona_horaria, c.fecha_hora) AS DATE) AS dia
  FROM {bronze_comidas} c JOIN {dim_usuario} u ON u.usuario_key = c.AuthorId
  WHERE c.RecipeId NOT IN (SELECT RecipeId FROM {bronze_recetas})),
ventana_dia AS (
  SELECT f.usuario_key, f.hasta,
         SUM(COALESCE(h.minutos_sesion, 0)) / {dias} AS minutos_sesion_7d,
         SUM(h.numero_comidas) AS comidas_7d, SUM(h.porciones) AS porciones_7d,
         SUM(COALESCE(h.calorias_consumidas, 0)) AS calorias_7d, SUM(COALESCE(h.sodio, 0)) AS sodio_7d,
         SUM(COALESCE(h.grasa_saturada, 0)) AS grasa_saturada_7d, SUM(COALESCE(h.azucar, 0)) AS azucar_7d,
         SUM(COALESCE(h.fibra, 0)) AS fibra_7d, SUM(COALESCE(h.proteina, 0)) AS proteina_7d
  FROM filas f JOIN {hecho} h ON h.usuario_key = f.usuario_key
   AND h.fecha_key BETWEEN f.hasta - {dias} + 1 AND f.hasta
  GROUP BY ALL)
SELECT f.usuario_key, f.hasta AS fecha_variables_hasta, f.hasta + 1 AS fecha_objetivo,
       ROUND(p.pasos_7d, {dec}) AS pasos_7d, {columnas},
       ROUND(f.objetivo_fc_reposo, {dec}) AS objetivo_fc_reposo
FROM filas f
JOIN ventana_pasos p USING (usuario_key, hasta)
JOIN ventana_dia d USING (usuario_key, hasta)
WHERE p.dias_con_pasos = {dias}
  AND NOT ({excluir} AND EXISTS (SELECT 1 FROM sin_receta x WHERE x.usuario_key = f.usuario_key
                                 AND x.dia BETWEEN f.hasta - {dias} + 1 AND f.hasta))
ORDER BY fecha_objetivo, usuario_key
"""


def huella(archivos) -> str:
    """sha256 del contenido de los archivos, en orden de ruta."""
    h = hashlib.sha256()
    for archivo in sorted(archivos):
        h.update(archivo.read_bytes())
    return h.hexdigest()


def construir_tabla(raiz: Path, excluir_sin_receta: bool = True) -> pd.DataFrame:
    gold, silver = raiz / "datos" / "gold", raiz / "datos" / "silver"
    bronze = raiz / "datos" / "datos_proyecto_INF3862"
    leer = lambda carpeta: f"read_parquet('{carpeta}/**/*.parquet', hive_partitioning = true)"
    consulta = CONSULTA_TABLA.format(
        silver_mediciones=leer(silver / "mediciones"), dim_usuario=leer(gold / "dim_usuario"),
        hecho=leer(gold / "hecho_usuario_dia"),
        bronze_comidas=f"read_csv('{bronze}/wearable/comidas.csv', types = {{'fecha_hora': 'TIMESTAMPTZ'}})",
        bronze_recetas=f"read_parquet('{bronze}/foodcom/recipes.parquet')",
        dias=DIAS_VENTANA, dec=DECIMALES, excluir=excluir_sin_receta,
        columnas=", ".join(f"ROUND(d.{v}, {DECIMALES}) AS {v}" for v in VARIABLES[1:]))
    con = duckdb.connect()
    con.sql("SET TimeZone = 'UTC'")
    return con.sql(consulta).df()


def separar_por_fecha(tabla: pd.DataFrame):
    """Entrenamiento, días de separación y prueba, en orden de fecha objetivo."""
    fechas = sorted(tabla["fecha_objetivo"].unique())
    corte = fechas[int(len(fechas) * FRACCION_TRAIN) - 1]
    inicio_test = corte + pd.Timedelta(days=DIAS_SEPARACION + 1)
    particion = pd.Series("separacion", index=tabla.index)
    particion[tabla["fecha_objetivo"] <= corte] = "train"
    particion[tabla["fecha_objetivo"] >= inicio_test] = "test"
    return tabla.assign(particion=particion), corte, inicio_test


def metricas(y, prediccion) -> dict:
    return {"mae": mean_absolute_error(y, prediccion),
            "rmse": mean_squared_error(y, prediccion) ** 0.5,
            "r2": r2_score(y, prediccion)}


def ejecutar(raiz: Path) -> dict:
    tabla, corte, inicio_test = separar_por_fecha(construir_tabla(raiz))
    train, test = tabla[tabla["particion"] == "train"], tabla[tabla["particion"] == "test"]
    objetivo = "objetivo_fc_reposo"
    y = test[objetivo]

    # en entrenamiento, el promedio usa solo las filas anteriores del mismo usuario (la tabla viene por fecha)
    promedio_previo = train.groupby("usuario_key")[objetivo].transform(lambda v: v.expanding().mean().shift())
    x_train = train[VARIABLES].assign(promedio_usuario=promedio_previo).dropna()
    modelo = LinearRegression().fit(x_train, train.loc[x_train.index, objetivo])

    # en prueba, el promedio de cada usuario es el de todo el entrenamiento
    promedio_usuario = train.groupby("usuario_key")[objetivo].mean()
    x_test = test[VARIABLES].assign(promedio_usuario=test["usuario_key"].map(promedio_usuario))
    if x_test["promedio_usuario"].isna().any():
        raise ValueError("Hay usuarios de prueba sin filas de entrenamiento")
    mediana = train[objetivo].median()
    resultado = {
        "filas": len(tabla), "filas_train": len(train), "filas_ajuste_regresion": len(x_train),
        "filas_separacion": int((tabla["particion"] == "separacion").sum()), "filas_test": len(test),
        "usuarios": tabla["usuario_key"].nunique(),
        "usuarios_train": train["usuario_key"].nunique(), "usuarios_test": test["usuario_key"].nunique(),
        "fecha_corte": str(corte.date()), "inicio_test": str(inicio_test.date()),
        "desviacion_objetivo_test": y.std(),
        "desviacion_dentro_usuario_test": test.groupby("usuario_key")[objetivo].std().mean(),
        "metricas": {
            "mediana de todos los usuarios": metricas(y, [mediana] * len(test)),
            "promedio histórico del usuario": metricas(y, x_test["promedio_usuario"]),
            "promedio del usuario más hábitos": metricas(y, modelo.predict(x_test)),
        },
    }

    destino = raiz / "datos" / "gold" / "modelamiento"
    destino.mkdir(parents=True, exist_ok=True)
    tabla.to_parquet(destino / "tabla_modelamiento.parquet", index=False)
    bronze = raiz / "datos" / "datos_proyecto_INF3862"
    visibles = [a for a in bronze.rglob("*") if a.is_file() and not a.name.startswith(".")]
    manifiesto = {
        **resultado,
        "variables": VARIABLES, "dias_ventana": DIAS_VENTANA, "fraccion_train": FRACCION_TRAIN,
        "dias_separacion": DIAS_SEPARACION, "decimales": DECIMALES,
        "esquema": {columna: str(tipo) for columna, tipo in tabla.dtypes.items()},
        "parametros_ajustados": {
            "mediana": mediana, "intercepto": modelo.intercept_,
            "coeficientes": dict(zip(x_train.columns, modelo.coef_)),
            "promedio_usuario": {str(u): v for u, v in promedio_usuario.items()}},
        "huella_bronze": huella(visibles),
        "huella_codigo": huella(Path(__file__).resolve().parent.glob("*.py")),
        "huella_uv_lock": huella([raiz / "uv.lock"]),
        "huella_tabla": huella([destino / "tabla_modelamiento.parquet"]),
    }
    (destino / "manifiesto.json").write_text(json.dumps(manifiesto, indent=2, default=float), encoding="utf-8")
    return {**resultado, "huella_tabla": manifiesto["huella_tabla"]}
