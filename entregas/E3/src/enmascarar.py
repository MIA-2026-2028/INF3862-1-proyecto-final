"""Enmascara gold: códigos al azar y promedios semanales por usuario, sin cambiar los promedios por grupo."""

import shutil
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

MIN_COMIDAS = 3   # comidas que debe juntar un promedio de nutrientes para publicarse
NUTRIENTES = ["calorias_consumidas", "sodio", "grasa_saturada", "azucar", "fibra", "proteina"]
ACTIVIDAD = ["pasos", "minutos_sesion", "fc_reposo"]


def codigos(valores, prefijo: str, azar) -> dict:
    """Un código al azar por cada valor distinto; la relación no se guarda."""
    distintos = pd.unique(valores)
    return {v: f"{prefijo}{n:05d}" for v, n in zip(distintos, azar.permutation(len(distintos)) + 1)}


def promediar(tabla: pd.DataFrame, grupo: list, columnas: list) -> pd.DataFrame:
    """Reemplaza cada valor por el promedio de su grupo; los nulos siguen nulos."""
    for columna in columnas:
        promedio = tabla.groupby(grupo)[columna].transform("mean")
        tabla[columna] = promedio.where(tabla[columna].notna())
    return tabla


def enmascarar(raiz: Path) -> dict:
    gold, destino = raiz / "datos" / "gold", raiz / "datos" / "gold_publicado"
    con = duckdb.connect()
    leer = lambda nombre: con.sql(
        f"select * from read_parquet('{gold}/{nombre}/**/*.parquet', hive_partitioning = true)").df()
    azar = np.random.default_rng()
    dia, reloj_dia, comida = leer("hecho_usuario_dia"), leer("hecho_usuario_reloj_dia"), leer("hecho_comida")
    dim_fecha, dim_reloj = leer("dim_fecha"), leer("dim_reloj")
    semana = dim_fecha.set_index("fecha_key")["semana"]

    # el grupo separa los días con y sin frecuencia en reposo, porque la consulta 4 solo usa los primeros
    dia["semana"] = dia["fecha_key"].map(semana)
    dia["con_fc"] = dia["fc_reposo"].notna()
    dia = promediar(dia, ["usuario_key", "semana", "con_fc"], ACTIVIDAD)

    # las semanas con pocas comidas se juntan en un solo grupo del usuario
    comidas_semana = dia.groupby(["usuario_key", "semana", "con_fc"])["numero_comidas"].transform("sum")
    dia["grupo"] = dia["semana"].where(comidas_semana >= MIN_COMIDAS, "resto")
    comidas_grupo = dia.groupby(["usuario_key", "con_fc", "grupo"])["numero_comidas"].transform("sum")
    # si aun así son pocas, se usa el período completo del usuario
    pocas = (comidas_grupo < MIN_COMIDAS) & (dia["numero_comidas"] > 0)
    claves = ["usuario_key", "con_fc"]
    dia.loc[pocas.groupby([dia[c] for c in claves]).transform("any"), "grupo"] = "periodo"
    comidas_grupo = dia.groupby([*claves, "grupo"])["numero_comidas"].transform("sum")
    dia = promediar(dia, [*claves, "grupo"], NUTRIENTES)
    ocultos = (comidas_grupo < MIN_COMIDAS) & dia["sodio"].notna()
    dia.loc[ocultos, NUTRIENTES] = np.nan

    # dentro de la semana se sortea en qué días aparecen los nutrientes, para ocultar la fecha de las comidas
    sorteo = dia.assign(orden=azar.random(len(dia))).sort_values(["usuario_key", "semana", "con_fc", "orden"])
    fijo = dia.sort_values(["usuario_key", "semana", "con_fc"])
    dia.loc[fijo.index, NUTRIENTES] = sorteo[NUTRIENTES].to_numpy()

    reloj_dia["semana"] = reloj_dia["fecha_key"].map(semana)
    reloj_dia = promediar(reloj_dia, ["usuario_key", "reloj_key", "semana"], ["pasos"])
    comida["semana"] = comida["fecha_key"].map(semana)

    usuario = codigos(pd.concat([dia["usuario_key"], comida["usuario_key"], dim_reloj["usuario_key"]]), "U", azar)
    reloj = codigos(pd.concat([reloj_dia["reloj_key"], dim_reloj["reloj_key"]]), "R", azar)
    receta = codigos(comida["receta_key"], "C", azar)
    for tabla in (dia, reloj_dia, comida, dim_reloj):
        tabla["usuario_key"] = tabla["usuario_key"].map(usuario)
    for tabla in (reloj_dia, dim_reloj):
        tabla["reloj_key"] = tabla["reloj_key"].map(reloj)
    comida["receta_key"] = comida["receta_key"].map(receta)

    publicadas = {
        "hecho_usuario_dia": dia[["usuario_key", "fecha_key", *ACTIVIDAD, *NUTRIENTES]],
        "hecho_usuario_reloj_dia": reloj_dia[["usuario_key", "reloj_key", "fecha_key", "pasos"]],
        "hecho_comida": comida[["usuario_key", "receta_key", "semana"]],
        "dim_fecha": dim_fecha,
        "dim_reloj": dim_reloj[["reloj_key", "modelo"]],
    }
    shutil.rmtree(destino, ignore_errors=True)
    destino.mkdir(parents=True)
    for nombre, tabla in publicadas.items():
        # el orden original de las filas también podría delatar al usuario
        tabla.sort_values(list(tabla.columns[:3])).to_parquet(destino / f"{nombre}.parquet", index=False)
    bytes_totales = sum(a.stat().st_size for a in destino.glob("*.parquet"))
    return {"usuarios": usuario, "dias_ocultos": int(ocultos.sum()), "mb": bytes_totales / 1e6}
