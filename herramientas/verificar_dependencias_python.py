"""Verifica la cadena de suministro de las dependencias Python (H09-1).

Comprueba, sin red y sin instalar nada:

- `herramientas/requirements-ci.txt` solo contiene pines exactos `nombre==version`;
- no hay duplicados ni opciones de pip, rangos, extras, URLs o marcadores;
- `herramientas/requirements.txt` (dependencias de ejecucion de las herramientas)
  esta contenido, con la misma version, en `requirements-ci.txt`;
- el digest SHA-256 declarado en `herramientas/requirements-ci.sha256` coincide
  con los bytes reales del archivo;
- el workflow instala desde `requirements-ci.txt` y ejecuta `pip-audit` con
  `--strict`, sin `--ignore-vuln` ni `--no-deps` y sin instalar pip-audit por una
  via paralela.

Uso:
    python3 herramientas/verificar_dependencias_python.py
    python3 herramientas/verificar_dependencias_python.py --json
    python3 herramientas/verificar_dependencias_python.py --raiz <directorio> --json

Codigos: 0 PASS, 1 problemas.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]

REQUISITOS_CI = Path("herramientas") / "requirements-ci.txt"
REQUISITOS_RUNTIME = Path("herramientas") / "requirements.txt"
MANIFIESTO = Path("herramientas") / "requirements-ci.sha256"
WORKFLOW = Path(".github") / "workflows" / "go-backend.yml"

PATRON_PIN = re.compile(r"^(?P<nombre>[A-Za-z0-9][A-Za-z0-9_.-]*)==(?P<version>[0-9][A-Za-z0-9._+!-]*)$")
PATRON_DIGEST = re.compile(r"^(?P<sha256>[0-9a-f]{64})\s+\*?(?P<ruta>herramientas/requirements-ci\.txt)$")

DEPENDENCIAS_OBLIGATORIAS = {"pyyaml", "pip-audit"}


def _lineas_utiles(texto: str) -> list[str]:
    return [
        linea.strip()
        for linea in texto.splitlines()
        if linea.strip() and not linea.lstrip().startswith("#")
    ]


def leer_requisitos(ruta: Path) -> tuple[list[tuple[str, str]], list[str]]:
    """Devuelve [(nombre, version)] y problemas de formato/duplicidad."""
    problemas: list[str] = []
    requisitos: list[tuple[str, str]] = []
    vistos: set[str] = set()
    try:
        texto = ruta.read_text(encoding="utf-8")
    except OSError as exc:
        return [], [f"no se puede leer {ruta}: {exc}"]

    for linea in _lineas_utiles(texto):
        if linea.startswith("-") or "://" in linea or "@" in linea:
            problemas.append(f"{ruta}: opcion o URL no permitida: {linea!r}")
            continue
        if any(caracter in linea for caracter in " \t,;[]'\"<>~*"):
            problemas.append(f"{ruta}: pin no exacto (rango, extra, marcador o comodin): {linea!r}")
            continue
        coincidencia = PATRON_PIN.fullmatch(linea)
        if not coincidencia:
            problemas.append(f"{ruta}: se exige nombre==version exacta: {linea!r}")
            continue
        nombre = coincidencia.group("nombre").lower()
        if nombre in vistos:
            problemas.append(f"{ruta}: dependencia duplicada: {nombre}")
            continue
        vistos.add(nombre)
        requisitos.append((nombre, coincidencia.group("version")))
    return requisitos, problemas


def verificar_workflow(ruta: Path) -> list[str]:
    problemas: list[str] = []
    try:
        texto = ruta.read_text(encoding="utf-8")
    except OSError as exc:
        return [f"no se puede leer {ruta}: {exc}"]

    if "-r herramientas/requirements-ci.txt" not in texto:
        problemas.append(f"{ruta}: no instala desde herramientas/requirements-ci.txt")
    if "python3 -m pip_audit -r herramientas/requirements-ci.txt" not in texto:
        problemas.append(f"{ruta}: no ejecuta pip-audit sobre herramientas/requirements-ci.txt")
    if "--strict" not in texto:
        problemas.append(f"{ruta}: pip-audit debe usar --strict (falla cerrado ante resolucion incompleta)")
    if "--ignore-vuln" in texto:
        problemas.append(f"{ruta}: prohibido --ignore-vuln (una vulnerabilidad no puede silenciarse en linea)")
    if "--no-deps" in texto:
        problemas.append(f"{ruta}: prohibido --no-deps (omitiria dependencias transitivas de la auditoria)")

    for numero, linea in enumerate(texto.splitlines(), start=1):
        limpia = linea.strip()
        if limpia.startswith("#"):
            continue
        if "pip install" in limpia and "pip-audit" in limpia and "requirements-ci.txt" not in limpia:
            problemas.append(
                f"{ruta}:{numero}: pip-audit se instala por una via paralela; debe venir de requirements-ci.txt"
            )
    return problemas


def verificar(raiz: Path = RAIZ) -> dict:
    problemas: list[str] = []

    ruta_ci = raiz / REQUISITOS_CI
    ruta_runtime = raiz / REQUISITOS_RUNTIME
    ruta_manifiesto = raiz / MANIFIESTO
    ruta_workflow = raiz / WORKFLOW

    requisitos_ci, problemas_ci = leer_requisitos(ruta_ci)
    problemas.extend(problemas_ci)
    requisitos_runtime, problemas_runtime = leer_requisitos(ruta_runtime)
    problemas.extend(problemas_runtime)

    mapa_ci = dict(requisitos_ci)
    for nombre, version in requisitos_runtime:
        if nombre not in mapa_ci:
            problemas.append(f"requirements.txt declara {nombre}=={version} y requirements-ci.txt no lo incluye")
        elif mapa_ci[nombre] != version:
            problemas.append(
                f"version divergente para {nombre}: requirements.txt={version} requirements-ci.txt={mapa_ci[nombre]}"
            )

    for obligatoria in sorted(DEPENDENCIAS_OBLIGATORIAS):
        if obligatoria not in mapa_ci:
            problemas.append(f"requirements-ci.txt no fija la dependencia obligatoria {obligatoria}")

    digest_observado = ""
    if ruta_ci.is_file():
        digest_observado = hashlib.sha256(ruta_ci.read_bytes()).hexdigest()
    if not ruta_manifiesto.is_file():
        problemas.append(f"falta el manifiesto {MANIFIESTO}")
    else:
        lineas = _lineas_utiles(ruta_manifiesto.read_text(encoding="utf-8"))
        if len(lineas) != 1:
            problemas.append(f"{MANIFIESTO} debe contener exactamente una linea (contiene {len(lineas)})")
        else:
            coincidencia = PATRON_DIGEST.fullmatch(lineas[0])
            if not coincidencia:
                problemas.append(f"{MANIFIESTO}: formato invalido (se espera '<sha256>  herramientas/requirements-ci.txt')")
            elif coincidencia.group("sha256") != digest_observado:
                problemas.append(
                    "requirements-ci.txt no coincide con su digest: "
                    f"declarado={coincidencia.group('sha256')} observado={digest_observado}"
                )

    problemas.extend(verificar_workflow(ruta_workflow))

    return {
        "resultado": "DEPENDENCIAS_PYTHON_PASS" if not problemas else "DEPENDENCIAS_PYTHON_FAIL",
        "problemas": problemas,
        "dependencias": [{"nombre": nombre, "version": version} for nombre, version in requisitos_ci],
        "runtime": [{"nombre": nombre, "version": version} for nombre, version in requisitos_runtime],
        "requirements_ci_sha256": digest_observado,
        "workflow": str(WORKFLOW).replace("\\", "/"),
        "aws_consultado": False,
        "red_consultada": False,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Dependencias Python fijadas y auditables (H09-1)")
    parser.add_argument("--raiz", default=str(RAIZ))
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    resultado = verificar(Path(args.raiz))
    if args.json:
        print(json.dumps(resultado, ensure_ascii=False, indent=2, sort_keys=True))
    elif resultado["problemas"]:
        print(resultado["resultado"])
        for problema in resultado["problemas"]:
            print(" -", problema)
    else:
        print(
            "DEPENDENCIAS_PYTHON_PASS: "
            f"{len(resultado['dependencias'])} dependencias fijadas; "
            f"sha256={resultado['requirements_ci_sha256']}"
        )
    return 0 if resultado["resultado"] == "DEPENDENCIAS_PYTHON_PASS" else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
