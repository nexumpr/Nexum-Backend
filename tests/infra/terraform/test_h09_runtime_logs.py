"""H09-90: identidad/version de runtime y rotacion local del log.

Dos defectos reales motivaron estas pruebas:

1. `telemetry.BuildVersion` devolvia el SHA corto de 7 caracteres de
   `-buildvcs`, que nunca coincide con `version_esperada` (`vX.Y.Z+sha12`).
   El bootstrap escribe `NEXUM_BUILD_VERSION` derivado de la ruta S3 del
   release y el codigo le da precedencia.
2. `StandardOutput=append:` no rota el archivo por si solo. La retencion de
   CloudWatch Logs (7 dias) es remota; el disco necesita un limite local.

Las pruebas de shell extraen el codigo REAL de la plantilla y lo ejecutan con
bash. Si bash o `truncate` no estan disponibles, se marcan `skip` con causa.
"""

from __future__ import annotations

import base64
import gzip
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[3]
PLANTILLA = RAIZ / "infra" / "terraform" / "modules" / "computo" / "user-data.sh.tftpl"
AGENTE = RAIZ / "infra" / "terraform" / "modules" / "computo" / "instalar-agente-cloudwatch.sh"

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


def _render() -> str:
    plantilla = PLANTILLA.read_text(encoding="utf-8")
    script = AGENTE.read_text(encoding="utf-8")
    texto = plantilla.replace("$${", "@@DOLLAR@@")
    valores = {
        "artefacto_uri": "s3://bucket/releases/v0.22.1+f70015366c7c/nexum-backend-linux-arm64",
        "artefacto_sha": "a" * 64,
        "unidad_uri": "s3://bucket/releases/v0.22.1+f70015366c7c/nexum-backend.service",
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

    return re.sub(r"\$\{([a-z_]+)\}", reemplazar, texto).replace("@@DOLLAR@@", "${")


class RuntimeEnvEstatico(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.render = _render()

    def test_app_env_produccion(self) -> None:
        self.assertIn("printf 'APP_ENV=PRODUCTION\\n'", self.render)

    def test_node_id_desde_imds_con_fallback(self) -> None:
        self.assertIn("NEXUM_NODE_ID", self.render)
        self.assertIn("/latest/meta-data/instance-id", self.render)
        self.assertIn("hostname -s", self.render)

    def test_build_version_desde_ruta_de_release(self) -> None:
        self.assertIn("NEXUM_BUILD_VERSION", self.render)
        self.assertIn("/releases/", self.render)
        self.assertIn(r"v[0-9]+\.[0-9]+\.[0-9]+\+[0-9a-f]{11,12}", self.render)

    def test_runtime_env_con_permisos_minimos(self) -> None:
        self.assertIn("chmod 0640 \"$RUNTIME_ENV\"", self.render)
        self.assertIn("chown root:\"$USUARIO\" \"$RUNTIME_ENV\"", self.render)

    def test_rotacion_local_acotada(self) -> None:
        self.assertIn("nexum-rotar-log.timer", self.render)
        self.assertIn("OnUnitActiveSec=5min", self.render)
        self.assertIn("Persistent=true", self.render)
        self.assertIn("ReadWritePaths=/var/log/nexum", self.render)
        self.assertIn("ProtectSystem=strict", self.render)
        self.assertIn("52428800", self.render)
        self.assertIn("truncate -c -s 0", self.render)

    def test_rotador_sin_privilegios(self) -> None:
        # El rotador opera sobre un archivo del propio servicio: no necesita root.
        # Ejecutarlo como `nexum` elimina el salto de privilegio que permitiria que
        # un backend comprometido hiciera leer o truncar rutas ajenas.
        inicio = self.render.index("[Service]", self.render.index("nexum-rotar-log.service"))
        fin = self.render.index("\nUNIT", inicio)
        unidad = self.render[inicio:fin]
        self.assertIn("User=nexum", unidad)
        self.assertIn("Group=nexum", unidad)
        self.assertIn("CapabilityBoundingSet=", unidad)
        self.assertIn("RestrictAddressFamilies=AF_UNIX", unidad)
        self.assertIn("UMask=0077", unidad)

    def test_rotador_no_rechaza_enlaces_ni_copia_no_atomica(self) -> None:
        inicio = self.render.index("cat > \"$ROTADOR\"")
        fin = self.render.index("\nROT\n", inicio)
        script = self.render[inicio:fin]
        self.assertIn('[[ -L "$ARCHIVO"', script)
        self.assertIn("enlaces duros", script)
        # La copia no puede ir directa al destino final ni truncarse a ciegas.
        self.assertNotIn('cp -f "$ARCHIVO" "$ARCHIVO.1"', script)
        self.assertIn('temporal="$COPIA.tmp"', script)
        self.assertIn('mv -f "$temporal" "$COPIA"', script)
        self.assertIn("no se trunca", script)

    def test_archivo_de_log_creado_antes_del_arranque(self) -> None:
        # El agente necesita la ruta existente y el rotador necesita que el archivo
        # sea del usuario del servicio antes de que systemd lo abra.
        creacion = self.render.index('install -m 0640 -o "$USUARIO" -g "$USUARIO" /dev/null "$DIR_LOGS/backend.log"')
        arranque = self.render.index('systemctl start "$SERVICIO"')
        self.assertLess(creacion, arranque)

    def test_agente_antes_del_primer_arranque_sin_reinicio(self) -> None:
        # Capturar `startup` reiniciando un backend que ya podria estar atendiendo
        # peticiones es un riesgo de disponibilidad: el health check grace no
        # demuestra ausencia de trafico. El agente arranca primero y el backend
        # arranca una sola vez.
        agente = self.render.index("if instalar_agente_cloudwatch")
        arranque = self.render.index('systemctl start "$SERVICIO"')
        self.assertLess(agente, arranque)
        self.assertNotIn('systemctl restart "$SERVICIO"', self.render)

    def test_directorio_de_logs_con_permisos_minimos(self) -> None:
        self.assertIn('install -d -m 0750 -o "$USUARIO" -g "$USUARIO" "$DIR_ESTADO" "$DIR_LOGS"', self.render)

    def test_user_data_comprimido_bajo_el_limite_de_aws(self) -> None:
        # AWS limita el user data a 16 384 bytes; Terraform envia base64(gzip).
        comprimido = gzip.compress(self.render.encode("utf-8"), 9, mtime=0)
        codificado = base64.b64encode(comprimido)
        self.assertLessEqual(len(codificado), 16384, f"base64gzip={len(codificado)}")


@unittest.skipIf(BASH is None, "bash no disponible")
class VersionReleaseEjecutable(unittest.TestCase):
    def _derivar(self, uri: str) -> str:
        render = _render()
        inicio = render.index('VERSION_RELEASE="$(printf')
        fin = render.index("RUNTIME_ENV=", inicio)
        fragmento = render[inicio:fin]
        guion = f"BINARIO_URI={uri!r}\n{fragmento}\nprintf '%s' \"$VERSION_RELEASE\"\n"
        resultado = subprocess.run(
            [BASH, "-c", guion],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(resultado.returncode, 0, resultado.stderr)
        return resultado.stdout.strip()

    def test_release_valido(self) -> None:
        self.assertEqual(
            self._derivar("s3://bucket/releases/v0.22.1+f70015366c7c/nexum-backend-linux-arm64"),
            "v0.22.1+f70015366c7c",
        )

    def test_ruta_historica_no_inventa_version(self) -> None:
        self.assertEqual(
            self._derivar("s3://bucket/releases/e001-d9f0696/nexum-backend-linux-arm64"),
            "",
        )


@unittest.skipIf(BASH is None, "bash no disponible")
class RotacionEjecutable(unittest.TestCase):
    def _rotador(self) -> str:
        render = _render()
        inicio = render.index("cat > \"$ROTADOR\" <<'ROT'\n") + len("cat > \"$ROTADOR\" <<'ROT'\n")
        fin = render.index("\nROT\n", inicio)
        return render[inicio:fin]

    def _ejecutar(self, contenido: bytes, limite: str, destino_copia: str | None = None) -> tuple[int, bytes, bool]:
        with tempfile.TemporaryDirectory(prefix="h09-rot-") as carpeta:
            archivo = Path(carpeta) / "backend.log"
            archivo.write_bytes(contenido)
            guion = self._rotador().replace(
                'ARCHIVO="/var/log/nexum/backend.log"', f'ARCHIVO="{archivo.as_posix()}"'
            )
            if destino_copia is not None:
                guion = guion.replace('COPIA="$ARCHIVO.1"', f'COPIA="{destino_copia}"')
            entorno = dict(os.environ)
            entorno["NEXUM_LOG_MAX_BYTES"] = limite
            resultado = subprocess.run(
                [BASH, "-c", guion],
                capture_output=True,
                text=True,
                timeout=30,
                env=entorno,
            )
            copia = Path(carpeta) / "backend.log.1"
            return (
                resultado.returncode,
                archivo.read_bytes(),
                copia.is_file() and copia.read_bytes() == contenido,
            )

    def test_rota_por_encima_del_limite(self) -> None:
        contenido = b"x" * 200
        codigo, actual, copia = self._ejecutar(contenido, "50")
        self.assertEqual(codigo, 0)
        self.assertEqual(actual, b"")
        self.assertTrue(copia)

    def test_no_rota_por_debajo_del_limite(self) -> None:
        contenido = b"y" * 20
        codigo, actual, copia = self._ejecutar(contenido, "50")
        self.assertEqual(codigo, 0)
        self.assertEqual(actual, contenido)
        self.assertFalse(copia)

    def test_no_trunca_si_la_copia_falla(self) -> None:
        # Defecto real de la version anterior: `cp ... || true` seguido de un
        # truncado incondicional destruia el log cuando la copia fallaba.
        contenido = b"z" * 200
        with tempfile.TemporaryDirectory(prefix="h09-sin-destino-") as carpeta:
            destino = (Path(carpeta) / "noexiste" / "backend.log.1").as_posix()
            codigo, actual, _ = self._ejecutar(contenido, "50", destino_copia=destino)
        self.assertEqual(codigo, 0, "el timer no debe fallar en bucle")
        self.assertEqual(actual, contenido, "sin copia verificada no se puede truncar")

    def test_copia_publicada_sin_restos_temporales(self) -> None:
        contenido = b"w" * 300
        with tempfile.TemporaryDirectory(prefix="h09-atomico-") as carpeta:
            archivo = Path(carpeta) / "backend.log"
            archivo.write_bytes(contenido)
            guion = self._rotador().replace(
                'ARCHIVO="/var/log/nexum/backend.log"', f'ARCHIVO="{archivo.as_posix()}"'
            )
            entorno = dict(os.environ)
            entorno["NEXUM_LOG_MAX_BYTES"] = "50"
            resultado = subprocess.run(
                [BASH, "-c", guion], capture_output=True, text=True, timeout=30, env=entorno
            )
            self.assertEqual(resultado.returncode, 0, resultado.stderr)
            self.assertEqual(archivo.read_bytes(), b"")
            self.assertEqual((Path(carpeta) / "backend.log.1").read_bytes(), contenido)
            self.assertFalse((Path(carpeta) / "backend.log.1.tmp").exists())

    def test_rechaza_enlace_simbolico(self) -> None:
        with tempfile.TemporaryDirectory(prefix="h09-symlink-") as carpeta:
            objetivo = Path(carpeta) / "objetivo.txt"
            objetivo.write_bytes(b"q" * 400)
            enlace = Path(carpeta) / "backend.log"
            try:
                enlace.symlink_to(objetivo)
            except (OSError, NotImplementedError) as exc:  # Windows sin privilegios
                self.skipTest(f"enlaces simbolicos no disponibles: {exc}")
            guion = self._rotador().replace(
                'ARCHIVO="/var/log/nexum/backend.log"', f'ARCHIVO="{enlace.as_posix()}"'
            )
            entorno = dict(os.environ)
            entorno["NEXUM_LOG_MAX_BYTES"] = "50"
            resultado = subprocess.run(
                [BASH, "-c", guion], capture_output=True, text=True, timeout=30, env=entorno
            )
            self.assertEqual(resultado.returncode, 0, resultado.stderr)
            self.assertEqual(objetivo.read_bytes(), b"q" * 400, "no se debe truncar el objetivo")

    def test_archivo_ausente_no_falla(self) -> None:
        with tempfile.TemporaryDirectory(prefix="h09-ausente-") as carpeta:
            guion = self._rotador().replace(
                'ARCHIVO="/var/log/nexum/backend.log"',
                f'ARCHIVO="{(Path(carpeta) / "backend.log").as_posix()}"',
            )
            resultado = subprocess.run(
                [BASH, "-c", guion], capture_output=True, text=True, timeout=30
            )
            self.assertEqual(resultado.returncode, 0, resultado.stderr)


if __name__ == "__main__":
    unittest.main()
