#!/usr/bin/env python3
"""Sondea con lecturas GET los permisos efectivos de GITHUB_TOKEN (Q31-E3, B6).

Solo GET. Registra el codigo HTTP por sonda y, si fue 200, un conteo no sensible. NUNCA imprime el
token ni cuerpos de respuesta. NO relaja verificaciones ante 401/403/404: los informa como resultado
(DENEGADO / NO_ENCONTRADO) para que el propietario sepa que puede hacer el token en un workflow.

Uso (el token llega por entorno, nunca por argv):
    GITHUB_TOKEN=... sondear_permisos_token.py --repo nexumpr/Nexum-Backend --digest <sha256> [--salida f.json]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request

API = "https://api.github.com"
PATRON_REPO = re.compile(r"^(?!\.+/)[A-Za-z0-9_.-]+/(?!\.+$)[A-Za-z0-9_.-]+$")
PATRON_DIGEST = re.compile(r"^[0-9a-f]{64}$")

# (nombre, ruta con {repo} y {digest}); `artifacts_del_run` depende del run hallado por `runs_go_backend`.
SONDAS = (
    ("environment_despliegue", "/repos/{repo}/environments/aws-deploy"),
    ("politicas_rama_despliegue", "/repos/{repo}/environments/aws-deploy/deployment-branch-policies"),
    ("runs_go_backend", "/repos/{repo}/actions/workflows/go-backend.yml/runs?per_page=1&branch=main"),
    ("artifacts_del_run", "/repos/{repo}/actions/runs/{run_id}/artifacts?per_page=5"),
    ("atestaciones_binario", "/repos/{repo}/attestations/sha256:{digest}"),
)


def _get(url: str, token: str, timeout: float = 20.0) -> tuple[int, bytes]:
    peticion = urllib.request.Request(  # noqa: S310 - URL fija de api.github.com
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "nexum-sondeo-permisos",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(peticion, timeout=timeout) as r:  # noqa: S310
            return r.status, r.read()
    except urllib.error.HTTPError as exc:
        return exc.code, b""
    except (urllib.error.URLError, TimeoutError, OSError):
        return 0, b""


def clasificar(status: int) -> str:
    if 200 <= status < 300:
        return "OK"
    if status in (401, 403):
        return "DENEGADO"
    if status == 404:
        return "NO_ENCONTRADO"
    if status == 0:
        return "ERROR_DE_RED"
    return "OTRO"


def _conteo(cuerpo: bytes) -> int | None:
    try:
        datos = json.loads(cuerpo)
    except (ValueError, TypeError):
        return None
    if isinstance(datos, dict):
        for clave in ("total_count", "attestations", "branch_policies", "workflow_runs", "artifacts"):
            valor = datos.get(clave)
            if isinstance(valor, int) and not isinstance(valor, bool):
                return valor
            if isinstance(valor, list):
                return len(valor)
    return None


def _id_run(cuerpo: bytes) -> int | None:
    try:
        runs = json.loads(cuerpo).get("workflow_runs")
        run_id = runs[0].get("id")
    except (ValueError, TypeError, AttributeError, IndexError):
        return None
    return run_id if isinstance(run_id, int) and not isinstance(run_id, bool) else None


def sondear(repo: str, token: str, digest: str, get=_get) -> list[dict]:
    if not PATRON_REPO.fullmatch(repo):
        raise ValueError("REPO_INVALIDO")
    if not PATRON_DIGEST.fullmatch(digest):
        raise ValueError("DIGEST_INVALIDO")
    if not token:
        raise ValueError("SIN_TOKEN")
    resultados: list[dict] = []
    run_id: int | None = None
    for nombre, plantilla in SONDAS:
        if "{run_id}" in plantilla and run_id is None:
            resultados.append({"sonda": nombre, "http_status": None, "resultado": "OMITIDA_SIN_RUN"})
            continue
        ruta = plantilla.format(repo=repo, digest=digest, run_id=run_id)
        estado, cuerpo = get(API + ruta, token)
        entrada = {"sonda": nombre, "http_status": estado, "resultado": clasificar(estado)}
        if entrada["resultado"] == "OK":
            conteo = _conteo(cuerpo)
            if conteo is not None:
                entrada["conteo"] = conteo
            if nombre == "runs_go_backend":
                run_id = _id_run(cuerpo)
        resultados.append(entrada)
    return resultados


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--digest", required=True, help="sha256 hexadecimal del binario de la release")
    parser.add_argument("--salida", help="archivo JSON de evidencia sanitizada")
    args = parser.parse_args(argv[1:])
    try:
        resultados = sondear(args.repo, os.environ.get("GITHUB_TOKEN", ""), args.digest)
    except ValueError as exc:
        print(f"SONDEO_FAIL: {exc}")
        return 1
    informe = {"sondeos": resultados, "nota": "solo GET; sin tokens ni cuerpos; DENEGADO se informa, no se elude"}
    texto = json.dumps(informe, ensure_ascii=False, indent=2)
    print(texto)
    if args.salida:
        with open(args.salida, "w", encoding="utf-8") as f:
            f.write(texto)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
