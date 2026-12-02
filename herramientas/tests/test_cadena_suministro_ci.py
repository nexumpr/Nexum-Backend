"""Pruebas de la verificacion de cadena de suministro de workflows (H09-1)."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
HERRAMIENTAS = RAIZ / "herramientas"
if str(HERRAMIENTAS) not in sys.path:
    sys.path.insert(0, str(HERRAMIENTAS))

import verificar_cadena_suministro_ci as cadena  # noqa: E402

SHA = "a" * 40

WORKFLOW_OK = f"""name: Prueba
on:
  pull_request:
permissions:
  contents: read
jobs:
  validar:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@{SHA} # v4
        with:
          persist-credentials: false
      - run: echo ok
"""


def _escribir(tmp: Path, texto: str, nombre: str = "prueba.yml") -> Path:
    directorio = tmp / ".github" / "workflows"
    directorio.mkdir(parents=True, exist_ok=True)
    (directorio / nombre).write_text(texto, encoding="utf-8", newline="\n")
    return directorio


def _verificar(texto: str, nombre: str = "prueba.yml", tmp: Path | None = None) -> dict:
    if tmp is None:
        tmp = Path(tempfile.mkdtemp(prefix="h09-cadena-"))
    directorio = _escribir(tmp, texto, nombre)
    return cadena.verificar(tmp, directorio)


class RepositorioReal(unittest.TestCase):
    def test_workflows_del_repositorio_pasan(self) -> None:
        resultado = cadena.verificar(RAIZ)
        self.assertEqual(resultado["resultado"], "CADENA_SUMINISTRO_CI_PASS", resultado["problemas"])
        self.assertGreaterEqual(resultado["total_workflows"], 4)
        self.assertGreaterEqual(resultado["total_uses"], 40)
        self.assertFalse(resultado["aws_consultado"])
        self.assertFalse(resultado["red_consultada"])

    def test_el_repositorio_no_tiene_escrituras_no_autorizadas(self) -> None:
        resultado = cadena.verificar(RAIZ)
        permitidas = {
            permiso
            for datos in resultado["workflows"].values()
            for permiso in datos.get("escrituras_permitidas", [])
        }
        self.assertEqual(
            permitidas,
            {
                "go-backend.yml:calidad:id-token",
                "go-backend.yml:calidad:attestations",
                "go-backend.yml:cadena-suministro:id-token",
                "go-backend.yml:cadena-suministro:attestations",
                "cd-backend.yml:despliegue:id-token",
                "cd-oidc-prueba.yml:oidc:id-token",
            },
        )


class Negativas(unittest.TestCase):
    def test_accion_por_tag_rechazada(self) -> None:
        texto = WORKFLOW_OK.replace(f"actions/checkout@{SHA}", "actions/checkout@v4")
        resultado = _verificar(texto)
        self.assertEqual(resultado["resultado"], "CADENA_SUMINISTRO_CI_FAIL")
        self.assertTrue(any("no fijada a SHA40" in p for p in resultado["problemas"]))

    def test_accion_por_rama_rechazada(self) -> None:
        texto = WORKFLOW_OK.replace(f"actions/checkout@{SHA}", "actions/checkout@main")
        resultado = _verificar(texto)
        self.assertTrue(any("no fijada a SHA40" in p for p in resultado["problemas"]))

    def test_sha_corto_rechazado(self) -> None:
        texto = WORKFLOW_OK.replace(f"actions/checkout@{SHA}", "actions/checkout@" + "a" * 39)
        resultado = _verificar(texto)
        self.assertTrue(any("no fijada a SHA40" in p for p in resultado["problemas"]))

    def test_docker_rechazado(self) -> None:
        texto = WORKFLOW_OK.replace(
            f"      - uses: actions/checkout@{SHA} # v4\n        with:\n          persist-credentials: false\n",
            "      - uses: docker://alpine:3.20\n",
        )
        resultado = _verificar(texto)
        self.assertTrue(any("docker://" in p for p in resultado["problemas"]))

    def test_sin_permissions_rechazado(self) -> None:
        texto = WORKFLOW_OK.replace("permissions:\n  contents: read\n", "")
        resultado = _verificar(texto)
        self.assertTrue(any("falta el bloque permissions" in p for p in resultado["problemas"]))

    def test_permiso_global_de_escritura_rechazado(self) -> None:
        texto = WORKFLOW_OK.replace("  contents: read", "  contents: write")
        resultado = _verificar(texto)
        self.assertTrue(any("escritura global" in p for p in resultado["problemas"]))

    def test_escritura_de_job_no_autorizada_rechazada(self) -> None:
        texto = WORKFLOW_OK.replace(
            "    runs-on: ubuntu-latest",
            "    runs-on: ubuntu-latest\n    permissions:\n      security-events: write",
        )
        resultado = _verificar(texto)
        self.assertTrue(any("no autorizado" in p for p in resultado["problemas"]))

    def test_escritura_de_job_autorizada_pasa(self) -> None:
        texto = f"""name: Prueba
on:
  push:
permissions:
  contents: read
jobs:
  calidad:
    runs-on: ubuntu-latest
    permissions:
      contents: read
      id-token: write
      attestations: write
    steps:
      - run: echo ok
"""
        resultado = _verificar(texto, nombre="go-backend.yml")
        self.assertEqual(resultado["resultado"], "CADENA_SUMINISTRO_CI_PASS", resultado["problemas"])
        self.assertIn("go-backend.yml:calidad:id-token", resultado["workflows"]["go-backend.yml"]["escrituras_permitidas"])

    def test_id_token_de_la_prueba_oidc_solo_en_su_job(self) -> None:
        cuerpo = """name: Prueba
on:
  workflow_dispatch:
permissions:
  contents: read
jobs:
  JOBID:
    runs-on: ubuntu-latest
    permissions:
      contents: read
      id-token: write
    steps:
      - run: echo ok
"""
        autorizado = _verificar(cuerpo.replace("JOBID", "oidc"), nombre="cd-oidc-prueba.yml")
        self.assertEqual(autorizado["resultado"], "CADENA_SUMINISTRO_CI_PASS", autorizado["problemas"])
        self.assertIn(
            "cd-oidc-prueba.yml:oidc:id-token",
            autorizado["workflows"]["cd-oidc-prueba.yml"]["escrituras_permitidas"],
        )
        # Otro job del mismo workflow, u otro workflow con el mismo job, NO hereda la excepcion.
        otro_job = _verificar(cuerpo.replace("JOBID", "otro"), nombre="cd-oidc-prueba.yml")
        self.assertTrue(any("no autorizado" in p for p in otro_job["problemas"]), otro_job["problemas"])
        otro_wf = _verificar(cuerpo.replace("JOBID", "oidc"), nombre="otro-workflow.yml")
        self.assertTrue(any("no autorizado" in p for p in otro_wf["problemas"]), otro_wf["problemas"])

    def test_id_token_global_en_la_prueba_oidc_rechazado(self) -> None:
        texto = """name: Prueba
on:
  workflow_dispatch:
permissions:
  contents: read
  id-token: write
jobs:
  oidc:
    runs-on: ubuntu-latest
    steps:
      - run: echo ok
"""
        resultado = _verificar(texto, nombre="cd-oidc-prueba.yml")
        self.assertTrue(any("escritura global" in p for p in resultado["problemas"]), resultado["problemas"])

    def test_permiso_desconocido_rechazado(self) -> None:
        texto = WORKFLOW_OK.replace("  contents: read", "  contents: read\n  permisos-inventados: read")
        resultado = _verificar(texto)
        self.assertTrue(any("permiso desconocido" in p for p in resultado["problemas"]))

    def test_pull_request_target_rechazado(self) -> None:
        texto = WORKFLOW_OK.replace("  pull_request:", "  pull_request_target:")
        resultado = _verificar(texto)
        self.assertTrue(any("pull_request_target" in p for p in resultado["problemas"]))

    def test_checkout_sin_persist_credentials_rechazado(self) -> None:
        texto = WORKFLOW_OK.replace("        with:\n          persist-credentials: false\n", "")
        resultado = _verificar(texto)
        self.assertTrue(any("persist-credentials" in p for p in resultado["problemas"]))

    def test_accion_local_inexistente_rechazada(self) -> None:
        texto = WORKFLOW_OK.replace(
            f"      - uses: actions/checkout@{SHA} # v4\n        with:\n          persist-credentials: false\n",
            "      - uses: ./.github/actions/inexistente\n",
        )
        resultado = _verificar(texto)
        self.assertTrue(any("accion local inexistente" in p for p in resultado["problemas"]))

    def test_accion_sin_ref_rechazada(self) -> None:
        texto = WORKFLOW_OK.replace(
            f"      - uses: actions/checkout@{SHA} # v4\n        with:\n          persist-credentials: false\n",
            "      - uses: actions/checkout\n",
        )
        resultado = _verificar(texto)
        self.assertTrue(any("accion sin ref" in p for p in resultado["problemas"]))

    def test_yaml_invalido_rechazado(self) -> None:
        resultado = _verificar("name: [sin cerrar\n")
        self.assertEqual(resultado["resultado"], "CADENA_SUMINISTRO_CI_FAIL")
        self.assertTrue(any("YAML invalido" in p for p in resultado["problemas"]))

    def test_directorio_sin_workflows_rechazado(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            vacio = Path(temporal) / "vacio"
            vacio.mkdir()
            resultado = cadena.verificar(Path(temporal), vacio)
            self.assertTrue(any("no hay workflows" in p for p in resultado["problemas"]))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
