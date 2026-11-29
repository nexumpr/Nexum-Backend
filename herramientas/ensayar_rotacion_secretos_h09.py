#!/usr/bin/env python3
"""Ensayo local de rotación del bundle RFC-004 (H09).

No contacta AWS, no lee secretos reales y no publica nada. Simula el contrato
operativo de un bundle v3:

- esquema compatible con el bootstrap de `infra/terraform/modules/computo`;
- escritura condicional ``If-Match`` (o ``If-None-Match: *`` en la creación);
- conservación del historial y rollback a una versión anterior;
- compatibilidad de variables entre la versión actual y la nueva;
- plan de rollout que preserva dos nodos sanos y no reinicia ambos a la vez.

Los valores usados en las pruebas son sintéticos. La herramienta imprime solo
nombres de variables, versiones y hashes; nunca valores.

Códigos: 0 correcto, 1 rechazado, 2 uso o bundle inválido.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

PATRON_CLAVE = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")
PATRON_VERSION = re.compile(r"^v(\d+)(?:\.(\d+))?(?:\.(\d+))?$")

# Variables que el runtime de producción necesita para arrancar y autenticar.
# No se exige que existan en un bundle de prueba antiguo, pero una rotación no
# puede eliminarlas.
VARIABLES_RUNTIME_OBLIGATORIAS = (
    "APP_ENV",
    "AWS_REGION",
    "DYNAMODB_TABLE",
    "REDIS_ADDR",
    "REDIS_TLS",
    "REDIS_USER",
    "JWT_KEY_ID",
    "JWT_PRIVATE_KEY_PEM_B64",
)

CLAVES_B64_32 = {
    "LOGIN_RATE_LIMIT_HMAC_KEY_B64",
    "NEXUM_PUSH_TOKEN_KEY_B64",
    "NEXUM_NOTIFICATION_CURSOR_KEY_B64",
    "PASSWORD_RESET_SEAL_KEY_B64",
}

CLAVES_FCM = ("NEXUM_FCM_CREDENTIALS_JSON", "FCM_SERVICE_ACCOUNT_JSON")

# Patrones de material que NUNCA debe viajar en un bundle de ensayo. No son
# valores: son expresiones de detección.
PATRONES_MATERIAL_REAL = (
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
    re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{35}"),
)


class ErrorRotacion(Exception):
    """Bundle, precondición o plan rechazado (código 1)."""


class ErrorUso(Exception):
    """Entrada inválida (código 2)."""


def _material_real(texto: str) -> bool:
    return any(patron.search(texto) for patron in PATRONES_MATERIAL_REAL)


def _validar_base64(nombre: str, valor: str) -> bytes:
    try:
        crudo = base64.b64decode(valor, validate=True)
    except Exception as exc:
        raise ErrorRotacion(f"'{nombre}' no es base64 estándar válido") from exc
    if not crudo:
        raise ErrorRotacion(f"'{nombre}' decodifica a cero bytes")
    return crudo


def validar_bundle(datos: Any) -> dict[str, Any]:
    """Valida el esquema que consume el bootstrap y devuelve una copia normalizada."""
    if not isinstance(datos, Mapping):
        raise ErrorRotacion("El bundle debe ser un objeto JSON.")
    version = datos.get("version")
    if not isinstance(version, str) or not version.strip():
        raise ErrorRotacion("El bundle no tiene 'version'.")
    if not PATRON_VERSION.fullmatch(version.strip()):
        raise ErrorRotacion(f"Versión de bundle no admitida: {version!r}.")
    variables = datos.get("variables")
    if not isinstance(variables, Mapping) or not variables:
        raise ErrorRotacion("El bundle no tiene 'variables' o está vacío.")

    normalizadas: dict[str, str] = {}
    for clave, valor in variables.items():
        if not isinstance(clave, str) or not PATRON_CLAVE.fullmatch(clave):
            raise ErrorRotacion(f"Clave inválida en el bundle: {clave!r}.")
        if not isinstance(valor, str):
            raise ErrorRotacion(f"El valor de '{clave}' no es texto.")
        if any(caracter in valor for caracter in "\n\r\0"):
            raise ErrorRotacion(f"El valor de '{clave}' contiene salto de línea o NUL.")
        if not valor.strip():
            raise ErrorRotacion(f"El valor de '{clave}' está vacío.")
        decodificado: bytes | None = None
        if clave.endswith("_B64"):
            decodificado = _validar_base64(clave, valor)
            if clave in CLAVES_B64_32 and len(decodificado) != 32:
                raise ErrorRotacion(f"'{clave}' debe decodificar a 32 bytes.")
        if clave in CLAVES_FCM:
            try:
                json.loads(valor)
            except ValueError as exc:
                raise ErrorRotacion(f"'{clave}' no contiene JSON válido.") from exc
        if _material_real(valor):
            raise ErrorRotacion(f"'{clave}' parece contener material real; el ensayo solo admite datos sintéticos.")
        if decodificado is not None:
            try:
                texto_decodificado = decodificado.decode("utf-8")
            except UnicodeDecodeError:
                texto_decodificado = ""
            if _material_real(texto_decodificado):
                raise ErrorRotacion(
                    f"'{clave}' decodifica a material real; el ensayo solo admite datos sintéticos."
                )
        normalizadas[clave] = valor

    if "APP_ENV" not in normalizadas or not normalizadas["APP_ENV"].strip():
        raise ErrorRotacion("El bundle no contiene la variable obligatoria APP_ENV.")
    return {"version": version.strip(), "variables": normalizadas}


def _version_numero(version: str) -> int:
    coincidencia = PATRON_VERSION.fullmatch(version.strip())
    if not coincidencia:
        return 0
    return int(coincidencia.group(1))


def _etag_simulado(contenido: bytes) -> str:
    # ETag de simulación, no MD5 de S3. Se documenta que no es el ETag real.
    return '"' + hashlib.sha256(contenido).hexdigest()[:32] + '"'


@dataclass(frozen=True)
class Bundle:
    version_id: str
    contenido: bytes
    sha256: str
    version: str
    variables: Mapping[str, str]
    etag: str

    @classmethod
    def desde_contenido(cls, version_id: str, contenido: bytes, etag: str | None = None) -> "Bundle":
        if not version_id.strip():
            raise ErrorRotacion("La versión necesita un identificador.")
        try:
            datos = json.loads(contenido.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise ErrorRotacion(f"El bundle no es JSON UTF-8 válido: {exc}") from exc
        normalizado = validar_bundle(datos)
        return cls(
            version_id=version_id.strip(),
            contenido=contenido,
            sha256=hashlib.sha256(contenido).hexdigest(),
            version=normalizado["version"],
            variables=dict(normalizado["variables"]),
            etag=etag or _etag_simulado(contenido),
        )

    def publico(self) -> dict[str, Any]:
        return {
            "version_id": self.version_id,
            "version": self.version,
            "etag": self.etag,
            "sha256": self.sha256,
            "bytes": len(self.contenido),
            "variables_nombres": sorted(self.variables),
        }


class AlmacenSimulado:
    """Versiones de un objeto S3 simulado; nunca toca AWS."""

    def __init__(self, inicial: Bundle):
        self._historial: list[Bundle] = [inicial]

    @property
    def actual(self) -> Bundle:
        return self._historial[-1]

    def put(
        self,
        contenido: bytes,
        *,
        version_id: str,
        if_match: str | None = None,
        if_none_match: bool = False,
    ) -> Bundle:
        if if_none_match and len(self._historial) > 0:
            raise ErrorRotacion("PRECONDICION_FALLIDA_412: el objeto ya existe y se pidió If-None-Match.")
        if any(bundle.version_id == version_id for bundle in self._historial):
            raise ErrorRotacion(f"VERSION_DUPLICADA: {version_id!r} ya existe en el historial.")
        if self._historial:
            if if_match is None:
                raise ErrorRotacion("IF_MATCH_OBLIGATORIO: una rotación exige la versión actual.")
            if if_match != self.actual.etag:
                raise ErrorRotacion(
                    f"PRECONDICION_FALLIDA_412: If-Match {if_match!r} no coincide con {self.actual.etag!r}."
                )
        elif not if_none_match:
            raise ErrorRotacion("IF_NONE_MATCH_OBLIGATORIO: la creación de una versión nueva exige If-None-Match.")
        nuevo = Bundle.desde_contenido(version_id, contenido)
        self._historial.append(nuevo)
        return nuevo

    def get(self, version_id: str | None = None) -> Bundle:
        if version_id is None:
            return self.actual
        for bundle in self._historial:
            if bundle.version_id == version_id:
                return bundle
        raise ErrorRotacion(f"VERSION_NO_ENCONTRADA: {version_id!r}.")

    def historial(self) -> list[dict[str, Any]]:
        return [bundle.publico() for bundle in self._historial]

    def restaurar(self, *, version_id_objetivo: str, version_id_nuevo: str, if_match: str | None = None) -> dict[str, Any]:
        objetivo = self.get(version_id_objetivo)
        anterior = self.actual
        restaurado = self.put(
            objetivo.contenido,
            version_id=version_id_nuevo,
            if_match=if_match if if_match is not None else anterior.etag,
        )
        return {
            "estado": "ROLLBACK_SIMULADO",
            "desde": anterior.publico(),
            "hacia": objetivo.publico(),
            "nuevo": restaurado.publico(),
            "contenido_restaurado": restaurado.sha256 == objetivo.sha256,
        }


def comparar_bundles(
    anterior: Bundle,
    nuevo: Bundle,
    *,
    permitir_eliminar: Sequence[str] = (),
) -> dict[str, Any]:
    eliminadas = sorted(set(anterior.variables) - set(nuevo.variables) - set(permitir_eliminar))
    faltan_runtime = sorted(set(VARIABLES_RUNTIME_OBLIGATORIAS) - set(nuevo.variables))
    nuevas = sorted(set(nuevo.variables) - set(anterior.variables))
    cambiadas = sorted(
        clave
        for clave in set(anterior.variables) & set(nuevo.variables)
        if anterior.variables[clave] != nuevo.variables[clave]
    )
    version_ok = _version_numero(nuevo.version) > _version_numero(anterior.version)
    motivos: list[str] = []
    if eliminadas:
        motivos.append("VARIABLES_ELIMINADAS: " + ", ".join(eliminadas))
    if faltan_runtime:
        motivos.append("VARIABLES_RUNTIME_AUSENTES: " + ", ".join(faltan_runtime))
    if not version_ok:
        motivos.append(
            f"VERSION_NO_INCREMENTA: {anterior.version} -> {nuevo.version}"
        )
    return {
        "compatible": not motivos,
        "version_anterior": anterior.version,
        "version_nueva": nuevo.version,
        "variables_eliminadas": eliminadas,
        "variables_nuevas": nuevas,
        "variables_cambiadas": cambiadas,
        "faltan_runtime": faltan_runtime,
        "motivos": motivos,
    }


def plan_rollout(
    *,
    nodos: int = 2,
    maximo: int = 3,
    min_healthy: int = 100,
    reinicio_simultaneo: bool = False,
    usa_instance_refresh: bool = True,
) -> dict[str, Any]:
    problemas: list[str] = []
    if nodos < 2:
        problemas.append("CAPACIDAD_INSUFICIENTE: se requieren dos nodos sanos.")
    if maximo < 3:
        problemas.append(
            "CAPACIDAD_TRANSITORIA_INSUFICIENTE: con MinHealthyPercentage=100 y max=2 no se puede reemplazar un nodo conservando dos sanos."
        )
    if min_healthy < 100:
        problemas.append("SIN_GARANTIA_CAPACIDAD: MinHealthyPercentage debe ser 100.")
    if reinicio_simultaneo:
        problemas.append("REINICIO_DESTRUCTIVO: no se reinician ambos nodos a la vez.")
    if not usa_instance_refresh:
        problemas.append(
            "MECANISMO_NO_VERIFICADO: el bundle se lee en el arranque; la versión nueva se aplica por reemplazo rolling."
        )
    aceptado = not problemas
    return {
        "estado": "ROTACION_ROLLING_NO_DESTRUCTIVA" if aceptado else "RECHAZADO",
        "aceptado": aceptado,
        "nodos_sanos_minimos": 2,
        "nodos_declarados": nodos,
        "capacidad_maxima_transitoria": maximo,
        "min_healthy_percentage": min_healthy,
        "requiere_instance_refresh": usa_instance_refresh,
        "reinicio_simultaneo": reinicio_simultaneo,
        "interrupcion_servicio_esperada": bool(problemas) or reinicio_simultaneo,
        "problemas": problemas,
        "mecanismo": (
            "El bundle se lee en el arranque de cada instancia; la rotación se aplica publicando "
            "la versión nueva y reemplazando nodos de forma rolling con dos sanos. No hay hot-reload "
            "ni reinicio simultáneo."
        ),
        "no_requiere_reinicio_destructivo": aceptado,
    }


def _cargar_json(ruta: str) -> Any:
    try:
        return json.loads(Path(ruta).read_text(encoding="utf-8"))
    except OSError as exc:
        raise ErrorUso(f"No se puede leer {ruta}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ErrorUso(f"{ruta} no es JSON válido: {exc}") from exc


def _bundle_desde_archivo(ruta: str, version_id: str) -> Bundle:
    contenido = Path(ruta).read_bytes()
    return Bundle.desde_contenido(version_id, contenido)


def construir_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ensayar_rotacion_secretos_h09.py",
        description="Ensayo local de rotación del bundle RFC-004. Sin AWS y sin secretos reales.",
    )
    sub = parser.add_subparsers(dest="comando", required=True)

    validar = sub.add_parser("validar", help="Valida el esquema y muestra solo metadatos")
    validar.add_argument("--bundle", required=True)
    validar.add_argument("--salida", default=None)

    rotar = sub.add_parser("rotar", help="Simula la publicación condicional de una versión nueva")
    rotar.add_argument("--actual", required=True)
    rotar.add_argument("--nuevo", required=True)
    rotar.add_argument("--version-id", required=True)
    rotar.add_argument("--if-match", default=None)
    rotar.add_argument("--permitir-eliminar", action="append", default=[])
    rotar.add_argument("--salida", default=None)

    rollback = sub.add_parser("rollback", help="Simula un rollback a una versión anterior")
    rollback.add_argument("--objetivo", required=True, help="Archivo de la versión a restaurar")
    rollback.add_argument("--version-id-objetivo", required=True)
    rollback.add_argument("--actual", required=True, help="Archivo de la versión actual")
    rollback.add_argument("--version-id-actual", required=True)
    rollback.add_argument("--version-id-nuevo", required=True)
    rollback.add_argument("--if-match", default=None)
    rollback.add_argument("--salida", default=None)

    plan = sub.add_parser("plan-rollout", help="Evalúa el plan de reemplazo rolling")
    plan.add_argument("--nodos", type=int, default=2)
    plan.add_argument("--maximo", type=int, default=3)
    plan.add_argument("--min-healthy", type=int, default=100)
    plan.add_argument("--reinicio-simultaneo", action="store_true")
    plan.add_argument("--sin-instance-refresh", action="store_true")
    plan.add_argument("--salida", default=None)
    return parser


def ejecutar(argv: Sequence[str] | None = None) -> tuple[int, dict[str, Any]]:
    args = construir_parser().parse_args(list(argv) if argv is not None else None)
    if args.comando == "validar":
        bundle = _bundle_desde_archivo(args.bundle, "validacion")
        resultado = {"estado": "BUNDLE_VALIDO", "bundle": bundle.publico(), "aws_consultado": False}
    elif args.comando == "rotar":
        actual = _bundle_desde_archivo(args.actual, "actual")
        nuevo_contenido = Path(args.nuevo).read_bytes()
        nuevo = Bundle.desde_contenido(args.version_id, nuevo_contenido)
        comparacion = comparar_bundles(actual, nuevo, permitir_eliminar=args.permitir_eliminar)
        if not comparacion["compatible"]:
            return 1, {
                "estado": "ROTACION_RECHAZADA",
                "comparacion": comparacion,
                "actual": actual.publico(),
                "nuevo": nuevo.publico(),
                "aws_consultado": False,
            }
        almacen = AlmacenSimulado(actual)
        try:
            publicado = almacen.put(
                nuevo_contenido,
                version_id=args.version_id,
                if_match=args.if_match if args.if_match is not None else actual.etag,
            )
        except ErrorRotacion as exc:
            return 1, {
                "estado": "ROTACION_RECHAZADA",
                "motivo": str(exc),
                "actual": actual.publico(),
                "nuevo": nuevo.publico(),
                "aws_consultado": False,
            }
        resultado = {
            "estado": "ROTACION_SIMULADA",
            "actual": actual.publico(),
            "nuevo": publicado.publico(),
            "comparacion": comparacion,
            "historial": almacen.historial(),
            "publicado_en_s3": False,
            "aws_consultado": False,
        }
    elif args.comando == "rollback":
        objetivo = _bundle_desde_archivo(args.objetivo, args.version_id_objetivo)
        actual = _bundle_desde_archivo(args.actual, args.version_id_actual)
        almacen = AlmacenSimulado(objetivo)
        almacen.put(actual.contenido, version_id=actual.version_id, if_match=objetivo.etag)
        resultado = almacen.restaurar(
            version_id_objetivo=objetivo.version_id,
            version_id_nuevo=args.version_id_nuevo,
            if_match=args.if_match if args.if_match is not None else actual.etag,
        )
        resultado["aws_consultado"] = False
    elif args.comando == "plan-rollout":
        resultado = plan_rollout(
            nodos=args.nodos,
            maximo=args.maximo,
            min_healthy=args.min_healthy,
            reinicio_simultaneo=args.reinicio_simultaneo,
            usa_instance_refresh=not args.sin_instance_refresh,
        )
        resultado["aws_consultado"] = False
    else:  # pragma: no cover
        raise ErrorUso(f"Comando desconocido: {args.comando!r}")

    if args.salida:
        Path(args.salida).write_text(
            json.dumps(resultado, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    return (1 if resultado.get("estado") in ("ROTACION_RECHAZADA", "RECHAZADO") else 0), resultado


def main(argv: Sequence[str] | None = None) -> int:
    try:
        codigo, resultado = ejecutar(argv)
    except ErrorUso as exc:
        print(f"USO_INVALIDO: {exc}", file=sys.stderr)
        return 2
    except ErrorRotacion as exc:
        print(f"ROTACION_RECHAZADA: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(resultado, ensure_ascii=False, indent=2, sort_keys=True))
    return codigo


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
