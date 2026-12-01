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
import hashlib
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


def ejecutar_pruebas(overlay: "Path | None") -> tuple[int, str]:
    """Ejecuta `go test`; sin overlay es la linea base (codigo sin mutar).

    Un timeout o la ausencia de la herramienta NO se tratan como prueba fallida: devuelven
    marcas de infraestructura que `clasificar` nunca cuenta como mutante eliminado.
    """
    orden = ["go", "test"]
    if overlay is not None:
        orden.append(f"-overlay={overlay}")
    orden += [PAQUETE_PRUEBAS, "-count=1"]
    try:
        proc = subprocess.run(
            orden,
            cwd=RAIZ,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=600,
            env={**os.environ, "GOFLAGS": ""},
        )
    except subprocess.TimeoutExpired:
        return -9, "INFRA: timeout de ejecucion (test timed out)"
    except OSError as exc:
        return -1, f"INFRA: no se pudo ejecutar go ({type(exc).__name__})"
    return proc.returncode, proc.stdout


# Marcas de fallo de infraestructura: un mutante con estas marcas NUNCA cuenta como eliminado.
MARCAS_INFRA = (
    "INFRA:",
    "test timed out",
    "[setup failed]",
    "signal: killed",
    "signal: interrupt",
    "cannot find module",
    "no required module",
    "connection refused",
    "i/o timeout",
)


def clasificar(rc: int, salida: str) -> str:
    """SUPERVIVIENTE | INVALIDO | MUERTO | ERROR_INFRA.

    MUERTO exige un fallo de prueba real (`--- FAIL:` con codigo de salida distinto de cero) y
    ausencia de marcas de infraestructura o de compilacion. Cualquier otro caso no cuenta.
    """
    if rc == 0:
        return "SUPERVIVIENTE"
    if any(m in salida for m in MARCAS_INFRA):
        return "ERROR_INFRA"
    if es_error_de_compilacion(salida):
        return "INVALIDO"
    if "--- FAIL:" in salida:
        return "MUERTO"
    return "ERROR_INFRA"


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

    # Linea base: sin mutar, las pruebas DEBEN pasar. Si ya fallan, "matar" mutantes no prueba nada.
    rc_base, salida_base = ejecutar_pruebas(None)
    linea_base = rc_base == 0
    if not linea_base:
        print(f"LINEA_BASE_FALLIDA rc={rc_base}", file=sys.stderr)
        if args.json_out:
            Path(args.json_out).write_text(
                json.dumps(
                    {
                        "objetivo": str(OBJETIVO.relative_to(RAIZ)),
                        "paquete_pruebas": PAQUETE_PRUEBAS,
                        "linea_base": False,
                        "mutantes": [],
                        "validos": 0,
                        "muertos": 0,
                        "puntuacion": 0.0,
                        "umbral": args.umbral,
                        "supervivientes": [],
                        "invalidos": [],
                    },
                    indent=2,
                    ensure_ascii=False,
                )
                + "\n",
                encoding="utf-8",
                newline="\n",
            )
        return 2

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
            estado = clasificar(rc, salida)
            resultados.append(
                {
                    "id": mid,
                    "descripcion": desc,
                    "estado": estado,
                    "rc": rc,
                    "evidencia_fallo_de_prueba": estado == "MUERTO",
                }
            )

    validos = [r for r in resultados if r["estado"] in {"MUERTO", "SUPERVIVIENTE"}]
    muertos = sum(1 for r in validos if r["estado"] == "MUERTO")
    puntuacion = (muertos / len(validos)) if validos else 0.0
    # ERROR_INFRA e INVALIDO/NO_APLICADO no son mutantes eliminados: se reportan y fallan cerrado.
    invalidos = [
        r["id"] for r in resultados if r["estado"] in {"INVALIDO", "NO_APLICADO", "ERROR_INFRA"}
    ]
    supervivientes = [r["id"] for r in validos if r["estado"] == "SUPERVIVIENTE"]

    informe = {
        "objetivo": str(OBJETIVO.relative_to(RAIZ)),
        "objetivo_sha256": hashlib.sha256(OBJETIVO.read_bytes()).hexdigest(),
        "paquete_pruebas": PAQUETE_PRUEBAS,
        "linea_base": True,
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
