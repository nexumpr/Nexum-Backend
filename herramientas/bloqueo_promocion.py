#!/usr/bin/env python3
"""Bloqueo compartido de promociones (CD y procedimiento asistido) sobre SSM Parameter Store (Q31-E3).

Un unico parametro estandar (gratuito) `/nexum/h08i/promocion/bloqueo` actua como cerrojo:

- ADQUISICION ATOMICA: `put-parameter` SIN `--overwrite` falla si el parametro ya existe, de modo que
  dos promociones simultaneas no pueden ser ambas titulares.
- PERSISTENCIA: el parametro sobrevive a la desaparicion del runner o de la sesion del operador. El estado
  necesario para recuperar (fase, version previa, id del refresh propio) vive aqui, no en artefactos del runner.
- TITULARIDAD: solo el titular (`run_id`) actualiza fases, pasa a reconciliacion o libera.
- SIN RUTA DE BORRADO PARA EL CD: SSM no tiene borrado ni escritura condicional. El rol de CD solo tendra
  Get/Put; `liberar` y `forzar` los ejecuta unicamente el propietario con herramienta asistida, exigiendo el
  `run_id` esperado (debe coincidir con el titular leido), ausencia de Instance Refresh activo y la confirmacion
  `--confirmo-propietario nexumpr`. Ninguna ejecucion antigua puede eliminar el bloqueo de una promocion nueva.
- RECONCILIACION: tras un despliegue exitoso (o recuperado) el estado pasa a RECONCILIACION_PENDIENTE y
  bloquea toda promocion y todo `apply` mutante hasta que el propietario verifique `No changes` de la IaC.
- RECUPERACION: `forzar` es una excepcion autorizada por el propietario; nunca libera con un Instance Refresh
  activo y deja rastro.

Limitacion declarada: SSM no ofrece escritura condicional. Las actualizaciones posteriores a la adquisicion
son lectura-verificacion-escritura (no atomicas); solo el titular las hace y `forzar` exige un propietario
humano. La atomicidad estricta existe unicamente en la adquisicion.

Sin dependencias de terceros. El backend AWS usa la CLI (`aws ssm`) por subprocess; las pruebas usan un
backend en memoria o de archivo. Codigos de salida: 0 permitido, 1 denegado/rechazado, 2 error de acceso
(falla cerrado), 3 uso incorrecto.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

PARAMETRO_POR_DEFECTO = "/nexum/h08i/promocion/bloqueo"
REGION_POR_DEFECTO = "us-east-2"
PROPIETARIO_REPOSITORIO = "nexumpr"
VARIABLE_IAC = "asg_launch_template_version"

ESTADO_ACTIVA = "ACTIVA"
ESTADO_RECONCILIACION = "RECONCILIACION_PENDIENTE"

FASES = (
    "ADQUIRIDA",
    "PREFLIGHT_OK",
    "S3_PUBLICANDO",
    "S3_PARCIAL",
    "S3_NO_PUBLICADO",
    "S3_COMPLETA",
    "ASG_MAX3",
    "ASG_LT_APLICADA",
    "REFRESH_INICIADO",
    "REFRESH_COMPLETADO",
    "VERIFICADO",
    "RECUPERACION_EN_CURSO",
    "RECUPERADA",
    "RECUPERACION_FALLIDA",
)

# Grafo de fases permitido. Una fase siempre puede repetirse (actualizacion idempotente de campos).
TRANSICIONES: dict[str, set[str]] = {
    "ADQUIRIDA": {"PREFLIGHT_OK"},
    "PREFLIGHT_OK": {"S3_PUBLICANDO"},
    "S3_PUBLICANDO": {"S3_PARCIAL", "S3_NO_PUBLICADO", "S3_COMPLETA"},
    "S3_PARCIAL": {"S3_COMPLETA"},  # solo tras la reanudacion verificada del propietario
    "S3_NO_PUBLICADO": set(),
    "S3_COMPLETA": {"ASG_MAX3"},
    "ASG_MAX3": {"ASG_LT_APLICADA"},
    "ASG_LT_APLICADA": {"REFRESH_INICIADO"},
    "REFRESH_INICIADO": {"REFRESH_COMPLETADO"},
    "REFRESH_COMPLETADO": {"VERIFICADO"},
    "VERIFICADO": set(),
    "RECUPERACION_EN_CURSO": {"RECUPERADA", "RECUPERACION_FALLIDA"},
    "RECUPERADA": set(),
    "RECUPERACION_FALLIDA": {"RECUPERACION_EN_CURSO"},
}

# Fases en las que el ASG pudo ser modificado (la fase se registra ANTES de mutar: intencion primero).
FASES_CON_MUTACION_ASG = frozenset(
    {
        "ASG_MAX3",
        "ASG_LT_APLICADA",
        "REFRESH_INICIADO",
        "REFRESH_COMPLETADO",
        "VERIFICADO",
        "RECUPERACION_EN_CURSO",
        "RECUPERADA",
        "RECUPERACION_FALLIDA",
    }
)
for _origen in ("ASG_MAX3", "ASG_LT_APLICADA", "REFRESH_INICIADO", "REFRESH_COMPLETADO", "VERIFICADO"):
    TRANSICIONES[_origen] = TRANSICIONES[_origen] | {"RECUPERACION_EN_CURSO"}

# Fases en las que el titular puede liberar sin reconciliacion: no hay residuo que reconciliar.
FASES_LIBERABLES_SIN_RECONCILIACION = frozenset({"ADQUIRIDA", "PREFLIGHT_OK", "S3_NO_PUBLICADO", "S3_COMPLETA"})
FASES_PARA_RECONCILIAR = frozenset({"VERIFICADO", "RECUPERADA"})

REFRESH_ACTIVOS = frozenset({"Pending", "InProgress", "Cancelling", "Baking", "RollbackInProgress"})

PATRON_RUN_ID = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")
PATRON_PROPIETARIO = re.compile(r"^[A-Za-z0-9_.@-]{1,64}$")
PATRON_RELEASE = re.compile(r"^v\d+\.\d+\.\d+\+[0-9a-f]{12}$")
PATRON_LT = re.compile(r"^[0-9]{1,6}$")
PATRON_REFRESH = re.compile(r"^[0-9A-Za-z-]{8,64}$")
PATRON_CLAVE_S3 = re.compile(r"^releases/[A-Za-z0-9._+/-]{1,200}$")
ORIGENES = ("cd", "asistido")
MAX_RASTRO = 12
MIN_MOTIVO = 15
MAX_ANTIGUEDAD_REFRESHES_S = 900


class ErrorAcceso(Exception):
    """No se pudo consultar o modificar el parametro (permisos, red, CLI ausente, respuesta invalida)."""


def _ahora() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --------------------------------------------------------------------------------------------------
# Backends
# --------------------------------------------------------------------------------------------------
class Backend(ABC):
    """Almacen de un unico valor con creacion atomica sin sobrescritura."""

    @abstractmethod
    def crear(self, valor: str) -> bool:
        """True si lo creo; False si ya existia (nunca sobrescribe)."""

    @abstractmethod
    def leer(self) -> str | None:
        """Valor actual o None si no existe. Lanza ErrorAcceso si no se puede determinar."""

    def leer_versionado(self) -> tuple[str | None, int | None]:
        """(valor, version). La version es None si el backend no la ofrece (SSM la incrementa en cada escritura)."""
        return self.leer(), None

    @abstractmethod
    def sobrescribir(self, valor: str) -> int | None:
        """Reemplaza el valor existente; devuelve la version resultante si el backend la ofrece."""

    @abstractmethod
    def eliminar(self) -> None:
        """Elimina el valor (idempotente)."""


class BackendMemoria(Backend):
    """Backend de pruebas; `crear` es atomico bajo un cerrojo de hilos."""

    def __init__(self, valor: str | None = None, *, fallo_acceso: bool = False) -> None:
        self._valor = valor
        self._version = 1
        self._cerrojo = threading.Lock()
        self.fallo_acceso = fallo_acceso
        self.escrituras = 0

    def _comprobar(self) -> None:
        if self.fallo_acceso:
            raise ErrorAcceso("SSM no accesible (simulado)")

    def crear(self, valor: str) -> bool:
        self._comprobar()
        with self._cerrojo:
            if self._valor is not None:
                return False
            self._valor = valor
            self._version = 1
            self.escrituras += 1
            return True

    def leer(self) -> str | None:
        self._comprobar()
        with self._cerrojo:
            return self._valor

    def leer_versionado(self) -> tuple[str | None, int | None]:
        self._comprobar()
        with self._cerrojo:
            return self._valor, (self._version if self._valor is not None else None)

    def sobrescribir(self, valor: str) -> int | None:
        self._comprobar()
        with self._cerrojo:
            self._valor = valor
            self._version += 1
            self.escrituras += 1
            return self._version

    def eliminar(self) -> None:
        self._comprobar()
        with self._cerrojo:
            self._valor = None
            self.escrituras += 1


class BackendArchivo(Backend):
    """Backend local SOLO PARA PRUEBAS de la CLI. No sustituye al parametro SSM."""

    def __init__(self, ruta: Path) -> None:
        self.ruta = Path(ruta)

    def crear(self, valor: str) -> bool:
        try:
            descriptor = os.open(self.ruta, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            return False
        except OSError as exc:
            raise ErrorAcceso(f"no se pudo crear el archivo: {exc}") from exc
        with os.fdopen(descriptor, "w", encoding="utf-8") as archivo:
            archivo.write(valor)
        return True

    def leer(self) -> str | None:
        try:
            return self.ruta.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise ErrorAcceso(f"no se pudo leer el archivo: {exc}") from exc

    def sobrescribir(self, valor: str) -> int | None:
        self.ruta.write_text(valor, encoding="utf-8")
        return None

    def eliminar(self) -> None:
        try:
            self.ruta.unlink()
        except FileNotFoundError:
            pass


Ejecutor = Callable[[list[str]], "subprocess.CompletedProcess[str]"]


class BackendAws(Backend):
    """SSM Parameter Store mediante la CLI `aws`. Tipo String, nivel Standard (sin coste)."""

    def __init__(
        self,
        nombre: str = PARAMETRO_POR_DEFECTO,
        region: str = REGION_POR_DEFECTO,
        perfil: str | None = None,
        ejecutor: Ejecutor | None = None,
    ) -> None:
        self.nombre = nombre
        self.region = region
        self.perfil = perfil
        self._ejecutor = ejecutor or self._ejecutar_real

    @staticmethod
    def _ejecutar_real(argumentos: list[str]) -> "subprocess.CompletedProcess[str]":
        ejecutable = shutil.which("aws")
        if ejecutable is None:
            raise ErrorAcceso("la CLI de AWS no esta disponible")
        try:
            return subprocess.run(
                [ejecutable, *argumentos], capture_output=True, text=True, timeout=60, check=False
            )
        except subprocess.TimeoutExpired as exc:
            raise ErrorAcceso("tiempo agotado consultando SSM") from exc
        except OSError as exc:
            raise ErrorAcceso(f"no se pudo ejecutar la CLI de AWS: {exc}") from exc

    def _base(self, subcomando: str) -> list[str]:
        base = ["ssm", subcomando, "--name", self.nombre, "--region", self.region, "--output", "json"]
        if self.perfil:
            base += ["--profile", self.perfil]
        return base

    def _ejecutar(self, argumentos: list[str]) -> "subprocess.CompletedProcess[str]":
        try:
            return self._ejecutor(argumentos)
        except ErrorAcceso:
            raise
        except Exception as exc:  # noqa: BLE001 - cualquier fallo del ejecutor es fallo de acceso
            raise ErrorAcceso(f"fallo ejecutando la CLI: {type(exc).__name__}") from exc

    def crear(self, valor: str) -> bool:
        argumentos = self._base("put-parameter") + [
            "--type", "String", "--tier", "Standard", "--no-overwrite", "--value", valor,
        ]
        r = self._ejecutar(argumentos)
        if r.returncode == 0:
            return True
        if "ParameterAlreadyExists" in (r.stderr or ""):
            return False
        raise ErrorAcceso(_resumir_error(r))

    def leer(self) -> str | None:
        return self.leer_versionado()[0]

    def leer_versionado(self) -> tuple[str | None, int | None]:
        r = self._ejecutar(self._base("get-parameter"))
        if r.returncode == 0:
            try:
                parametro = json.loads(r.stdout)["Parameter"]
                version = parametro.get("Version")
                return parametro["Value"], version if isinstance(version, int) else None
            except (ValueError, KeyError, TypeError, AttributeError) as exc:
                raise ErrorAcceso("respuesta de SSM invalida") from exc
        if "ParameterNotFound" in (r.stderr or ""):
            return None, None
        raise ErrorAcceso(_resumir_error(r))

    def sobrescribir(self, valor: str) -> int | None:
        argumentos = self._base("put-parameter") + [
            "--type", "String", "--tier", "Standard", "--overwrite", "--value", valor,
        ]
        r = self._ejecutar(argumentos)
        if r.returncode != 0:
            raise ErrorAcceso(_resumir_error(r))
        try:
            version = json.loads(r.stdout or "{}").get("Version")
        except (ValueError, AttributeError):
            version = None
        return version if isinstance(version, int) else None

    def eliminar(self) -> None:
        r = self._ejecutar(self._base("delete-parameter"))
        if r.returncode != 0 and "ParameterNotFound" not in (r.stderr or ""):
            raise ErrorAcceso(_resumir_error(r))


def _resumir_error(r: "subprocess.CompletedProcess[str]") -> str:
    """Resume el error de la CLI sin volcar la salida completa (puede incluir ARNs o cuentas)."""
    texto = (r.stderr or "").strip().splitlines()
    codigo = re.search(r"\(([A-Za-z]+Exception|[A-Za-z]+)\)", texto[-1] if texto else "")
    return f"SSM rc={r.returncode} {codigo.group(1) if codigo else 'ERROR'}"


# --------------------------------------------------------------------------------------------------
# Operaciones
# --------------------------------------------------------------------------------------------------
def _res(ok: bool, codigo: str, detalle: str = "", bloqueo: dict | None = None, **extra: Any) -> dict:
    datos: dict[str, Any] = {"ok": ok, "codigo": codigo}
    if detalle:
        datos["detalle"] = detalle
    if bloqueo is not None:
        datos["bloqueo"] = bloqueo
    datos.update(extra)
    return datos


def _serializar(bloqueo: dict) -> str:
    return json.dumps(bloqueo, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _cargar(backend: Backend) -> tuple[str | None, dict | None]:
    """Devuelve (crudo, dict). dict es None si no existe o es ilegible (crudo no None => ilegible)."""
    crudo = backend.leer()
    if crudo is None:
        return None, None
    try:
        datos = json.loads(crudo)
    except ValueError:
        return crudo, None
    if not isinstance(datos, dict) or datos.get("estado") not in (ESTADO_ACTIVA, ESTADO_RECONCILIACION):
        return crudo, None
    return crudo, datos


def _anadir_rastro(bloqueo: dict, evento: str, ahora: str, **extra: str) -> None:
    rastro = list(bloqueo.get("rastro") or [])
    entrada = {"utc": ahora, "evento": evento}
    entrada.update(extra)
    rastro.append(entrada)
    bloqueo["rastro"] = rastro[-MAX_RASTRO:]


def adquirir(
    backend: Backend,
    *,
    run_id: str,
    propietario: str,
    origen: str,
    release_id: str,
    lt_objetivo: str,
    ahora: Callable[[], str] = _ahora,
) -> dict:
    if not PATRON_RUN_ID.fullmatch(run_id or ""):
        return _res(False, "RUN_ID_INVALIDO")
    if not PATRON_PROPIETARIO.fullmatch(propietario or ""):
        return _res(False, "PROPIETARIO_INVALIDO")
    if origen not in ORIGENES:
        return _res(False, "ORIGEN_INVALIDO")
    if not PATRON_RELEASE.fullmatch(release_id or ""):
        return _res(False, "RELEASE_ID_INVALIDO")
    if not PATRON_LT.fullmatch(lt_objetivo or ""):
        return _res(False, "LT_OBJETIVO_INVALIDO")
    inicio = ahora()
    bloqueo: dict[str, Any] = {
        "version_esquema": 1,
        "run_id": run_id,
        "propietario": propietario,
        "origen": origen,
        "fase": "ADQUIRIDA",
        "estado": ESTADO_ACTIVA,
        "release_id": release_id,
        "release_previo": "",
        "lt_previa": "",
        "lt_objetivo": lt_objetivo,
        "max_size_previo": None,
        "refresh_id": "",
        "refresh_recuperacion_id": "",
        "pendientes_s3": [],
        "reconciliacion": None,
        "inicio_utc": inicio,
        "actualizado_utc": inicio,
        "rastro": [{"utc": inicio, "evento": "ADQUIRIDA", "por": propietario}],
    }
    try:
        if backend.crear(_serializar(bloqueo)):
            return _res(True, "ADQUIRIDO", bloqueo=bloqueo)
        _, actual = _cargar(backend)
        crudo_ilegible = actual is None
    except ErrorAcceso as exc:
        return _res(False, "ERROR_ACCESO", str(exc))
    if crudo_ilegible:
        return _res(False, "BLOQUEO_ILEGIBLE", "existe un bloqueo que no se puede interpretar; resolver con el propietario")
    if actual["estado"] == ESTADO_RECONCILIACION:
        return _res(False, "BLOQUEO_RECONCILIACION_PENDIENTE", bloqueo=_publico(actual))
    return _res(False, "BLOQUEO_ACTIVO", bloqueo=_publico(actual))


def _publico(bloqueo: dict) -> dict:
    """Vista del bloqueo para mensajes (sin el rastro completo)."""
    return {k: v for k, v in bloqueo.items() if k != "rastro"}


def _titular(backend: Backend, run_id: str, *, exigir_activa: bool = True) -> tuple[dict | None, dict | None]:
    """Devuelve (bloqueo, error). Error es un resultado listo para devolver."""
    try:
        _, actual = _cargar(backend)
    except ErrorAcceso as exc:
        return None, _res(False, "ERROR_ACCESO", str(exc))
    if actual is None:
        crudo_existe = None
        try:
            crudo_existe = backend.leer()
        except ErrorAcceso as exc:
            return None, _res(False, "ERROR_ACCESO", str(exc))
        return None, _res(False, "BLOQUEO_ILEGIBLE" if crudo_existe is not None else "SIN_BLOQUEO")
    if actual.get("run_id") != run_id:
        return None, _res(False, "NO_ES_TITULAR", bloqueo=_publico(actual))
    if exigir_activa and actual.get("estado") != ESTADO_ACTIVA:
        return None, _res(False, "ESTADO_NO_ACTIVA", bloqueo=_publico(actual))
    return actual, None


def _escribir_verificado(backend: Backend, run_id: str, nuevo: dict) -> dict | None:
    """Escritura con deteccion de clobber. Devuelve un resultado de error o None si todo fue bien.

    Antes: relee y exige que el valor siga siendo del titular. Despues: relee y exige que sea EXACTAMENTE lo
    escrito y, si SSM ofrece version, que haya subido en uno (otra escritura intercalada la incrementaria; una
    promocion nueva reinicia la version a 1). Limitacion: SSM no tiene escritura condicional, de modo que una
    escritura obsoleta intercalada entre la relectura previa y la escritura no puede impedirse, solo detectarse.
    """
    serializado = _serializar(nuevo)
    try:
        antes, version_previa = backend.leer_versionado()
        try:
            actual = json.loads(antes or "")
        except ValueError:
            actual = None
        if not isinstance(actual, dict) or actual.get("run_id") != run_id:
            return _res(False, "PERDIDA_DE_TITULARIDAD", "el valor ya no es de esta ejecucion; no se escribe")
        version_escrita = backend.sobrescribir(serializado)
        despues, _ = backend.leer_versionado()
    except ErrorAcceso as exc:
        return _res(False, "ERROR_ACCESO", str(exc))
    if despues != serializado:
        return _res(False, "PERDIDA_DE_TITULARIDAD", "el valor releido no coincide con lo escrito; alguien lo modifico")
    if version_previa is not None and version_escrita is not None and version_escrita != version_previa + 1:
        return _res(False, "PERDIDA_DE_TITULARIDAD", "la version salto: hubo otra escritura intercalada")
    return None


def verificar_titular(backend: Backend, run_id: str) -> dict:
    actual, error = _titular(backend, run_id)
    return error if error else _res(True, "TITULAR", bloqueo=_publico(actual))


def actualizar_fase(
    backend: Backend,
    run_id: str,
    fase: str,
    *,
    refresh_id: str | None = None,
    refresh_recuperacion_id: str | None = None,
    lt_previa: str | None = None,
    release_previo: str | None = None,
    max_size_previo: int | None = None,
    pendientes: list[str] | None = None,
    ahora: Callable[[], str] = _ahora,
) -> dict:
    if fase not in FASES:
        return _res(False, "FASE_INVALIDA")
    actual, error = _titular(backend, run_id)
    if error:
        return error
    nuevo = json.loads(json.dumps(actual))
    origen = nuevo["fase"]
    if fase != origen and fase not in TRANSICIONES.get(origen, set()):
        return _res(False, "TRANSICION_INVALIDA", f"{origen}->{fase}", bloqueo=_publico(actual))

    def _fijar_una_vez(campo: str, valor: str | None, patron: re.Pattern[str], codigo: str) -> dict | None:
        if valor is None:
            return None
        if not patron.fullmatch(valor):
            return _res(False, codigo)
        previo = nuevo.get(campo) or ""
        if previo and previo != valor:
            return _res(False, f"{campo.upper()}_INMUTABLE", bloqueo=_publico(actual))
        nuevo[campo] = valor
        return None

    for rechazo in (
        _fijar_una_vez("lt_previa", lt_previa, PATRON_LT, "LT_PREVIA_INVALIDA"),
        _fijar_una_vez("release_previo", release_previo, PATRON_RELEASE, "RELEASE_PREVIO_INVALIDO"),
        _fijar_una_vez("refresh_id", refresh_id, PATRON_REFRESH, "REFRESH_ID_INVALIDO"),
        _fijar_una_vez(
            "refresh_recuperacion_id", refresh_recuperacion_id, PATRON_REFRESH, "REFRESH_RECUPERACION_ID_INVALIDO"
        ),
    ):
        if rechazo:
            return rechazo
    if lt_previa is not None and origen not in ("ADQUIRIDA", "PREFLIGHT_OK"):
        return _res(False, "LT_PREVIA_SOLO_ANTES_DE_MUTAR")
    if refresh_recuperacion_id is not None and fase != "RECUPERACION_EN_CURSO":
        return _res(False, "REFRESH_RECUPERACION_FUERA_DE_FASE")
    if max_size_previo is not None:
        if not isinstance(max_size_previo, int) or not 1 <= max_size_previo <= 10:
            return _res(False, "MAX_SIZE_PREVIO_INVALIDO")
        if nuevo.get("max_size_previo") not in (None, max_size_previo):
            return _res(False, "MAX_SIZE_PREVIO_INMUTABLE")
        nuevo["max_size_previo"] = max_size_previo
    if pendientes is not None:
        if any(not PATRON_CLAVE_S3.fullmatch(c) for c in pendientes):
            return _res(False, "PENDIENTES_INVALIDOS")
        nuevo["pendientes_s3"] = sorted(set(pendientes))

    if fase == "PREFLIGHT_OK":
        if not (nuevo.get("lt_previa") and nuevo.get("release_previo") and nuevo.get("max_size_previo")):
            return _res(False, "FALTAN_DATOS_PREVIOS", "lt_previa, release_previo y max_size_previo son obligatorios")
        if nuevo["lt_previa"] == nuevo["lt_objetivo"]:
            return _res(False, "LT_PREVIA_IGUAL_A_OBJETIVO")
    if fase == "S3_PARCIAL" and not nuevo["pendientes_s3"]:
        return _res(False, "S3_PARCIAL_SIN_PENDIENTES")
    if fase in ("S3_COMPLETA", "S3_NO_PUBLICADO"):
        nuevo["pendientes_s3"] = [] if fase == "S3_COMPLETA" else nuevo["pendientes_s3"]
    if fase == "REFRESH_INICIADO" and not nuevo.get("refresh_id"):
        return _res(False, "REFRESH_ID_OBLIGATORIO")

    ts = ahora()
    nuevo["fase"] = fase
    nuevo["actualizado_utc"] = ts
    if fase != origen:
        _anadir_rastro(nuevo, fase, ts)
    error = _escribir_verificado(backend, run_id, nuevo)
    if error:
        return error
    return _res(True, "FASE_ACTUALIZADA", bloqueo=_publico(nuevo))


def registrar_evento(backend: Backend, run_id: str, evento: str, ahora: Callable[[], str] = _ahora) -> dict:
    if not re.fullmatch(r"[A-Z0-9_]{3,40}", evento or ""):
        return _res(False, "EVENTO_INVALIDO")
    actual, error = _titular(backend, run_id, exigir_activa=False)
    if error:
        return error
    _anadir_rastro(actual, evento, ahora())
    error = _escribir_verificado(backend, run_id, actual)
    if error:
        return error
    return _res(True, "EVENTO_REGISTRADO", bloqueo=_publico(actual))


def pasar_a_reconciliacion(backend: Backend, run_id: str, ahora: Callable[[], str] = _ahora) -> dict:
    actual, error = _titular(backend, run_id)
    if error:
        return error
    fase = actual["fase"]
    if fase not in FASES_PARA_RECONCILIAR:
        return _res(False, "FASE_NO_RECONCILIABLE", fase, bloqueo=_publico(actual))
    # El valor que debe quedar fijado en la IaC es la version del LT que AWS tiene realmente:
    # la del release (VERIFICADO) o la previa restaurada (RECUPERADA). Nunca un valor externo.
    valor = actual["lt_objetivo"] if fase == "VERIFICADO" else actual["lt_previa"]
    ts = ahora()
    actual["estado"] = ESTADO_RECONCILIACION
    actual["actualizado_utc"] = ts
    actual["reconciliacion"] = {
        "variable": VARIABLE_IAC,
        "valor": str(valor),
        "origen_fase": fase,
        "verificada": False,
        "pendiente_desde_utc": ts,
    }
    _anadir_rastro(actual, ESTADO_RECONCILIACION, ts)
    error = _escribir_verificado(backend, run_id, actual)
    if error:
        return error
    return _res(True, "RECONCILIACION_PENDIENTE", bloqueo=_publico(actual))


def registrar_reconciliacion(
    backend: Backend, run_id: str, *, verificada_por: str, evidencia_sha256: str, ahora: Callable[[], str] = _ahora
) -> dict:
    """Marca la reconciliacion como verificada. La invoca `verificar_reconciliacion_iac.py`."""
    actual, error = _titular(backend, run_id, exigir_activa=False)
    if error:
        return error
    if actual.get("estado") != ESTADO_RECONCILIACION or not actual.get("reconciliacion"):
        return _res(False, "NO_HAY_RECONCILIACION_PENDIENTE", bloqueo=_publico(actual))
    ts = ahora()
    actual["reconciliacion"].update(
        {"verificada": True, "verificada_utc": ts, "verificada_por": verificada_por, "evidencia_sha256": evidencia_sha256}
    )
    actual["actualizado_utc"] = ts
    _anadir_rastro(actual, "RECONCILIACION_VERIFICADA", ts, por=verificada_por)
    error = _escribir_verificado(backend, run_id, actual)
    if error:
        return error
    return _res(True, "RECONCILIACION_VERIFICADA", bloqueo=_publico(actual))


def _comprobar_sin_refresh_activo(refreshes: Any, antiguedad_s: float) -> dict | None:
    activos = refreshes_activos(refreshes)
    if activos is None:
        return _res(False, "REFRESHES_NO_VERIFICABLES", "se exige el JSON de describe-instance-refreshes")
    if antiguedad_s > MAX_ANTIGUEDAD_REFRESHES_S:
        return _res(False, "REFRESHES_OBSOLETOS", f"mas de {MAX_ANTIGUEDAD_REFRESHES_S} s")
    if activos:
        ids = [str(r.get("InstanceRefreshId", "?")) for r in activos]
        return _res(False, "REFRESH_ACTIVO_NO_SE_LIBERA", "hay un Instance Refresh activo", refreshes_activos=ids)
    return None


def _eliminar_con_postverificacion(backend: Backend, crudo_leido: str) -> dict | None:
    """Relee justo antes de borrar (el valor no debe haber cambiado) y comprueba el resultado despues.

    NO es atomico: entre la relectura y `delete-parameter` hay una ventana (TOCTOU). Se acota porque solo el
    propietario borra (el rol de CD no tiene Delete), siempre con el run_id esperado y sin refresh activo.
    """
    try:
        if backend.leer() != crudo_leido:
            return _res(False, "BLOQUEO_CAMBIO_DURANTE_LIBERACION", "el valor cambio tras leerlo; no se borra")
        backend.eliminar()
        restante = backend.leer()
    except ErrorAcceso as exc:
        return _res(False, "ERROR_ACCESO", str(exc))
    if restante is not None:
        return _res(False, "POSTVERIFICACION_BLOQUEO_PRESENTE", "tras borrar existe un bloqueo: revisar de inmediato")
    return None


def liberar(
    backend: Backend,
    run_id_esperado: str,
    *,
    confirmo_propietario: str,
    refreshes: Any,
    antiguedad_refreshes_s: float,
    evidencia_dir: Path | None = None,
    ahora: Callable[[], str] = _ahora,
) -> dict:
    """Liberacion SOLO del propietario (el CD no tiene ruta de borrado): run_id esperado, sin refresh activo."""
    if confirmo_propietario != PROPIETARIO_REPOSITORIO:
        return _res(False, "CONFIRMACION_PROPIETARIO_INVALIDA")
    if not PATRON_RUN_ID.fullmatch(run_id_esperado or ""):
        return _res(False, "RUN_ID_ESPERADO_OBLIGATORIO")
    rechazo = _comprobar_sin_refresh_activo(refreshes, antiguedad_refreshes_s)
    if rechazo:
        return rechazo
    try:
        crudo, actual = _cargar(backend)
    except ErrorAcceso as exc:
        return _res(False, "ERROR_ACCESO", str(exc))
    if crudo is None:
        return _res(False, "SIN_BLOQUEO")
    if actual is None:
        return _res(False, "BLOQUEO_ILEGIBLE")
    if actual.get("run_id") != run_id_esperado:
        return _res(False, "NO_ES_TITULAR", "el run_id esperado no coincide con el titular leido", bloqueo=_publico(actual))
    if actual["estado"] == ESTADO_RECONCILIACION:
        if not (actual.get("reconciliacion") or {}).get("verificada"):
            return _res(False, "RECONCILIACION_NO_VERIFICADA", bloqueo=_publico(actual))
    elif actual["fase"] not in FASES_LIBERABLES_SIN_RECONCILIACION:
        return _res(False, "FASE_NO_LIBERABLE", actual["fase"], bloqueo=_publico(actual))
    if evidencia_dir is not None:
        try:
            _guardar_evidencia(evidencia_dir, "liberar", {"liberado_utc": ahora(), "bloqueo": actual})
        except OSError as exc:
            return _res(False, "ERROR_EVIDENCIA", str(exc))
    error = _eliminar_con_postverificacion(backend, crudo)
    if error:
        return error
    return _res(True, "LIBERADO", bloqueo=_publico(actual))


def _guardar_evidencia(directorio: Path, nombre: str, datos: dict) -> Path:
    directorio = Path(directorio)
    directorio.mkdir(parents=True, exist_ok=True)
    marca = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    ruta = directorio / f"bloqueo-{nombre}-{marca}.json"
    ruta.write_text(json.dumps(datos, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    return ruta


def refreshes_activos(datos: Any) -> list[dict] | None:
    """Refreshes activos del JSON de `describe-instance-refreshes`; None si el dato no es verificable."""
    if not isinstance(datos, dict) or not isinstance(datos.get("InstanceRefreshes"), list):
        return None
    return [r for r in datos["InstanceRefreshes"] if isinstance(r, dict) and r.get("Status") in REFRESH_ACTIVOS]


def forzar(
    backend: Backend,
    *,
    motivo: str,
    confirmo_propietario: str,
    run_id_esperado: str,
    refreshes: Any,
    antiguedad_refreshes_s: float,
    evidencia_dir: Path,
    actor: str = "",
    ahora: Callable[[], str] = _ahora,
) -> dict:
    """Recuperacion AUTORIZADA por el propietario. Nunca libera con un Instance Refresh activo."""
    if confirmo_propietario != PROPIETARIO_REPOSITORIO:
        return _res(False, "CONFIRMACION_PROPIETARIO_INVALIDA")
    if len((motivo or "").strip()) < MIN_MOTIVO:
        return _res(False, "MOTIVO_REQUERIDO", f"minimo {MIN_MOTIVO} caracteres")
    rechazo = _comprobar_sin_refresh_activo(refreshes, antiguedad_refreshes_s)
    if rechazo:
        return rechazo
    try:
        crudo, actual = _cargar(backend)
    except ErrorAcceso as exc:
        return _res(False, "ERROR_ACCESO", str(exc))
    if crudo is None:
        return _res(True, "SIN_BLOQUEO")
    esperado_real = actual["run_id"] if actual is not None else "ILEGIBLE"
    if run_id_esperado != esperado_real:
        return _res(False, "RUN_ID_NO_COINCIDE", "se exige el run_id del titular leido (ILEGIBLE si no se puede interpretar)")
    ts = ahora()
    sin_reconciliar = bool(
        actual
        and (
            (actual["estado"] == ESTADO_RECONCILIACION and not (actual.get("reconciliacion") or {}).get("verificada"))
            or actual["estado"] == ESTADO_ACTIVA and actual.get("fase") in FASES_CON_MUTACION_ASG
        )
    )
    registro = {
        "forzado_utc": ts,
        "motivo": motivo.strip(),
        "autorizado_por": confirmo_propietario,
        "actor_del_sistema": actor,
        "refreshes_activos": 0,
        "reconciliacion_omitida_o_recuperacion_pendiente": sin_reconciliar,
        "bloqueo_previo": actual if actual is not None else {"ilegible_sha256": hashlib.sha256(crudo.encode()).hexdigest()},
    }
    try:
        ruta = _guardar_evidencia(evidencia_dir, "forzar", registro)
    except OSError as exc:
        return _res(False, "ERROR_EVIDENCIA", str(exc))
    error = _eliminar_con_postverificacion(backend, crudo)
    if error:
        return error
    return _res(True, "FORZADO", evidencia=str(ruta), advertencia_deriva=sin_reconciliar)


def verificar_apply(
    backend: Backend,
    *,
    id_bloqueo: str = "",
    recuperacion_autorizada: bool = False,
    motivo: str = "",
    evidencia_dir: Path | None = None,
    ahora: Callable[[], str] = _ahora,
) -> dict:
    """Guardia para un `apply` mutante. NUNCA se invoca para `plan` ni lecturas."""
    if recuperacion_autorizada:
        if len((motivo or "").strip()) < MIN_MOTIVO:
            return _res(False, "MOTIVO_REQUERIDO", f"-Motivo exige al menos {MIN_MOTIVO} caracteres")
        if evidencia_dir is not None:
            try:
                _guardar_evidencia(evidencia_dir, "apply-recuperacion", {"utc": ahora(), "motivo": motivo.strip()})
            except OSError:
                pass
        return _res(True, "PERMITIDO_RECUPERACION_AUTORIZADA", "el apply de recuperacion no consulta el cerrojo")
    try:
        crudo, actual = _cargar(backend)
    except ErrorAcceso as exc:
        return _res(False, "ERROR_ACCESO", str(exc))
    if crudo is None:
        return _res(True, "SIN_BLOQUEO")
    if actual is None:
        return _res(False, "BLOQUEO_ILEGIBLE")
    if actual["estado"] == ESTADO_RECONCILIACION:
        return _res(False, "BLOQUEO_RECONCILIACION_PENDIENTE", bloqueo=_publico(actual))
    if id_bloqueo and actual.get("run_id") == id_bloqueo and actual.get("origen") == "asistido":
        return _res(True, "TITULAR_ASISTIDO", bloqueo=_publico(actual))
    return _res(False, "BLOQUEO_ACTIVO_DE_OTRO_TITULAR", bloqueo=_publico(actual))


# --------------------------------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------------------------------
def _construir_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Bloqueo compartido de promociones (Q31-E3)")
    p.add_argument("--backend", choices=("aws", "archivo"), default="aws")
    p.add_argument("--archivo", type=Path, help="solo con --backend archivo (pruebas locales)")
    p.add_argument("--parametro", default=os.environ.get("NEXUM_BLOQUEO_PARAMETRO", PARAMETRO_POR_DEFECTO))
    p.add_argument("--region", default=os.environ.get("AWS_REGION", REGION_POR_DEFECTO))
    p.add_argument("--perfil", default=os.environ.get("NEXUM_BLOQUEO_PERFIL") or None)
    p.add_argument("--run-id", default=os.environ.get("NEXUM_BLOQUEO_RUN_ID", ""))
    sub = p.add_subparsers(dest="comando", required=True)

    a = sub.add_parser("adquirir")
    a.add_argument("--propietario", required=True)
    a.add_argument("--origen", choices=ORIGENES, required=True)
    a.add_argument("--release-id", required=True)
    a.add_argument("--lt-objetivo", required=True)

    sub.add_parser("verificar-titular")

    f = sub.add_parser("actualizar-fase")
    f.add_argument("--fase", required=True)
    f.add_argument("--refresh-id")
    f.add_argument("--refresh-recuperacion-id")
    f.add_argument("--lt-previa")
    f.add_argument("--release-previo")
    f.add_argument("--max-size-previo", type=int)
    f.add_argument("--pendientes", help="claves S3 separadas por coma")

    e = sub.add_parser("registrar-evento")
    e.add_argument("--evento", required=True)

    sub.add_parser("pasar-a-reconciliacion")

    l = sub.add_parser("liberar", help="SOLO propietario: --run-id esperado, sin refresh activo, reconciliacion verificada")
    l.add_argument("--confirmo-propietario", required=True)
    l.add_argument("--refreshes-json", type=Path, required=True)
    l.add_argument("--evidencia-dir", type=Path)

    s = sub.add_parser("estado")
    s.add_argument("--salida", type=Path, help="escribe el bloqueo (JSON) para decidir_recuperacion.py")

    z = sub.add_parser("forzar")
    z.add_argument("--motivo", required=True)
    z.add_argument("--confirmo-propietario", required=True)
    z.add_argument("--refreshes-json", type=Path, required=True)
    z.add_argument("--evidencia-dir", type=Path, default=Path("dist/bloqueo"))

    v = sub.add_parser("verificar-apply")
    v.add_argument("--id-bloqueo", default="")
    v.add_argument("--recuperacion-autorizada", action="store_true")
    v.add_argument("--motivo", default="")
    v.add_argument("--evidencia-dir", type=Path)
    return p


def _backend(args: argparse.Namespace) -> Backend:
    if args.backend == "archivo":
        if args.archivo is None:
            raise SystemExit(3)
        return BackendArchivo(args.archivo)
    return BackendAws(args.parametro, args.region, args.perfil)


def ejecutar(args: argparse.Namespace, backend: Backend) -> dict:
    c = args.comando
    if c == "adquirir":
        return adquirir(
            backend, run_id=args.run_id, propietario=args.propietario, origen=args.origen,
            release_id=args.release_id, lt_objetivo=args.lt_objetivo,
        )
    if c == "verificar-apply":
        return verificar_apply(
            backend, id_bloqueo=args.id_bloqueo, recuperacion_autorizada=args.recuperacion_autorizada,
            motivo=args.motivo, evidencia_dir=args.evidencia_dir,
        )
    if c == "estado":
        try:
            crudo, actual = _cargar(backend)
        except ErrorAcceso as exc:
            return _res(False, "ERROR_ACCESO", str(exc))
        if crudo is None:
            return _res(True, "SIN_BLOQUEO")
        if actual is None:
            return _res(False, "BLOQUEO_ILEGIBLE")
        if args.salida is not None:
            args.salida.write_text(json.dumps(actual, ensure_ascii=False, indent=2), encoding="utf-8")
        return _res(True, "BLOQUEO_PRESENTE", bloqueo=actual)
    if c in ("forzar", "liberar"):
        ruta = args.refreshes_json
        if not ruta.is_file():
            return _res(False, "REFRESHES_NO_VERIFICABLES", "no existe el JSON de refreshes")
        try:
            datos = json.loads(ruta.read_text(encoding="utf-8"))
        except ValueError:
            return _res(False, "REFRESHES_NO_VERIFICABLES", "JSON invalido")
        antiguedad = max(0.0, datetime.now(timezone.utc).timestamp() - ruta.stat().st_mtime)
        if c == "liberar":
            return liberar(
                backend, args.run_id, confirmo_propietario=args.confirmo_propietario, refreshes=datos,
                antiguedad_refreshes_s=antiguedad, evidencia_dir=args.evidencia_dir,
            )
        return forzar(
            backend, motivo=args.motivo, confirmo_propietario=args.confirmo_propietario, run_id_esperado=args.run_id,
            refreshes=datos, antiguedad_refreshes_s=antiguedad, evidencia_dir=args.evidencia_dir,
            actor=os.environ.get("USERNAME") or os.environ.get("USER") or "",
        )
    if not args.run_id:
        return _res(False, "RUN_ID_OBLIGATORIO", "--run-id o NEXUM_BLOQUEO_RUN_ID")
    if c == "verificar-titular":
        return verificar_titular(backend, args.run_id)
    if c == "actualizar-fase":
        pendientes = [x for x in (args.pendientes or "").split(",") if x] if args.pendientes is not None else None
        return actualizar_fase(
            backend, args.run_id, args.fase, refresh_id=args.refresh_id,
            refresh_recuperacion_id=args.refresh_recuperacion_id, lt_previa=args.lt_previa,
            release_previo=args.release_previo, max_size_previo=args.max_size_previo, pendientes=pendientes,
        )
    if c == "registrar-evento":
        return registrar_evento(backend, args.run_id, args.evento)
    if c == "pasar-a-reconciliacion":
        return pasar_a_reconciliacion(backend, args.run_id)
    return _res(False, "COMANDO_DESCONOCIDO")


def main(argv: list[str]) -> int:
    parser = _construir_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return 3 if exc.code not in (0, None) else 0
    resultado = ejecutar(args, _backend(args))
    print(json.dumps(resultado, ensure_ascii=False, sort_keys=True))
    if resultado["ok"]:
        return 0
    return 2 if resultado["codigo"] == "ERROR_ACCESO" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
