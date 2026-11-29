#!/usr/bin/env python3
"""Matriz honesta E001-E075: operacion OpenAPI -> evidencia de prueba existente.

No inventa cobertura. Para cada operacion del contrato versionado busca evidencia
en archivos `_test.go` del repositorio y clasifica:

  EXPLICITA     el test menciona el `operationId` o el E-ID (nexum_e001 / E001).
  RUTA_METODO   el mismo archivo contiene la ruta y el metodo HTTP.
  RUTA          el archivo contiene la ruta, sin evidencia del metodo.
  GAP           ninguna evidencia localizada.

La cobertura se calcula sobre las 75 operaciones del contrato (denominador fijo).
`--minimo` permite fijar un umbral; por defecto no falla y solo reporta.

Uso:
    python3 herramientas/verificar_matriz_pruebas_e2e.py --json matriz.json
    python3 herramientas/verificar_matriz_pruebas_e2e.py --json matriz.json --minimo 86.8
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
CONTRATO = RAIZ / "sdd" / "03-endpoints" / "openapi" / "nexum-api-v1.json"
DIRECTORIOS = ("tests", "cmd", "internal")
PATRON_OPERATION = re.compile(r"nexum[_-]?e(\d{3})", re.IGNORECASE)
# El E-ID suele ir pegado al nombre de la prueba (`TestE056HTTP...`): se permite
# una minuscula delante (TestE0xx) pero se rechazan prefijos en mayuscula que
# formen otra palabra (SE056) y cualquier digito adicional.
PATRON_EID = re.compile(r"(?<![A-Z])E(\d{3})(?![0-9])")
PATRON_ESQUEMA = re.compile(r"\{[^}]+\}")


def _archivos_prueba() -> list[Path]:
    archivos: list[Path] = []
    for directorio in DIRECTORIOS:
        base = RAIZ / directorio
        if not base.is_dir():
            continue
        archivos.extend(sorted(base.rglob("*_test.go")))
    return archivos


def _normalizar_ruta(ruta: str) -> str:
    return PATRON_ESQUEMA.sub("{}", ruta)


def _variantes_ruta(ruta: str) -> set[str]:
    """Variantes literales que un test puede citar para la misma operacion."""
    variantes = {ruta}
    # Sin el prefijo /api/v1: algunos tests montan el router y piden /auth/login.
    if ruta.startswith("/api/v1"):
        variantes.add(ruta[len("/api/v1") :])
    # Plantilla -> valor sintetico no se puede adivinar; se conserva la plantilla.
    return {v for v in variantes if len(v) > 3}


def _operaciones() -> list[dict]:
    datos = json.loads(CONTRATO.read_text(encoding="utf-8"))
    operaciones: list[dict] = []
    for ruta, metodos in sorted(datos.get("paths", {}).items()):
        if not isinstance(metodos, dict):
            continue
        for metodo, operacion in sorted(metodos.items()):
            if metodo.lower() not in {"get", "post", "put", "patch", "delete", "head", "options"}:
                continue
            if not isinstance(operacion, dict):
                continue
            operaciones.append(
                {
                    "metodo": metodo.upper(),
                    "ruta": ruta,
                    "operationId": operacion.get("operationId", ""),
                    "tags": operacion.get("tags", []),
                    "security": operacion.get("security", datos.get("security", [])),
                }
            )
    return operaciones


def _contar(contenidos: list[tuple[Path, str]], operacion: dict) -> tuple[str, list[str]]:
    operation_id = str(operacion.get("operationId") or "")
    numero = ""
    coincidencia = re.search(r"(\d{3})$", operation_id)
    if coincidencia:
        numero = coincidencia.group(1)
    metodos = {operacion["metodo"], operacion["metodo"].lower()}
    variantes = _variantes_ruta(operacion["ruta"])

    evidencias_explicitas: list[str] = []
    evidencias_ruta_metodo: list[str] = []
    evidencias_ruta: list[str] = []
    ruta_en_evidencia_explicita = False
    for ruta_archivo, contenido in contenidos:
        relativo = str(ruta_archivo.relative_to(RAIZ)).replace("\\", "/")
        tiene_ruta = any(variante in contenido for variante in variantes)
        tiene_id = False
        if operation_id and operation_id.lower() in contenido.lower():
            tiene_id = True
        if numero:
            for patron in (PATRON_OPERATION, PATRON_EID):
                for encontrado in patron.finditer(contenido):
                    if encontrado.group(1) == numero:
                        tiene_id = True
                        break
                if tiene_id:
                    break
        if tiene_id:
            evidencias_explicitas.append(relativo)
            ruta_en_evidencia_explicita = ruta_en_evidencia_explicita or tiene_ruta
            continue
        if not tiene_ruta:
            continue
        tiene_metodo = any(
            re.search(rf"\b{re.escape(metodo)}\b", contenido)
            or re.search(rf"http\.Method{metodo.title()}\b", contenido)
            for metodo in metodos
        )
        if tiene_metodo:
            evidencias_ruta_metodo.append(relativo)
        else:
            evidencias_ruta.append(relativo)

    if evidencias_explicitas:
        return ("EXPLICITA", sorted(set(evidencias_explicitas))[:5], ruta_en_evidencia_explicita)
    if evidencias_ruta_metodo:
        return ("RUTA_METODO", sorted(set(evidencias_ruta_metodo))[:5], True)
    if evidencias_ruta:
        return ("RUTA", sorted(set(evidencias_ruta))[:5], True)
    return ("GAP", [], False)


def construir(contenidos: list[tuple[Path, str]] | None = None) -> dict:
    archivos = _archivos_prueba()
    if contenidos is None:
        contenidos = []
        for archivo in archivos:
            try:
                contenidos.append((archivo, archivo.read_text(encoding="utf-8", errors="replace")))
            except OSError:
                continue
    operaciones = _operaciones()
    filas: list[dict] = []
    for operacion in operaciones:
        tipo, evidencias, ruta_literal = _contar(contenidos, operacion)
        filas.append(
            {
                **operacion,
                "tipo_evidencia": tipo,
                "archivos": evidencias,
                "ruta_literal_en_archivo": ruta_literal,
                "cubierta": tipo in ("EXPLICITA", "RUTA_METODO"),
            }
        )
    total = len(filas)
    cubiertas = sum(1 for fila in filas if fila["cubierta"])
    parciales = sum(1 for fila in filas if fila["tipo_evidencia"] == "RUTA")
    gaps = sum(1 for fila in filas if fila["tipo_evidencia"] == "GAP")
    con_ruta = sum(1 for fila in filas if fila["ruta_literal_en_archivo"])
    porcentaje = 100.0 * cubiertas / total if total else 0.0
    return {
        "comando": "matriz-pruebas-e2e",
        "contrato": str(CONTRATO.relative_to(RAIZ)).replace("\\", "/"),
        "archivos_de_prueba": len(archivos),
        "total_operaciones": total,
        "cubiertas": cubiertas,
        "con_ruta_literal": con_ruta,
        "parciales_solo_ruta": parciales,
        "gaps": gaps,
        "porcentaje_cubierto": round(porcentaje, 2),
        "operaciones": filas,
        "advertencia": (
            "La evidencia se limita a rastros verificables en archivos _test.go; "
            "no demuestra por si sola ejecucion en AWS ni sustitucion de la "
            "certificacion HTTPS real."
        ),
        "aws_consultado": False,
    }


def _resumen(reporte: dict) -> str:
    lineas = [
        "MATRIZ PRUEBAS E2E E001-E075",
        f"operaciones: {reporte['total_operaciones']}",
        f"cubiertas: {reporte['cubiertas']} ({reporte['porcentaje_cubierto']}%)",
        f"con ruta literal en la evidencia: {reporte['con_ruta_literal']}",
        f"parciales (solo ruta): {reporte['parciales_solo_ruta']}",
        f"gaps: {reporte['gaps']}",
    ]
    if reporte["gaps"]:
        lineas.append("GAPS:")
        for fila in reporte["operaciones"]:
            if fila["tipo_evidencia"] == "GAP":
                lineas.append(f"  - {fila['metodo']} {fila['ruta']} ({fila['operationId']})")
    return "\n".join(lineas)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Matriz E001-E075 -> pruebas existentes")
    parser.add_argument("--json", default="", help="ruta del reporte JSON")
    parser.add_argument("--minimo", type=float, default=None, help="umbral opcional de cobertura")
    args = parser.parse_args(argv)

    if not CONTRATO.is_file():
        print(f"MATRIZ_FAIL: contrato inexistente: {CONTRATO}", file=sys.stderr)
        return 2
    reporte = construir()
    texto = json.dumps(reporte, ensure_ascii=False, indent=2, sort_keys=True)
    print(_resumen(reporte))
    if args.json:
        Path(args.json).write_text(texto + "\n", encoding="utf-8")
    if args.minimo is not None and reporte["porcentaje_cubierto"] + 1e-9 < args.minimo:
        print(
            f"MATRIZ_FAIL: {reporte['porcentaje_cubierto']}% < minimo {args.minimo}%",
            file=sys.stderr,
        )
        return 1
    print("MATRIZ_PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
