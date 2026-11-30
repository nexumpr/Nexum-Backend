#!/usr/bin/env python3
"""Mutacion real en Go con `-overlay` (Q3), sin modificar el repositorio.

Cada mutante se aplica a una copia temporal de `internal/domain/money/money.go`
y se inyecta con `go test -overlay=...`, de modo que el arbol de trabajo nunca
se altera. Un mutante **muerto** hace fallar las pruebas; uno **superviviente**
pasa y revela una laguna de cobertura.

Reglas:
  - Si el mutante no compila se clasifica `INVALIDO` y NO cuenta como muerto.
  - Se falla cerrado: cualquier superviviente o mutante no aplicado devuelve
    codigo 1.
  - Sin red, sin AWS, sin escritura fuera del directorio temporal.

Uso:
  py -3 herramientas/mutacion_go.py [--umbral 0.8] [--json salida.json]
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
OBJETIVO = RAIZ / "internal" / "domain" / "money" / "money.go"
PAQUETE_PRUEBAS = "./tests/unit/domain"

# (id, descripcion, buscar, reemplazar) — cadenas unicas del archivo objetivo.
MUTANTES = [
    (
        "M1",
        "Add suma en vez de restar",
        "amount:   m.amount + other.amount,",
        "amount:   m.amount - other.amount,",
    ),
    (
        "M2",
        "New acepta divisas de 4 letras",
        "if len(curr) != 3 {",
        "if len(curr) != 4 {",
    ),
    (
        "M3",
        "New no valida el limite superior A-Z",
        "if ch < 'A' || ch > 'Z' {",
        "if ch < 'A' {",
    ),
    (
        "M4",
        "New no normaliza a mayusculas",
        "curr := strings.TrimSpace(strings.ToUpper(currency))",
        "curr := strings.TrimSpace(currency)",
    ),
    (
        "M5",
        "Amount devuelve un centavo de mas",
        "func (m Money) Amount() int64 {\n\treturn m.amount",
        "func (m Money) Amount() int64 {\n\treturn m.amount + 1",
    ),
]


def ejecutar_pruebas(overlay: Path) -> tuple[int, str]:
    proc = subprocess.run(
        ["go", "test", f"-overlay={overlay}", PAQUETE_PRUEBAS, "-count=1"],
        cwd=RAIZ,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=600,
        env={**os.environ, "GOFLAGS": ""},
    )
    return proc.returncode, proc.stdout


def es_error_de_compilacion(salida: str) -> bool:
    marcas = (
        "[build failed]",
        "cannot use",
        "undefined:",
        "syntax error",
        "declared and not used",
        "invalid operation",
    )
    return any(m in salida for m in marcas)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Mutacion Go con overlay")
    ap.add_argument("--umbral", type=float, default=0.8)
    ap.add_argument("--json", dest="json_out")
    args = ap.parse_args(argv)

    if not OBJETIVO.is_file():
        print(f"FALTA_OBJETIVO {OBJETIVO}", file=sys.stderr)
        return 2
    original = OBJETIVO.read_text(encoding="utf-8")

    resultados = []
    with tempfile.TemporaryDirectory(prefix="nexum-mutacion-") as tmp:
        tmpdir = Path(tmp)
        for mid, desc, buscar, reemplazar in MUTANTES:
            if original.count(buscar) != 1:
                resultados.append(
                    {
                        "id": mid,
                        "descripcion": desc,
                        "estado": "NO_APLICADO",
                        "detalle": f"ocurrencias={original.count(buscar)}",
                    }
                )
                continue
            mutado = tmpdir / f"{mid}.go"
            mutado.write_text(original.replace(buscar, reemplazar), encoding="utf-8")
            overlay = tmpdir / f"{mid}.json"
            overlay.write_text(
                json.dumps({"Replace": {str(OBJETIVO): str(mutado)}}), encoding="utf-8"
            )
            rc, salida = ejecutar_pruebas(overlay)
            if rc == 0:
                estado = "SUPERVIVIENTE"
            elif es_error_de_compilacion(salida):
                estado = "INVALIDO"
            else:
                estado = "MUERTO"
            resultados.append(
                {"id": mid, "descripcion": desc, "estado": estado, "rc": rc}
            )

    validos = [r for r in resultados if r["estado"] in {"MUERTO", "SUPERVIVIENTE"}]
    muertos = sum(1 for r in validos if r["estado"] == "MUERTO")
    puntuacion = (muertos / len(validos)) if validos else 0.0
    invalidos = [r["id"] for r in resultados if r["estado"] in {"INVALIDO", "NO_APLICADO"}]
    supervivientes = [r["id"] for r in validos if r["estado"] == "SUPERVIVIENTE"]

    informe = {
        "objetivo": str(OBJETIVO.relative_to(RAIZ)),
        "paquete_pruebas": PAQUETE_PRUEBAS,
        "mutantes": resultados,
        "validos": len(validos),
        "muertos": muertos,
        "puntuacion": round(puntuacion, 4),
        "umbral": args.umbral,
        "supervivientes": supervivientes,
        "invalidos": invalidos,
    }
    if args.json_out:
        Path(args.json_out).write_text(
            json.dumps(informe, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
            newline="\n",
        )
    print(
        json.dumps(
            {
                "validos": len(validos),
                "muertos": muertos,
                "puntuacion": informe["puntuacion"],
                "supervivientes": supervivientes,
                "invalidos": invalidos,
            }
        )
    )
    if invalidos or supervivientes or puntuacion < args.umbral:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
