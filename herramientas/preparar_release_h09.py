#!/usr/bin/env python3
"""Prepara y verifica un release ARM64 de Nexum-Backend sin publicarlo.

Recibe el JSON de un run de CI, el JSON de artefactos, un SHA40 y una versión
SemVer. Descarga opcionalmente los artefactos con ``gh`` o verifica ZIPs locales,
comprueba:

- autenticidad del run (repositorio, workflow, evento, rama, estado y SHA);
- nombres exactos ``binario-<sha40>`` y ``sbom-spdx-<sha40>``;
- digest del ZIP contra el ``digest`` publicado por GitHub;
- ``binario.sha256`` interno contra los bytes del binario;
- ELF de 64 bits, little-endian, AArch64;
- SBOM SPDX 2.x **vinculado al SHA-256 del binario** (paquete
  ``SPDXRef-Package-nexum-backend-binario``);
- unidad systemd esperada.

Escribe un manifiesto de custodia **fuera del repositorio**. No publica en S3,
no ejecuta Terraform, no despliega y no contiene secretos.

Códigos: 0 release verificado, 1 rechazado, 2 uso inválido.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any, Mapping, Sequence

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "herramientas"))

import verificar_run_ci as run_ci  # noqa: E402
import vincular_sbom_binario as sbom_binario  # noqa: E402

REPOSITORIO = "nexumpr/Nexum-Backend"
WORKFLOW = ".github/workflows/go-backend.yml"
EVENTO = "push"
RAMA = "main"
PATRON_SHA = re.compile(r"^[0-9a-f]{40}$")
PATRON_VERSION = re.compile(r"^v[0-9]+\.[0-9]+\.[0-9]+$")
PATRON_DIGEST = re.compile(r"^sha256:([0-9a-f]{64})$")


class ErrorRelease(Exception):
    """Release rechazado (código 1). Contiene la lista de problemas."""

    def __init__(self, problemas: Sequence[str]):
        self.problemas = list(problemas)
        super().__init__("; ".join(self.problemas))


class ErrorUso(Exception):
    """Entrada inválida (código 2)."""


def cargar_json(ruta: Path | str) -> Any:
    try:
        return json.loads(Path(ruta).read_text(encoding="utf-8"))
    except OSError as exc:
        raise ErrorUso(f"No se puede leer {ruta}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ErrorUso(f"{ruta} no es JSON válido: {exc}") from exc


def sha256_bytes(datos: bytes) -> str:
    return hashlib.sha256(datos).hexdigest()


def sha256_archivo(ruta: Path) -> str:
    return sha256_bytes(ruta.read_bytes())


def validar_version(version: str) -> str:
    limpia = version.strip()
    if not PATRON_VERSION.fullmatch(limpia):
        raise ErrorUso(f"Versión inválida {version!r}: se requiere vX.Y.Z.")
    return limpia


def construir_release_id(version: str, sha40: str) -> str:
    return f"{validar_version(version)}+{sha40[:12]}"


def _lista_artefactos(datos: Any) -> list[Mapping[str, Any]]:
    if isinstance(datos, Mapping):
        artefactos = datos.get("artifacts")
    else:
        artefactos = datos
    if not isinstance(artefactos, list):
        raise ErrorUso("El JSON de artefactos debe contener 'artifacts' como lista.")
    return [art for art in artefactos if isinstance(art, Mapping)]


def _artefacto_por_nombre(artefactos: list[Mapping[str, Any]], nombre: str) -> Mapping[str, Any]:
    encontrados = [art for art in artefactos if art.get("name") == nombre]
    if len(encontrados) != 1:
        raise ErrorRelease([f"ARTEFACTO_AUSENTE_O_DUPLICADO: {nombre} (encontrados={len(encontrados)})"])
    return encontrados[0]


def _validar_artefacto_zip(artefacto: Mapping[str, Any], zip_path: Path) -> dict[str, Any]:
    problemas: list[str] = []
    nombre = str(artefacto.get("name", ""))
    if artefacto.get("expired") is True:
        problemas.append(f"ARTEFACTO_EXPIRADO: {nombre}")
    digest = artefacto.get("digest")
    if not isinstance(digest, str) or not PATRON_DIGEST.fullmatch(digest):
        problemas.append(f"ARTEFACTO_SIN_DIGEST: {nombre}")
        digest_hex = ""
    else:
        digest_hex = PATRON_DIGEST.fullmatch(digest).group(1)
    if not zip_path.is_file():
        problemas.append(f"ARTEFACTO_ZIP_AUSENTE: {zip_path}")
        return {"nombre": nombre, "zip": str(zip_path), "problemas": problemas}
    observado = sha256_archivo(zip_path)
    if digest_hex and observado != digest_hex:
        problemas.append(
            f"ARTEFACTO_DIGEST_NO_COINCIDE: {nombre} esperado {digest_hex} obtenido {observado}"
        )
    tamano = zip_path.stat().st_size
    declarado = artefacto.get("size_in_bytes")
    if isinstance(declarado, int) and declarado != tamano:
        problemas.append(f"ARTEFACTO_TAMANO_NO_COINCIDE: {nombre} esperado {declarado} obtenido {tamano}")
    if problemas:
        raise ErrorRelease(problemas)
    return {
        "nombre": nombre,
        "zip": zip_path.name,
        "bytes_zip": tamano,
        "sha256_zip": observado,
        "digest_github": digest,
    }


def _leer_miembro_zip(zip_path: Path, sufijo: str, etiqueta: str) -> bytes:
    try:
        with zipfile.ZipFile(zip_path) as archivo:
            nombres = [n for n in archivo.namelist() if not n.endswith("/") and n.endswith(sufijo)]
            if len(nombres) != 1:
                raise ErrorRelease([f"{etiqueta}_AUSENTE_O_DUPLICADO: {sufijo} en {zip_path.name}"])
            return archivo.read(nombres[0])
    except zipfile.BadZipFile as exc:
        raise ErrorRelease([f"ZIP_INVALIDO: {zip_path.name}: {exc}"]) from exc


def _elf_arm64(datos: bytes) -> dict[str, Any]:
    if len(datos) < 20 or datos[:4] != b"\x7fELF":
        raise ErrorRelease(["BINARIO_NO_ES_ELF"])
    clase = datos[4]
    endianness = datos[5]
    maquina = int.from_bytes(datos[18:20], "little")
    if clase != 2:
        raise ErrorRelease([f"BINARIO_NO_ES_ELF64: clase={clase}"])
    if endianness != 1:
        raise ErrorRelease([f"BINARIO_NO_ES_LITTLE_ENDIAN: data={endianness}"])
    if maquina != 183:
        raise ErrorRelease([f"ARQUITECTURA_NO_ARM64: e_machine={maquina}"])
    return {"formato": "ELF64", "endianness": "little", "arquitectura": "AArch64", "e_machine": maquina}


def _verificar_binario(zip_path: Path, sha40: str, artefacto: Mapping[str, Any]) -> dict[str, Any]:
    binario = _leer_miembro_zip(zip_path, "nexum-backend-linux-arm64", "BINARIO")
    sha_texto = _leer_miembro_zip(zip_path, "binario.sha256", "DIGEST_INTERNO")
    try:
        linea = sha_texto.decode("utf-8").strip().splitlines()[0]
        digest_interno = linea.split()[0]
    except (UnicodeDecodeError, IndexError) as exc:
        raise ErrorRelease(["DIGEST_INTERNO_ILEGIBLE"]) from exc
    if not re.fullmatch(r"[0-9a-f]{64}", digest_interno):
        raise ErrorRelease(["DIGEST_INTERNO_INVALIDO"])
    observado = sha256_bytes(binario)
    if observado != digest_interno:
        raise ErrorRelease(
            [f"DIGEST_INTERNO_NO_COINCIDE: esperado {digest_interno} obtenido {observado}"]
        )
    elf = _elf_arm64(binario)
    return {
        "nombre": "nexum-backend-linux-arm64",
        "bytes": len(binario),
        "sha256": observado,
        "digest_interno": digest_interno,
        "elf": elf,
        "artefacto_zip": _validar_artefacto_zip(artefacto, zip_path),
    }


def _verificar_sbom(zip_path: Path, artefacto: Mapping[str, Any], sha256_binario: str) -> dict[str, Any]:
    contenido = _leer_miembro_zip(zip_path, "sbom.spdx.json", "SBOM")
    try:
        datos = json.loads(contenido.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ErrorRelease([f"SBOM_JSON_INVALIDO: {exc}"]) from exc
    if not isinstance(datos, Mapping):
        raise ErrorRelease(["SBOM_NO_ES_OBJETO"])
    spdx = str(datos.get("spdxVersion", ""))
    if not spdx.startswith("SPDX-2"):
        raise ErrorRelease([f"SBOM_VERSION_NO_SPDX_2: {spdx!r}"])
    if not isinstance(datos.get("name"), str) or not datos["name"].strip():
        raise ErrorRelease(["SBOM_SIN_NOMBRE"])
    if not isinstance(datos.get("packages"), list):
        raise ErrorRelease(["SBOM_SIN_PACKAGES"])
    problemas = sbom_binario.verificar_vinculo(datos, sha256_binario)
    if problemas:
        raise ErrorRelease([f"SBOM_SIN_VINCULO_BINARIO: {problema}" for problema in problemas])
    return {
        "nombre": "sbom.spdx.json",
        "bytes": len(contenido),
        "sha256": sha256_bytes(contenido),
        "spdx_version": spdx,
        "packages": len(datos["packages"]),
        "binario_sha256": sha256_binario,
        "binario_vinculado": True,
        "artefacto_zip": _validar_artefacto_zip(artefacto, zip_path),
    }


def _verificar_unidad(ruta: Path, sha_esperado: str | None) -> dict[str, Any]:
    if not ruta.is_file():
        raise ErrorRelease([f"UNIDAD_AUSENTE: {ruta}"])
    contenido = ruta.read_bytes()
    try:
        texto = contenido.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ErrorRelease([f"UNIDAD_NO_UTF8: {exc}"]) from exc
    faltan = [
        marca
        for marca in ("ExecStart=/opt/nexum/bin/nexum-backend", "User=nexum", "NoNewPrivileges=true", "ProtectSystem=strict")
        if marca not in texto
    ]
    if faltan:
        raise ErrorRelease([f"UNIDAD_INVALIDA: faltan {', '.join(faltan)}"])
    observado = sha256_bytes(contenido)
    if sha_esperado and observado != sha_esperado.strip().lower():
        raise ErrorRelease([f"UNIDAD_SHA_NO_COINCIDE: esperado {sha_esperado} obtenido {observado}"])
    return {"nombre": "nexum-backend.service", "bytes": len(contenido), "sha256": observado}


def _validar_destino(destino: Path) -> Path:
    resuelto = destino.resolve()
    repo = RAIZ.resolve()
    if resuelto == repo or repo in resuelto.parents:
        raise ErrorUso("El destino de custodia debe estar fuera del repositorio.")
    return resuelto


def _verificar_run(run: Mapping[str, Any], sha40: str, run_id: int | None) -> dict[str, Any]:
    problemas = run_ci.validar(dict(run), sha40, WORKFLOW, EVENTO, RAMA)
    if run_id is not None and run.get("id") != run_id:
        problemas.append(f"RUN_ID_DISTINTO: esperado {run_id} obtenido {run.get('id')}")
    if problemas:
        raise ErrorRelease(problemas)
    return {
        "id": run.get("id"),
        "html_url": run.get("html_url"),
        "head_sha": run.get("head_sha"),
        "head_branch": run.get("head_branch"),
        "event": run.get("event"),
        "conclusion": run.get("conclusion"),
        "path": run.get("path"),
        "repository": (run.get("repository") or {}).get("full_name"),
    }


def _descargar_artefacto(repositorio: str, artefacto_id: int, destino: Path) -> Path:
    destino.parent.mkdir(parents=True, exist_ok=True)
    comando = [
        "gh",
        "api",
        f"repos/{repositorio}/actions/artifacts/{artefacto_id}/zip",
        "--output",
        str(destino),
    ]
    try:
        resultado = subprocess.run(comando, check=False, capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ErrorUso(f"No se pudo ejecutar gh para descargar el artefacto: {exc}") from exc
    if resultado.returncode != 0:
        raise ErrorUso(
            f"gh falló al descargar el artefacto {artefacto_id}: {resultado.stderr.strip()[:300]}"
        )
    return destino


def preparar_release(
    *,
    run: Mapping[str, Any],
    artefactos_json: Any,
    sha40: str,
    version: str,
    destino: Path,
    binario_zip: Path,
    sbom_zip: Path,
    unidad: Path,
    unidad_sha256_esperado: str | None = None,
    run_id: int | None = None,
) -> dict[str, Any]:
    sha = sha40.strip().lower()
    if not PATRON_SHA.fullmatch(sha):
        raise ErrorUso("El SHA40 debe ser 40 hexadecimales minúscula.")
    version_limpia = validar_version(version)
    release = construir_release_id(version_limpia, sha)
    destino_resuelto = _validar_destino(destino)

    run_verificado = _verificar_run(run, sha, run_id)
    artefactos = _lista_artefactos(artefactos_json)
    nombre_binario = f"binario-{sha}"
    nombre_sbom = f"sbom-spdx-{sha}"
    art_binario = _artefacto_por_nombre(artefactos, nombre_binario)
    art_sbom = _artefacto_por_nombre(artefactos, nombre_sbom)

    binario = _verificar_binario(binario_zip, sha, art_binario)
    sbom = _verificar_sbom(sbom_zip, art_sbom, binario["sha256"])
    unidad_verificada = _verificar_unidad(unidad, unidad_sha256_esperado)

    destino_resuelto.mkdir(parents=True, exist_ok=True)
    (destino_resuelto / "nexum-backend-linux-arm64").write_bytes(
        _leer_miembro_zip(binario_zip, "nexum-backend-linux-arm64", "BINARIO")
    )
    (destino_resuelto / "sbom.spdx.json").write_bytes(
        _leer_miembro_zip(sbom_zip, "sbom.spdx.json", "SBOM")
    )
    shutil.copyfile(unidad, destino_resuelto / "nexum-backend.service")

    manifiesto = {
        "release_id": release,
        "version": version_limpia,
        "sha40": sha,
        "run": run_verificado,
        "artefactos": {
            "binario": binario,
            "sbom": sbom,
            "unidad": unidad_verificada,
        },
        "verificaciones": {
            "run_autentico": True,
            "sha_coincide": True,
            "artefactos_presentes": True,
            "digest_zip_github": True,
            "digest_interno_binario": True,
            "elf_aarch64": True,
            "sbom_spdx_2": True,
            "sbom_binario_vinculado": True,
            "unidad_valida": True,
            "destino_fuera_del_repositorio": True,
        },
        "custodia": {
            "ruta": str(destino_resuelto),
            "fuera_del_repositorio": True,
            "archivos": [
                "nexum-backend-linux-arm64",
                "sbom.spdx.json",
                "nexum-backend.service",
                "manifiesto_release.json",
            ],
        },
        "publicado_en_s3": False,
        "aws_consultado": False,
        "release_creada": False,
        "limitaciones": [
            "No se reconstruye el binario desde el código; se promueve el artefacto de CI.",
            "La cadena de custodia empieza en el run autenticado y su digest de artefacto.",
            "El SBOM debe declarar el SHA-256 del binario; el vinculo es una comprobacion de consistencia, no una firma criptografica.",
            "No se verifica la unidad instalada en las instancias.",
            "No se publica en S3 ni se ejecuta Terraform, ASG o instance refresh.",
        ],
    }
    (destino_resuelto / "manifiesto_release.json").write_text(
        json.dumps(manifiesto, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return manifiesto


def construir_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="preparar_release_h09.py",
        description="Verifica un release ARM64 y escribe custodia fuera del repositorio. Sin publicar.",
    )
    parser.add_argument("--run", required=True, help="JSON de gh api .../actions/runs/<id>")
    parser.add_argument("--artefactos", required=True, help="JSON de gh api .../actions/runs/<id>/artifacts")
    parser.add_argument("--sha", required=True, help="SHA40 del commit de main")
    parser.add_argument("--version", required=True, help="vX.Y.Z, por ejemplo v0.22.0")
    parser.add_argument("--destino", required=True)
    parser.add_argument("--run-id", type=int, default=None)
    parser.add_argument("--binario-zip", default=None)
    parser.add_argument("--sbom-zip", default=None)
    parser.add_argument("--unidad", default=str(RAIZ / "infra" / "systemd" / "nexum-backend.service"))
    parser.add_argument("--unidad-sha256-esperado", default=None)
    parser.add_argument("--descargar", action="store_true", help="Descarga los ZIP con gh antes de verificar")
    return parser


def ejecutar(argv: Sequence[str] | None = None) -> tuple[int, dict[str, Any]]:
    args = construir_parser().parse_args(list(argv) if argv is not None else None)
    run = cargar_json(args.run)
    if not isinstance(run, Mapping):
        raise ErrorUso("El JSON del run debe ser un objeto.")
    artefactos = cargar_json(args.artefactos)
    destino = Path(args.destino)

    if args.descargar:
        if args.run_id is None:
            raise ErrorUso("--descargar requiere --run-id.")
        lista = _lista_artefactos(artefactos)
        sha = args.sha.strip().lower()
        binario_art = _artefacto_por_nombre(lista, f"binario-{sha}")
        sbom_art = _artefacto_por_nombre(lista, f"sbom-spdx-{sha}")
        carpeta = destino / "_descarga"
        binario_zip = _descargar_artefacto(REPOSITORIO, int(binario_art["id"]), carpeta / "binario.zip")
        sbom_zip = _descargar_artefacto(REPOSITORIO, int(sbom_art["id"]), carpeta / "sbom.zip")
    else:
        if not args.binario_zip or not args.sbom_zip:
            raise ErrorUso("Sin --descargar se requieren --binario-zip y --sbom-zip.")
        binario_zip = Path(args.binario_zip)
        sbom_zip = Path(args.sbom_zip)

    manifiesto = preparar_release(
        run=run,
        artefactos_json=artefactos,
        sha40=args.sha,
        version=args.version,
        destino=destino,
        binario_zip=binario_zip,
        sbom_zip=sbom_zip,
        unidad=Path(args.unidad),
        unidad_sha256_esperado=args.unidad_sha256_esperado,
        run_id=args.run_id,
    )
    return 0, manifiesto


def main(argv: Sequence[str] | None = None) -> int:
    try:
        codigo, manifiesto = ejecutar(argv)
    except ErrorUso as exc:
        print(f"RELEASE_USO_INVALIDO: {exc}", file=sys.stderr)
        return 2
    except ErrorRelease as exc:
        print("RELEASE_RECHAZADA")
        for problema in exc.problemas:
            print(" -", problema)
        return 1
    print(json.dumps(manifiesto, ensure_ascii=False, indent=2, sort_keys=True))
    return codigo


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
