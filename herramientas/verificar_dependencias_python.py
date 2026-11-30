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
import shlex
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]

REQUISITOS_CI = Path("herramientas") / "requirements-ci.txt"
REQUISITOS_RUNTIME = Path("herramientas") / "requirements.txt"
MANIFIESTO = Path("herramientas") / "requirements-ci.sha256"
WORKFLOW = Path(".github") / "workflows" / "go-backend.yml"
WORKFLOWS = Path(".github") / "workflows"

PATRON_PIN = re.compile(r"^(?P<nombre>[A-Za-z0-9][A-Za-z0-9_.-]*)==(?P<version>[0-9][A-Za-z0-9._+!-]*)$")
PATRON_DIGEST = re.compile(r"^(?P<sha256>[0-9a-f]{64})\s+\*?(?P<ruta>herramientas/requirements-ci\.txt)$")
PATRON_INSTALACION = re.compile(r"(?:^|[\s;&|])pip\s+install\s+(?P<args>.+)$")
PATRON_MODULO_INSTALACION = re.compile(r"python3?\s+-m\s+pip\s+install\s+(?P<args>.+)$")

DEPENDENCIAS_OBLIGATORIAS = {"pyyaml", "pip-audit"}
REQUISITOS_PERMITIDOS = {
    "herramientas/requirements-ci.txt",
    "herramientas/requirements.txt",
}
BANDERAS_PERMITIDAS = {
    "--disable-pip-version-check",
    "--no-cache-dir",
    "--quiet",
    "-q",
    "--require-hashes",
    "--no-input",
    "--progress-bar",
    "off",
    "auto",
    "on",
}
BANDERAS_PROHIBIDAS = {
    "--upgrade",
    "-U",
    "--pre",
    "--force-reinstall",
    "-e",
    "--editable",
    "--no-deps",
    "--index-url",
    "-i",
    "--extra-index-url",
    "--trusted-host",
    "--find-links",
    "-f",
    "--no-binary",
    "--only-binary",
}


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


def _lineas_encadenadas(texto: str) -> list[tuple[int, str]]:
    """Une lineas con continuacion de shell (`\\`) conservando el numero inicial."""
    salida: list[tuple[int, str]] = []
    acumulado = ""
    inicio = 0
    for numero, linea in enumerate(texto.splitlines(), start=1):
        if acumulado:
            acumulado += " " + linea.strip()
        else:
            acumulado = linea
            inicio = numero
        if acumulado.rstrip().endswith("\\"):
            acumulado = acumulado.rstrip()[:-1]
            continue
        salida.append((inicio, acumulado))
        acumulado = ""
    if acumulado:
        salida.append((inicio, acumulado))
    return salida


def _una_instalacion(archivo: str, numero: int, argumentos: str) -> tuple[list[tuple[str, str]], list[str]]:
    """Valida una invocacion `pip install`; devuelve pines exactos y problemas."""
    problemas: list[str] = []
    pines: list[tuple[str, str]] = []
    try:
        tokens = shlex.split(argumentos, posix=True)
    except ValueError:
        return [], [f"{archivo}:{numero}: no se puede tokenizar `pip install {argumentos.strip()}`"]

    indice = 0
    while indice < len(tokens):
        token = tokens[indice]
        if token in ("-r", "--requirement"):
            indice += 1
            if indice >= len(tokens):
                problemas.append(f"{archivo}:{numero}: -r sin archivo de requisitos")
                break
            ruta = tokens[indice].replace("\\", "/")
            if ruta not in REQUISITOS_PERMITIDOS:
                problemas.append(
                    f"{archivo}:{numero}: instala desde {ruta!r}; solo se admiten "
                    + ", ".join(sorted(REQUISITOS_PERMITIDOS))
                )
            indice += 1
            continue
        if token.startswith("-"):
            if token in BANDERAS_PROHIBIDAS:
                problemas.append(f"{archivo}:{numero}: opcion de pip prohibida {token}")
            elif token not in BANDERAS_PERMITIDAS:
                problemas.append(f"{archivo}:{numero}: opcion de pip no reconocida {token}")
            indice += 1
            continue
        if "://" in token or "@" in token or "[" in token:
            problemas.append(f"{archivo}:{numero}: dependencia por URL, ruta VCS o extra: {token!r}")
            indice += 1
            continue
        coincidencia = PATRON_PIN.fullmatch(token)
        if not coincidencia:
            problemas.append(
                f"{archivo}:{numero}: dependencia sin pin exacto nombre==version: {token!r}"
            )
            indice += 1
            continue
        pines.append((coincidencia.group("nombre").lower(), coincidencia.group("version")))
        indice += 1
    return pines, problemas


def verificar_instalaciones(raiz: Path) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Valida TODAS las invocaciones `pip install` de los workflows.

    Devuelve (pines ad hoc, problemas). Los pines ad hoc deben ser exactos y no
    pueden contradecir `requirements-ci.txt` ni entre workflows.
    """
    problemas: list[str] = []
    pines: list[tuple[str, str, str]] = []
    directorio = raiz / WORKFLOWS
    if not directorio.is_dir():
        return [], [f"no existe el directorio de workflows {WORKFLOWS}"]
    for ruta in sorted(list(directorio.glob("*.yml")) + list(directorio.glob("*.yaml"))):
        try:
            texto = ruta.read_text(encoding="utf-8")
        except OSError as exc:
            problemas.append(f"no se puede leer {ruta}: {exc}")
            continue
        for numero, linea in _lineas_encadenadas(texto):
            if "pip_audit" in linea or "pip-audit" in linea:
                continue
            coincidencia = PATRON_MODULO_INSTALACION.search(linea) or PATRON_INSTALACION.search(linea)
            if not coincidencia:
                continue
            encontrados, encontrados_problemas = _una_instalacion(
                ruta.name, numero, coincidencia.group("args")
            )
            problemas.extend(encontrados_problemas)
            for nombre, version in encontrados:
                pines.append((ruta.name, nombre, version))
    return pines, problemas


def _validar_pines_ad_hoc(
    pines: list[tuple[str, str, str]], mapa_ci: dict[str, str]
) -> list[str]:
    problemas: list[str] = []
    vistos: dict[str, tuple[str, str]] = {}
    for archivo, nombre, version in pines:
        if nombre in mapa_ci and mapa_ci[nombre] != version:
            problemas.append(
                f"{archivo}: {nombre}=={version} contradice requirements-ci.txt "
                f"({nombre}=={mapa_ci[nombre]})"
            )
        anterior = vistos.get(nombre)
        if anterior and anterior[1] != version:
            problemas.append(
                f"{archivo}: {nombre} se instala como {version} y como {anterior[1]} en {anterior[0]}"
            )
        else:
            vistos[nombre] = (archivo, version)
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

    pines_ad_hoc, problemas_instalaciones = verificar_instalaciones(raiz)
    problemas.extend(problemas_instalaciones)
    problemas.extend(_validar_pines_ad_hoc(pines_ad_hoc, mapa_ci))

    return {
        "resultado": "DEPENDENCIAS_PYTHON_PASS" if not problemas else "DEPENDENCIAS_PYTHON_FAIL",
        "problemas": problemas,
        "dependencias": [{"nombre": nombre, "version": version} for nombre, version in requisitos_ci],
        "runtime": [{"nombre": nombre, "version": version} for nombre, version in requisitos_runtime],
        "pines_ad_hoc": [
            {"workflow": archivo, "nombre": nombre, "version": version}
            for archivo, nombre, version in pines_ad_hoc
        ],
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
