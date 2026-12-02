#!/usr/bin/env python3
"""Verifica los claims REALES de un token OIDC de GitHub Actions antes de acreditar autenticacion.

El token se lee por la entrada estandar (nunca por argv) y NUNCA se imprime. Solo se decodifica el
payload para comparar claims con valores exactos; la firma la valida AWS STS al asumir el rol, no
este script. Una coincidencia aqui no sustituye a la validacion de STS: es una comprobacion previa
de que el contexto (repositorio, IDs inmutables, environment, rama, workflow) es el esperado.

Uso:
    printf '%s' "$TOKEN" | verificar_claims_oidc.py --environment aws-oidc-prueba
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
import time

EMISOR = "https://token.actions.githubusercontent.com"
AUDIENCIA = "sts.amazonaws.com"
REPOSITORIO = "nexumpr/Nexum-Backend"
OWNER_ID = "349666511"
REPO_ID = "1447636433"
RAMA = "refs/heads/main"
PREFIJO_SUB = f"repo:nexumpr@{OWNER_ID}/Nexum-Backend@{REPO_ID}"


def decodificar_payload(token: str) -> dict:
    partes = token.strip().split(".")
    if len(partes) != 3 or not all(partes):
        raise ValueError("TOKEN_MALFORMADO")
    relleno = "=" * (-len(partes[1]) % 4)
    try:
        crudo = base64.urlsafe_b64decode(partes[1] + relleno)
        datos = json.loads(crudo)
    except (ValueError, json.JSONDecodeError) as exc:
        raise ValueError("PAYLOAD_ILEGIBLE") from exc
    if not isinstance(datos, dict):
        raise ValueError("PAYLOAD_NO_ES_OBJETO")
    return datos


def verificar(claims: dict, environment: str, workflow: str, ahora: float | None = None) -> list[str]:
    problemas: list[str] = []
    esperado_sub = f"{PREFIJO_SUB}:environment:{environment}"

    def igual(nombre: str, valor_esperado: str, codigo: str) -> None:
        if str(claims.get(nombre)) != valor_esperado:
            problemas.append(codigo)

    igual("iss", EMISOR, "ISS_DISTINTO")
    aud = claims.get("aud")
    if aud != AUDIENCIA and aud != [AUDIENCIA]:
        problemas.append("AUD_DISTINTA")
    igual("sub", esperado_sub, "SUB_DISTINTO")
    igual("repository", REPOSITORIO, "REPOSITORIO_DISTINTO")
    igual("repository_id", REPO_ID, "REPOSITORY_ID_DISTINTO")
    igual("repository_owner_id", OWNER_ID, "OWNER_ID_DISTINTO")
    igual("environment", environment, "ENVIRONMENT_DISTINTO")
    igual("ref", RAMA, "REF_NO_ES_MAIN")
    igual("ref_type", "branch", "REF_TYPE_NO_ES_BRANCH")
    igual("event_name", "workflow_dispatch", "EVENTO_NO_ES_WORKFLOW_DISPATCH")
    jwr = str(claims.get("job_workflow_ref", ""))
    if not jwr.startswith(f"{REPOSITORIO}/.github/workflows/{workflow}@{RAMA}"):
        problemas.append("JOB_WORKFLOW_REF_DISTINTO")
    exp = claims.get("exp")
    if not isinstance(exp, (int, float)) or exp <= (time.time() if ahora is None else ahora):
        problemas.append("TOKEN_EXPIRADO_O_SIN_EXP")
    return problemas


def resumen_publico(claims: dict) -> dict:
    """Claims no sensibles para el registro (sin el token ni identificadores de ejecucion)."""
    campos = ("iss", "aud", "sub", "repository", "repository_id", "repository_owner_id", "environment",
              "ref", "ref_type", "event_name", "job_workflow_ref")
    return {c: claims.get(c) for c in campos}


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--environment", required=True)
    parser.add_argument("--workflow", required=True, help="nombre del archivo de workflow esperado")
    args = parser.parse_args(argv[1:])
    token = sys.stdin.read()
    try:
        claims = decodificar_payload(token)
    except ValueError as exc:
        print(f"CLAIMS_OIDC_FAIL: {exc}")
        return 1
    problemas = verificar(claims, args.environment, args.workflow)
    print(json.dumps(resumen_publico(claims), ensure_ascii=False))
    if problemas:
        print("CLAIMS_OIDC_FAIL")
        for problema in problemas:
            print(" -", problema)
        return 1
    print("CLAIMS_OIDC_PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
