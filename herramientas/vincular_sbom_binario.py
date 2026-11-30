"""Vincula un SBOM SPDX 2.x con el binario ARM64 del mismo run (H09-1).

El SBOM de `syft dir:.` describe el arbol de codigo, pero no contiene el digest del
binario compilado. Este paso anade al SBOM un paquete explicito
`SPDXRef-Package-nexum-backend-binario` cuyo checksum SHA-256 es el del binario
publicado. No inventa firmas: solo declara un hecho verificable (el digest) para que
`preparar_release_h09.py` pueda rechazar un SBOM que no corresponda al binario.

Uso:
    python3 herramientas/vincular_sbom_binario.py sbom.spdx.json --sha256 <64 hex> \\
        --version <sha40 o vX.Y.Z> --salida sbom.spdx.json
    python3 herramientas/vincular_sbom_binario.py sbom.spdx.json --sha256 <64 hex> --verificar

Codigos: 0 correcto, 1 problema, 2 uso invalido.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Mapping

SPDXID = "SPDXRef-Package-nexum-backend-binario"
NOMBRE = "nexum-backend"
PATRON_SHA256 = re.compile(r"^[0-9a-fA-F]{64}$")


class ErrorSbom(Exception):
    """SBOM invalido o sin el vinculo esperado."""


def _validar_digest(sha256_hex: str) -> str:
    limpio = sha256_hex.strip().lower()
    if not PATRON_SHA256.fullmatch(limpio):
        raise ErrorSbom("el digest debe ser SHA-256 de 64 hexadecimales")
    return limpio


def _validar_sbom(datos: Any) -> dict:
    if not isinstance(datos, dict):
        raise ErrorSbom("el SBOM debe ser un objeto JSON")
    spdx = str(datos.get("spdxVersion", ""))
    if not spdx.startswith("SPDX-2"):
        raise ErrorSbom(f"spdxVersion no es SPDX 2.x: {spdx!r}")
    paquetes = datos.get("packages")
    if not isinstance(paquetes, list):
        raise ErrorSbom("el SBOM no contiene una lista 'packages'")
    for paquete in paquetes:
        if not isinstance(paquete, dict):
            raise ErrorSbom("'packages' contiene entradas que no son objetos")
        if paquete.get("SPDXID") == SPDXID and paquete.get("name") != NOMBRE:
            raise ErrorSbom(f"el SPDXID {SPDXID} ya lo usa otro paquete: {paquete.get('name')!r}")
    return datos


def vincular(datos: Any, sha256_hex: str, version: str | None = None) -> dict:
    """Anade (o reemplaza, de forma idempotente) el paquete de vinculo al binario."""
    sbom = _validar_sbom(datos)
    digest = _validar_digest(sha256_hex)
    sbom["packages"] = [p for p in sbom["packages"] if p.get("SPDXID") != SPDXID]
    paquete = {
        "SPDXID": SPDXID,
        "name": NOMBRE,
        "versionInfo": version.strip() if version and version.strip() else "NOASSERTION",
        "downloadLocation": "NOASSERTION",
        "filesAnalyzed": False,
        "checksums": [{"algorithm": "SHA256", "checksumValue": digest}],
        "licenseConcluded": "NOASSERTION",
        "licenseDeclared": "NOASSERTION",
        "copyrightText": "NOASSERTION",
        "primaryPackagePurpose": "APPLICATION",
        "comment": (
            "Vinculo generado por herramientas/vincular_sbom_binario.py: el checksum "
            "SHA256 corresponde al binario linux/arm64 del mismo run de CI."
        ),
    }
    sbom["packages"].append(paquete)
    return sbom


def verificar_vinculo(datos: Any, sha256_hex: str) -> list[str]:
    """Devuelve la lista de problemas (vacia si el SBOM declara el digest del binario)."""
    try:
        sbom = _validar_sbom(datos)
        digest = _validar_digest(sha256_hex)
    except ErrorSbom as exc:
        return [str(exc)]

    for paquete in sbom["packages"]:
        if paquete.get("SPDXID") != SPDXID:
            continue
        checksums = paquete.get("checksums")
        if not isinstance(checksums, list):
            return [f"{SPDXID} no declara checksums"]
        for checksum in checksums:
            if not isinstance(checksum, dict):
                continue
            algoritmo = str(checksum.get("algorithm", "")).upper()
            valor = str(checksum.get("checksumValue", "")).lower()
            if algoritmo == "SHA256" and valor == digest:
                return []
        return [
            f"{SPDXID} no declara el SHA-256 del binario "
            f"(esperado {digest}, declarado {checksums!r})"
        ]
    return [f"falta el paquete de vinculo {SPDXID}"]


def _leer(ruta: Path) -> dict:
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ErrorSbom(f"no se puede leer {ruta}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ErrorSbom(f"{ruta} no es JSON valido: {exc}") from exc
    return _validar_sbom(datos)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Vincula el SBOM con el digest del binario (H09-1)")
    parser.add_argument("sbom", type=Path)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--version", default="")
    parser.add_argument("--salida", type=Path, default=None)
    parser.add_argument("--verificar", action="store_true")
    args = parser.parse_args(argv)

    try:
        if args.verificar:
            problemas = verificar_vinculo(_leer(args.sbom), args.sha256)
            if problemas:
                print("SBOM_BINARIO_FAIL")
                for problema in problemas:
                    print(" -", problema)
                return 1
            print("SBOM_BINARIO_PASS: el SBOM declara el SHA-256 del binario.")
            return 0

        datos = vincular(_leer(args.sbom), args.sha256, args.version)
        salida = args.salida or args.sbom
        salida.write_text(
            json.dumps(datos, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        problemas = verificar_vinculo(datos, args.sha256)
        if problemas:
            print("SBOM_BINARIO_FAIL")
            for problema in problemas:
                print(" -", problema)
            return 1
        print(json.dumps({
            "resultado": "SBOM_BINARIO_PASS",
            "sbom": str(salida),
            "paquete": SPDXID,
            "sha256": _validar_digest(args.sha256),
            "paquetes": len(datos["packages"]),
            "aws_consultado": False,
        }, ensure_ascii=False, sort_keys=True))
        return 0
    except ErrorSbom as exc:
        print(f"SBOM_BINARIO_FAIL: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
