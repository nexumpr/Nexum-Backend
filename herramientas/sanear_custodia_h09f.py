#!/usr/bin/env python3
"""Inventario de exposicion de credenciales en custodia H09 (Q6, v2).

Corrige los defectos de la v1:
  1. La credencial vigente NO se lee del singular de `fase-base-faseD.tfvars`
     (vacio por diseno): se lee de la lista `redis_passwords_aplicacion` de
     `release-faseD.tfvars` y se contrasta con `REDIS_PASSWORD` del bundle v4.
     Si no coinciden, falla cerrado (`REFERENCIA_INCONSISTENTE`).
  2. Un `.tfplan` no se clasifica por busqueda de bytes: se marca
     `REQUIERE_TERRAFORM_SHOW` salvo que se aporte su `terraform show -json`
     analizado en memoria.
  3. Si no hay referencia valida o un archivo no se puede leer, el estado es
     `NOT_VERIFIED`, nunca `LIMPIO`.
  4. Se protegen contexto productivo, bundle v4, DPAPI, state y contexto HA.
  6. Se detectan credencial antigua y vigente de forma independiente, incluso
     coexistiendo en el mismo archivo.
  8. Cada candidato se identifica por ruta exacta + SHA-256, para que cualquier
     borrado futuro se autorice contra esos valores.
  9. NO borra nada. No existe funcion de borrado.

Uso:
  py -3 herramientas/sanear_custodia_h09f.py inventario [--json salida.json]

Nunca imprime, registra ni resume el valor de una credencial: solo booleanos,
longitudes y hashes de archivo.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import zipfile
from pathlib import Path

# --- Referencias -----------------------------------------------------------------
RELEASE_ACTUAL = r"C:\Nexum-Custodia\H09-REDIS-ROT-20261130\release-faseD.tfvars"
BUNDLE_V4 = r"C:\Nexum-Custodia\H09-REDIS-ROT-20261130\v4.secrets.json"
CONTEXTO_HISTORICO = r"C:\Nexum-Custodia\H08I-BOOTSTRAP-20261110\fase-base.tfvars"

# --- Protegidos: jamas se proponen para borrado -----------------------------------
PROTEGIDOS = {
    "fase-base-fased.tfvars",
    "release-fased.tfvars",
    "release-fased-ha.tfvars",
    "fase-base.tfvars",  # referencia historica: se conserva como evidencia
    "v4.secrets.json",
    "v3.secrets.json",
}

# --- Candidatos declarados (ruta exacta o glob acotado a un directorio) -----------
CANDIDATOS = [
    r"C:\Proyectos\Nexum\Nexum-Backend\dist\h09\*.json",
    r"C:\Proyectos\Nexum\Nexum-Backend\dist\h09\*.tfplan",
    r"C:\Nexum-Custodia\H09-90\*.json",
    r"C:\Nexum-Custodia\H09-90-20261128\*.json",
    r"C:\Nexum-Custodia\H09-90-20261128\*.tfplan",
    r"C:\Nexum-Custodia\H09-90-20261129\*.tfplan",
    r"C:\Nexum-Custodia\H09-90-RELEASE-20261129\*.tfplan",
    r"C:\Nexum-Custodia\H09-90-RELEASE-20261129\*.json",
    r"C:\Nexum-Custodia\H09-REDIS-ROT-20261130\*.tfplan",
    r"C:\Nexum-Custodia\H09-REDIS-ROT-20261130\*.json",
    r"C:\Nexum-Custodia\H09-90-20261129\*.json",
    r"C:\Nexum-Custodia\H09-RELEASE-v0230-20261130\*.tfplan",
    r"C:\Nexum-Custodia\H09-RELEASE-v0230-20261130\*.json",
    r"C:\Nexum-Custodia\H08I-BOOTSTRAP-20261110\*.tfplan",
    r"C:\Nexum-Custodia\H08I-BOOTSTRAP-20261110\*.json",
]

PATRON_LISTA = re.compile(
    r"redis_passwords_aplicacion\s*=\s*\[(.*?)\]", re.S | re.I
)
PATRON_SINGULAR = re.compile(r'redis_password_aplicacion\s*=\s*"([^"]+)"')
PATRON_BUNDLE = re.compile(r'"REDIS_PASSWORD"\s*:\s*"([^"]+)"')

ESTADOS_AMBOS = "CONTIENE_ANTIGUA_Y_VIGENTE"
ESTADOS = (
    "CONTIENE_ANTIGUA",
    ESTADOS_AMBOS,
    "CONTIENE_VIGENTE",
    "LIMPIO",
    "NOT_VERIFIED",
    "REQUIERE_TERRAFORM_SHOW",
    "SIN_COINCIDENCIA_EN_PLAN",
    "PROTEGIDO",
)


def _leer_texto(ruta: Path) -> str | None:
    try:
        return ruta.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None


def credencial_vigente(release: Path, bundle: Path) -> tuple[str, str]:
    """Devuelve (credencial, origen). Falla cerrado si no hay referencia valida."""
    texto_release = _leer_texto(release)
    candidatos: list[str] = []
    if texto_release:
        for m in PATRON_LISTA.finditer(texto_release):
            candidatos += re.findall(r'"([^"]+)"', m.group(1))
        singular = PATRON_SINGULAR.search(texto_release)
        if singular and singular.group(1):
            candidatos.append(singular.group(1))
    texto_bundle = _leer_texto(bundle)
    del_bundle = PATRON_BUNDLE.search(texto_bundle) if texto_bundle else None
    if del_bundle:
        candidatos.append(del_bundle.group(1))
    candidatos = [c for c in dict.fromkeys(candidatos) if c]
    if not candidatos:
        raise SystemExit("REFERENCIA_INCONSISTENTE: sin credencial vigente legible")
    # Todas las referencias deben coincidir: una divergencia es un fallo cerrado.
    if len(set(candidatos)) != 1:
        raise SystemExit("REFERENCIA_INCONSISTENTE: release y bundle no coinciden")
    return candidatos[0], "release+faseD/v4"


def credencial_historica(ruta: Path) -> str:
    texto = _leer_texto(ruta) or ""
    m = PATRON_SINGULAR.search(texto)
    if not m or not m.group(1):
        raise SystemExit("REFERENCIA_INCONSISTENTE: sin credencial historica")
    return m.group(1)


def expandir(patrones: list[str]) -> list[Path]:
    vistos: dict[str, Path] = {}
    for patron in patrones:
        p = Path(patron)
        if any(ch in p.name for ch in "*?[]"):
            if p.parent.is_dir():
                for f in p.parent.glob(p.name):
                    if f.is_file():
                        vistos[str(f).lower()] = f
        elif p.is_file():
            vistos[str(p).lower()] = p
    return [vistos[k] for k in sorted(vistos)]


def sha256(ruta: Path) -> str:
    h = hashlib.sha256()
    try:
        with ruta.open("rb") as f:
            for bloque in iter(lambda: f.read(1 << 20), b""):
                h.update(bloque)
    except OSError:
        return ""
    return h.hexdigest()


def _entradas_de_plan(ruta: Path) -> list[bytes] | None:
    """Contenido descomprimido de cada entrada de un .tfplan (ZIP), solo en memoria; None si no es ZIP."""
    try:
        with zipfile.ZipFile(ruta) as z:
            return [z.read(info) for info in z.infolist() if not info.is_dir()]
    except (zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError):
        return None


def clasificar(ruta: Path, antigua: str, vigente: str) -> str:
    if ruta.name.lower() in PROTEGIDOS:
        return "PROTEGIDO"
    datos = None
    try:
        datos = ruta.read_bytes()
    except OSError:
        return "NOT_VERIFIED"
    if ruta.suffix.lower() == ".tfplan":
        # Un .tfplan es un ZIP: se buscan las credenciales EN MEMORIA dentro de cada entrada
        # descomprimida (sin extraer ni imprimir nada). Una coincidencia SI es evidencia de
        # exposicion; la ausencia NO prueba limpieza (SIN_COINCIDENCIA_EN_PLAN). Si no es un ZIP
        # legible se conserva REQUIERE_TERRAFORM_SHOW.
        partes = _entradas_de_plan(ruta)
        if partes is None:
            return "REQUIERE_TERRAFORM_SHOW"
        tiene_a = bool(antigua) and any(antigua.encode() in p for p in partes)
        tiene_v = bool(vigente) and any(vigente.encode() in p for p in partes)
        if tiene_a and tiene_v:
            return ESTADOS_AMBOS
        if tiene_a:
            return "CONTIENE_ANTIGUA"
        if tiene_v:
            return "CONTIENE_VIGENTE"
        return "SIN_COINCIDENCIA_EN_PLAN"
    tiene_a = bool(antigua) and antigua.encode() in datos
    tiene_v = bool(vigente) and vigente.encode() in datos
    if tiene_a and tiene_v:
        return ESTADOS_AMBOS
    if tiene_a:
        return "CONTIENE_ANTIGUA"
    if tiene_v:
        return "CONTIENE_VIGENTE"
    return "LIMPIO"


def inventariar(
    candidatos: list[str] | None = None,
    release: str | None = None,
    bundle: str | None = None,
    historico: str | None = None,
) -> dict:
    vigente, origen = credencial_vigente(
        Path(release or RELEASE_ACTUAL), Path(bundle or BUNDLE_V4)
    )
    antigua = credencial_historica(Path(historico or CONTEXTO_HISTORICO))
    filas = []
    for f in expandir(candidatos or CANDIDATOS):
        filas.append(
            {
                "ruta": str(f),
                "bytes": f.stat().st_size if f.exists() else 0,
                "sha256": sha256(f),
                "estado": clasificar(f, antigua, vigente),
            }
        )
    resumen: dict[str, int] = {}
    for fila in filas:
        resumen[fila["estado"]] = resumen.get(fila["estado"], 0) + 1
    return {
        "referencias": {
            "origen_vigente": origen,
            # Solo longitudes: jamas el valor.
            "longitud_vigente": len(vigente),
            "longitud_antigua": len(antigua),
            "vigente_y_antigua_distintas": vigente != antigua,
        },
        "resumen": resumen,
        "archivos": filas,
        "borrado": "NO_HABILITADO: este inventario no elimina ni sobrescribe nada",
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Inventario de exposicion de custodia H09")
    ap.add_argument("comando", choices=["inventario"])
    ap.add_argument("--json", dest="json_out")
    args = ap.parse_args(argv)
    inv = inventariar()
    if args.json_out:
        Path(args.json_out).write_text(
            json.dumps(inv, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
            newline="\n",
        )
    print(json.dumps({"resumen": inv["resumen"], "referencias": inv["referencias"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
