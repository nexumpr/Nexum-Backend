"""Contrato del procedimiento productivo de apply H09 (diseño de dos modos).

Verifica por analisis del texto que el envoltorio:
  - separa `plan` y `aplicar` (la autorizacion humana ocurre entre ambos),
  - no usa `Read-Host` (apto para ejecucion no interactiva),
  - invoca el guardia en modo productivo con el plan binario, su SHA y el env-dir,
  - nunca usa `-auto-approve`,
  - no pasa `--plan` externo al guardia,
  - aplica la ruta absoluta verificada, sin copiar el plan al entorno,
  - exige `-ShaAutorizado` y re-verifica el SHA antes de aplicar,
  - falla si la reconciliacion posterior deja cambios pendientes.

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

    def test_dos_modos(self) -> None:
        self.assertIn("ValidateSet('plan', 'aplicar')", self.plano)
        self.assertIn("-Modo", self.plano)

    def test_sin_read_host(self) -> None:
        self.assertNotIn("Read-Host", self.plano)

    def test_usa_modo_productivo_con_tfplan_sha_y_envdir(self) -> None:
        self.assertIn("--productivo", self.plano)
        self.assertIn("--tfplan", self.plano)
        self.assertIn("--sha-autorizado", self.plano)
        self.assertIn("--env-dir", self.plano)

    def test_no_usa_auto_approve(self) -> None:
        for linea in self.plano.splitlines():
            if "-auto-approve" in linea:
                limpia = linea.strip()
                self.assertTrue(
                    limpia.startswith(("Write-Host", "#", "[")),
                    f"bandera -auto-approve en una invocacion: {limpia}",
                )

    def test_no_pasa_plan_externo_al_guardia(self) -> None:
        self.assertNotIn("'--plan'", self.plano)

    def test_exige_sha_autorizado_en_aplicar(self) -> None:
        self.assertIn("modo aplicar exige -ShaAutorizado", self.plano)
        self.assertIn("$ShaAutorizado", self.plano)

    def test_reverifica_sha_antes_de_aplicar(self) -> None:
        self.assertIn("Re-verificando SHA", self.plano)
        self.assertIn("$shaActual", self.plano)
        self.assertIn("SHA distinto del autorizado", self.plano)

    def test_aplica_ruta_absoluta_sin_copiar(self) -> None:
        self.assertIn('terraform apply "$plan"', self.plano)
        self.assertNotIn("Copy-Item $plan", self.plano)

    def test_aborta_si_el_guardia_rechaza(self) -> None:
        self.assertIn("el guardia rechazo el plan", self.plano)
        self.assertIn("el guardia dejo de aceptar el plan", self.plano)

    def test_verificacion_posterior_estricta(self) -> None:
        self.assertIn("detailed-exitcode", self.plano)
        self.assertIn("CAMBIOS_PENDIENTES", self.plano)

    def test_max_creates_validado_con_default_cero_y_transmitido(self) -> None:
        self.assertIn("[ValidatePattern('^[0-9]{1,4}$')][string]$MaxCreates = '0'", self.plano)
        self.assertIn("'--max-creates', $MaxCreates", self.plano)

    def test_max_creates_invalido_aborta_antes_de_ejecutar(self) -> None:
        import shutil
        import subprocess
        import tempfile

        pwsh = shutil.which("pwsh")
        if pwsh is None:
            self.skipTest("pwsh no disponible")
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "x.tfvars"
            f.write_text("a = 1\n", encoding="utf-8")
            for valor in ("-1", "abc"):
                r = subprocess.run(
                    [pwsh, "-NoProfile", "-File", str(PS1), "-Modo", "plan", "-Base", str(f),
                     "-Release", str(f), "-Custodia", d, "-MaxCreates", valor],
                    capture_output=True, text=True, timeout=120)
                self.assertNotEqual(r.returncode, 0, valor)
                self.assertNotIn("[1] Preflight", r.stdout, valor)

    def test_no_imprime_tfvars(self) -> None:
        self.assertNotIn("Get-Content $Base", self.plano)
        self.assertNotIn("Get-Content $Release", self.plano)

    def test_permitir_admite_varias_autorizaciones_separadas_por_punto_y_coma(self) -> None:
        """Con `pwsh -File` un parametro [string[]] llega como una sola cadena: `;` separa autorizaciones."""
        import shutil
        import subprocess

        self.assertIn("-split ';'", self.plano)
        ps1_apply = RAIZ / "herramientas" / "nexum_apply.ps1"
        self.assertIn("-split ';'", ps1_apply.read_text(encoding="utf-8"))
        pwsh = shutil.which("pwsh")
        if not pwsh:
            self.skipTest("pwsh no disponible")
        # La misma expresion que usan ambos envoltorios, sobre una entrada de dos autorizaciones y una vacia.
        codigo = (
            "$Permitir = @('a.b[0]|create;c.d[0]|create,x;  ;'); $r = @(); "
            "foreach ($p in $Permitir) { foreach ($q in ($p -split ';')) { if ($q.Trim()) { $r += @('--permitir', $q.Trim()) } } }; "
            "$r -join '#'"
        )
        out = subprocess.run([pwsh, "-NoProfile", "-Command", codigo], capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0)
        self.assertEqual(out.stdout.strip(), "--permitir#a.b[0]|create#--permitir#c.d[0]|create,x")


if __name__ == "__main__":
    unittest.main()
