"""Regresiones de los tres defectos que hicieron fallar el apply de H09-90.

1. `user_data` del Launch Template superaba 16 384 bytes con el agente CloudWatch.
2. La topic policy de SNS incluia `sns:Unsubscribe`, fuera del alcance permitido.
3. La descripcion de la WebACL contenia `;`, `(` y `)`, rechazados por AWS.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[3]

# Acciones validas en una topic policy de SNS segun la referencia oficial de AWS.
ACCIONES_SNS_VALIDAS = {
    "sns:AddPermission",
    "sns:DeleteTopic",
    "sns:GetDataProtectionPolicy",
    "sns:GetTopicAttributes",
    "sns:ListSubscriptionsByTopic",
    "sns:ListTagsForResource",
    "sns:Publish",
    "sns:PutDataProtectionPolicy",
    "sns:RemovePermission",
    "sns:SetTopicAttributes",
    "sns:Subscribe",
}

PATRON_DESCRIPCION_WAF = re.compile(
    r"^[\w+=:#@/\-,\.][\w+=:#@/\-,\.\s]+[\w+=:#@/\-,\.]$"
)


class DefectosApplyH09(unittest.TestCase):
    def test_launch_template_comprime_user_data(self) -> None:
        texto = (RAIZ / "infra/terraform/modules/computo/main.tf").read_text(encoding="utf-8")
        self.assertIn("user_data = base64gzip(", texto)
        self.assertNotIn("user_data = base64encode(", texto)

    def test_topic_policy_solo_usa_acciones_validas(self) -> None:
        texto = (RAIZ / "infra/terraform/modules/observabilidad/main.tf").read_text(encoding="utf-8")
        inicio = texto.index('data "aws_iam_policy_document" "sns_alertas"')
        fin = texto.index('resource "aws_sns_topic_policy"', inicio)
        bloque = texto[inicio:fin]
        acciones = set(re.findall(r'"(sns:[A-Za-z]+)"', bloque))
        fuera = acciones - ACCIONES_SNS_VALIDAS
        self.assertFalse(fuera, f"acciones fuera de alcance: {sorted(fuera)}")
        self.assertIn("sns:Publish", acciones)

    def test_descripcion_web_acl_cumple_patron_de_aws(self) -> None:
        texto = (RAIZ / "infra/terraform/modules/waf/main.tf").read_text(encoding="utf-8")
        coincidencia = re.search(r'description\s*=\s*"([^"]*)"', texto)
        self.assertIsNotNone(coincidencia)
        # H09-90: la descripcion interpola los modos efectivos por regla. Se
        # valida el VALOR RENDERIZADO (sustituyendo cualquier ${...}), no el
        # literal HCL, porque AWS valida el valor final.
        descripcion = re.sub(r"\$\{[^}]+\}", "count", coincidencia.group(1))
        self.assertRegex(descripcion, PATRON_DESCRIPCION_WAF)
        for prohibido in (";", "(", ")", "$", "{", "}"):
            self.assertNotIn(prohibido, descripcion)


if __name__ == "__main__":
    unittest.main()
