"""Verifica la prueba negativa de Semgrep (RFC-008, ampliada en H09-1).

El job `sast-semgrep` ejecuta las reglas reales contra los fixtures inseguros y
exige que **todas** las reglas propias de cada lenguaje detecten su patron. Si una
regla deja de detectar, este verificador falla: la prueba negativa no puede pasar
por accidente.

Uso:
    python3 herramientas/verificar_fixture_semgrep.py <reporte.json> <codigo_salida>
    python3 herramientas/verificar_fixture_semgrep.py <reporte.json> <codigo_salida> --lenguaje python

Sin `--lenguaje`, el lenguaje se infiere de la extension de los archivos del reporte.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

REGLAS_POR_LENGUAJE: dict[str, tuple[str, ...]] = {
    "go": (
        "nexum-tls-skip-verify",
        "nexum-hash-debil-md5",
        "nexum-hash-debil-sha1",
        "nexum-http-cliente-sin-timeout",
    ),
    "python": (
        "nexum-python-subprocess-shell",
        "nexum-python-eval-exec",
        "nexum-python-yaml-loader-inseguro",
        "nexum-python-requests-sin-timeout",
    ),
}

EXTENSION_POR_LENGUAJE = {"go": ".go", "python": ".py"}

MARCADOR_FIXTURE = {
    "go": "herramientas/semgrep/fixtures/inseguro/",
    # Fuera de `.semgrepignore`: Semgrep aplica ese archivo incluso con ruta
    # explicita, y el escaneo principal lo omite con `--exclude`.
    "python": "herramientas/semgrep/fixtures-python/",
}


def _ids(reporte: dict) -> set[str]:
    encontrados: set[str] = set()
    for resultado in reporte.get("results") or []:
        identificador = str(resultado.get("check_id", ""))
        encontrados.add(identificador.split(".")[-1])
    return encontrados


def _rutas(reporte: dict) -> list[str]:
    return [str(item.get("path", "")).replace("\\", "/") for item in reporte.get("results") or []]


def inferir_lenguaje(rutas: list[str]) -> str | None:
    """Devuelve el lenguaje solo si todas las rutas comparten una extension conocida."""
    extensiones = {Path(ruta).suffix.lower() for ruta in rutas if ruta}
    if extensiones == {".go"}:
        return "go"
    if extensiones == {".py"}:
        return "python"
    return None


def verificar(ruta: Path, codigo: int, lenguaje: str | None = None) -> tuple[bool, list[str]]:
    problemas: list[str] = []

    if lenguaje is not None and lenguaje not in REGLAS_POR_LENGUAJE:
        return False, [f"lenguaje desconocido {lenguaje!r}; validos: {', '.join(sorted(REGLAS_POR_LENGUAJE))}"]

    if codigo != 1:
        problemas.append(
            f"se esperaba codigo de salida 1 (hallazgos con --error) y se obtuvo {codigo}"
        )
    if not ruta.is_file():
        problemas.append(f"no existe el reporte {ruta}")
        return False, problemas

    try:
        reporte = json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        problemas.append(f"reporte ilegible: {exc}")
        return False, problemas

    resultados = reporte.get("results") or []
    if not resultados:
        problemas.append("Semgrep no reporto ningun hallazgo en el fixture inseguro")
        return False, problemas

    rutas = _rutas(reporte)
    if lenguaje is None:
        lenguaje = inferir_lenguaje(rutas)
        if lenguaje is None:
            problemas.append(
                "no se puede inferir el lenguaje del reporte (rutas: "
                + ", ".join(sorted(set(Path(r).suffix for r in rutas)))
                + "); pasar --lenguaje"
            )
            return False, problemas

    esperadas = REGLAS_POR_LENGUAJE[lenguaje]
    marcador = MARCADOR_FIXTURE[lenguaje]
    extension = EXTENSION_POR_LENGUAJE[lenguaje]

    if not any(marcador in ruta for ruta in rutas):
        problemas.append(f"los hallazgos no corresponden al fixture esperado ({marcador})")

    extensiones = {Path(ruta).suffix.lower() for ruta in rutas}
    if extensiones != {extension}:
        problemas.append(
            f"el reporte {lenguaje} contiene extensiones {sorted(extensiones)} y se esperaba solo {extension}"
        )

    detectadas = _ids(reporte)
    faltantes = [regla for regla in esperadas if regla not in detectadas]
    if faltantes:
        problemas.append("reglas que no detectaron su patron: " + ", ".join(faltantes))

    return not problemas, problemas


def main(argv: list[str] | None = None) -> int:
    argumentos = list(sys.argv[1:] if argv is None else argv)
    lenguaje: str | None = None
    if "--lenguaje" in argumentos:
        posicion = argumentos.index("--lenguaje")
        if posicion + 1 >= len(argumentos):
            print("uso: verificar_fixture_semgrep.py <reporte.json> <codigo_salida> [--lenguaje go|python]", file=sys.stderr)
            return 2
        lenguaje = argumentos[posicion + 1]
        del argumentos[posicion : posicion + 2]

    if len(argumentos) != 2:
        print("uso: verificar_fixture_semgrep.py <reporte.json> <codigo_salida> [--lenguaje go|python]", file=sys.stderr)
        return 2
    try:
        codigo = int(argumentos[1])
    except ValueError:
        print(f"codigo de salida no numerico: {argumentos[1]}", file=sys.stderr)
        return 2

    correcto, problemas = verificar(Path(argumentos[0]), codigo, lenguaje)
    if correcto:
        print(f"SEMGREP_FIXTURE_PASS: las reglas {lenguaje or 'inferidas'} detectaron el fixture inseguro.")
        return 0
    for problema in problemas:
        print(f"::error::{problema}")
    return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
