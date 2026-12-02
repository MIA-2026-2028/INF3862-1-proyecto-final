"""Exporta resultados agregados ya calculados y guardados en el notebook principal.

No carga ni procesa datos fuente. Para actualizar las cifras, primero ejecutamos
el notebook principal y lo guardamos; luego generamos el JSON público desde sus
tablas y métricas de salida.
"""

from __future__ import annotations

import argparse
import json
import math
import re
from html.parser import HTMLParser
from pathlib import Path

MIN_GROUP_SIZE = 10
WEEKLY_ROWS_PER_USER_MAX = 7


class TableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tables: list[list[list[str]]] = []
        self._table: list[list[str]] | None = None
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag == "table":
            self._table = []
            self.tables.append(self._table)
        elif tag == "tr" and self._table is not None:
            self._row = []
            self._table.append(self._row)
        elif tag in {"th", "td"} and self._row is not None:
            self._cell = []

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag in {"th", "td"} and self._row is not None and self._cell is not None:
            self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif tag == "tr":
            self._row = None
        elif tag == "table":
            self._table = None


def cell_source(cell: dict) -> str:
    return "".join(cell.get("source", []))


def outputs_text(cell: dict) -> str:
    chunks = []
    for output in cell.get("outputs", []):
        if output.get("text"):
            chunks.append("".join(output["text"]))
        data = output.get("data", {})
        if data.get("text/plain"):
            chunks.append("".join(data["text/plain"]))
    return "\n".join(chunks)


def html_tables(cell: dict) -> list[list[list[str]]]:
    tables = []
    for output in cell.get("outputs", []):
        html = output.get("data", {}).get("text/html")
        if html:
            parser = TableParser()
            parser.feed("".join(html))
            tables.extend(parser.tables)
    return tables


def find_table(cells: list[dict], predicate, description: str) -> list[list[str]]:
    for cell in cells:
        for table in html_tables(cell):
            if any(predicate(row) for row in table):
                return table
    raise ValueError(f"No encuentro la tabla {description}; vuelve a ejecutar y guardar el notebook principal.")


def profile_data(cells: list[dict]) -> list[dict]:
    table = find_table(cells, lambda row: "cuartil" in row and "fc_reposo" in row, "de perfil por cuartil")
    header = next(row for row in table if "cuartil" in row and "fc_reposo" in row)
    headers = [value for value in header if value]
    profiles = []
    for row in table:
        if not row or not re.fullmatch(r"\d+", row[0] or "") or len(row) < len(headers) + 1:
            continue
        values = dict(zip(headers, row[1:]))
        profiles.append({
            "grupo": f"Cuartil {int(values['cuartil'])}",
            "usuarios": int(float(values["usuarios"])),
            "fc_reposo": float(values["fc_reposo"]),
            "pasos": float(values["pasos"]),
            "minutos_sesion": float(values["minutos_sesion"]),
            "sodio": float(values["sodio"]),
            "grasa_saturada": float(values["grasa_saturada"]),
            "fibra": float(values["fibra"]),
        })
    if not profiles or any(p["usuarios"] < MIN_GROUP_SIZE for p in profiles):
        raise ValueError("El perfil contiene grupos pequeños que no cumplen el mínimo de publicación.")
    return profiles


def weekly_data(cells: list[dict]) -> list[dict]:
    table = find_table(cells, lambda row: "FitBand 2" in row and "Pulso S" in row,
                       "semanal por modelo de reloj")
    model_header = next(row for row in table if "FitBand 2" in row and "Pulso S" in row)
    models = list(dict.fromkeys(value for value in model_header if value in {"FitBand 2", "Pulso S"}))
    if len(models) != 2:
        raise ValueError("No reconozco las columnas de modelo en la tabla semanal.")
    # La tabla de pandas guarda primero el promedio por modelo y luego las filas.
    week_rows = [row for row in table if row and re.fullmatch(r"\d{4}-W\d{2}", row[0] or "")]
    weekly = []
    for row in week_rows:
        if len(row) < 5:
            continue
        for index, model in enumerate(models):
            steps = float(row[1 + index])
            source_rows = int(float(row[3 + index]))
            # Cada usuario puede aportar como máximo siete filas por modelo y semana.
            users_lower_bound = math.ceil(source_rows / WEEKLY_ROWS_PER_USER_MAX)
            if users_lower_bound >= MIN_GROUP_SIZE:
                weekly.append({"semana": row[0], "modelo": model,
                               "usuarios": users_lower_bound, "pasos": steps})
    if not weekly:
        raise ValueError("La tabla semanal no contiene grupos que superen el mínimo de publicación.")
    return weekly


def model_metrics(cells: list[dict]) -> dict:
    for cell in cells:
        source = cell_source(cell)
        if "run_model" not in source:
            continue
        for output in cell.get("outputs", []):
            text = "".join(output.get("text", []))
            match = re.search(r'\{\s*"objetivo".*?\n\}', text, re.S)
            if match:
                values = json.loads(match.group(0))
                return {"baseline": values["baseline"], "ols": values["ols"],
                        "filas_test": int(values["n_rows_test"]),
                        "filas_modelamiento": int(values["n_rows_total"])}
    raise ValueError("No encuentro las métricas ejecutadas de E3 en el notebook principal.")


def period_info(cells: list[dict]) -> tuple[str, str, int]:
    for cell in cells:
        text = outputs_text(cell)
        match = re.search(r"Particiones de mediciones:\s*(\d+).*?primera:\s*fecha_medicion=([\d-]+).*?última:\s*fecha_medicion=([\d-]+)", text, re.S)
        if match:
            return match.group(2), match.group(3), int(match.group(1))
    raise ValueError("No encuentro el período de mediciones ejecutado en el notebook principal.")


def build(notebook_path: Path, output_path: Path) -> dict:
    notebook = json.loads(notebook_path.read_text(encoding="utf-8"))
    cells = notebook.get("cells", [])
    profiles = profile_data(cells)
    weekly = weekly_data(cells)
    model = model_metrics(cells)
    start, end, days = period_info(cells)
    result = {
        "schema_version": 1,
        "generado": __import__("datetime").date.today().isoformat(),
        "periodo": {"inicio": start, "fin": end},
        "regla_privacidad": {
            "minimo_usuarios_por_grupo": MIN_GROUP_SIZE,
            "incluye_identificadores": False,
            "incluye_registros_individuales": False,
            "usuarios_semanales_es_cota_inferior": True,
            "nota_cota": "Cota inferior calculada como filas observadas / 7 días; no es un conteo exacto de personas.",
        },
        "resumen": {
            "usuarios": sum(profile["usuarios"] for profile in profiles),
            "dias": days,
            "filas_modelamiento": model["filas_modelamiento"],
            "filas_prueba": model["filas_test"],
        },
        "perfiles": profiles,
        "semanal": weekly,
        "modelo_e3": {key: value for key, value in model.items() if key != "filas_modelamiento"},
        "nota": "Resultados agregados de las salidas guardadas del notebook. Son descriptivos; no identifican causalidad ni son diagnósticos.",
        "origen": "notebooks/proyecto.ipynb (salidas ejecutadas y guardadas)",
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    root = Path(__file__).resolve().parents[1]
    parser.add_argument("--notebook", type=Path, default=root / "notebooks" / "proyecto.ipynb")
    parser.add_argument("--output", type=Path, default=root / "dashboard" / "data" / "dashboard.json")
    args = parser.parse_args()
    result = build(args.notebook.resolve(), args.output.resolve())
    print(f"JSON agregado creado: {args.output.resolve()}")
    print(f"Usuarios agrupados: {result['resumen']['usuarios']}; grupos de perfil: {len(result['perfiles'])}; puntos semanales: {len(result['semanal'])}.")
    print(f"E3: {result['resumen']['filas_modelamiento']} filas; prueba: {result['resumen']['filas_prueba']}.")
    print("No se exportan claves de usuario ni filas individuales.")


if __name__ == "__main__":
    main()
