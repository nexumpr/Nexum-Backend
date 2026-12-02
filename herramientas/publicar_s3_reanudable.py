#!/usr/bin/env python3
"""Publicacion S3 inmutable, clasificada y verificable por checksum (Q31-E3).

Hechos de la politica del bucket de artefactos que condicionan el diseno (tratados como restricciones reales):

- `GetObject`/`GetObjectVersion` denegados para el publicador y para todo principal salvo el runtime.
- `PutObject`/`DeleteObject` denegados salvo al publicador (solo `releases/*`, SSE AES256) y al runtime.
- `ListBucket` denegado a todo el mundo salvo el rol de administracion.

Reglas:

1. `publicar` (CD) solo acepta un objeto PREEXISTENTE (HTTP 412 por `If-None-Match: *`) si PUEDE DEMOSTRAR
   criptograficamente que es el contenido aprobado: `s3api get-object-attributes --object-attributes Checksum`
   (ChecksumSHA256 del objeto) igual al digest aprobado, con la identidad que ejecuta la publicacion. No bastan
   existencia, nombre, tamano, ETag/MD5 ni la palabra del operador; no existe ningun input manual que omita la
   publicacion. Si coincide, continua; si difiere, rechaza; si la verificacion es DENEGADA o imposible (hoy lo es:
   GetObject denegado a todo principal salvo el runtime) FALLA CERRADO en `S3_PARCIAL` y emite
   `PERMISOS_REQUERIDOS` (accion, recurso, identidad; exige cambio de bucket policy/permisos, frente C).
   Un 403/AccessDenied jamas se interpreta como inexistencia ni como "ya existe". Nunca sobrescribe ni elimina.
2. `reanudar` es una AYUDA de la recuperacion ASISTIDA del propietario con verificacion LIMITADA: lista con la
   identidad de administracion (prefijo EXACTO) y compara tamano y ETag con el MD5 local (un ETag multiparte se
   rechaza). No es una verificacion criptografica de SHA-256 y JAMAS alimenta la aceptacion del CD.

Codigos de salida: 0 completo, 1 parcial o rechazo, 3 uso incorrecto.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))

PUBLICADO = "PUBLICADO"
EXISTENTE = "EXISTENTE"
IDENTIDAD_NO_AUTORIZADA = "IDENTIDAD_NO_AUTORIZADA"
CONFLICTO_CONCURRENTE = "CONFLICTO_CONCURRENTE"
ERROR = "ERROR"
VERIFICADO_SHA256 = "EXISTENTE_VERIFICADO_SHA256"
ETIQUETA_VERIFICACION_LIMITADA = "LIMITADA_ETAG_MD5_NO_CRIPTOGRAFICA_SHA256"

PATRON_CLAVE = re.compile(r"^releases/[A-Za-z0-9._+/-]{1,200}$")
PATRON_SHA256 = re.compile(r"^[0-9a-f]{64}$")

Ejecutor = Callable[[list[str], "str | None"], "subprocess.CompletedProcess[str]"]


@dataclass(frozen=True)
class Objeto:
    clave: str
    archivo: Path
    sha256: str

    @property
    def sha256_b64(self) -> str:
        return base64.b64encode(bytes.fromhex(self.sha256)).decode("ascii")


def clasificar_put(returncode: int, stderr: str) -> str:
    """Clasifica el resultado de `s3api put-object` sin inferir inexistencia a partir de un 403."""
    if returncode == 0:
        return PUBLICADO
    texto = stderr or ""
    if "AccessDenied" in texto or "(403)" in texto or "Forbidden" in texto:
        return IDENTIDAD_NO_AUTORIZADA
    if "PreconditionFailed" in texto or "(412)" in texto:
        return EXISTENTE
    if "ConditionalRequestConflict" in texto or "(409)" in texto:
        return CONFLICTO_CONCURRENTE
    return ERROR


def verificar_checksum_remoto(
    objeto: Objeto, bucket: str, region: str, ejecutor: Ejecutor, perfil: str | None
) -> str:
    """Compara el ChecksumSHA256 del objeto remoto con el digest aprobado. Solo SHA-256; nada mas vale."""
    argumentos = [
        "s3api", "get-object-attributes", "--bucket", bucket, "--key", objeto.clave,
        "--object-attributes", "Checksum", "--region", region, "--output", "json",
    ]
    r = ejecutor(argumentos, perfil)
    texto = r.stderr or ""
    if r.returncode != 0:
        if "AccessDenied" in texto or "(403)" in texto or "Forbidden" in texto:
            return "VERIFICACION_DENEGADA"  # jamas equivale a "no existe" ni a "coincide"
        if "NoSuchKey" in texto or "(404)" in texto:
            return "VERIFICACION_OBJETO_AUSENTE"
        return "VERIFICACION_ERROR"
    try:
        remoto = ((json.loads(r.stdout or "{}") or {}).get("Checksum") or {}).get("ChecksumSHA256")
    except ValueError:
        return "VERIFICACION_ERROR"
    if not remoto:
        return "CHECKSUM_NO_DISPONIBLE"
    return VERIFICADO_SHA256 if remoto == objeto.sha256_b64 else "DISCREPANTE_SHA256"


def permisos_requeridos(objeto: Objeto, bucket: str) -> dict:
    return {
        "accion": "s3:GetObject (requerida por s3:GetObjectAttributes con Checksum)",
        "recurso": f"arn:aws:s3:::{bucket}/{objeto.clave}",
        "identidad": "la que ejecuta la publicacion (rol de CD nexum-h08i-github-cd-deploy)",
        "requiere": "cambio de bucket policy y/o permisos de IAM (Gate; frente C): hoy la bucket policy deniega "
                    "GetObject a todo principal salvo backend-runtime",
        "resultado": "FALLA_CERRADO",
    }


def _aws_real(argumentos: list[str], perfil: str | None) -> "subprocess.CompletedProcess[str]":
    ejecutable = shutil.which("aws")
    if ejecutable is None:
        return subprocess.CompletedProcess(argumentos, 127, "", "CLI de AWS no disponible")
    comando = [ejecutable, *argumentos]
    if perfil:
        comando += ["--profile", perfil]
    try:
        return subprocess.run(comando, capture_output=True, text=True, timeout=600, check=False)
    except (subprocess.TimeoutExpired, OSError) as exc:
        return subprocess.CompletedProcess(comando, 124, "", f"fallo de ejecucion: {type(exc).__name__}")


def _put(objeto: Objeto, bucket: str, region: str, ejecutor: Ejecutor, perfil: str | None) -> tuple[str, dict]:
    argumentos = [
        "s3api", "put-object", "--bucket", bucket, "--key", objeto.clave, "--body", str(objeto.archivo),
        "--checksum-algorithm", "SHA256", "--checksum-sha256", objeto.sha256_b64,
        "--server-side-encryption", "AES256", "--if-none-match", "*", "--region", region, "--output", "json",
    ]
    r = ejecutor(argumentos, perfil)
    clase = clasificar_put(r.returncode, r.stderr)
    cuerpo: dict = {}
    if clase == PUBLICADO:
        try:
            cuerpo = json.loads(r.stdout or "{}")
        except ValueError:
            cuerpo = {}
    return clase, cuerpo


def validar_objetos(objetos: list[Objeto]) -> list[str]:
    """El SHA-256 declarado debe coincidir con los bytes locales: nunca se publica algo no verificado."""
    problemas: list[str] = []
    for o in objetos:
        if not PATRON_CLAVE.fullmatch(o.clave):
            problemas.append(f"CLAVE_INVALIDA {o.clave}")
            continue
        if not PATRON_SHA256.fullmatch(o.sha256):
            problemas.append(f"SHA256_INVALIDO {o.clave}")
            continue
        if not o.archivo.is_file():
            problemas.append(f"ARCHIVO_AUSENTE {o.clave}")
            continue
        if _sha256_archivo(o.archivo) != o.sha256:
            problemas.append(f"SHA256_LOCAL_DISTINTO {o.clave}")
    return problemas


def _hash_archivo(ruta: Path, algoritmo: str) -> str:
    h = hashlib.new(algoritmo)
    with ruta.open("rb") as f:
        for bloque in iter(lambda: f.read(1024 * 1024), b""):
            h.update(bloque)
    return h.hexdigest()


def _sha256_archivo(ruta: Path) -> str:
    return _hash_archivo(ruta, "sha256")


def publicar(
    objetos: list[Objeto], bucket: str, region: str = "us-east-2", ejecutor: Ejecutor = _aws_real,
    perfil: str | None = None,
) -> dict:
    """Publica en orden; un 412 solo continua si el ChecksumSHA256 remoto es el digest aprobado."""
    problemas = validar_objetos(objetos)
    if problemas:
        return {
            "resultado": "ENTRADA_INVALIDA", "publicados": [], "verificados_existentes": [],
            "pendientes": [o.clave for o in objetos],
            "detalle": [{"clave": "-", "clase": p} for p in problemas], "fase_bloqueo": "S3_NO_PUBLICADO",
        }
    publicados: list[str] = []
    verificados: list[str] = []
    detalle: list[dict] = []
    for indice, objeto in enumerate(objetos):
        clase, cuerpo = _put(objeto, bucket, region, ejecutor, perfil)
        if clase == PUBLICADO and cuerpo.get("ChecksumSHA256") != objeto.sha256_b64:
            clase = "CHECKSUM_DEVUELTO_DISTINTO"
        if clase == EXISTENTE:
            # 412: solo se acepta con prueba criptografica (ChecksumSHA256 == digest aprobado).
            clase = verificar_checksum_remoto(objeto, bucket, region, ejecutor, perfil)
        detalle.append({"clave": objeto.clave, "clase": clase})
        if clase == PUBLICADO:
            publicados.append(objeto.clave)
            continue
        if clase == VERIFICADO_SHA256:
            verificados.append(objeto.clave)
            continue
        pendientes = [o.clave for o in objetos[indice:]]
        # Solo un 403 con certeza de no haber escrito nada y sin objetos resueltos deja el bucket sin residuo.
        sin_residuo = not publicados and not verificados and clase == IDENTIDAD_NO_AUTORIZADA
        resultado = {
            "resultado": "SIN_PUBLICAR" if sin_residuo else "PARCIAL",
            "publicados": publicados, "verificados_existentes": verificados, "pendientes": pendientes,
            "detalle": detalle, "fase_bloqueo": "S3_NO_PUBLICADO" if sin_residuo else "S3_PARCIAL",
        }
        if clase == "VERIFICACION_DENEGADA":
            resultado["PERMISOS_REQUERIDOS"] = [permisos_requeridos(objeto, bucket)]
        return resultado
    return {
        "resultado": "COMPLETA", "publicados": publicados, "verificados_existentes": verificados, "pendientes": [],
        "detalle": detalle, "fase_bloqueo": "S3_COMPLETA",
    }


# --------------------------------------------------------------------------------------------------
# Ayuda de recuperacion ASISTIDA del propietario (verificacion LIMITADA; nunca alimenta al CD)
# --------------------------------------------------------------------------------------------------
def _buscar_exacto(salida: str, clave: str) -> dict | None:
    if not (salida or "").strip():
        return None
    datos = json.loads(salida)
    for entrada in (datos or {}).get("Contents") or []:
        if entrada.get("Key") == clave:  # el prefijo puede coincidir con claves mas largas
            return entrada
    return None


def _listar(clave: str, bucket: str, region: str, ejecutor: Ejecutor, perfil: str | None) -> tuple[str, dict | None]:
    argumentos = [
        "s3api", "list-objects-v2", "--bucket", bucket, "--prefix", clave, "--region", region, "--output", "json",
    ]
    r = ejecutor(argumentos, perfil)
    if r.returncode != 0:
        texto = r.stderr or ""
        if "AccessDenied" in texto or "(403)" in texto:
            return "LISTADO_NO_AUTORIZADO", None  # jamas equivale a "no existe"
        return "ERROR_LISTADO", None
    try:
        return "OK", _buscar_exacto(r.stdout, clave)
    except ValueError:
        return "ERROR_LISTADO", None


def comparar_existente(objeto: Objeto, entrada: dict) -> tuple[bool, str]:
    """Compara el objeto remoto (Size y ETag) con el local. Rechaza cualquier duda. NO es prueba de SHA-256."""
    tamano_local = objeto.archivo.stat().st_size
    if entrada.get("Size") != tamano_local:
        return False, "DISCREPANTE_TAMANO"
    etag = str(entrada.get("ETag", "")).strip('"')
    if "-" in etag:
        return False, "ETAG_MULTIPARTE_NO_VALE_COMO_IDENTIDAD"
    if etag != _hash_archivo(objeto.archivo, "md5"):
        return False, "DISCREPANTE_ETAG"
    return True, "COINCIDE"


def reanudar(
    objetos: list[Objeto], bucket: str, region: str = "us-east-2", *, listar_ejecutor: Ejecutor = _aws_real,
    publicar_ejecutor: Ejecutor = _aws_real, perfil_listado: str | None = None, perfil_publicador: str | None = None,
) -> dict:
    etiqueta = {"verificacion": ETIQUETA_VERIFICACION_LIMITADA, "alimenta_al_cd": False}
    problemas = validar_objetos(objetos)
    if problemas:
        return {"resultado": "ENTRADA_INVALIDA", "completa": False, "detalle": [{"clave": "-", "clase": p} for p in problemas], **etiqueta}
    detalle: list[dict] = []
    for objeto in objetos:
        estado, entrada = _listar(objeto.clave, bucket, region, listar_ejecutor, perfil_listado)
        if estado != "OK":
            detalle.append({"clave": objeto.clave, "clase": estado})
            return {"resultado": "RECHAZADA", "completa": False, "detalle": detalle, **etiqueta}
        if entrada is not None:
            coincide, motivo = comparar_existente(objeto, entrada)
            detalle.append({"clave": objeto.clave, "clase": "YA_PRESENTE_COINCIDENTE" if coincide else motivo})
            if not coincide:
                return {"resultado": "RECHAZADA", "completa": False, "detalle": detalle, **etiqueta}
            continue
        clase, cuerpo = _put(objeto, bucket, region, publicar_ejecutor, perfil_publicador)
        if clase == PUBLICADO and cuerpo.get("ChecksumSHA256") != objeto.sha256_b64:
            clase = "CHECKSUM_DEVUELTO_DISTINTO"
        if clase == PUBLICADO:
            detalle.append({"clave": objeto.clave, "clase": "PUBLICADO_AHORA"})
            continue
        if clase == EXISTENTE:
            # Alguien lo creo entre el listado y el put: se vuelve a comparar UNA vez; nunca se asume que coincide.
            estado2, entrada2 = _listar(objeto.clave, bucket, region, listar_ejecutor, perfil_listado)
            if estado2 == "OK" and entrada2 is not None:
                coincide, motivo = comparar_existente(objeto, entrada2)
                detalle.append({"clave": objeto.clave, "clase": "CARRERA_COINCIDENTE" if coincide else motivo})
                if coincide:
                    continue
                return {"resultado": "RECHAZADA", "completa": False, "detalle": detalle, **etiqueta}
        detalle.append({"clave": objeto.clave, "clase": clase})
        return {"resultado": "RECHAZADA", "completa": False, "detalle": detalle, **etiqueta}
    return {"resultado": "COMPLETA", "completa": True, "detalle": detalle, "fase_bloqueo": "S3_COMPLETA", **etiqueta}


# --------------------------------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------------------------------
def _objeto(texto: str) -> Objeto:
    partes = texto.split("|")
    if len(partes) != 3:
        raise argparse.ArgumentTypeError("formato: clave|archivo|sha256")
    return Objeto(partes[0], Path(partes[1]), partes[2].lower())


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(description="Publicacion S3 inmutable y verificable (Q31-E3)")
    p.add_argument("--region", default="us-east-2")
    sub = p.add_subparsers(dest="comando", required=True)
    a = sub.add_parser("publicar", help="CD: publica; un 412 solo se acepta con ChecksumSHA256 igual al digest aprobado")
    a.add_argument("--bucket", required=True)
    a.add_argument("--objeto", type=_objeto, action="append", required=True)
    a.add_argument("--perfil")
    a.add_argument("--salida", type=Path)
    b = sub.add_parser("reanudar", help="AYUDA ASISTIDA del propietario (verificacion limitada ETag/MD5, no SHA-256; no alimenta al CD)")
    b.add_argument("--bucket", required=True)
    b.add_argument("--objeto", type=_objeto, action="append", required=True)
    b.add_argument("--perfil-listado", required=True, help="identidad de administracion (ListBucket)")
    b.add_argument("--perfil-publicador", required=True, help="identidad publicadora (PutObject)")
    b.add_argument("--actualizar-bloqueo", action="store_true", help="si completa, fase S3_COMPLETA en el bloqueo")
    b.add_argument("--run-id", default="")
    b.add_argument("--perfil-ssm", default=None)
    b.add_argument("--salida", type=Path)
    try:
        args = p.parse_args(argv)
    except SystemExit as exc:
        return 3 if exc.code not in (0, None) else 0

    if args.comando == "publicar":
        resultado = publicar(args.objeto, args.bucket, args.region, perfil=args.perfil)
        ok = resultado["resultado"] == "COMPLETA"
    else:
        resultado = reanudar(
            args.objeto, args.bucket, args.region, perfil_listado=args.perfil_listado,
            perfil_publicador=args.perfil_publicador,
        )
        ok = bool(resultado.get("completa"))
        if ok and args.actualizar_bloqueo:
            import bloqueo_promocion as bq

            if not args.run_id:
                resultado["bloqueo"] = {"ok": False, "codigo": "RUN_ID_OBLIGATORIO"}
                ok = False
            else:
                backend = bq.BackendAws(region=args.region, perfil=args.perfil_ssm)
                resultado["bloqueo"] = bq.actualizar_fase(backend, args.run_id, "S3_COMPLETA")
                ok = bool(resultado["bloqueo"]["ok"])
    texto = json.dumps(resultado, ensure_ascii=False, sort_keys=True)
    if args.salida:
        args.salida.write_text(texto, encoding="utf-8")
    print(texto)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
