"""Contrato del procedimiento productivo de apply H09.

Verifica por analisis del texto que el envoltorio:
  - invoca el guardia en modo productivo con el plan binario y su SHA,
  - no admite `-auto-approve`,
  - exige el Gate ligado al SHA,
  - re-verifica antes de aplicar,
  - aplica el archivo exacto y no un plan regenerado al vuelo.

No ejecuta Terraform ni toca AWS.
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
PS1 = RAIZ / "herramientas" / "procedimiento_apply_h09.ps1"
GUARDIA = RAIZ / "herramientas" / "verificar_plan_h09.py"


class ContratoProcedimiento(unittest.TestCase):
    def setUp(self) -> None:
        self.texto = PS1.read_text(encoding="utf-8")
        self.plano = re.sub(r"<#.*?#>", "", self.texto, flags=re.S)

    def test_existe(self) -> None:
        self.assertTrue(PS1.is_file())
        self.assertTrue(GUARDIA.is_file())

    def test_usa_modo_productivo_con_tfplan_y_sha(self) -> None:
        self.assertIn("'--productivo'", self.plano)
        self.assertIn("'--tfplan'", self.plano)
        self.assertIn("'--sha-autorizado'", self.plano)

    def test_no_usa_auto_approve(self) -> None:
        """No debe existir ninguna invocacion con la bandera; solo puede citarse en mensajes."""
        for linea in self.plano.splitlines():
            if "-auto-approve" in linea:
                limpia = linea.strip()
                self.assertTrue(
                    limpia.startswith(("Write-Host", "#", "Paso ")),
                    f"bandera -auto-approve en una invocacion: {limpia}",
                )

    def test_no_aplica_un_plan_externo_al_guardia(self) -> None:
        """El modo productivo no debe recibir --plan externo."""
        bloque = self.plano.split("$argsGuardia = @(", 1)[1].split(")", 1)[0]
        self.assertNotIn("'--plan'", bloque)

    def test_exige_gate_ligado_al_sha(self) -> None:
        self.assertIn("APRUEBO_APPLY_", self.plano)
        self.assertIn("$sha", self.plano)
        self.assertIn("Read-Host", self.plano)
        self.assertIn("Gate NO concedido", self.plano)

    def test_reverifica_sha_antes_de_aplicar(self) -> None:
        self.assertIn("Re-verificando SHA", self.plano)
        self.assertIn("$sha2", self.plano)
        self.assertIn("Abortado", self.plano)

    def test_aborta_si_el_guardia_rechaza(self) -> None:
        self.assertIn("Guardia RECHAZO el plan", self.plano)
        self.assertIn("no se aplica", self.plano)

    def test_genera_json_desde_el_plan(self) -> None:
        self.assertIn("terraform show", (RAIZ / "herramientas" / "verificar_plan_h09.py").read_text(encoding="utf-8"))

    def test_diez_pasos(self) -> None:
        pasos = set(re.findall(r"Paso (\d+)\b", self.plano))
        for n in range(1, 11):
            self.assertIn(str(n), pasos, f"falta el paso {n}")

    def test_verificacion_posterior_presente(self) -> None:
        self.assertIn("detailed-exitcode", self.plano)
        self.assertIn("POST_APPLY", self.plano)

    def test_no_imprime_tfvars_ni_secretos(self) -> None:
        self.assertNotIn("Get-Content $Base", self.plano)
        self.assertNotIn("Get-Content $Release", self.plano)
        self.assertNotIn("cat $Base", self.plano)


if __name__ == "__main__":
    unittest.main()
