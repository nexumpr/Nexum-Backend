"""Contrato H09-2: CloudWatch agent con journald nativo y stream por instancia."""

from __future__ import annotations

import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[3]
MODULO = RAIZ / "infra" / "terraform" / "modules" / "computo"
OBS = RAIZ / "infra" / "terraform" / "modules" / "observabilidad" / "main.tf"
IAM = RAIZ / "infra" / "terraform" / "modules" / "iam" / "main.tf"


def _leer(ruta: Path) -> str:
    return ruta.read_text(encoding="utf-8")


class CloudWatchAgent(unittest.TestCase):
    def test_usa_journald_nativo(self) -> None:
        plantilla = _leer(MODULO / "user-data.sh.tftpl")
        self.assertIn('"journald"', plantilla)
        self.assertIn('"collect_list"', plantilla)
        self.assertIn('"units": ["$${SERVICIO}"]', plantilla)
        self.assertIn('"log_group_name": "${log_group}"', plantilla)
        self.assertIn('"log_stream_name": "$INSTANCE_ID"', plantilla)

    def test_instala_y_arranca_el_agente(self) -> None:
        plantilla = _leer(MODULO / "user-data.sh.tftpl")
        self.assertIn("dnf install -y amazon-cloudwatch-agent", plantilla)
        self.assertIn("amazon-cloudwatch-agent-ctl -a fetch-config", plantilla)
        self.assertIn("systemctl enable amazon-cloudwatch-agent", plantilla)
        self.assertIn("systemctl restart amazon-cloudwatch-agent", plantilla)
        self.assertIn("systemctl is-active --quiet amazon-cloudwatch-agent", plantilla)

    def test_fallo_del_agente_no_es_fatal(self) -> None:
        plantilla = _leer(MODULO / "user-data.sh.tftpl")
        self.assertIn("if instalar_agente; then", plantilla)
        self.assertIn("WARN: CloudWatch agent no activo; el backend continua", plantilla)
        self.assertNotIn('|| fail "no se pudo instalar amazon-cloudwatch-agent"', plantilla)

    def test_stream_por_instance_id_con_imdsv2(self) -> None:
        plantilla = _leer(MODULO / "user-data.sh.tftpl")
        self.assertIn("X-aws-ec2-metadata-token", plantilla)
        self.assertIn("/latest/meta-data/instance-id", plantilla)

    def test_variable_activa_por_defecto_y_cableada(self) -> None:
        variables = _leer(MODULO / "variables.tf")
        self.assertIn('variable "habilitar_cloudwatch_agent"', variables)
        self.assertRegex(variables, r'variable "habilitar_cloudwatch_agent"[\s\S]*?default\s*=\s*true')
        self.assertIn('variable "cloudwatch_log_group"', variables)
        main = _leer(MODULO / "main.tf")
        self.assertIn("habilitar_agente = var.habilitar_cloudwatch_agent", main)
        self.assertIn("log_group        = var.cloudwatch_log_group", main)


class Observabilidad(unittest.TestCase):
    def test_retencion_siete_dias(self) -> None:
        self.assertIn("retention_in_days = var.retencion_dias", _leer(OBS))

    def test_iam_solo_acciones_de_escritura_de_logs(self) -> None:
        iam = _leer(IAM)
        self.assertIn('"logs:CreateLogStream"', iam)
        self.assertIn('"logs:PutLogEvents"', iam)
        self.assertNotIn('"logs:*"', iam)


if __name__ == "__main__":
    unittest.main()
