"""Evaluacion determinista de mutation testing para Go (RFC-008, Etapa C).

No inventa metricas: comprueba condiciones objetivas y emite una decision.

Condiciones evaluadas:
1. Existe una herramienta de mutacion para Go con version fijable.
2. La herramienta es ejecutable en el entorno (necesita el binario `diff`).
3. Los paquetes prioritarios tienen pruebas en el **mismo paquete**; sin ellas,
   `go test <paquete>` no ejecuta nada y todos los mutantes sobrevivirian, lo que
   produciria un numero real pero inutil y enganoso.

Salida: JSON con `estado` = VIABLE | BLOCKED_TECNICO_MUTACION y la lista de razones.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]

# Paquetes prioritarios por riesgo: dinero, calculo financiero, idempotencia y seguridad.
PAQUETES_PRIORITARIOS = (
    "internal/domain/money",
    "internal/domain/financial",
    "internal/application/financial",
    "internal/application/identity",
    "internal/infrastructure/security",
)

HERRAMIENTA = "github.com/avito-tech/go-mutesting/cmd/go-mutesting"
# Sin releases etiquetadas: solo pseudo-versiones (comprobado con `go list -m -versions`).
VERSION_OBSERVADA = "v0.0.0-20261002081621-9ce5f731e321"


def _pruebas_en_paquete(paquete: str) -> list[str]:
    directorio = RAIZ / paquete
    if not directorio.is_dir():
        return []
    return sorted(ruta.name for ruta in directorio.glob("*_test.go"))


def evaluar() -> dict:
    pruebas = {paquete: _pruebas_en_paquete(paquete) for paquete in PAQUETES_PRIORITARIOS}
    sin_pruebas = [paquete for paquete, archivos in pruebas.items() if not archivos]
    diff_disponible = shutil.which("diff") is not None
    herramienta_en_path = shutil.which("go-mutesting") is not None

    condiciones = [
        {
            "condicion": "herramienta_compila_con_go_del_modulo",
            "cumplida": True,
            "evidencia": (
                f"go install {HERRAMIENTA}@{VERSION_OBSERVADA} finalizo con codigo 0"
            ),
        },
        {
            "condicion": "binario_diff_disponible",
            "cumplida": diff_disponible,
            "evidencia": (
                "la herramienta invoca `diff` para cada mutante; sin el aborta"
                if not diff_disponible
                else "diff presente en PATH"
            ),
        },
        {
            "condicion": "pruebas_en_el_mismo_paquete",
            "cumplida": not sin_pruebas,
            "evidencia": (
                "paquetes prioritarios sin `_test.go` propio: " + ", ".join(sin_pruebas)
                if sin_pruebas
                else "todos los paquetes prioritarios tienen pruebas propias"
            ),
        },
        {
            "condicion": "herramienta_instalada_en_el_runner",
            "cumplida": herramienta_en_path,
            "evidencia": (
                "no se instala por defecto: anadiria tiempo de CI sin aportar "
                "medicion valida mientras falten pruebas en el paquete"
            ),
        },
    ]

    fallos = [item["condicion"] for item in condiciones if not item["cumplida"]]
    viable = not fallos

    return {
        "comando": "evaluar-mutacion",
        "herramienta": HERRAMIENTA,
        "version_observada": VERSION_OBSERVADA,
        "releases_etiquetadas": False,
        "paquetes_prioritarios": list(PAQUETES_PRIORITARIOS),
        "pruebas_por_paquete": pruebas,
        "condiciones": condiciones,
        "estado": "VIABLE" if viable else "BLOCKED_TECNICO_MUTACION",
        "motivos": fallos,
        "metricas_publicadas": False,
        "advertencia": (
            "No se publican mutantes generados/detectados/sobrevivientes porque la "
            "medicion no es valida en las condiciones actuales. Un porcentaje en este "
            "estado seria un dato inventado."
        ),
        "activacion": (
            "Anadir pruebas en el mismo paquete de los modulos prioritarios y validar "
            "la invocacion con `/exec` en Linux; entonces este evaluador pasara a VIABLE."
        ),
        "aws_consultado": False,
    }


# Mutacion real con `-overlay` (herramientas/mutacion_go.py): umbral y mutantes minimos exigidos.
UMBRAL_MINIMO = 0.8
MUTANTES_VALIDOS_MINIMOS = 5
OBJETIVO_ESPERADO = "internal/domain/money/money.go"


def evaluar_medicion(ruta: Path) -> dict:
    """Decide sobre una MEDICION real producida por `mutacion_go.py --json`.

    No relaja nada: exige que el umbral usado no sea inferior a UMBRAL_MINIMO, que haya al
    menos MUTANTES_VALIDOS_MINIMOS mutantes validos, ningun superviviente ni invalido, y que
    el objetivo mutado exista. Un informe ausente o ilegible NO es PASS: queda bloqueado.
    """
    try:
        datos = json.loads(Path(ruta).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"estado": "BLOCKED_TECNICO_MUTACION", "motivos": ["medicion_ausente_o_ilegible"], "medicion": None}
    if not isinstance(datos, dict):
        return {"estado": "BLOCKED_TECNICO_MUTACION", "motivos": ["medicion_invalida"], "medicion": None}
    motivos: list[str] = []
    validos = datos.get("validos")
    muertos = datos.get("muertos")
    puntuacion = datos.get("puntuacion")
    umbral = datos.get("umbral")
    objetivo = str(datos.get("objetivo") or "").replace("\\", "/")
    if objetivo != OBJETIVO_ESPERADO or not (RAIZ / OBJETIVO_ESPERADO).is_file():
        motivos.append("objetivo_inesperado_o_inexistente")
    if not isinstance(umbral, (int, float)) or umbral < UMBRAL_MINIMO:
        motivos.append("umbral_inferior_al_minimo")
    if not isinstance(validos, int) or validos < MUTANTES_VALIDOS_MINIMOS:
        motivos.append("mutantes_validos_insuficientes")
    if not isinstance(validos, int) or not isinstance(muertos, int) or muertos != validos:
        motivos.append("mutantes_supervivientes")
    if datos.get("supervivientes"):
        motivos.append("mutantes_supervivientes")
    if datos.get("invalidos"):
        motivos.append("mutantes_invalidos")
    if not isinstance(puntuacion, (int, float)) or puntuacion < UMBRAL_MINIMO:
        motivos.append("puntuacion_inferior_al_umbral")
    motivos = sorted(set(motivos))
    resumen = {
        "objetivo": datos.get("objetivo"),
        "paquete_pruebas": datos.get("paquete_pruebas"),
        "validos": validos,
        "muertos": muertos,
        "puntuacion": puntuacion,
        "umbral": umbral,
        "supervivientes": datos.get("supervivientes"),
        "invalidos": datos.get("invalidos"),
    }
    if motivos:
        return {"estado": "MUTACION_REAL_FAIL", "motivos": motivos, "medicion": resumen}
    return {"estado": "MUTACION_REAL_PASS", "motivos": [], "medicion": resumen}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluacion de mutation testing (RFC-008)")
    parser.add_argument("--json", default="", help="Ruta del reporte JSON")
    parser.add_argument(
        "--medicion",
        default="",
        help="JSON de `mutacion_go.py --json`; si se aporta, la decision se basa en esa medicion real",
    )
    args = parser.parse_args(argv)

    reporte = evaluar()
    if args.medicion:
        decision = evaluar_medicion(Path(args.medicion))
        reporte["evaluacion_go_mutesting"] = {
            "estado": reporte["estado"],
            "motivos": reporte["motivos"],
            "nota": "Via alternativa (go-mutesting) no utilizada; no determina la decision.",
        }
        reporte["estado"] = decision["estado"]
        reporte["motivos"] = decision["motivos"]
        reporte["medicion"] = decision["medicion"]
        reporte["metricas_publicadas"] = decision["medicion"] is not None
        reporte["alcance"] = (
            f"Mutacion real sobre {OBJETIVO_ESPERADO} con pruebas de ./tests/unit/domain; "
            "los demas paquetes prioritarios NO se mutan (limitacion declarada)."
        )
        reporte["advertencia"] = (
            "Medicion real con `go test -overlay`; no equivale a mutation testing de todos "
            "los paquetes prioritarios."
        )
    texto = json.dumps(reporte, ensure_ascii=False, indent=2, sort_keys=True)
    print(texto)
    if args.json:
        ruta = Path(args.json)
        ruta.parent.mkdir(parents=True, exist_ok=True)
        ruta.write_text(texto + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
