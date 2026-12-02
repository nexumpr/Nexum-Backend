#!/usr/bin/env python3
"""Verifica la configuracion EXACTA del entorno `aws-deploy` (gobierno unipersonal del propietario).

Recibe el JSON de `gh api repos/<owner>/<repo>/environments/aws-deploy` y el JSON de
`gh api repos/<owner>/<repo>/environments/aws-deploy/deployment-branch-policies`.

Condiciones (todas obligatorias; el estado desconocido o ausente falla cerrado):

- unico revisor obligatorio: el propietario `nexumpr` (ID 349666511), tipo User;
- `prevent_self_review` es **false** de forma expresa (el propietario aprueba sus propios
  despliegues: no hay dependencia de terceros);
- `can_admins_bypass` es **false**;
- politica de ramas personalizada (`custom_branch_policies` true, `protected_branches` false)
  con UNA sola politica: la rama `main` de tipo `branch` (sin tags, sin otras ramas).

Esto describe una aprobacion humana UNIPERSONAL: no constituye separacion independiente de
cuatro ojos. El verificador NO exige un segundo revisor y NO acepta uno adicional obligatorio.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ENTORNO = "aws-deploy"
PROPIETARIO_LOGIN = "nexumpr"
PROPIETARIO_ID = 349666511
RAMA_AUTORIZADA = "main"


def _revisores(reglas: list) -> list[dict]:
    salida: list[dict] = []
    for regla in reglas:
        if isinstance(regla, dict) and regla.get("type") == "required_reviewers":
            salida.append(regla)
    return salida


def validar(datos: dict, politicas: dict | None) -> list[str]:
    problemas: list[str] = []
    if datos.get("name") != ENTORNO:
        problemas.append("ENTORNO_DISTINTO")

    reglas = datos.get("protection_rules") or []
    bloques = _revisores(reglas)
    if len(bloques) != 1 or not bloques[0].get("reviewers"):
        problemas.append("SIN_REVISORES_OBLIGATORIOS")
    else:
        bloque = bloques[0]
        revisores = bloque.get("reviewers") or []
        if len(revisores) != 1:
            problemas.append("REVISORES_NO_UNICOS")
        else:
            rev = revisores[0] if isinstance(revisores[0], dict) else {}
            ident = rev.get("reviewer") if isinstance(rev.get("reviewer"), dict) else {}
            if (
                rev.get("type") != "User"
                or ident.get("login") != PROPIETARIO_LOGIN
                or ident.get("id") != PROPIETARIO_ID
            ):
                problemas.append("REVISOR_NO_ES_EL_PROPIETARIO")
        # El atributo debe existir y ser exactamente False (no basta con omitirlo).
        if bloque.get("prevent_self_review") is not False:
            problemas.append("PREVENT_SELF_REVIEW_DEBE_SER_FALSE")

    if datos.get("can_admins_bypass") is not False:
        problemas.append("CAN_ADMINS_BYPASS_DEBE_SER_FALSE")

    politica = datos.get("deployment_branch_policy")
    if not isinstance(politica, dict):
        problemas.append("POLITICA_DE_RAMAS_AUSENTE")
    else:
        if politica.get("custom_branch_policies") is not True:
            problemas.append("POLITICA_RAMAS_NO_PERSONALIZADA")
        if politica.get("protected_branches") is not False:
            problemas.append("PROTECTED_BRANCHES_DEBE_SER_FALSE")

    if not isinstance(politicas, dict):
        problemas.append("POLITICAS_DE_RAMAS_ILEGIBLES")
    else:
        lista = politicas.get("branch_policies")
        if not isinstance(lista, list):
            problemas.append("POLITICAS_DE_RAMAS_ILEGIBLES")
        else:
            pares = [(p.get("name"), p.get("type")) for p in lista if isinstance(p, dict)]
            if pares != [(RAMA_AUTORIZADA, "branch")]:
                problemas.append("RAMAS_AUTORIZADAS_DISTINTAS_DE_MAIN")
            if any(tipo != "branch" for _, tipo in pares):
                problemas.append("POLITICA_DE_TAG_NO_PERMITIDA")
    return problemas


def _cargar(ruta: Path, etiqueta: str) -> dict | None:
    if not ruta.is_file():
        print(f"ENTORNO_PROTEGIDO_FAIL: no existe el JSON de {etiqueta}")
        return None
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print(f"ENTORNO_PROTEGIDO_FAIL: JSON de {etiqueta} invalido: {exc}")
        return None
    if not isinstance(datos, dict):
        print(f"ENTORNO_PROTEGIDO_FAIL: el JSON de {etiqueta} no es un objeto")
        return None
    return datos


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("uso: verificar_entorno_protegido.py <entorno.json> <politicas-ramas.json>")
        return 2
    datos = _cargar(Path(argv[1]), "entorno")
    politicas = _cargar(Path(argv[2]), "politicas de ramas")
    if datos is None or politicas is None:
        return 1
    problemas = validar(datos, politicas)
    if problemas:
        print("ENTORNO_PROTEGIDO_FAIL")
        for problema in problemas:
            print(" -", problema)
        return 1
    print(
        "ENTORNO_PROTEGIDO_PASS: aws-deploy con revisor unico nexumpr, prevent_self_review=false, "
        "can_admins_bypass=false y solo la rama main (aprobacion humana unipersonal)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
