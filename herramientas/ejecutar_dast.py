#!/usr/bin/env python3
"""Ejecuta el DAST real de H09 contra un harness HTTP en loopback.

Cadena:
  1. Compila y arranca `tests/dast/harness` en 127.0.0.1 (datos sinteticos).
  2. Genera una copia saneada del OpenAPI con `servers` apuntando al harness.
  3. Ejecuta OWASP ZAP nativo (Automation Framework): import OpenAPI, spider,
     passive scan y active scan, con el JWT sintetico inyectado mediante las
     variables de entorno oficiales ZAP_AUTH_HEADER_*.
  4. Comprueba evidencia de trafico autenticado real leyendo la auditoria del
     harness (peticiones con Authorization y respuestas 2xx en rutas
     protegidas).
  5. Falla cerrado ante cualquier hallazgo de riesgo alto, ausencia de evidencia
     autenticada o error de ejecucion. Publica reportes saneados para CI.

Limites:
  - El objetivo es exclusivamente loopback; se rechaza cualquier otra URL.
  - El token no se imprime ni se escribe en el repositorio; vive en el
    directorio de salida (fuera del repo) y se redacta de todos los artefactos.
  - No consulta AWS ni Internet. ZAP puede descargar add-ons solo si se le
    permite explicitamente con --instalar-addons; en CI se pasan preinstalados.

Uso:
  python3 herramientas/ejecutar_dast.py --salida <dir-fuera-del-repo> \
      --zap-jar <ruta>/zap-2.17.0.jar [--zap-addons <dir>] [--perfil completo]
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import yaml

RAIZ = Path(__file__).resolve().parents[1]
HARNESS = RAIZ / "tests" / "dast" / "harness"
CONTRATO = RAIZ / "sdd" / "03-endpoints" / "openapi" / "nexum-api-v1.json"

RIESGO_ALTO = 3
RUTAS_PROTEGIDAS = (
    "/api/v1/users/me",
    "/api/v1/notification-preferences",
    "/api/v1/demo/bootstrap",
    "/api/v1/voice/parse",
)
PATRON_TOKEN = re.compile(r"[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}")
PATRON_BEARER = re.compile(r"Bearer\s+[A-Za-z0-9._~+/-]{16,}=*", re.IGNORECASE)


class ErrorDast(RuntimeError):
    """Error de preparacion o ejecucion que invalida el resultado."""


def _puerto_libre() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _esperar_archivo(ruta: Path, limite: float = 30.0) -> dict:
    fin = time.monotonic() + limite
    while time.monotonic() < fin:
        if ruta.is_file():
            try:
                return json.loads(ruta.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                pass
        time.sleep(0.25)
    raise ErrorDast(f"el harness no publico {ruta.name} en {limite:.0f}s")


def _compilar_harness(salida: Path) -> Path:
    binario = salida / ("nexum-dast-harness.exe" if os.name == "nt" else "nexum-dast-harness")
    comando = [
        "go",
        "build",
        "-trimpath",
        "-buildvcs=false",
        "-o",
        str(binario),
        "./tests/dast/harness",
    ]
    resultado = subprocess.run(comando, cwd=RAIZ, capture_output=True, text=True)
    if resultado.returncode != 0:
        raise ErrorDast(f"no se pudo compilar el harness: {resultado.stderr.strip()}")
    return binario


def _sane(lista: list[str], token: str) -> list[str]:
    limpio = []
    for texto in lista:
        texto = texto.replace(token, "<REDACTED>")
        texto = PATRON_BEARER.sub("Bearer <REDACTED>", texto)
        texto = PATRON_TOKEN.sub("<REDACTED>", texto)
        limpio.append(texto)
    return limpio


def _sanear_contrato(destino: Path, base: str) -> Path:
    datos = json.loads(CONTRATO.read_text(encoding="utf-8"))
    datos["servers"] = [{"url": base}]
    for ruta, operaciones in datos.get("paths", {}).items():
        if not isinstance(operaciones, dict):
            continue
        for operacion in operaciones.values():
            if isinstance(operacion, dict):
                operacion.pop("servers", None)
                operacion.pop("externalDocs", None)
    destino.write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")
    return destino


def _plan_yaml(
    salida: Path,
    base: str,
    contrato: Path,
    perfil: str,
    max_scan: int,
    zap_puerto: int,
) -> Path:
    host = urllib.parse.urlparse(base).hostname or ""
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise ErrorDast(f"objetivo no loopback rechazado: {host}")
    # La raiz "/" del harness responde 200 (identificador de servicio, sin datos
    # de negocio): es la semilla del spider y evita el warning que ZAP
    # convertiria en codigo de salida 2.
    plan = {
        "env": {
            "contexts": [
                {
                    "name": "nexum-dast",
                    "urls": [base],
                    "includePaths": [re.escape(base) + r"/.*"],
                    "excludePaths": [re.escape(base) + r"/metrics"],
                    # La autenticacion real la aporta ZAP_AUTH_HEADER_VALUE en el
                    # 100% de las peticiones. El usuario ZAP existe solo porque el
                    # activeScan lo exige; su verificacion manual registra un
                    # "Authentication failed" cosmetico que se documenta y no se
                    # usa como evidencia. La prueba es el 2xx autenticado del
                    # harness.
                    "authentication": {"method": "manual", "parameters": {}},
                    "users": [{"name": "dast-user", "credentials": {}}],
                }
            ]
        },
        "jobs": [
            {
                "type": "openapi",
                "parameters": {
                    "apiFile": str(contrato).replace("\\", "/"),
                    "targetUrl": base,
                    "context": "nexum-dast",
                    "user": "dast-user",
                },
            },
            {
                "type": "spider",
                "parameters": {
                    "context": "nexum-dast",
                    "user": "dast-user",
                    "maxDepth": 4,
                    "maxDuration": 2,
                    "acceptCookies": False,
                },
            },
            {"type": "passiveScan-wait", "parameters": {"maxDuration": 4}},
            {
                "type": "activeScan",
                "parameters": {
                    "context": "nexum-dast",
                    "user": "dast-user",
                    "maxRuleDurationInMins": 2,
                    "maxScanDurationInMins": max_scan,
                    "threadPerHost": 4,
                    "delayInMs": 10,
                    "addQueryParam": False,
                },
            },
            {
                "type": "report",
                "parameters": {
                    "template": "traditional-json",
                    "reportDir": str(salida).replace("\\", "/"),
                    "reportFile": "zap-report.json",
                },
            },
            {
                "type": "report",
                "parameters": {
                    "template": "traditional-html",
                    "reportDir": str(salida).replace("\\", "/"),
                    "reportFile": "zap-report.html",
                },
            },
        ],
    }
    del perfil, zap_puerto  # parametros reservados para futuras politicas
    ruta = salida / "plan-dast.yaml"
    ruta.write_text(yaml.safe_dump(plan, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return ruta


def _java_disponible() -> str:
    java = shutil.which("java")
    if not java:
        raise ErrorDast("java no esta en PATH; instala Temurin 21 o usa actions/setup-java")
    resultado = subprocess.run([java, "-version"], capture_output=True, text=True)
    if resultado.returncode != 0:
        raise ErrorDast(f"java no ejecuta: {resultado.stderr.strip()}")
    return java


def _copiar_addons(zap_addons: Path | None, home: Path) -> None:
    if zap_addons is None:
        return
    if not zap_addons.is_dir():
        raise ErrorDast(f"directorio de add-ons inexistente: {zap_addons}")
    destino = home / "plugin"
    destino.mkdir(parents=True, exist_ok=True)
    copiados = 0
    for archivo in sorted(zap_addons.glob("*.zap")):
        shutil.copy2(archivo, destino / archivo.name)
        copiados += 1
    if copiados == 0:
        raise ErrorDast("no se copio ningun add-on; el escaneo fallaria sin OpenAPI/Automation")


def _ejecutar_zap(
    java: str,
    jar: Path,
    home: Path,
    plan: Path,
    token: str,
    salida: Path,
    timeout_seg: int,
    instalar_addons: bool,
) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["ZAP_AUTH_HEADER"] = "Authorization"
    env["ZAP_AUTH_HEADER_VALUE"] = f"Bearer {token}"
    env["ZAP_AUTH_HEADER_SITE"] = "127.0.0.1"
    env["JAVA_TOOL_OPTIONS"] = env.get("JAVA_TOOL_OPTIONS", "") + " -Djava.awt.headless=true"

    comando = [
        java,
        "-Xmx1024m",
        "-jar",
        str(jar),
        "-cmd",
        "-dir",
        str(home),
        "-autorun",
        str(plan),
        "-silent",
    ]
    registro = salida / "zap.log"
    if instalar_addons:
        for addon in ("automation", "openapi"):
            preparacion = subprocess.run(
                [java, "-Xmx1024m", "-jar", str(jar), "-cmd", "-dir", str(home), "-addoninstall", addon],
                capture_output=True,
                text=True,
                env=env,
            )
            if preparacion.returncode != 0:
                raise ErrorDast(f"no se pudo instalar el add-on {addon}: {preparacion.stderr.strip()}")

    with registro.open("w", encoding="utf-8") as log:
        try:
            return subprocess.run(
                comando,
                stdout=log,
                stderr=subprocess.STDOUT,
                env=env,
                timeout=timeout_seg,
            )
        except subprocess.TimeoutExpired as exc:
            raise ErrorDast(f"ZAP excedio el tiempo maximo de {timeout_seg}s") from exc


def _riesgo(texto: str) -> int:
    try:
        return int(str(texto).strip())
    except (TypeError, ValueError):
        return -1


def _leer_hallazgos(reporte: Path) -> tuple[list[dict], dict]:
    if not reporte.is_file():
        raise ErrorDast("ZAP no genero el reporte JSON")
    datos = json.loads(reporte.read_text(encoding="utf-8"))
    hallazgos: list[dict] = []
    conteo = {"alto": 0, "medio": 0, "bajo": 0, "informativo": 0}
    for sitio in datos.get("site", []):
        for alerta in sitio.get("alerts", []):
            codigo = _riesgo(alerta.get("riskcode", "-1"))
            nombre = str(alerta.get("name") or alerta.get("alert") or "sin-nombre")
            instancias = alerta.get("instances") or []
            urls = []
            for instancia in instancias:
                uri = str(instancia.get("uri") or "")
                if uri:
                    urls.append(uri)
            hallazgos.append(
                {
                    "nombre": nombre,
                    "riesgo": codigo,
                    "riesgo_texto": alerta.get("riskdesc", ""),
                    "confianza": alerta.get("confidence", ""),
                    "cweid": alerta.get("cweid", ""),
                    "instancias": len(instancias),
                    "urls": sorted(set(urls))[:10],
                    "solucion": str(alerta.get("solution") or "")[:500],
                }
            )
            if codigo == 3:
                conteo["alto"] += 1
            elif codigo == 2:
                conteo["medio"] += 1
            elif codigo == 1:
                conteo["bajo"] += 1
            elif codigo == 0:
                conteo["informativo"] += 1
    return hallazgos, conteo


def _evidencia_autenticada(auditoria: Path) -> dict:
    if not auditoria.is_file():
        raise ErrorDast("el harness no genero la auditoria de peticiones")
    total = 0
    con_autorizacion = 0
    autenticadas_2xx: dict[str, int] = {}
    protegidas_2xx: dict[str, int] = {}
    for linea in auditoria.read_text(encoding="utf-8").splitlines():
        if not linea.strip():
            continue
        try:
            registro = json.loads(linea)
        except json.JSONDecodeError:
            continue
        total += 1
        if registro.get("authorized"):
            con_autorizacion += 1
        ruta = str(registro.get("path") or "")
        estado = int(registro.get("status") or 0)
        if registro.get("authorized") and 200 <= estado < 300:
            autenticadas_2xx[ruta] = autenticadas_2xx.get(ruta, 0) + 1
            if ruta in RUTAS_PROTEGIDAS:
                protegidas_2xx[ruta] = protegidas_2xx.get(ruta, 0) + 1
    return {
        "total_peticiones": total,
        "peticiones_con_authorization": con_autorizacion,
        "autenticadas_2xx": dict(sorted(autenticadas_2xx.items())),
        "protegidas_2xx": dict(sorted(protegidas_2xx.items())),
        "rutas_protegidas_verificadas": list(RUTAS_PROTEGIDAS),
        "evidencia_suficiente": bool(protegidas_2xx) and con_autorizacion > 0,
    }


def _redactar_archivo(ruta: Path, token: str) -> None:
    if not ruta.is_file():
        return
    try:
        texto = ruta.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return
    limpio = texto.replace(token, "<REDACTED>")
    limpio = PATRON_BEARER.sub("Bearer <REDACTED>", limpio)
    limpio = PATRON_TOKEN.sub("<REDACTED>", limpio)
    ruta.write_text(limpio, encoding="utf-8")


def _preflight_loopback(base: str) -> None:
    """Comprueba que la semilla del spider responde 200 antes de lanzar ZAP.

    Evita el warning 'status code returned: 404 expected 200' que ZAP convierte
    en codigo de salida 2 aunque el escaneo haya terminado correctamente.
    """
    url = base.rstrip("/") + "/api/v1/health/live"
    try:
        with urllib.request.urlopen(url, timeout=10) as respuesta:
            if respuesta.status != 200:
                raise ErrorDast(f"la semilla {url} respondio {respuesta.status}, se exige 200")
            respuesta.read(1024)
    except (urllib.error.URLError, OSError) as exc:
        raise ErrorDast(f"preflight del harness fallo en {url}: {exc}") from exc


def _verificar_sin_token(directorio: Path, token: str) -> None:
    """Falla si algun artefacto conserva el token sintetico tras la redaccion."""
    if not token:
        return
    for ruta in directorio.rglob("*"):
        if not ruta.is_file() or ruta.stat().st_size > 20 * 1024 * 1024:
            continue
        try:
            texto = ruta.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if token in texto:
            raise ErrorDast(f"el token sintetico permanece en el artefacto {ruta.name}")


def ejecutar(args: argparse.Namespace) -> int:
    salida = args.salida.resolve()
    salida.mkdir(parents=True, exist_ok=True)
    contrato = CONTRATO if args.contrato is None else Path(args.contrato).resolve()
    if not contrato.is_file():
        raise ErrorDast(f"contrato OpenAPI inexistente: {contrato}")

    java = _java_disponible()
    jar = Path(args.zap_jar).resolve() if args.zap_jar else None
    if jar is None or not jar.is_file():
        raise ErrorDast("--zap-jar es obligatorio y debe existir")

    puerto = _puerto_libre()
    base = f"http://127.0.0.1:{puerto}"
    # El binario, el zap-home y el token viven en un directorio de trabajo fuera
    # del artefacto: solo la evidencia saneada se publica en CI.
    if args.trabajo:
        trabajo = Path(args.trabajo).resolve()
        trabajo.mkdir(parents=True, exist_ok=True)
    else:
        trabajo = Path(tempfile.mkdtemp(prefix="nexum-dast-work-"))
    token_path = trabajo / "token-sintetico.txt"
    ready_path = trabajo / "harness-ready.json"
    audit_path = salida / "auditoria-harness.jsonl"
    for ruta in (token_path, ready_path, audit_path):
        if ruta.exists():
            ruta.unlink()

    binario = _compilar_harness(trabajo)
    err_log = (trabajo / "harness.err.log").open("w", encoding="utf-8")
    proceso = subprocess.Popen(
        [
            str(binario),
            "--addr",
            f"127.0.0.1:{puerto}",
            "--token-file",
            str(token_path),
            "--ready-file",
            str(ready_path),
            "--audit-file",
            str(audit_path),
        ],
        stdout=subprocess.DEVNULL,
        stderr=err_log,
    )

    codigo_salida = 0
    token = ""
    try:
        listo = _esperar_archivo(ready_path)
        url = listo.get("url")
        if url != base:
            raise ErrorDast(f"el harness publico {url!r} en vez de {base!r}")
        token = token_path.read_text(encoding="utf-8").strip()
        if not token:
            raise ErrorDast("el harness no escribio el token sintetico")
        _preflight_loopback(base)

        contrato_saneado = _sanear_contrato(salida / "openapi-dast.json", base)
        max_scan = 8 if args.perfil == "completo" else 5
        plan = _plan_yaml(salida, base, contrato_saneado, args.perfil, max_scan, args.zap_puerto or 0)

        home = trabajo / "zap-home"
        home.mkdir(parents=True, exist_ok=True)
        _copiar_addons(Path(args.zap_addons).resolve() if args.zap_addons else None, home)

        inicio = dt.datetime.now(dt.timezone.utc)
        resultado = _ejecutar_zap(
            java,
            jar,
            home,
            plan,
            token,
            salida,
            args.timeout,
            args.instalar_addons,
        )
        fin = dt.datetime.now(dt.timezone.utc)

        hallazgos, conteo = _leer_hallazgos(salida / "zap-report.json")
        evidencia = _evidencia_autenticada(audit_path)
        version = subprocess.run([java, "-jar", str(jar), "-version"], capture_output=True, text=True)
        zap_version = (version.stdout or "").strip().splitlines()[-1] if version.stdout else "desconocida"
        java_version = subprocess.run([java, "-version"], capture_output=True, text=True)
        java_texto = (java_version.stderr or java_version.stdout or "").strip().splitlines()[:1]

        resumen = {
            "herramienta": "OWASP ZAP",
            "zap_version": zap_version,
            "java": java_texto,
            "objetivo": base,
            "perfil": args.perfil,
            "inicio": inicio.isoformat(),
            "fin": fin.isoformat(),
            "zap_exit": resultado.returncode,
            "hallazgos": conteo,
            "evidencia_autenticada": evidencia,
            "aws_consultado": False,
            "internet_desde_harness": False,
            "estado": "PASS",
            "motivos": [],
        }
        if resultado.returncode != 0:
            resumen["estado"] = "FAIL"
            resumen["motivos"].append(f"ZAP termino con codigo {resultado.returncode}")
        if conteo["alto"] > 0:
            resumen["estado"] = "FAIL"
            resumen["motivos"].append(f"{conteo['alto']} hallazgo(s) de riesgo alto")
        if not evidencia["evidencia_suficiente"]:
            resumen["estado"] = "FAIL"
            resumen["motivos"].append("sin respuestas 2xx autenticadas en rutas protegidas")

        (salida / "hallazgos.json").write_text(
            json.dumps({"hallazgos": hallazgos, "conteo": conteo}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        (salida / "evidencia-autenticada.json").write_text(
            json.dumps(evidencia, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (salida / "resumen.json").write_text(
            json.dumps(resumen, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        for ruta in (
            salida / "zap-report.json",
            salida / "zap-report.html",
            salida / "hallazgos.json",
            salida / "resumen.json",
            salida / "evidencia-autenticada.json",
            audit_path,
            salida / "zap.log",
        ):
            _redactar_archivo(ruta, token)
        _verificar_sin_token(salida, token)

        print(f"DAST_ESTADO={resumen['estado']}")
        print(f"DAST_ZAP_VERSION={zap_version}")
        print(
            "DAST_HALLAZGOS="
            f"alto:{conteo['alto']} medio:{conteo['medio']} bajo:{conteo['bajo']} info:{conteo['informativo']}"
        )
        print(
            "DAST_AUTENTICADO="
            f"peticiones:{evidencia['total_peticiones']} "
            f"con_authorization:{evidencia['peticiones_con_authorization']} "
            f"protegidas_2xx:{sum(evidencia['protegidas_2xx'].values())}"
        )
        for ruta, veces in evidencia["protegidas_2xx"].items():
            print(f"DAST_PROTEGIDA_2XX {ruta} = {veces}")
        if resumen["motivos"]:
            for motivo in resumen["motivos"]:
                print(f"DAST_MOTIVO={motivo}")
        if hallazgos:
            print("DAST_HALLAZGO_RESUMEN:")
            for hallazgo in sorted(hallazgos, key=lambda h: (-h["riesgo"], h["nombre"])):
                print(
                    f"  [{hallazgo['riesgo']}] {hallazgo['nombre']} "
                    f"(instancias={hallazgo['instancias']}, confianza={hallazgo['confianza']})"
                )

        codigo_salida = 0 if resumen["estado"] == "PASS" else 1
        return codigo_salida
    finally:
        if proceso.poll() is None:
            proceso.terminate()
            try:
                proceso.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proceso.kill()
        err_log.close()
        # El log del harness se conserva como evidencia saneada; el token jamas
        # se publica ni se deja en el directorio de artefactos.
        try:
            original = (trabajo / "harness.err.log").read_text(encoding="utf-8", errors="replace")
            (salida / "harness.err.log").write_text(original, encoding="utf-8")
            if token:
                _redactar_archivo(salida / "harness.err.log", token)
        except OSError:
            pass
        try:
            token_path.unlink()
        except OSError:
            pass
        if not args.conservar_trabajo and not args.trabajo:
            shutil.rmtree(trabajo, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DAST real de H09 con OWASP ZAP nativo")
    parser.add_argument("--salida", type=Path, required=True, help="directorio de evidencia fuera del repo")
    parser.add_argument("--zap-jar", default=os.environ.get("ZAP_JAR", ""), help="ruta a zap-<version>.jar")
    parser.add_argument("--zap-addons", default=os.environ.get("ZAP_ADDONS", ""), help="directorio con .zap fijados")
    parser.add_argument("--contrato", default=None, help="OpenAPI de entrada (por defecto el versionado)")
    parser.add_argument("--perfil", choices=("rapido", "completo"), default="completo")
    parser.add_argument("--timeout", type=int, default=1500, help="timeout total de ZAP en segundos")
    parser.add_argument("--zap-puerto", type=int, default=0, help="reservado para el proxy de ZAP")
    parser.add_argument(
        "--trabajo",
        type=Path,
        default=None,
        help="directorio de trabajo (binario, zap-home, token); por defecto temporal",
    )
    parser.add_argument(
        "--conservar-trabajo",
        action="store_true",
        help="conserva el directorio temporal de trabajo para depuracion",
    )
    parser.add_argument(
        "--instalar-addons",
        action="store_true",
        help="permite a ZAP descargar add-ons de su marketplace (requiere red)",
    )
    args = parser.parse_args(argv)
    try:
        return ejecutar(args)
    except ErrorDast as exc:
        print(f"DAST_ERROR={exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
