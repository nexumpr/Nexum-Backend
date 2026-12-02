"""Verifica la cadena de suministro de los workflows de GitHub Actions (H09-1).

Comprueba, sin red y sin ejecutar Actions:

- cada `uses:` de `.github/workflows/*.yml` esta fijado a un SHA de 40 hex;
- no se reintroducen acciones por tag, rama, `latest` ni `docker://`;
- las acciones locales `./...` existen en el repositorio;
- cada workflow declara `permissions:` y ningun permiso de escritura global;
- los permisos de escritura a nivel de job estan en una allowlist explicita con
  justificacion (atestacion SLSA y OIDC del CD);
- no se usa `pull_request_target`;
- cada `actions/checkout` desactiva `persist-credentials` para no dejar el token
  en la configuracion de git del runner.

Uso:
    python3 herramientas/verificar_cadena_suministro_ci.py
    python3 herramientas/verificar_cadena_suministro_ci.py --json
    python3 herramientas/verificar_cadena_suministro_ci.py --raiz <repo> --directorio <workflows> --json

Codigos: 0 PASS, 1 problemas.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import yaml

RAIZ = Path(__file__).resolve().parents[1]

PATRON_ACCION_FIJADA = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*@[0-9a-f]{40}$")
PATRON_SHA40 = re.compile(r"^[0-9a-f]{40}$")
PATRON_USES = re.compile(r"(?m)^\s*(?:-\s+)?uses:\s*([^\s#]+)")
PATRON_LOCAL = re.compile(r"^\./[A-Za-z0-9_.\-/]+$")

CLAVES_PERMISO = {
    "actions",
    "attestations",
    "checks",
    "contents",
    "deployments",
    "discussions",
    "id-token",
    "issues",
    "models",
    "packages",
    "pages",
    "pull-requests",
    "repository-projects",
    "security-events",
    "statuses",
}

# Escrituras permitidas: (workflow, job, permiso) -> justificacion. Cualquier otra
# escritura, o una escritura global, es un fallo. No hay allowlist de acciones sin
# SHA: una accion nueva debe fijarse por commit, sin excepciones.
ESCRITURAS_PERMITIDAS: dict[tuple[str, str, str], str] = {
    ("go-backend.yml", "calidad", "id-token"): "Atestacion SLSA del binario ARM64 (RFC-008)",
    ("go-backend.yml", "calidad", "attestations"): "Atestacion SLSA del binario ARM64 (RFC-008)",
    ("go-backend.yml", "cadena-suministro", "id-token"): "Atestacion SLSA del SBOM (RFC-008)",
    ("go-backend.yml", "cadena-suministro", "attestations"): "Atestacion SLSA del SBOM (RFC-008)",
    ("cd-backend.yml", "despliegue", "id-token"): "OIDC efimero para el despliegue manual (I-090)",
    ("cd-oidc-prueba.yml", "oidc", "id-token"): "OIDC efimero para la prueba de autenticacion de solo lectura (Q31-E2)",
}

ACCIONES_SIN_SHA_PERMITIDAS: dict[str, str] = {}


def _workflows(directorio: Path) -> list[Path]:
    return sorted(
        [ruta for ruta in directorio.glob("*.yml") if ruta.is_file()]
        + [ruta for ruta in directorio.glob("*.yaml") if ruta.is_file()]
    )


def _normalizar(valor: str) -> str:
    return valor.strip().strip("'\"")


def verificar_uses(archivo: str, texto: str, raiz: Path) -> tuple[list[str], int]:
    problemas: list[str] = []
    total = 0
    for valor_crudo in PATRON_USES.findall(texto):
        total += 1
        valor = _normalizar(valor_crudo)
        if not valor:
            problemas.append(f"{archivo}: uses vacio")
            continue
        if valor.startswith("docker://"):
            problemas.append(f"{archivo}: docker:// no permitido ({valor})")
            continue
        if valor.startswith("./"):
            if not PATRON_LOCAL.fullmatch(valor):
                problemas.append(f"{archivo}: ruta de accion local invalida ({valor})")
                continue
            if not (raiz / valor).exists():
                problemas.append(f"{archivo}: accion local inexistente ({valor})")
            continue
        if "@" not in valor:
            problemas.append(f"{archivo}: accion sin ref ({valor})")
            continue
        accion, ref = valor.rsplit("@", 1)
        if not PATRON_ACCION_FIJADA.fullmatch(valor):
            permitida = ACCIONES_SIN_SHA_PERMITIDAS.get(valor)
            if permitida:
                continue
            if not PATRON_SHA40.fullmatch(ref):
                problemas.append(
                    f"{archivo}: accion no fijada a SHA40 ({valor}); se exige <owner>/<repo>@<40 hex>"
                )
            else:
                problemas.append(f"{archivo}: nombre de accion invalido ({accion})")
    return problemas, total


def _validar_bloque_permisos(
    archivo: str, job: str, bloque: object, problemas: list[str]
) -> list[tuple[str, str]]:
    escrituras: list[tuple[str, str]] = []
    if isinstance(bloque, str):
        problemas.append(f"{archivo}: {job}: permissions debe ser un mapa, no {bloque!r}")
        return escrituras
    if not isinstance(bloque, dict):
        problemas.append(f"{archivo}: {job}: permissions debe ser un mapa")
        return escrituras
    for clave, valor in bloque.items():
        clave_texto = str(clave)
        valor_texto = str(valor)
        if clave_texto not in CLAVES_PERMISO:
            problemas.append(f"{archivo}: {job}: permiso desconocido '{clave_texto}'")
            continue
        if valor_texto not in {"read", "write", "none"}:
            problemas.append(
                f"{archivo}: {job}: valor de permiso no reconocido '{clave_texto}: {valor_texto}'"
            )
            continue
        if valor_texto == "write":
            if job == "top":
                problemas.append(f"{archivo}: permission de escritura global '{clave_texto}: write'")
            else:
                justificacion = ESCRITURAS_PERMITIDAS.get((archivo, job, clave_texto))
                if not justificacion:
                    problemas.append(
                        f"{archivo}: {job}: permiso de escritura no autorizado '{clave_texto}: write'"
                    )
                else:
                    escrituras.append((f"{archivo}:{job}", clave_texto))
    return escrituras


def verificar_checkout(archivo: str, datos: dict, problemas: list[str]) -> int:
    total = 0
    jobs = datos.get("jobs")
    if not isinstance(jobs, dict):
        return 0
    for job, contenido in jobs.items():
        if not isinstance(contenido, dict):
            continue
        for paso in contenido.get("steps") or []:
            if not isinstance(paso, dict):
                continue
            uses = str(paso.get("uses", ""))
            if not uses.startswith("actions/checkout@"):
                continue
            total += 1
            con = paso.get("with")
            if not isinstance(con, dict):
                problemas.append(f"{archivo}: {job}: actions/checkout sin 'with: persist-credentials: false'")
                continue
            valor = con.get("persist-credentials")
            if valor is not False and str(valor).strip().lower() != "false":
                problemas.append(
                    f"{archivo}: {job}: actions/checkout no desactiva persist-credentials (valor={valor!r})"
                )
    return total


def verificar_workflow(ruta: Path, raiz: Path, archivo: str) -> tuple[list[str], dict]:
    problemas: list[str] = []
    try:
        texto = ruta.read_text(encoding="utf-8")
    except OSError as exc:
        return [f"{archivo}: no se puede leer: {exc}"], {}

    problemas_uses, total_uses = verificar_uses(archivo, texto, raiz)
    problemas.extend(problemas_uses)

    try:
        datos = yaml.safe_load(texto)
    except yaml.YAMLError as exc:
        return problemas + [f"{archivo}: YAML invalido: {exc}"], {"uses": total_uses}
    if not isinstance(datos, dict):
        return problemas + [f"{archivo}: el workflow no es un mapa YAML"], {"uses": total_uses}

    disparadores = datos.get("on", datos.get(True))
    if isinstance(disparadores, dict) and "pull_request_target" in disparadores:
        problemas.append(f"{archivo}: pull_request_target no permitido (ejecuta codigo con secretos)")

    if "permissions" not in datos:
        problemas.append(f"{archivo}: falta el bloque permissions de nivel superior")
        escrituras: list[tuple[str, str]] = []
    else:
        escrituras = _validar_bloque_permisos(archivo, "top", datos.get("permissions"), problemas)

    jobs = datos.get("jobs")
    if not isinstance(jobs, dict) or not jobs:
        problemas.append(f"{archivo}: no declara jobs")
        jobs = {}
    for job, contenido in jobs.items():
        if not isinstance(contenido, dict):
            problemas.append(f"{archivo}: job '{job}' malformado")
            continue
        if "permissions" in contenido:
            escrituras.extend(
                _validar_bloque_permisos(archivo, str(job), contenido.get("permissions"), problemas)
            )

    checkouts = verificar_checkout(archivo, datos, problemas)

    return problemas, {
        "uses": total_uses,
        "jobs": len(jobs),
        "checkouts": checkouts,
        "escrituras_permitidas": [f"{origen}:{permiso}" for origen, permiso in escrituras],
    }


def verificar(raiz: Path = RAIZ, directorio: Path | None = None) -> dict:
    workflows_dir = directorio if directorio is not None else raiz / ".github" / "workflows"
    problemas: list[str] = []
    detalle: dict[str, dict] = {}

    if not workflows_dir.is_dir():
        problemas.append(f"no existe el directorio de workflows {workflows_dir}")
        archivos: list[Path] = []
    else:
        archivos = _workflows(workflows_dir)
        if not archivos:
            problemas.append(f"no hay workflows en {workflows_dir}")

    for ruta in archivos:
        archivo = ruta.name
        encontrados, datos = verificar_workflow(ruta, raiz, archivo)
        problemas.extend(encontrados)
        detalle[archivo] = datos

    return {
        "resultado": "CADENA_SUMINISTRO_CI_PASS" if not problemas else "CADENA_SUMINISTRO_CI_FAIL",
        "problemas": problemas,
        "workflows": detalle,
        "total_workflows": len(archivos),
        "total_uses": sum(int(datos.get("uses", 0)) for datos in detalle.values()),
        "aws_consultado": False,
        "red_consultada": False,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Cadena de suministro de workflows (H09-1)")
    parser.add_argument("--raiz", default=str(RAIZ))
    parser.add_argument("--directorio", default=None)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    raiz = Path(args.raiz)
    directorio = Path(args.directorio) if args.directorio else None
    resultado = verificar(raiz, directorio)

    if args.json:
        print(json.dumps(resultado, ensure_ascii=False, indent=2, sort_keys=True))
    elif resultado["problemas"]:
        print(resultado["resultado"])
        for problema in resultado["problemas"]:
            print(" -", problema)
    else:
        print(
            "CADENA_SUMINISTRO_CI_PASS: "
            f"{resultado['total_workflows']} workflows, {resultado['total_uses']} acciones fijadas a SHA40"
        )
    return 0 if resultado["resultado"] == "CADENA_SUMINISTRO_CI_PASS" else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
