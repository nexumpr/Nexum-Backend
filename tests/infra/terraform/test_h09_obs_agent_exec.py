"""Pruebas de comportamiento REALES del agente CloudWatch (H09-2).

No buscan cadenas: renderizan el user-data y EJECUTAN la funcion del agente con
stubs de shell (`aws`, `dnf`, `rpm`, `curl`, `systemctl`, `install`, `timeout`)
en un sandbox temporal. Cada caso comprueba que el backend seguiria arrancando
(BACKEND_CONTINUA) y que no se descarga nada de Internet.

Los stubs son FUNCIONES de bash, no ejecutables en PATH: asi `curl` no puede
resolver al `curl.exe` del sistema y el resultado es identico en Windows y Linux.

Requiere bash. En Windows se usa el bash de Git si existe; si no hay bash, el
test se marca `skip` con causa explicita (no se declara PASS sin ejecucion).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[3]
MODULO = RAIZ / "infra" / "terraform" / "modules" / "computo"
PLANTILLA = MODULO / "user-data.sh.tftpl"
AGENTE = MODULO / "instalar-agente-cloudwatch.sh"

CANDIDATOS_BASH = (
    "bash",
    r"C:\Program Files\Git\bin\bash.exe",
    r"C:\Program Files\Git\usr\bin\bash.exe",
    "/bin/bash",
    "/usr/bin/bash",
)


def _bash() -> str | None:
    encontrado = shutil.which("bash")
    if encontrado:
        return encontrado
    for candidato in CANDIDATOS_BASH:
        if os.path.isabs(candidato) and Path(candidato).is_file():
            return candidato
    return None


BASH = _bash()
if BASH:
    _dir = str(Path(BASH).parent)
    if _dir not in os.environ.get("PATH", ""):
        os.environ["PATH"] = _dir + os.pathsep + os.environ.get("PATH", "")


STUBS = r"""
aws() {
  if [ "${FAKE_AWS_RC:-0}" != "0" ]; then return "$FAKE_AWS_RC"; fi
  local dest="" a
  for a in "$@"; do dest="$a"; done
  echo "aws $*" >> "$FAKE_LOG"
  cp "$FAKE_RPM" "$dest"
}
dnf() {
  echo "dnf $*" >> "$FAKE_LOG"
  return "${FAKE_DNF_RC:-0}"
}
rpm() {
  echo "${FAKE_RPM_VERSION:-1.300075.0b2061}"
  return "${FAKE_RPM_RC:-0}"
}
curl() {
  echo "curl $*" >> "$FAKE_LOG"
  if [ "${FAKE_CURL_RC:-0}" != "0" ]; then return "$FAKE_CURL_RC"; fi
  case "$*" in
    *api/token*) echo "token-sintetico"; return 0 ;;
    *instance-id*) echo "i-0123456789abcdef0"; return 0 ;;
    *) return 22 ;;
  esac
}
systemctl() {
  echo "systemctl $*" >> "$FAKE_LOG"
  case "$*" in
    *is-active*systemd-journald*) return "${FAKE_JOURNALD_RC:-0}" ;;
    *is-active*amazon-cloudwatch-agent*) return "${FAKE_ACTIVE_RC:-0}" ;;
    *is-active*) return 0 ;;
    *) return "${FAKE_SYSTEMD_RC:-0}" ;;
  esac
}
install() {
  if [ "$1" = "-d" ]; then
    shift
    while [ "$#" -gt 1 ]; do shift; done
    mkdir -p "$1"
    return 0
  fi
  return 1
}
timeout() {
  shift
  "$@"
}
"""


def _sandbox(base: Path) -> dict:
    trabajo = base / "work"
    agente = base / "agent"
    systemd = base / "systemd"
    for ruta in (trabajo, agente / "bin", systemd):
        ruta.mkdir(parents=True, exist_ok=True)

    ctl = agente / "bin" / "amazon-cloudwatch-agent-ctl"
    ctl.write_text(
        '#!/bin/bash\necho "ctl $*" >> "$FAKE_LOG"\nexit "${FAKE_CTL_RC:-0}"\n',
        encoding="utf-8",
        newline="\n",
    )
    return {"work": trabajo, "agent": agente, "systemd": systemd, "ctl": ctl}


def _entorno(base: Path, cajas: dict, rpm: Path, sha: str, **extra: str) -> dict:
    entorno = dict(os.environ)
    entorno.update(
        {
            "FAKE_LOG": (base / "llamadas.log").as_posix(),
            "FAKE_RPM": rpm.as_posix(),
            "DIR_AGENTE": cajas["agent"].as_posix(),
            "DIR_SYSTEMD": cajas["systemd"].as_posix(),
            "DIR_TRABAJO": cajas["work"].as_posix(),
            "AGENTE_URI": "s3://bucket/agents/cloudwatch/1.300075.0b2061/amazon-cloudwatch-agent.rpm",
            "AGENTE_SHA": sha,
            "AGENTE_VERSION": "1.300075.0b2061",
            "SERVICIO": "nexum-backend",
            "LOG_GROUP": "/nexum/h09/backend",
        }
    )
    entorno.update(extra)
    return entorno


def _wrapper(destino: Path, script_agente: str) -> None:
    destino.write_text(
        "#!/bin/bash\n"
        "set -euo pipefail\n"
        + STUBS
        + "\n"
        + script_agente
        + "\n"
        + 'chmod +x "$DIR_AGENTE/bin/amazon-cloudwatch-agent-ctl" 2>/dev/null || true\n'
        + "set +e\n"
        + "instalar_agente_cloudwatch\n"
        + 'rc=$?\n'
        + 'echo "RC=$rc"\n'
        + "echo BACKEND_CONTINUA\n"
        + "exit 0\n",
        encoding="utf-8",
        newline="\n",
    )


@unittest.skipIf(BASH is None, "bash no disponible en este host: no se puede ejecutar la prueba de comportamiento")
class AgenteCloudWatchComportamiento(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.script = AGENTE.read_text(encoding="utf-8")

    def _run(self, base: Path, cajas: dict, rpm: Path, sha: str, **extra: str):
        wrapper = base / "wrapper.sh"
        _wrapper(wrapper, self.script)
        entorno = _entorno(base, cajas, rpm, sha, **extra)
        return subprocess.run(
            [BASH, wrapper.as_posix()],
            cwd=str(base),
            env=entorno,
            capture_output=True,
            text=True,
            timeout=120,
        )

    def _base(self) -> tuple[Path, dict, Path, str]:
        base = Path(tempfile.mkdtemp(prefix="nexum-h09-agente-"))
        self.addCleanup(shutil.rmtree, base, True)
        cajas = _sandbox(base)
        rpm = base / "fake.rpm"
        rpm.write_bytes(b"rpm-sintetico-h09")
        sha = hashlib.sha256(rpm.read_bytes()).hexdigest()
        return base, cajas, rpm, sha

    def _log(self, base: Path) -> str:
        ruta = base / "llamadas.log"
        return ruta.read_text(encoding="utf-8") if ruta.exists() else ""

    def test_exito_instala_configura_y_no_usa_internet(self) -> None:
        base, cajas, rpm, sha = self._base()
        resultado = self._run(base, cajas, rpm, sha)
        self.assertEqual(resultado.returncode, 0, resultado.stderr)
        self.assertIn("RC=0", resultado.stdout)
        self.assertIn("BACKEND_CONTINUA", resultado.stdout)
        self.assertIn("CloudWatch agent activo", resultado.stdout)

        log = self._log(base)
        self.assertIn("--disablerepo=*", log)
        self.assertIn((cajas["work"] / "amazon-cloudwatch-agent.rpm").as_posix(), log)
        self.assertIn("-a fetch-config", log)
        self.assertIn("systemctl restart amazon-cloudwatch-agent", log)

        config = json.loads((cajas["agent"] / "etc" / "amazon-cloudwatch-agent.json").read_text(encoding="utf-8"))
        unidad = config["logs"]["logs_collected"]["files"]["collect_list"][0]
        self.assertEqual(unidad["file_path"], "/var/log/nexum/backend.log")
        self.assertNotIn("log_format", unidad)
        self.assertEqual(unidad["log_group_name"], "/nexum/h09/backend")
        self.assertEqual(unidad["log_stream_name"], "i-0123456789abcdef0")
        # Contraste con el esquema oficial de la version fijada: cualquier clave
        # fuera de `logsFilesDefinition` haria que fetch-config rechazara todo.
        permitidas = {
            "file_path",
            "log_group_name",
            "log_stream_name",
            "log_group_class",
            "multi_line_start_pattern",
            "timestamp_format",
            "timezone",
            "trim_timestamp",
            "encoding",
            "auto_removal",
            "backpressure_mode",
            "blacklist",
            "publish_multi_logs",
            "retention_in_days",
            "filters",
            "service.name",
            "deployment.environment",
        }
        self.assertLessEqual(set(unidad), permitidas)

        limites = (cajas["systemd"] / "amazon-cloudwatch-agent.service.d" / "limites.conf").read_text(encoding="utf-8")
        self.assertIn("MemoryMax=256M", limites)

        urls = [linea for linea in log.splitlines() if linea.startswith("curl ")]
        self.assertTrue(urls)
        for linea in urls:
            self.assertIn("169.254.169.254", linea)

    def test_descarga_fallida_no_instala_y_backend_continua(self) -> None:
        base, cajas, rpm, sha = self._base()
        resultado = self._run(base, cajas, rpm, sha, FAKE_AWS_RC="1")
        self.assertIn("RC=1", resultado.stdout)
        self.assertIn("BACKEND_CONTINUA", resultado.stdout)
        self.assertNotIn("dnf ", self._log(base))

    def test_sha_distinto_no_instala_y_backend_continua(self) -> None:
        base, cajas, rpm, _ = self._base()
        resultado = self._run(base, cajas, rpm, "0" * 64)
        self.assertIn("RC=1", resultado.stdout)
        self.assertIn("SHA-256 del RPM no coincide", resultado.stdout)
        self.assertIn("BACKEND_CONTINUA", resultado.stdout)
        self.assertNotIn("dnf ", self._log(base))

    def test_dnf_falla_y_backend_continua(self) -> None:
        base, cajas, rpm, sha = self._base()
        resultado = self._run(base, cajas, rpm, sha, FAKE_DNF_RC="1")
        self.assertIn("RC=1", resultado.stdout)
        self.assertIn("BACKEND_CONTINUA", resultado.stdout)

    def test_version_distinta_y_backend_continua(self) -> None:
        base, cajas, rpm, sha = self._base()
        resultado = self._run(base, cajas, rpm, sha, FAKE_RPM_VERSION="9.9.9")
        self.assertIn("RC=1", resultado.stdout)
        self.assertIn("version instalada", resultado.stdout)
        self.assertIn("BACKEND_CONTINUA", resultado.stdout)

    def test_config_usa_archivo_json_y_no_journald(self) -> None:
        base, cajas, rpm, sha = self._base()
        resultado = self._run(base, cajas, rpm, sha)
        self.assertIn("RC=0", resultado.stdout)
        config = json.loads((cajas["agent"] / "etc" / "amazon-cloudwatch-agent.json").read_text())
        self.assertNotIn("journald", config["logs"]["logs_collected"])
        entrada = config["logs"]["logs_collected"]["files"]["collect_list"][0]
        self.assertEqual(entrada["file_path"], "/var/log/nexum/backend.log")
        self.assertNotIn("log_format", entrada)

    def test_imds_falla_y_backend_continua(self) -> None:
        base, cajas, rpm, sha = self._base()
        resultado = self._run(base, cajas, rpm, sha, FAKE_CURL_RC="1")
        self.assertIn("RC=1", resultado.stdout)
        self.assertIn("BACKEND_CONTINUA", resultado.stdout)

    def test_fetch_config_falla_y_backend_continua(self) -> None:
        base, cajas, rpm, sha = self._base()
        resultado = self._run(base, cajas, rpm, sha, FAKE_CTL_RC="1")
        self.assertIn("RC=1", resultado.stdout)
        self.assertIn("fetch-config rechazo", resultado.stdout)
        self.assertIn("BACKEND_CONTINUA", resultado.stdout)

    def test_servicio_inactivo_y_backend_continua(self) -> None:
        base, cajas, rpm, sha = self._base()
        resultado = self._run(base, cajas, rpm, sha, FAKE_ACTIVE_RC="1")
        self.assertIn("RC=1", resultado.stdout)
        self.assertIn("BACKEND_CONTINUA", resultado.stdout)

    def test_pin_vacio_no_descarga_y_backend_continua(self) -> None:
        base, cajas, rpm, sha = self._base()
        resultado = self._run(base, cajas, rpm, sha, AGENTE_URI="")
        self.assertIn("RC=1", resultado.stdout)
        self.assertIn("pin incompleto", resultado.stdout)
        self.assertIn("BACKEND_CONTINUA", resultado.stdout)
        self.assertNotIn("aws ", self._log(base))


class UserDataSintaxis(unittest.TestCase):
    """`bash -n` del user-data renderizado: el script completo debe parsear."""

    @unittest.skipIf(BASH is None, "bash no disponible: bash -n no ejecutado")
    def test_user_data_renderizado_parsea(self) -> None:
        plantilla = PLANTILLA.read_text(encoding="utf-8")
        script = AGENTE.read_text(encoding="utf-8")
        texto = plantilla.replace("$${", "@@DOLLAR@@")
        valores = {
            "artefacto_uri": "s3://bucket/releases/v0/x",
            "artefacto_sha": "a" * 64,
            "unidad_uri": "s3://bucket/releases/v0/nexum-backend.service",
            "unidad_sha": "b" * 64,
            "secretos_uri": "s3://bucket/secrets/v3/secrets.json",
            "servicio": "nexum-backend",
            "habilitar_agente": "true",
            "log_group": "/nexum/h09/backend",
            "agente_uri": "s3://bucket/agents/cloudwatch/1.300075.0b2061/amazon-cloudwatch-agent.rpm",
            "agente_sha": "c" * 64,
            "agente_version": "1.300075.0b2061",
            "agente_script": script,
        }

        def reemplazar(match: re.Match) -> str:
            clave = match.group(1)
            if clave not in valores:
                raise AssertionError(f"placeholder sin valor: {clave}")
            return valores[clave]

        render = re.sub(r"\$\{([a-z_]+)\}", reemplazar, texto).replace("@@DOLLAR@@", "${")
        base = Path(tempfile.mkdtemp(prefix="nexum-h09-userdata-"))
        self.addCleanup(shutil.rmtree, base, True)
        archivo = base / "user-data.sh"
        archivo.write_text(render, encoding="utf-8", newline="\n")
        resultado = subprocess.run(
            [BASH, "-n", archivo.as_posix()], capture_output=True, text=True, timeout=60
        )
        self.assertEqual(resultado.returncode, 0, resultado.stderr)
        self.assertIn("instalar_agente_cloudwatch", render)


if __name__ == "__main__":
    unittest.main()
