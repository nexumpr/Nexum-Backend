#!/usr/bin/env python3
"""Verifica la identidad AWS efectiva (salida de `aws sts get-caller-identity`) de un rol asumido por OIDC.

Exige cuenta exacta, rol asumido exacto (no un usuario IAM ni otro rol) y prefijo de sesion esperado.
Solo imprime campos no sensibles.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path


def verificar(datos: dict, cuenta: str, rol: str, prefijo_sesion: str) -> list[str]:
    problemas: list[str] = []
    if datos.get("Account") != cuenta:
        problemas.append("CUENTA_DISTINTA")
    arn = str(datos.get("Arn", ""))
    patron = rf"^arn:aws:sts::{re.escape(cuenta)}:assumed-role/{re.escape(rol)}/(.+)$"
    coincide = re.match(patron, arn)
    if not coincide:
        problemas.append("ROL_ASUMIDO_DISTINTO")
    elif not coincide.group(1).startswith(prefijo_sesion):
        problemas.append("SESION_CON_PREFIJO_INESPERADO")
    return problemas


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("identidad_json", type=Path)
    parser.add_argument("--cuenta", required=True)
    parser.add_argument("--rol", required=True, help="nombre del rol (sin ruta ni ARN)")
    parser.add_argument("--prefijo-sesion", default="")
    args = parser.parse_args(argv[1:])
    try:
        datos = json.loads(args.identidad_json.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        print("IDENTIDAD_AWS_FAIL: JSON ilegible")
        return 1
    if not isinstance(datos, dict):
        print("IDENTIDAD_AWS_FAIL: JSON no es un objeto")
        return 1
    problemas = verificar(datos, args.cuenta, args.rol, args.prefijo_sesion)
    if problemas:
        print("IDENTIDAD_AWS_FAIL")
        for problema in problemas:
            print(" -", problema)
        return 1
    print(f"IDENTIDAD_AWS_PASS: cuenta {args.cuenta}, rol asumido {args.rol}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
