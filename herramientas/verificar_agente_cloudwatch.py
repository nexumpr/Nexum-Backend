#!/usr/bin/env python3
"""Verifica el pin y la firma GPG del RPM del CloudWatch agent (H09-2).

Contrato:
  * Lee `infra/terraform/agents/cloudwatch-agent.lock.json` (version, SHA-256,
    huella GPG, URL y clave publicada por AWS).
  * Descarga el RPM y su firma detached `.sig` desde la URL oficial, y la clave
    publica desde la URL oficial.
  * Comprueba SHA-256 exacto contra el lock.
  * Importa la clave en un GNUPGHOME temporal, exige la huella EXACTA del lock y
    ejecuta `gpg --verify firma rpm`. No se simula ni se "da por buena" la firma.
  * Devuelve codigo 0 solo si todo coincide; cualquier fallo es codigo 1.

No contiene secretos ni direcciones personales. La salida son hashes, version y
resultado. Uso en CI (Linux, gpg disponible):

    python3 herramientas/verificar_agente_cloudwatch.py --json agente-cloudwatch.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path
from typing import Callable

RAIZ = Path(__file__).resolve().parents[1]
LOCK_POR_DEFECTO = RAIZ / "infra" / "terraform" / "agents" / "cloudwatch-agent.lock.json"


class ErrorVerificacion(RuntimeError):
    """Fallo de verificacion del agente."""


def cargar_lock(ruta: Path) -> dict:
    datos = json.loads(Path(ruta).read_text(encoding="utf-8"))
    requeridos = (
        "nombre",
        "version",
        "arch",
        "url",
        "url_firma",
        "sha256",
        "sha256_base64",
        "clave_gpg_url",
        "clave_gpg_fingerprint",
    )
    faltan = [campo for campo in requeridos if not datos.get(campo)]
    if faltan:
        raise ErrorVerificacion(f"lock incompleto: faltan {', '.join(faltan)}")
    if len(datos["sha256"]) != 64 or any(c not in "0123456789abcdef" for c in datos["sha256"]):
        raise ErrorVerificacion("sha256 del lock no es hexadecimal de 64 caracteres")
    esperado_b64 = _base64_de_hex(datos["sha256"])
    if datos["sha256_base64"] != esperado_b64:
        raise ErrorVerificacion("sha256_base64 no corresponde al sha256 hexadecimal")
    huella = datos["clave_gpg_fingerprint"].replace(" ", "").upper()
    if len(huella) != 40 or any(c not in "0123456789ABCDEF" for c in huella):
        raise ErrorVerificacion("clave_gpg_fingerprint no es una huella SHA-1 de 40 hex")
    if datos["arch"] != "aarch64":
        raise ErrorVerificacion("el RPM del agente debe ser aarch64 (EC2 t4g)")
    for campo in ("url", "url_firma", "clave_gpg_url"):
        if not str(datos[campo]).startswith("https://"):
            raise ErrorVerificacion(f"{campo} debe usar HTTPS")
    return datos


def _base64_de_hex(valor_hex: str) -> str:
    import base64

    return base64.b64encode(bytes.fromhex(valor_hex)).decode("ascii")


def sha256_archivo(ruta: Path) -> str:
    digest = hashlib.sha256()
    with open(ruta, "rb") as manejador:
        for bloque in iter(lambda: manejador.read(1024 * 1024), b""):
            digest.update(bloque)
    return digest.hexdigest()


def descargar(url: str, destino: Path, timeout: int = 300) -> None:
    peticion = urllib.request.Request(url, headers={"User-Agent": "nexum-h09-verificador/1"})
    with urllib.request.urlopen(peticion, timeout=timeout) as respuesta, open(destino, "wb") as salida:
        shutil.copyfileobj(respuesta, salida)


def huella_importada(salida_colons: str) -> list[str]:
    """Extrae las huellas primarias del formato `gpg --with-colons`."""
    huellas: list[str] = []
    tipo_actual = None
    for linea in salida_colons.splitlines():
        campos = linea.split(":")
        if len(campos) < 10:
            continue
        if campos[0] == "pub":
            tipo_actual = "pub"
        elif campos[0] == "sub":
            tipo_actual = "sub"
        elif campos[0] == "fpr" and tipo_actual == "pub":
            huellas.append(campos[9].replace(" ", "").upper())
    return huellas


def _ejecutar(comando: list[str], **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(comando, capture_output=True, text=True, **kwargs)


def _gpg_es_msys(gpg: str) -> bool:
    """El gpg de Git for Windows es MSYS y solo entiende rutas POSIX (/c/...)."""
    return os.name == "nt" and "/usr/bin/gpg" in gpg.replace("\\", "/").lower()


def _ruta_para_gpg(ruta: Path, gpg: str) -> str:
    texto = str(Path(ruta).resolve())
    if not _gpg_es_msys(gpg):
        return texto
    if len(texto) >= 3 and texto[1] == ":":
        return "/" + texto[0].lower() + "/" + texto[3:].replace("\\", "/")
    return texto.replace("\\", "/")


def verificar(
    ruta_lock: Path = LOCK_POR_DEFECTO,
    workdir: Path | None = None,
    offline_dir: Path | None = None,
    descargador: Callable[[str, Path], None] = descargar,
    runner: Callable[..., subprocess.CompletedProcess] = _ejecutar,
) -> dict:
    lock = cargar_lock(ruta_lock)
    gpg = shutil.which("gpg")
    if gpg is None:
        raise ErrorVerificacion("gpg no esta instalado: la firma NO se puede verificar (fail-closed)")

    directorio = Path(workdir) if workdir else Path(tempfile.mkdtemp(prefix="nexum-cwagent-"))
    directorio.mkdir(parents=True, exist_ok=True)
    rpm = directorio / "amazon-cloudwatch-agent.rpm"
    firma = directorio / "amazon-cloudwatch-agent.rpm.sig"
    clave = directorio / "amazon-cloudwatch-agent.gpg"

    if offline_dir is not None:
        origen = Path(offline_dir)
        shutil.copyfile(origen / rpm.name, rpm)
        shutil.copyfile(origen / firma.name, firma)
        shutil.copyfile(origen / clave.name, clave)
    else:
        descargador(lock["url"], rpm)
        descargador(lock["url_firma"], firma)
        descargador(lock["clave_gpg_url"], clave)

    tamano = rpm.stat().st_size
    if tamano != int(lock.get("bytes", tamano)):
        raise ErrorVerificacion(f"tamano del RPM {tamano} distinto del lock {lock['bytes']}")
    calculado = sha256_archivo(rpm)
    if calculado != lock["sha256"]:
        raise ErrorVerificacion(f"SHA-256 del RPM no coincide: {calculado} != {lock['sha256']}")

    gnupg = directorio / "gnupg"
    gnupg.mkdir(mode=0o700, exist_ok=True)
    homedir = _ruta_para_gpg(gnupg, gpg)
    clave_gpg = _ruta_para_gpg(clave, gpg)
    rpm_gpg = _ruta_para_gpg(rpm, gpg)
    firma_gpg = _ruta_para_gpg(firma, gpg)
    entorno_gpg = dict(os.environ)
    # MSYS necesita HOME; se aísla en el directorio temporal del trabajo.
    if os.name == "nt":
        entorno_gpg.setdefault("HOME", _ruta_para_gpg(directorio, gpg))

    importacion = runner(
        [gpg, "--batch", "--homedir", homedir, "--import", clave_gpg], env=entorno_gpg
    )
    if importacion.returncode != 0:
        raise ErrorVerificacion(f"no se pudo importar la clave GPG: {importacion.stderr.strip()[:200]}")

    listado = runner(
        [gpg, "--batch", "--homedir", homedir, "--with-colons", "--fingerprint"], env=entorno_gpg
    )
    if listado.returncode != 0:
        raise ErrorVerificacion("gpg no pudo listar la clave importada")
    huellas = huella_importada(listado.stdout)
    esperada = lock["clave_gpg_fingerprint"].replace(" ", "").upper()
    if not huellas:
        raise ErrorVerificacion("la clave importada no expone huella primaria")
    if huellas[0] != esperada:
        raise ErrorVerificacion(f"huella GPG {huellas[0]} distinta de la oficial {esperada}")
    if esperada not in huellas:
        raise ErrorVerificacion("la huella oficial no esta entre las claves importadas")

    verificacion = runner(
        [gpg, "--batch", "--homedir", homedir, "--status-fd", "1", "--verify", firma_gpg, rpm_gpg],
        env=entorno_gpg,
    )
    if verificacion.returncode != 0:
        raise ErrorVerificacion(f"firma GPG invalida: {verificacion.stderr.strip()[:300]}")
    if "GOODSIG" not in verificacion.stdout:
        raise ErrorVerificacion("gpg no emitio GOODSIG: la firma no se valido")

    return {
        "resultado": "AGENTE_CLOUDWATCH_VERIFICADO",
        "nombre": lock["nombre"],
        "version": lock["version"],
        "arch": lock["arch"],
        "bytes": tamano,
        "sha256": calculado,
        "url": lock["url"],
        "clave_gpg_fingerprint": esperada,
        "firma": "GOODSIG",
        "verificado": True,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lock", type=Path, default=LOCK_POR_DEFECTO)
    parser.add_argument("--workdir", type=Path, default=None)
    parser.add_argument("--offline-dir", type=Path, default=None)
    parser.add_argument("--json", type=Path, default=None, help="Escribe la evidencia JSON")
    args = parser.parse_args(argv)

    try:
        evidencia = verificar(args.lock, args.workdir, args.offline_dir)
    except (ErrorVerificacion, OSError, ValueError) as exc:
        print(f"AGENTE_CLOUDWATCH_FAIL: {exc}", file=sys.stderr)
        return 1

    texto = json.dumps(evidencia, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if args.json:
        args.json.write_text(texto, encoding="utf-8", newline="\n")
    print(texto, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
