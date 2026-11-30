"""Prueba funcional real del guardia y del envoltorio H09 (sin AWS, sin Docker).

Usa Terraform local con el recurso incorporado `terraform_data` y backend local,
por lo que no descarga providers ni contacta ningun servicio.

Demuestra sobre artefactos reales:
  - `terraform plan` genera un plan binario;
  - el guardia en modo productivo genera su propio JSON con `terraform show`;
  - acepta el plan autorizado y rechaza SHA alterado, plan destructivo y
    direccion no autorizada.

Se omite si `terraform` no esta disponible.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ / "herramientas"))

import verificar_plan_h09 as guardia  # noqa: E402

TERRAFORM = shutil.which("terraform")

CONFIG_UNO = """
terraform {
  required_version = ">= 1.4.0"
}

resource "terraform_data" "a" {
  input = "sintetico"
}
"""

CONFIG_VACIO = """
terraform {
  required_version = ">= 1.4.0"
}
"""


def _tf(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(list(args), cwd=str(cwd), stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, check=False)


@unittest.skipIf(TERRAFORM is None, "terraform no disponible")
class FlujoRealLocal(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls._tmp.name)
        (cls.dir / "main.tf").write_text(CONFIG_UNO, encoding="utf-8")
        r = _tf(cls.dir, TERRAFORM, "init", "-backend=false", "-input=false")
        if r.returncode != 0:
            raise unittest.SkipTest("terraform init fallo en este host")

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def _plan(self, nombre: str) -> Path:
        destino = self.dir / nombre
        r = _tf(self.dir, TERRAFORM, "plan", "-input=false", "-out", str(destino))
        self.assertEqual(r.returncode, 0, r.stdout.decode("utf-8", "replace")[-800:])
        return destino

    def test_plan_real_aceptado_con_autorizacion_exacta(self) -> None:
        p = self._plan("a.tfplan")
        sha = hashlib.sha256(p.read_bytes()).hexdigest().upper()
        rc = guardia.main([
            "--productivo", "--tfplan", str(p), "--sha-autorizado", sha,
            "--env-dir", str(self.dir),
            "--permitir", "terraform_data.a|create", "--max-creates", "1",
        ])
        self.assertEqual(rc, 0)

    def test_sha_alterado_rechazado(self) -> None:
        p = self._plan("b.tfplan")
        falso = hashlib.sha256(b"otro").hexdigest().upper()
        rc = guardia.main([
            "--productivo", "--tfplan", str(p), "--sha-autorizado", falso,
            "--env-dir", str(self.dir), "--permitir", "terraform_data.a|create",
            "--max-creates", "1",
        ])
        self.assertEqual(rc, 1)

    def test_direccion_no_autorizada_rechazada(self) -> None:
        p = self._plan("c.tfplan")
        sha = hashlib.sha256(p.read_bytes()).hexdigest().upper()
        rc = guardia.main([
            "--productivo", "--tfplan", str(p), "--sha-autorizado", sha,
            "--env-dir", str(self.dir),
            "--permitir", "terraform_data.OTRO|create", "--max-creates", "1",
        ])
        self.assertEqual(rc, 1)

    def test_plan_destructivo_rechazado(self) -> None:
        p = self._plan("d.tfplan")
        r = _tf(self.dir, TERRAFORM, "apply", str(p))
        self.assertEqual(r.returncode, 0, r.stdout.decode("utf-8", "replace")[-800:])

        (self.dir / "main.tf").write_text(CONFIG_VACIO, encoding="utf-8")
        try:
            p2 = self._plan("e.tfplan")
            sha2 = hashlib.sha256(p2.read_bytes()).hexdigest().upper()
            # Se autoriza `create` (valido) para probar que el delete se rechaza
            # por si mismo, no por un permiso mal formado.
            rc = guardia.main([
                "--productivo", "--tfplan", str(p2), "--sha-autorizado", sha2,
                "--env-dir", str(self.dir),
                "--permitir", "terraform_data.a|create", "--max-creates", "0",
            ])
            self.assertEqual(rc, 1, "un delete debe rechazarse aunque se autorice otra accion")
        finally:
            (self.dir / "main.tf").write_text(CONFIG_UNO, encoding="utf-8")

    def test_json_generado_por_el_guardia_tiene_formato_real(self) -> None:
        p = self._plan("f.tfplan")
        datos = guardia.mostrar_plan_json(p, self.dir)
        self.assertIn("format_version", datos)
        self.assertIsInstance(datos.get("resource_changes"), list)
        self.assertTrue(any(c.get("address") == "terraform_data.a"
                            for c in datos["resource_changes"]))

    def test_productivo_sin_env_dir_rechazado(self) -> None:
        p = self._plan("g.tfplan")
        sha = hashlib.sha256(p.read_bytes()).hexdigest().upper()
        rc = guardia.main(["--productivo", "--tfplan", str(p), "--sha-autorizado", sha])
        self.assertEqual(rc, 2)


CONFIG_DOS = """
terraform {
  required_version = ">= 1.4.0"
}

resource "terraform_data" "a" {
  input = "sintetico"
}

resource "terraform_data" "b" {
  input = "sintetico"
}
"""


@unittest.skipIf(TERRAFORM is None, "terraform no disponible")
class LimiteDeCreaciones(unittest.TestCase):
    """--max-creates: default 0, 2 autorizadas, extras y fuera de alcance rechazados."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls._tmp.name)
        (cls.dir / "main.tf").write_text(CONFIG_DOS, encoding="utf-8")
        r = _tf(cls.dir, TERRAFORM, "init", "-backend=false", "-input=false")
        if r.returncode != 0:
            raise unittest.SkipTest("terraform init fallo en este host")
        cls.plan = cls.dir / "dos.tfplan"
        r = _tf(cls.dir, TERRAFORM, "plan", "-input=false", "-out", str(cls.plan))
        if r.returncode != 0:
            raise unittest.SkipTest("terraform plan fallo en este host")
        cls.sha = hashlib.sha256(cls.plan.read_bytes()).hexdigest().upper()

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def _guardia(self, *extra: str, sha: str | None = None, permitir: tuple[str, ...] = (
            "terraform_data.a|create", "terraform_data.b|create")) -> int:
        args = ["--productivo", "--tfplan", str(self.plan),
                "--sha-autorizado", sha or self.sha, "--env-dir", str(self.dir)]
        for p in permitir:
            args += ["--permitir", p]
        return guardia.main(args + list(extra))

    def test_valor_por_defecto_es_cero_creaciones(self) -> None:
        self.assertEqual(self._guardia(), 1)

    def test_dos_creaciones_autorizadas_aceptadas(self) -> None:
        self.assertEqual(self._guardia("--max-creates", "2"), 0)

    def test_creaciones_adicionales_rechazadas(self) -> None:
        self.assertEqual(self._guardia("--max-creates", "1"), 1)

    def test_recurso_fuera_de_alcance_rechazado_aun_con_limite_suficiente(self) -> None:
        self.assertEqual(self._guardia("--max-creates", "2",
                                       permitir=("terraform_data.a|create",)), 1)

    def test_sin_autorizacion_rechazado(self) -> None:
        self.assertEqual(self._guardia("--max-creates", "2", permitir=()), 1)

    def test_sha_incorrecto_rechazado(self) -> None:
        falso = hashlib.sha256(b"otro").hexdigest().upper()
        self.assertEqual(self._guardia("--max-creates", "2", sha=falso), 1)

    def test_parametro_invalido_rechazado_por_argparse(self) -> None:
        for valor in ("-1", "abc", "1.5", ""):
            with self.assertRaises(SystemExit) as cm:
                self._guardia("--max-creates", valor)
            self.assertEqual(cm.exception.code, 2, valor)


if __name__ == "__main__":
    unittest.main()
