"""Contrato H09-2: CloudWatch agent reproducible, versionado y NO fatal.

Complementa `test_h09_obs_agent_exec.py`, que EJECUTA la funcion con bash y
stubs. Aqui se fija el contrato estatico: pin, S3 versionado, IAM exacto,
preconditions y ausencia de instalacion desde repositorios/Internet.
"""

from __future__ import annotations

import base64
import json
import re
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[3]
COMPUTO = RAIZ / "infra" / "terraform" / "modules" / "computo"
ARTEFACTOS = RAIZ / "infra" / "terraform" / "modules" / "artefactos"
IAM = RAIZ / "infra" / "terraform" / "modules" / "iam"
ENV = RAIZ / "infra" / "terraform" / "envs" / "h08i"
LOCK = RAIZ / "infra" / "terraform" / "agents" / "cloudwatch-agent.lock.json"


def _leer(ruta: Path) -> str:
    return ruta.read_text(encoding="utf-8")


class PinDelAgente(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.lock = json.loads(_leer(LOCK))

    def test_version_sha_y_arquitectura(self) -> None:
        self.assertEqual(self.lock["nombre"], "amazon-cloudwatch-agent")
        self.assertEqual(self.lock["arch"], "aarch64")
        self.assertRegex(self.lock["version"], r"^[0-9A-Za-z._-]+$")
        self.assertRegex(self.lock["sha256"], r"^[0-9a-f]{64}$")
        self.assertEqual(int(self.lock["bytes"]), 70475426)
        self.assertTrue(self.lock["url"].startswith("https://amazoncloudwatch-agent.s3.amazonaws.com/"))

    def test_sha_base64_corresponde_al_hex(self) -> None:
        esperado = base64.b64encode(bytes.fromhex(self.lock["sha256"])).decode("ascii")
        self.assertEqual(self.lock["sha256_base64"], esperado)

    def test_huella_gpg_oficial(self) -> None:
        self.assertEqual(self.lock["clave_gpg_fingerprint"], "937616F3450B7D806CBD9725D58167303B789C72")
        self.assertEqual(self.lock["clave_gpg_keyid"], "D58167303B789C72")
        self.assertTrue(self.lock["clave_gpg_url"].endswith("amazon-cloudwatch-agent.gpg"))

    def test_fuentes_documentadas(self) -> None:
        self.assertIn("docs.aws.amazon.com", self.lock["fuente_documentacion"])
        self.assertIn("verify-CloudWatch-Agent-Package-Signature", self.lock["fuente_firma"])


class InstalacionReproducible(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.script = _leer(COMPUTO / "instalar-agente-cloudwatch.sh")
        cls.userdata = _leer(COMPUTO / "user-data.sh.tftpl")
        cls.main = _leer(COMPUTO / "main.tf")
        cls.vars = _leer(COMPUTO / "variables.tf")

    def test_no_instala_desde_repositorios(self) -> None:
        self.assertNotIn("dnf install -y amazon-cloudwatch-agent", self.script)
        self.assertIn("--disablerepo='*'", self.script)
        self.assertIn("--nogpgcheck", self.script)

    def test_descarga_de_s3_y_verifica_sha_antes_de_instalar(self) -> None:
        self.assertIn('[[ "$uri" != s3://* ]]', self.script)
        self.assertLess(self.script.index("sha256sum"), self.script.index("dnf install"))
        self.assertIn("SHA-256 del RPM no coincide", self.script)
        self.assertIn("AGENTE_SHA", self.script)

    def test_version_exacta_y_configuracion_validada(self) -> None:
        self.assertIn("rpm -q --qf", self.script)
        self.assertIn("version instalada", self.script)
        self.assertIn("-a fetch-config", self.script)
        self.assertIn("MemoryMax=256M", self.script)
        self.assertIn('"files"', self.script)
        self.assertIn("/var/log/nexum/backend.log", self.script)
        self.assertNotIn("systemd-journald", self.script)

    def test_sin_log_format_fuera_del_esquema_oficial(self) -> None:
        """`log_format` no existe en el esquema del agente fijado.

        Referencia: translator/config/schema.json de amazon-cloudwatch-agent
        v1.300075.0; `logsFilesDefinition.collect_list` declara
        `additionalProperties: false` y no admite `log_format`. El agente publica
        la linea JSON tal cual, que es lo que leen los metric filters.
        """
        self.assertNotIn('"log_format"', self.script)
        self.assertIn("additionalProperties", self.script)

    def test_reintentos_y_timeouts_acotados(self) -> None:
        self.assertIn("for intento in 1 2 3", self.script)
        self.assertIn("timeout 120", self.script)
        self.assertIn("timeout 300", self.script)

    def test_stream_por_instance_id_con_imdsv2(self) -> None:
        self.assertIn("X-aws-ec2-metadata-token", self.script)
        self.assertIn("/latest/meta-data/instance-id", self.script)
        self.assertIn("i-[0-9a-f]{8,17}", self.script)
        self.assertIn('"log_stream_name": "$instancia"', self.script)

    def test_fallo_del_agente_no_es_fatal(self) -> None:
        self.assertIn('if [[ "${habilitar_agente}" == "true" ]]; then', self.userdata)
        self.assertIn("if instalar_agente_cloudwatch; then", self.userdata)
        self.assertIn("WARN: CloudWatch agent no activo; el backend continua", self.userdata)
        self.assertNotIn("exit 1", self.script)
        self.assertNotIn('|| fail "no se pudo instalar', self.script)

    def test_plantilla_inserta_el_script_y_los_pines(self) -> None:
        self.assertIn("${agente_script}", self.userdata)
        self.assertIn('AGENTE_URI="${agente_uri}"', self.userdata)
        self.assertIn('AGENTE_SHA="${agente_sha}"', self.userdata)
        self.assertIn('AGENTE_VERSION="${agente_version}"', self.userdata)
        self.assertIn('agente_script    = file("${path.module}/instalar-agente-cloudwatch.sh")', self.main)

    def test_precondition_exige_pin_cuando_esta_habilitado(self) -> None:
        self.assertIn("var.habilitar_cloudwatch_agent", self.main)
        self.assertIn("URI S3, SHA-256 de 64 hex y version del pin", self.main)
        for variable in ("agente_cloudwatch_uri", "agente_cloudwatch_sha256", "agente_cloudwatch_version"):
            self.assertIn(f'variable "{variable}"', self.vars)


class ObjetoEnBucket(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.main = _leer(ARTEFACTOS / "main.tf")
        cls.vars = _leer(ARTEFACTOS / "variables.tf")
        cls.outs = _leer(ARTEFACTOS / "outputs.tf")

    def test_objeto_versionado_y_cifrado(self) -> None:
        self.assertIn('resource "aws_s3_object" "agente_cloudwatch"', self.main)
        self.assertIn("server_side_encryption = \"AES256\"", self.main)
        self.assertIn("source_hash            = filebase64sha256(local.agente_ruta)", self.main)
        self.assertIn("agents/cloudwatch/[0-9A-Za-z._-]+/amazon-cloudwatch-agent", self.main)
        self.assertIn("rpm$", self.main)

    def test_ruta_vacia_no_crea_objeto(self) -> None:
        self.assertIn("count = local.agente_publicado ? 1 : 0", self.main)
        self.assertIn('default     = ""', self.vars.split('variable "agente_cloudwatch_ruta_local"')[1].split("}")[0])

    def test_precondition_de_hash_exacto(self) -> None:
        self.assertIn("filebase64sha256(local.agente_ruta) == var.agente_cloudwatch_sha256_base64", self.main)

    def test_deny_por_prefijo_sin_romper_releases(self) -> None:
        self.assertIn("DenegarAPrincipalsNoAutorizadosEnAgentes", self.main)
        self.assertIn('not_resources = ["${aws_s3_bucket.artefactos.arn}/agents/*"]', self.main)
        self.assertIn("var.rol_runtime_arn, var.publicador_arn, var.gestor_iac_arn", self.main)

    def test_outputs_del_objeto(self) -> None:
        for salida in ("agente_cloudwatch_uri", "agente_cloudwatch_objeto_arn", "agente_cloudwatch_publicado"):
            self.assertIn(f'output "{salida}"', self.outs, salida)


class PermisoRuntime(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.main = _leer(IAM / "main.tf")
        cls.vars = _leer(IAM / "variables.tf")
        cls.outs = _leer(IAM / "outputs.tf")

    def test_solo_getobject_sobre_el_objeto_exacto(self) -> None:
        self.assertIn('variable "agent_object_arns"', self.vars)
        self.assertIn("ReadOnlyCloudWatchAgentPackage", self.main)
        bloque = self.main.split("ReadOnlyCloudWatchAgentPackage")[1].split("] : []")[0]
        self.assertIn('Action   = ["s3:GetObject"]', bloque)
        self.assertIn("Resource = var.agent_object_arns", bloque)
        self.assertNotIn("s3:ListBucket", bloque)

    def test_sin_wildcards(self) -> None:
        validacion = self.vars.split('variable "agent_object_arns"')[1]
        self.assertIn('!strcontains(arn, "*")', validacion)
        self.assertIn("amazon-cloudwatch-agent", validacion)


class CableadoEnEntorno(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.main = _leer(ENV / "main.tf")
        cls.vars = _leer(ENV / "variables.tf")
        cls.checks = _leer(ENV / "checks.tf")

    def test_lee_el_lock_y_deriva_clave_versionada(self) -> None:
        self.assertIn("cloudwatch-agent.lock.json", self.main)
        self.assertIn("agents/cloudwatch/${local.agente_cloudwatch_lock.version}/amazon-cloudwatch-agent.rpm", self.main)

    def test_agente_deshabilitado_por_defecto(self) -> None:
        bloque = self.vars.split('variable "habilitar_cloudwatch_agent"')[1].split("}")[0]
        self.assertIn("default     = false", bloque)

    def test_precondition_fail_closed(self) -> None:
        self.assertIn("invariantes_agente_cloudwatch", self.checks)
        self.assertIn("habilitar_cloudwatch_agent=true exige agente_cloudwatch_ruta_local", self.checks)
        self.assertIn("El lock del agente debe fijar version y SHA-256 validos", self.checks)

    def test_iam_recibe_el_arn_solo_si_esta_habilitado(self) -> None:
        self.assertIn("agent_object_arns         = var.habilitar_cloudwatch_agent ? [local.agente_cloudwatch_arn] : []", self.main)


if __name__ == "__main__":
    unittest.main()
