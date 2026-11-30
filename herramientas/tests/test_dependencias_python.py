"""Pruebas de la cadena de suministro Python (H09-1). Sin red y sin instalar nada."""

from __future__ import annotations

import hashlib
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
HERRAMIENTAS = RAIZ / "herramientas"
if str(HERRAMIENTAS) not in sys.path:
    sys.path.insert(0, str(HERRAMIENTAS))

import verificar_dependencias_python as dep  # noqa: E402

REQUISITOS_OK = """# dependencias de herramientas
pyyaml==6.0.2
pip-audit==2.10.1
"""

WORKFLOW_OK = """name: CI de prueba
permissions:
  contents: read
jobs:
  seguridad:
    runs-on: ubuntu-latest
    steps:
      - name: Dependencias fijadas
        run: python3 -m pip install --disable-pip-version-check -r herramientas/requirements-ci.txt
      - name: Auditar
        run: python3 -m pip_audit -r herramientas/requirements-ci.txt --strict --format json --output pip-audit.json
"""


def _escribir(ruta: Path, texto: str) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(texto, encoding="utf-8", newline="\n")


def _base(tmp: Path, requisitos_ci: str = REQUISITOS_OK, runtime: str = "pyyaml==6.0.2\n", workflow: str = WORKFLOW_OK) -> Path:
    _escribir(tmp / "herramientas" / "requirements-ci.txt", requisitos_ci)
    _escribir(tmp / "herramientas" / "requirements.txt", runtime)
    _escribir(tmp / ".github" / "workflows" / "go-backend.yml", workflow)
    digest = hashlib.sha256((tmp / "herramientas" / "requirements-ci.txt").read_bytes()).hexdigest()
    _escribir(
        tmp / "herramientas" / "requirements-ci.sha256",
        f"{digest}  herramientas/requirements-ci.txt\n",
    )
    return tmp


class DependenciasPython(unittest.TestCase):
    def test_repositorio_real_pasa(self) -> None:
        resultado = dep.verificar(RAIZ)
        self.assertEqual(resultado["resultado"], "DEPENDENCIAS_PYTHON_PASS", resultado["problemas"])
        self.assertFalse(resultado["aws_consultado"])
        self.assertFalse(resultado["red_consultada"])
        self.assertGreaterEqual(len(resultado["dependencias"]), 2)

    def test_requirements_ci_real_y_hash_coinciden(self) -> None:
        real = RAIZ / "herramientas" / "requirements-ci.txt"
        manifest = RAIZ / "herramientas" / "requirements-ci.sha256"
        declarado = manifest.read_text(encoding="utf-8").strip().split()[0]
        self.assertEqual(hashlib.sha256(real.read_bytes()).hexdigest(), declarado)

    def test_pin_exacto_valido(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            raiz = _base(Path(temporal))
            self.assertEqual(dep.verificar(raiz)["resultado"], "DEPENDENCIAS_PYTHON_PASS")

    def test_rango_rechazado(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            raiz = _base(Path(temporal), requisitos_ci="pyyaml>=6.0\npip-audit==2.10.1\n")
            resultado = dep.verificar(raiz)
            self.assertEqual(resultado["resultado"], "DEPENDENCIAS_PYTHON_FAIL")
            self.assertTrue(any("pin no exacto" in p or "nombre==version" in p for p in resultado["problemas"]))

    def test_comodin_rechazado(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            raiz = _base(Path(temporal), requisitos_ci="pyyaml==6.*\npip-audit==2.10.1\n")
            resultado = dep.verificar(raiz)
            self.assertTrue(any("pin no exacto" in p for p in resultado["problemas"]))

    def test_url_rechazada(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            raiz = _base(
                Path(temporal),
                requisitos_ci="pyyaml==6.0.2\npip-audit==2.10.1\nhttps://example.invalid/paquete.whl\n",
            )
            resultado = dep.verificar(raiz)
            self.assertTrue(any("URL" in p for p in resultado["problemas"]))

    def test_duplicado_rechazado(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            raiz = _base(Path(temporal), requisitos_ci="pyyaml==6.0.2\npip-audit==2.10.1\nPyYAML==6.0.2\n")
            resultado = dep.verificar(raiz)
            self.assertTrue(any("duplicada" in p for p in resultado["problemas"]))

    def test_falta_pip_audit_rechazado(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            raiz = _base(Path(temporal), requisitos_ci="pyyaml==6.0.2\n")
            resultado = dep.verificar(raiz)
            self.assertTrue(any("pip-audit" in p for p in resultado["problemas"]))

    def test_runtime_divergente_rechazado(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            raiz = _base(Path(temporal), runtime="pyyaml==5.4.0\n")
            resultado = dep.verificar(raiz)
            self.assertTrue(any("divergente" in p for p in resultado["problemas"]))

    def test_manifest_desactualizado_rechazado(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            raiz = _base(Path(temporal))
            _escribir(
                raiz / "herramientas" / "requirements-ci.sha256",
                f"{'0' * 64}  herramientas/requirements-ci.txt\n",
            )
            resultado = dep.verificar(raiz)
            self.assertTrue(any("no coincide con su digest" in p for p in resultado["problemas"]))

    def test_workflow_sin_pip_audit_rechazado(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            workflow = WORKFLOW_OK.replace(
                "python3 -m pip_audit -r herramientas/requirements-ci.txt --strict", "echo omitido"
            )
            raiz = _base(Path(temporal), workflow=workflow)
            resultado = dep.verificar(raiz)
            self.assertTrue(any("pip-audit" in p for p in resultado["problemas"]))

    def test_ignore_vuln_rechazado(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            workflow = WORKFLOW_OK.replace("--strict", "--strict --ignore-vuln CVE-2026-0001")
            raiz = _base(Path(temporal), workflow=workflow)
            resultado = dep.verificar(raiz)
            self.assertTrue(any("ignore-vuln" in p for p in resultado["problemas"]))

    def test_no_deps_rechazado(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            workflow = WORKFLOW_OK.replace("--strict", "--strict --no-deps")
            raiz = _base(Path(temporal), workflow=workflow)
            resultado = dep.verificar(raiz)
            self.assertTrue(any("no-deps" in p for p in resultado["problemas"]))

    def test_instalacion_paralela_de_pip_audit_rechazada(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            workflow = WORKFLOW_OK + "      - run: python3 -m pip install pip-audit==2.10.1\n"
            raiz = _base(Path(temporal), workflow=workflow)
            resultado = dep.verificar(raiz)
            self.assertTrue(any("via paralela" in p for p in resultado["problemas"]))

    def test_dependencia_ad_hoc_sin_pin_rechazada(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            workflow = WORKFLOW_OK + "      - run: python3 -m pip install requests\n"
            raiz = _base(Path(temporal), workflow=workflow)
            resultado = dep.verificar(raiz)
            self.assertTrue(any("sin pin exacto" in p for p in resultado["problemas"]), resultado)

    def test_pin_ad_hoc_exacto_aceptado(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            workflow = WORKFLOW_OK + '      - run: python3 -m pip install "semgrep==1.184.0"\n'
            raiz = _base(Path(temporal), workflow=workflow)
            resultado = dep.verificar(raiz)
            self.assertEqual(resultado["resultado"], "DEPENDENCIAS_PYTHON_PASS", resultado["problemas"])
            self.assertIn({"workflow": "go-backend.yml", "nombre": "semgrep", "version": "1.184.0"}, resultado["pines_ad_hoc"])

    def test_pin_ad_hoc_contradice_requirements_rechazado(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            workflow = WORKFLOW_OK + "      - run: python3 -m pip install pyyaml==5.4.0\n"
            raiz = _base(Path(temporal), workflow=workflow)
            resultado = dep.verificar(raiz)
            self.assertTrue(any("contradice requirements-ci.txt" in p for p in resultado["problemas"]), resultado)

    def test_versiones_en_conflicto_entre_workflows_rechazadas(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            workflow = WORKFLOW_OK + '      - run: python3 -m pip install "semgrep==1.184.0"\n'
            raiz = _base(Path(temporal), workflow=workflow)
            _escribir(
                raiz / ".github" / "workflows" / "otro.yml",
                "name: otro\non: push\njobs:\n  x:\n    runs-on: ubuntu-latest\n"
                "    steps:\n      - run: python3 -m pip install \"semgrep==1.183.0\"\n",
            )
            resultado = dep.verificar(raiz)
            self.assertTrue(any("se instala como 1.183.0" in p for p in resultado["problemas"]), resultado)

    def test_index_url_rechazado(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            workflow = WORKFLOW_OK + "      - run: python3 -m pip install --index-url https://example.invalid/simple pyyaml==6.0.2\n"
            raiz = _base(Path(temporal), workflow=workflow)
            resultado = dep.verificar(raiz)
            self.assertTrue(any("opcion de pip prohibida --index-url" in p for p in resultado["problemas"]), resultado)

    def test_upgrade_rechazado(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            workflow = WORKFLOW_OK + "      - run: python3 -m pip install --upgrade pyyaml==6.0.2\n"
            raiz = _base(Path(temporal), workflow=workflow)
            resultado = dep.verificar(raiz)
            self.assertTrue(any("opcion de pip prohibida --upgrade" in p for p in resultado["problemas"]), resultado)

    def test_requisitos_desconocidos_rechazado(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            workflow = WORKFLOW_OK + "      - run: python3 -m pip install -r otros/requirements.txt\n"
            raiz = _base(Path(temporal), workflow=workflow)
            resultado = dep.verificar(raiz)
            self.assertTrue(any("solo se admiten" in p for p in resultado["problemas"]), resultado)

    def test_url_y_extra_rechazados(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            workflow = (
                WORKFLOW_OK
                + "      - run: python3 -m pip install https://example.invalid/x.whl\n"
                + "      - run: python3 -m pip install \"pyyaml[all]==6.0.2\"\n"
            )
            raiz = _base(Path(temporal), workflow=workflow)
            resultado = dep.verificar(raiz)
            self.assertTrue(any("URL, ruta VCS o extra" in p for p in resultado["problemas"]), resultado)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
