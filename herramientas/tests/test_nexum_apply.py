"""Contrato del envoltorio unico de apply H09 (Q8).

Dos niveles:

1. Analisis estatico del texto: prohibiciones, SHA obligatorio, guardia antes del
   apply, evidencia y ausencia de `-auto-approve` en la invocacion de Terraform.
2. Ejecucion real de los caminos de rechazo con `pwsh` (si esta disponible):
   SHA incorrecto, plan ausente y bandera `-AutoApprove`. Ninguno debe invocar
   Terraform ni tocar AWS.

No ejecuta Terraform, no usa credenciales y no escribe fuera de un directorio
temporal.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
PS1 = RAIZ / "herramientas" / "nexum_apply.ps1"
GUARDIA = RAIZ / "herramientas" / "verificar_plan_h09.py"
PWSH = shutil.which("pwsh")

PROHIBIDAS = ("-auto-approve", "-target", "-destroy", "-refresh-only")


def _sin_bloque_comentario(texto: str) -> str:
    inicio = texto.find("<#")
    fin = texto.find("#>")
    if inicio >= 0 and fin > inicio:
        return texto[:inicio] + texto[fin + 2 :]
    return texto


class ContratoEstatico(unittest.TestCase):
    def setUp(self) -> None:
        self.texto = PS1.read_text(encoding="utf-8")
        self.plano = _sin_bloque_comentario(self.texto)

    def test_existe_script_y_guardia(self) -> None:
        self.assertTrue(PS1.is_file())
        self.assertTrue(GUARDIA.is_file())

    def test_parametros_obligatorios(self) -> None:
        for parametro in ("PlanFile", "Sha256", "VarFileFaseBase", "VarFileRelease"):
            self.assertIn(
                f"[Parameter(Mandatory = $true)][string]${parametro}",
                self.plano,
                f"{parametro} no es obligatorio",
            )

    def test_declara_las_cuatro_banderas_prohibidas(self) -> None:
        self.assertIn("$prohibidas", self.plano)
        for bandera in PROHIBIDAS:
            self.assertIn(f"'{bandera}'", self.plano, f"falta la prohibicion {bandera}")

    def test_apply_no_usa_auto_approve(self) -> None:
        invocaciones = [l.strip() for l in self.plano.splitlines() if l.strip().startswith("terraform apply")]
        self.assertEqual(len(invocaciones), 1, f"se esperaba una sola invocacion de apply: {invocaciones}")
        self.assertTrue(invocaciones[0].startswith("terraform apply $planAbs"), invocaciones[0])
        self.assertNotIn("-auto-approve", invocaciones[0])
        for linea in self.plano.splitlines():
            if "-auto-approve" in linea:
                limpia = linea.strip()
                permitido = (
                    limpia.startswith(("Write-Host", "#", "$prohibidas"))
                    or "bandera prohibida" in limpia
                )
                self.assertTrue(permitido, f"-auto-approve fuera de una prohibicion: {limpia}")

    def test_sha_obligatorio_y_comparado_exacto(self) -> None:
        self.assertIn("Get-FileHash", self.plano)
        self.assertIn("'^[0-9a-fA-F]{64}$'", self.plano)
        self.assertIn("ToUpperInvariant()", self.plano)
        self.assertIn("SHA distinto del autorizado", self.plano)

    def test_guardia_antes_del_apply(self) -> None:
        pos_guardia = self.plano.index("verificar_plan_h09.py")
        pos_apply = self.plano.index("terraform apply")
        self.assertLess(pos_guardia, pos_apply, "la guardia debe ejecutarse antes del apply")
        self.assertIn("if ($rcGuardia -ne 0)", self.plano)
        self.assertIn("la guardia rechazo el plan", self.plano)

    def test_guardia_recibe_contexto_y_autorizaciones(self) -> None:
        for argumento in (
            "--productivo",
            "--tfplan",
            "--sha-autorizado",
            "--contexto",
            "--env-dir",
            "--region",
            "--permitir",
            "--permitir-waf-cambio",
        ):
            self.assertIn(argumento, self.plano, f"falta {argumento} en la guardia")
        self.assertNotIn("'--plan'", self.plano)

    def test_max_creates_validado_con_default_cero_y_transmitido(self) -> None:
        self.assertIn("[ValidatePattern('^[0-9]{1,4}$')][string]$MaxCreates = '0'", self.plano)
        self.assertIn("'--max-creates', $MaxCreates", self.plano)

    def test_evidencia_con_campos_exigidos(self) -> None:
        self.assertIn("dist/apply", self.plano)
        for campo in ("hora_utc", "usuario", "sha256", "sha_autorizado", "resultado", "codigo", "guardia", "apply"):
            self.assertIn(campo, self.plano, f"la evidencia no registra {campo}")

    def test_falla_cerrado_ante_ausencias(self) -> None:
        self.assertIn("$ErrorActionPreference = 'Stop'", self.plano)
        self.assertIn("no existe", self.plano)
        self.assertIn("no se encontro `py -3`", self.plano)
        self.assertIn("no se encontro terraform", self.plano)
        self.assertIn("exit 1", self.plano)

    def test_no_imprime_tfvars_ni_copia_el_plan(self) -> None:
        self.assertNotIn("Get-Content $VarFileFaseBase", self.plano)
        self.assertNotIn("Get-Content $VarFileRelease", self.plano)
        self.assertNotIn("Copy-Item", self.plano)


class BloqueoDePromociones(unittest.TestCase):
    """Q31-E3: el apply mutante consulta el bloqueo compartido; el plan, las lecturas y la recuperacion no se bloquean."""

    def setUp(self) -> None:
        self.plano = _sin_bloque_comentario(PS1.read_text(encoding="utf-8"))

    def test_la_guardia_de_bloqueo_va_entre_la_guardia_del_plan_y_el_apply(self) -> None:
        self.assertLess(self.plano.index("verificar_plan_h09.py"), self.plano.index("Invoke-GuardiaBloqueo"))
        self.assertLess(self.plano.index("Invoke-GuardiaBloqueo"), self.plano.index("terraform apply"))
        self.assertEqual(self.plano.count("Invoke-GuardiaBloqueo"), 1)

    def test_parametros_de_recuperacion_autorizada(self) -> None:
        for parametro in ("[switch]$RecuperacionAutorizada", "[string]$Motivo", "[string]$IdBloqueo", "[string]$PerfilAws"):
            self.assertIn(parametro, self.plano)
        self.assertIn("-RecuperacionAutorizada:$RecuperacionAutorizada", self.plano)

    def test_un_rechazo_del_bloqueo_deja_evidencia_y_no_aplica(self) -> None:
        self.assertIn("BLOQUEO_PROMOCION_RC_", self.plano)
        self.assertIn("if ($rcBloqueo -ne 0)", self.plano)
        self.assertIn("NO_EJECUTADA", self.plano)


@unittest.skipIf(PWSH is None, "pwsh no disponible en este entorno")
class RechazoReal(unittest.TestCase):
    """Ejecuta solo los caminos previos a la guardia; nunca Terraform."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.plan = self.dir / "plan.tfplan"
        self.plan.write_bytes(b"PLAN SINTETICO DE PRUEBA")
        self.base = self.dir / "fase-base.tfvars"
        self.base.write_text("desplegar_aplicacion = true\n", encoding="utf-8")
        self.release = self.dir / "release-test.tfvars"
        self.release.write_text('secretos_version = "v2"\n', encoding="utf-8")
        self.evidencia = self.dir / "ev"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _ejecutar(self, *extra: str) -> subprocess.CompletedProcess:
        comando = [
            PWSH,
            "-NoProfile",
            "-File",
            str(PS1),
            "-PlanFile",
            str(self.plan),
            "-VarFileFaseBase",
            str(self.base),
            "-VarFileRelease",
            str(self.release),
            "-EvidenciaDir",
            str(self.evidencia),
        ]
        comando.extend(extra)
        return subprocess.run(comando, capture_output=True, text=True, timeout=120)

    def test_sha_incorrecto_aborta_y_deja_evidencia(self) -> None:
        resultado = self._ejecutar("-Sha256", "0" * 64)
        self.assertEqual(resultado.returncode, 1, resultado.stdout + resultado.stderr)
        self.assertIn("SHA distinto del autorizado", resultado.stdout)
        self.assertNotIn("APPLY_COMPLETO", resultado.stdout)
        archivos = list(self.evidencia.glob("apply-*.json"))
        self.assertEqual(len(archivos), 1)
        datos = json.loads(archivos[0].read_text(encoding="utf-8"))
        self.assertEqual(datos["resultado"], "RECHAZADO")
        self.assertEqual(datos["detalle"], "SHA_DISTINTO")
        self.assertEqual(datos["guardia"]["resultado"], "NO_EJECUTADA")
        self.assertEqual(datos["apply"]["codigo"], -1)
        self.assertEqual(datos["plan"]["sha256"], datos["plan"]["sha256"].upper())
        self.assertEqual(len(datos["plan"]["sha256"]), 64)

    def test_plan_ausente_aborta(self) -> None:
        self.plan.unlink()
        resultado = self._ejecutar("-Sha256", "0" * 64)
        self.assertEqual(resultado.returncode, 1)
        self.assertIn("no existe", resultado.stdout)

    def test_bandera_autoapprove_aborta(self) -> None:
        resultado = self._ejecutar("-Sha256", "0" * 64, "-AutoApprove")
        self.assertEqual(resultado.returncode, 1)
        self.assertIn("bandera prohibida -auto-approve", resultado.stdout)

    def test_max_creates_invalido_aborta_sin_evidencia_ni_apply(self) -> None:
        for valor in ("-1", "abc", "1.5"):
            resultado = self._ejecutar("-Sha256", "0" * 64, "-MaxCreates", valor)
            self.assertNotEqual(resultado.returncode, 0, valor)
            self.assertNotIn("APPLY_COMPLETO", resultado.stdout)
            self.assertFalse(self.evidencia.exists(), valor)

    def test_max_creates_valido_no_altera_el_rechazo_por_sha(self) -> None:
        resultado = self._ejecutar("-Sha256", "0" * 64, "-MaxCreates", "2")
        self.assertEqual(resultado.returncode, 1)
        self.assertIn("SHA distinto del autorizado", resultado.stdout)

    def test_sha_malformado_aborta(self) -> None:
        resultado = self._ejecutar("-Sha256", "xyz")
        self.assertEqual(resultado.returncode, 1)
        self.assertIn("64 hex", resultado.stdout)


if __name__ == "__main__":
    unittest.main()
