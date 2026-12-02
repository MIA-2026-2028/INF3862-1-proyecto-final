"""Exporta solo agregados aprobados para el dashboard público de Pages."""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

import duckdb

MIN_GROUP_SIZE = 10


def parquet_glob(path: Path) -> str:
    return (path / "**" / "*.parquet").as_posix().replace("'", "''")


def run(root: Path, output: Path) -> dict:
    gold = root / "datos" / "gold"
    daily = gold / "hecho_usuario_dia"
    by_watch = gold / "hecho_usuario_reloj_dia"
    watch_dim = gold / "dim_reloj"
    date_dim = gold / "dim_fecha"
    required = [daily, by_watch, watch_dim, date_dim]
    missing = [str(p) for p in required if not p.exists() or not list(p.rglob("*.parquet"))]
    if missing:
        raise FileNotFoundError("Faltan capas Gold. Ejecute primero el notebook principal de E2. Faltan: " + ", ".join(missing))

    con = duckdb.connect()
    daily_path, watch_path = parquet_glob(daily), parquet_glob(by_watch)
    watch_dim_path, date_dim_path = map(parquet_glob, (watch_dim, date_dim))
    try:
        profile_rows = con.execute(f"""
            WITH por_usuario AS (
                SELECT usuario_key,
                       AVG(fc_reposo) AS fc_reposo,
                       AVG(pasos) AS pasos,
                       AVG(minutos_sesion) AS minutos_sesion,
                       AVG(sodio) AS sodio,
                       AVG(grasa_saturada) AS grasa_saturada,
                       AVG(fibra) AS fibra
                FROM read_parquet('{daily_path}', hive_partitioning=true)
                WHERE fecha_key BETWEEN DATE '2007-12-01' AND DATE '2008-02-29'
                GROUP BY usuario_key
                HAVING AVG(fc_reposo) IS NOT NULL
            ), grupos AS (
                SELECT *, NTILE(4) OVER (ORDER BY fc_reposo) AS cuartil
                FROM por_usuario
            )
            SELECT cuartil, COUNT(*) AS usuarios,
                   AVG(fc_reposo) AS fc_reposo,
                   AVG(pasos) AS pasos,
                   AVG(minutos_sesion) AS minutos_sesion,
                   AVG(sodio) AS sodio,
                   AVG(grasa_saturada) AS grasa_saturada,
                   AVG(fibra) AS fibra
            FROM grupos GROUP BY cuartil ORDER BY cuartil
        """).fetchall()
        profiles = [
            {"grupo": f"Cuartil {q}", "usuarios": int(n), "fc_reposo": round(fc, 2),
             "pasos": round(steps, 1), "minutos_sesion": round(minutes or 0, 2),
             "sodio": round(sodium or 0, 1), "grasa_saturada": round(fat or 0, 1),
             "fibra": round(fiber or 0, 1)}
            for q, n, fc, steps, minutes, sodium, fat, fiber in profile_rows if n >= MIN_GROUP_SIZE
        ]

        weekly_rows = con.execute(f"""
            SELECT d.semana, r.modelo,
                   COUNT(DISTINCT h.usuario_key) AS usuarios,
                   AVG(h.pasos) AS pasos
            FROM read_parquet('{watch_path}', hive_partitioning=true) h
            JOIN read_parquet('{date_dim_path}', hive_partitioning=true) d USING (fecha_key)
            JOIN read_parquet('{watch_dim_path}', hive_partitioning=true) r USING (reloj_key)
            WHERE h.fecha_key BETWEEN DATE '2007-12-01' AND DATE '2008-02-29'
              AND h.pasos IS NOT NULL
            GROUP BY d.semana, r.modelo
            HAVING COUNT(DISTINCT h.usuario_key) >= {MIN_GROUP_SIZE}
            ORDER BY d.semana, r.modelo
        """).fetchall()
        weekly = [{"semana": str(week), "modelo": str(model), "usuarios": int(n), "pasos": round(steps, 1)}
                  for week, model, n, steps in weekly_rows]

        summary = con.execute(f"""
            WITH perfiles AS (
                SELECT usuario_key, AVG(fc_reposo) fc
                FROM read_parquet('{daily_path}', hive_partitioning=true)
                WHERE fecha_key BETWEEN DATE '2007-12-01' AND DATE '2008-02-29'
                GROUP BY usuario_key HAVING AVG(fc_reposo) IS NOT NULL
            ), fechas AS (
                SELECT COUNT(DISTINCT fecha_key) dias
                FROM read_parquet('{daily_path}', hive_partitioning=true)
                WHERE fecha_key BETWEEN DATE '2007-12-01' AND DATE '2008-02-29'
            )
            SELECT (SELECT COUNT(*) FROM perfiles), (SELECT dias FROM fechas)
        """).fetchone()
        if summary[0] < MIN_GROUP_SIZE:
            raise ValueError(f"La cohorte completa tiene menos de {MIN_GROUP_SIZE} usuarios; no se exporta para publicación.")
        start_end = con.execute(f"""
            SELECT CAST(MIN(fecha_key) AS VARCHAR), CAST(MAX(fecha_key) AS VARCHAR)
            FROM read_parquet('{daily_path}', hive_partitioning=true)
            WHERE fecha_key BETWEEN DATE '2007-12-01' AND DATE '2008-02-29'
        """).fetchone()

        model_path = gold / "modelamiento" / "metricas_modelo.json"
        model = None
        model_metrics = None
        if model_path.exists():
            metrics = json.loads(model_path.read_text(encoding="utf-8"))
            model = {"baseline": metrics["baseline"], "ols": metrics["ols"], "filas_test": metrics["n_rows_test"]}
            model_metrics = metrics

        result = {
            "schema_version": 1,
            "generado": date.today().isoformat(),
            "periodo": {"inicio": start_end[0], "fin": start_end[1]},
            "regla_privacidad": {"minimo_usuarios_por_grupo": MIN_GROUP_SIZE,
                                 "incluye_identificadores": False, "incluye_registros_individuales": False,
                                 "usuarios_semanales_es_cota_inferior": False},
            "resumen": {"usuarios": int(summary[0]), "dias": int(summary[1]),
                        "filas_modelamiento": model_metrics["n_rows_total"] if model_metrics else 0,
                        "filas_prueba": model_metrics["n_rows_test"] if model_metrics else 0},
            "perfiles": profiles,
            "semanal": weekly,
            "modelo_e3": model,
            "nota": "Resultados descriptivos agregados. Sin datos individuales; no son diagnósticos ni estiman efectos causales."
        }
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return result
    finally:
        con.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1], help="Raíz del repositorio")
    parser.add_argument("--output", type=Path, default=None, help="Destino del JSON agregado")
    args = parser.parse_args()
    output = args.output or args.root / "dashboard" / "data" / "dashboard.json"
    result = run(args.root.resolve(), output.resolve())
    print(f"JSON agregado escrito en {output.resolve()}")
    print(f"Se publican {len(result['perfiles'])} perfiles y {len(result['semanal'])} combinaciones semana-modelo.")
    print(f"Umbral mínimo por grupo: {MIN_GROUP_SIZE} usuarios; no se exportan claves de usuario.")


if __name__ == "__main__":
    main()
