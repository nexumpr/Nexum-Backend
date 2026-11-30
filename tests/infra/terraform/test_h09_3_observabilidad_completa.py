"""Contrato H09-3: SNS + CMK + alarmas con acción y reconciliación.

El destinatario real NUNCA se usa aquí: solo se comprueba que el código lo toma
de una variable `sensitive` sin default y de tfvars de custodia.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[3]
MODULO = RAIZ / "infra" / "terraform" / "modules" / "observabilidad"
ENV = RAIZ / "infra" / "terraform" / "envs" / "h08i"
DOC = RAIZ / "sdd" / "_control" / "H08" / "H09_3_SNS_KMS_ALARMAS.md"
MATRIZ = RAIZ / "sdd" / "_control" / "H08" / "MATRIZ_METRICAS_ALERTAS.md"


def _leer(ruta: Path) -> str:
    return ruta.read_text(encoding="utf-8")


def _recursos(texto: str) -> list[tuple[str, str, str]]:
    marcas = list(re.finditer(r'^resource "([^"]+)" "([^"]+)" \{', texto, re.M))
    bloques: list[tuple[str, str, str]] = []
    for indice, marca in enumerate(marcas):
        fin = marcas[indice + 1].start() if indice + 1 < len(marcas) else len(texto)
        bloques.append((marca.group(1), marca.group(2), texto[marca.start() : fin]))
    return bloques


class _TieneRecurso:
    def _tiene(self, tipo: str, nombre: str) -> bool:
        return any(t == tipo and n == nombre for t, n, _ in self.r)


class CmkYSns(_TieneRecurso, unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.main = _leer(MODULO / "main.tf")
        cls.vars = _leer(MODULO / "variables.tf")
        cls.outs = _leer(MODULO / "outputs.tf")
        cls.r = _recursos(cls.main)

    def test_cmk_rotacion_y_alias_propio(self) -> None:
        self.assertTrue(self._tiene("aws_kms_key", "alertas"))
        self.assertTrue(self._tiene("aws_kms_alias", "alertas"))
        self.assertIn("enable_key_rotation     = true", self.main)
        self.assertRegex(self.main, r'kms_alias_name\s*=\s*"alias/\$\{var\.proyecto\}-\$\{var\.entorno\}-alertas"')
        self.assertNotIn("alias/aws/sns", self.main)

    def test_key_policy_explicita_para_cloudwatch_y_sns(self) -> None:
        politica = self.main.split('data "aws_iam_policy_document" "kms_alertas"')[1].split("resource \"aws_kms_key\"")[0]
        self.assertIn("cloudwatch.amazonaws.com", politica)
        self.assertIn("sns.amazonaws.com", politica)
        self.assertIn('variable = "aws:SourceArn"', politica)
        self.assertIn('values   = ["arn:aws:cloudwatch:${var.region}:${local.cuenta_id}:alarm:*"]', politica)
        self.assertIn("values   = [local.topic_arn]", politica)
        self.assertIn('variable = "aws:SourceAccount"', politica)
        # H09-90: CloudWatch necesita GenerateDataKey* Y Decrypt para publicar en
        # un topic cifrado; sólo GenerateDataKey* produce "Failed to execute
        # action" en cada transición de alarma.
        self.assertIn('actions   = ["kms:GenerateDataKey*", "kms:Decrypt"]', politica)
        self.assertNotIn('actions   = ["kms:GenerateDataKey*"]', politica)
        self.assertIn('identifiers = ["arn:aws:iam::${local.cuenta_id}:root"]', politica)

    def test_topic_cifrado_y_politica_de_minimo_privilegio(self) -> None:
        self.assertTrue(self._tiene("aws_sns_topic", "alertas"))
        self.assertTrue(self._tiene("aws_sns_topic_policy", "alertas"))
        self.assertIn("kms_master_key_id = local.kms_habilitado ? aws_kms_key.alertas[0].arn : null", self.main)
        politica = self.main.split('data "aws_iam_policy_document" "sns_alertas"')[1].split("resource \"aws_sns_topic_policy\"")[0]
        self.assertIn('actions   = ["sns:Publish"]', politica)
        self.assertIn("cloudwatch.amazonaws.com", politica)
        self.assertNotIn('identifiers = ["*"]', politica)
        self.assertNotIn("NotPrincipal", politica)
        self.assertIn('variable = "aws:SourceAccount"', politica)

    def test_suscripcion_solo_si_hay_destinatario(self) -> None:
        self.assertTrue(self._tiene("aws_sns_topic_subscription", "email"))
        self.assertIn("count = local.sns_habilitado && local.email_configurado ? 1 : 0", self.main)
        self.assertIn("protocol  = \"email\"", self.main)
        self.assertIn("endpoint  = var.email_alertas", self.main)
        self.assertIn("PENDIENTE_CONFIRMACION_HUMANA", self.outs)

    def test_variable_sin_default_y_sensitive(self) -> None:
        variable = self.vars.split('variable "email_alertas"')[1].split("}")[0]
        self.assertIn("sensitive   = true", variable)
        self.assertNotRegex(variable, r"(?m)^\s*default\s*=")

    def test_precondition_no_admite_sns_sin_cifrar(self) -> None:
        self.assertIn("!var.habilitar_notificaciones || var.habilitar_kms_alertas", self.main)
        self.assertIn("No se admite SNS sin cifrar", self.main)


class AccionesDeAlarma(_TieneRecurso, unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.main = _leer(MODULO / "main.tf")
        cls.r = _recursos(cls.main)

    def test_todas_las_alarmas_publican_en_sns(self) -> None:
        alarmas = [bloque for tipo, _, bloque in self.r if tipo == "aws_cloudwatch_metric_alarm"]
        self.assertEqual(len(alarmas), 16)
        self.assertEqual(len(re.findall(r"alarm_actions\s*=\s*local\.acciones_alarma", self.main)), len(alarmas))
        self.assertEqual(len(re.findall(r"ok_actions\s*=\s*local\.acciones_ok", self.main)), len(alarmas))

    def test_a9_latencia_sobre_metrica_real(self) -> None:
        self.assertTrue(self._tiene("aws_cloudwatch_metric_alarm", "latencia_p95"))
        bloque = [b for t, n, b in self.r if n == "latencia_p95"][0]
        self.assertRegex(bloque, r'namespace\s*=\s*"AWS/ApplicationELB"')
        self.assertRegex(bloque, r'metric_name\s*=\s*"TargetResponseTime"')
        self.assertRegex(bloque, r'extended_statistic\s*=\s*"p95"')
        self.assertIn("var.umbral_latencia_p95_segundos", bloque)
        self.assertIn("MATRIZ_METRICAS_ALERTAS.md#A9", bloque)

    def test_a10_rebotes_ses(self) -> None:
        self.assertTrue(self._tiene("aws_cloudwatch_metric_alarm", "ses_bounces"))
        bloque = [b for t, n, b in self.r if n == "ses_bounces"][0]
        self.assertRegex(bloque, r'namespace\s*=\s*"AWS/SES"')
        self.assertRegex(bloque, r'metric_name\s*=\s*"Bounce"')
        self.assertIn("var.umbral_ses_bounces", bloque)
        self.assertIn("MATRIZ_METRICAS_ALERTAS.md#A10", bloque)

    def test_fcm_sigue_deshabilitado_sin_metricas(self) -> None:
        fcm = [b for t, n, b in self.r if t == "aws_cloudwatch_metric_alarm" and "var.habilitar_alarmas_fcm" in b]
        self.assertEqual(len(fcm), 6)
        for bloque in fcm:
            self.assertRegex(bloque, r"count\s*=\s*var\.habilitar_alarmas_fcm")


class DashboardYReconciliacion(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.main = _leer(MODULO / "main.tf")
        cls.outs = _leer(MODULO / "outputs.tf")

    def test_dashboard_con_latencia_ses_y_dependencias(self) -> None:
        self.assertIn('title  = "Latencia p95 y rebotes SES"', self.main)
        self.assertIn('"TargetResponseTime"', self.main)
        self.assertIn('"Bounce"', self.main)
        self.assertIn("local.widgets_dependencias", self.main)
        self.assertIn('"ThrottledRequests"', self.main)
        self.assertIn('"CurrConnections"', self.main)
        # H09-90: la dimension real de CurrConnections es CacheClusterId, no
        # ReplicationGroupId. Sin esto la alarma queda en ALARM por no tener
        # datapoints y el dashboard muestra una serie vacia.
        self.assertIn('"CacheClusterId"', self.main)
        self.assertIn('CacheClusterId = "${var.redis_replication_group_id}-001"', self.main)
        self.assertNotIn('ReplicationGroupId = var.redis_replication_group_id', self.main)
        # Condicional: solo si hay tabla/replication group reales.
        self.assertIn("var.dynamodb_table_name != \"\" || var.redis_replication_group_id != \"\"", self.main)

    def test_outputs_reconcilian_16_10_6(self) -> None:
        self.assertIn("declaradas_en_modulo = 16", self.outs)
        self.assertIn("creadas_en_este_plan = 8 +", self.outs)
        self.assertIn("fcm_deshabilitadas   = 6", self.outs)
        self.assertIn("descartadas_sin_metrica", self.outs)
        self.assertNotIn("BLOCKED_RFC007_SNS_KMS", self.outs)

    def test_documento_con_evidencia_aws(self) -> None:
        doc = _leer(DOC)
        self.assertIn("**6 alarmas**", doc)
        self.assertIn("logs-sin-eventos", doc)
        self.assertIn("**ALARM**", doc)
        self.assertIn("describe-log-streams", doc)
        self.assertIn("**`[]`**", doc)
        self.assertIn("10 previstas", doc)
        self.assertIn("6 reales", doc)
        self.assertIn("Prueba de alarma real", doc)
        self.assertIn("PENDING_CONFIRMATION", doc)

    def test_matriz_actualizada_con_a9_a10(self) -> None:
        matriz = _leer(MATRIZ)
        self.assertIn("| A9 |", matriz)
        self.assertIn("| A10 |", matriz)
        self.assertIn("RFC-007 APROBADA", matriz)
        self.assertNotIn("BLOCKED_RFC007_SNS_KMS`. Las notificaciones", matriz)
        self.assertIn("pct(latencyMs", matriz)


class CableadoDeEntorno(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.main = _leer(ENV / "main.tf")
        cls.vars = _leer(ENV / "variables.tf")

    def test_destinatario_solo_por_variable(self) -> None:
        bloque = self.vars.split('variable "email_alertas"')[1].split("}")[0]
        self.assertIn("sensitive   = true", bloque)
        self.assertIn('default     = ""', bloque)
        self.assertIn("email_alertas            = var.email_alertas", self.main)

    def test_metricas_reales_cableadas(self) -> None:
        self.assertRegex(self.main, r"redis_replication_group_id\s*=\s*module\.redis\.replication_group_id")
        self.assertRegex(self.main, r"dynamodb_table_name\s*=\s*module\.dynamodb\.table_name")
        self.assertRegex(self.main, r"umbral_latencia_p95_segundos\s*=\s*var\.umbral_latencia_p95_segundos")
        self.assertRegex(self.main, r"umbral_ses_bounces\s*=\s*var\.umbral_ses_bounces")

    def test_alarmas_fcm_opt_in_por_variable(self) -> None:
        self.assertIn("habilitar_alarmas_fcm  = var.observabilidad_fcm_habilitar_alarmas", self.main)
        self.assertIn("habilitar_metricas_fcm = var.observabilidad_fcm_habilitar_metricas", self.main)


def _statements(politica: str) -> list[str]:
    """Extrae los bloques `statement { ... }` con conteo de llaves y salto de cadenas."""
    bloques: list[str] = []
    indice = 0
    while True:
        inicio = politica.find("statement {", indice)
        if inicio < 0:
            break
        i = politica.index("{", inicio)
        nivel = 0
        while i < len(politica):
            c = politica[i]
            if c == '"':
                i += 1
                while i < len(politica) and politica[i] != '"':
                    if politica[i] == "\\":
                        i += 1
                    i += 1
            elif c == "{":
                nivel += 1
            elif c == "}":
                nivel -= 1
                if nivel == 0:
                    break
            i += 1
        bloques.append(politica[inicio : i + 1])
        indice = i + 1
    return bloques


def _statement(politica: str, sid: str) -> str:
    for bloque in _statements(politica):
        if re.search(rf'\bsid\s*=\s*"{re.escape(sid)}"', bloque):
            return bloque
    raise AssertionError(f"statement {sid!r} no encontrado")


class PoliticasDeAlarmaPorEnunciado(unittest.TestCase):
    """H09-90 §3: se inspecciona el enunciado EXACTO de CloudWatch, no una cadena suelta.

    Una prueba que sólo busque `kms:Decrypt` en cualquier parte de la política
    aprobaría aunque el permiso estuviera concedido a otro principal o sin
    condiciones. Aquí se aísla cada `statement` por su `sid`.
    """

    @classmethod
    def setUpClass(cls) -> None:
        cls.main = _leer(MODULO / "main.tf")
        cls.kms = cls.main.split('data "aws_iam_policy_document" "kms_alertas"')[1].split('resource "aws_kms_key"')[0]
        cls.sns = cls.main.split('data "aws_iam_policy_document" "sns_alertas"')[1].split('resource "aws_sns_topic_policy"')[0]

    def test_cloudwatch_tiene_decrypt_y_generate_en_su_propio_enunciado(self) -> None:
        cw = _statement(self.kms, "CloudWatchCifraMensajesDeAlarma")
        self.assertIn('identifiers = ["cloudwatch.amazonaws.com"]', cw)
        self.assertIn("effect = \"Allow\"", cw)
        acciones = re.search(r"actions\s*=\s*\[(.*?)\]", cw, re.S)
        self.assertIsNotNone(acciones)
        conjunto = {a.strip().strip('"') for a in acciones.group(1).split(",") if a.strip()}
        self.assertEqual(conjunto, {"kms:GenerateDataKey*", "kms:Decrypt"}, conjunto)
        # Sin comodín total ni principal amplio.
        self.assertNotIn("kms:*", cw)
        self.assertNotIn('identifiers = ["*"]', cw)
        self.assertNotIn("NotPrincipal", cw)
        self.assertNotIn("NotAction", cw)

    def test_cloudwatch_conserva_las_condiciones_restrictivas(self) -> None:
        cw = _statement(self.kms, "CloudWatchCifraMensajesDeAlarma")
        self.assertIn('test     = "ArnLike"', cw)
        self.assertIn('variable = "aws:SourceArn"', cw)
        self.assertIn("arn:aws:cloudwatch:${var.region}:${local.cuenta_id}:alarm:*", cw)
        self.assertIn('test     = "StringEquals"', cw)
        self.assertIn('variable = "aws:SourceAccount"', cw)
        self.assertIn("values   = [local.cuenta_id]", cw)

    def test_sns_conserva_permisos_legitimos_sobre_la_clave(self) -> None:
        sns = _statement(self.kms, "SnsUsaLaClaveDelTopic")
        self.assertIn('identifiers = ["sns.amazonaws.com"]', sns)
        acciones = re.search(r"actions\s*=\s*\[(.*?)\]", sns, re.S)
        conjunto = {a.strip().strip('"') for a in acciones.group(1).split(",") if a.strip()}
        self.assertEqual(conjunto, {"kms:GenerateDataKey*", "kms:Decrypt"})
        self.assertIn("aws:SourceArn", sns)
        self.assertIn("values   = [local.topic_arn]", sns)
        self.assertIn("aws:SourceAccount", sns)
        self.assertNotIn("NotPrincipal", sns)

    def test_administracion_de_la_cmk_disponible_para_rollback(self) -> None:
        admin = _statement(self.kms, "AdministracionDeLaCuenta")
        self.assertIn("arn:aws:iam::${local.cuenta_id}:root", admin)
        self.assertIn('actions   = ["kms:*"]', admin)
        # El comodín queda acotado a la cuenta propietaria, no a "*".
        self.assertNotIn('identifiers = ["*"]', admin)

    def test_no_hay_enunciados_con_principal_comodin(self) -> None:
        for bloque in _statements(self.kms):
            self.assertNotIn('identifiers = ["*"]', bloque)
        self.assertEqual(len(_statements(self.kms)), 3)

    def test_topic_policy_cloudwatch_solo_publica_con_origen_acotado(self) -> None:
        cw = _statement(self.sns, "PermitirPublicarAlarmasCloudWatch")
        self.assertIn('identifiers = ["cloudwatch.amazonaws.com"]', cw)
        self.assertIn('actions   = ["sns:Publish"]', cw)
        self.assertIn("resources = [local.topic_arn]", cw)
        self.assertIn("alarm:*", cw)
        self.assertIn('variable = "aws:SourceAccount"', cw)
        self.assertNotIn('identifiers = ["*"]', cw)

    def test_topic_policy_conserva_la_administracion_de_la_cuenta(self) -> None:
        admin = _statement(self.sns, "AdministracionDeLaCuenta")
        for accion in ("sns:GetTopicAttributes", "sns:DeleteTopic", "sns:Subscribe", "sns:Publish"):
            self.assertIn(accion, admin)


if __name__ == "__main__":
    unittest.main()
