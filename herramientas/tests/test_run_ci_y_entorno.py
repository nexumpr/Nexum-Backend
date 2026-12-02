"""Pruebas de las verificaciones de run de CI y entorno protegido (I-090)."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
RUN = RAIZ / "herramientas" / "verificar_run_ci.py"
ENTORNO = RAIZ / "herramientas" / "verificar_entorno_protegido.py"
SHA = "a" * 40


def _json(datos: dict) -> Path:
    carpeta = Path(tempfile.mkdtemp(prefix="i090-"))
    ruta = carpeta / "datos.json"
    ruta.write_text(json.dumps(datos), encoding="utf-8")
    return ruta


class RunCI(unittest.TestCase):
    def _run(self, datos: dict, sha: str = SHA) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(RUN), str(_json(datos)), sha],
            capture_output=True, text=True, timeout=60,
        )

    def _valido(self, **cambios: object) -> dict:
        datos = {
            "status": "completed",
            "conclusion": "success",
            "head_sha": SHA,
            "head_branch": "main",
            "event": "push",
            "path": ".github/workflows/go-backend.yml",
            "repository": {"full_name": "nexumpr/Nexum-Backend"},
        }
        datos.update(cambios)
        return datos

    def test_run_verde_pasa(self) -> None:
        r = self._run(self._valido())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("RUN_CI_PASS", r.stdout)

    def test_run_fallido_se_rechaza(self) -> None:
        r = self._run(self._valido(conclusion="failure"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("RUN_NO_VERDE", r.stdout)

    def test_run_de_otro_sha_se_rechaza(self) -> None:
        r = self._run(self._valido(head_sha="b" * 40))
        self.assertEqual(r.returncode, 1)
        self.assertIn("RUN_SHA_DISTINTO", r.stdout)

    def test_run_de_otra_rama_se_rechaza(self) -> None:
        r = self._run(self._valido(head_branch="feature/x"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("RUN_RAMA_NO_AUTORIZADA", r.stdout)

    def test_run_de_otro_repositorio_se_rechaza(self) -> None:
        r = self._run(self._valido(repository={"full_name": "otro/repo"}))
        self.assertEqual(r.returncode, 1)
        self.assertIn("RUN_REPOSITORIO_DISTINTO", r.stdout)

    def test_json_inexistente_falla(self) -> None:
        r = subprocess.run([sys.executable, str(RUN), "no-existe.json", SHA], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 1)


def _entorno_valido(**cambios) -> dict:
    datos = {
        "name": "aws-deploy",
        "can_admins_bypass": False,
        "deployment_branch_policy": {"protected_branches": False, "custom_branch_policies": True},
        "protection_rules": [
            {
                "type": "required_reviewers",
                "prevent_self_review": False,
                "reviewers": [{"type": "User", "reviewer": {"login": "nexumpr", "id": 349666511}}],
            },
            {"type": "branch_policy"},
        ],
    }
    datos.update(cambios)
    return datos


def _politicas_validas(pares=(("main", "branch"),)) -> dict:
    lista = [{"name": nombre, "type": tipo} for nombre, tipo in pares]
    return {"total_count": len(lista), "branch_policies": lista}


class EntornoProtegido(unittest.TestCase):
    """Gobierno unipersonal del propietario: revisor unico nexumpr, sin bloquear self-review, solo main."""

    def _run(self, datos: dict, politicas: dict | None = None) -> subprocess.CompletedProcess:
        politicas = _politicas_validas() if politicas is None else politicas
        return subprocess.run(
            [sys.executable, str(ENTORNO), str(_json(datos)), str(_json(politicas))],
            capture_output=True, text=True, timeout=60,
        )

    def _rechaza(self, codigo: str, datos: dict, politicas: dict | None = None) -> None:
        r = self._run(datos, politicas)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(codigo, r.stdout)

    def test_configuracion_exacta_pasa(self) -> None:
        r = self._run(_entorno_valido())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("unipersonal", r.stdout)

    def test_sin_revisores_falla(self) -> None:
        self._rechaza("SIN_REVISORES_OBLIGATORIOS", _entorno_valido(protection_rules=[]))

    def test_revisores_vacios_falla(self) -> None:
        regla = {"type": "required_reviewers", "prevent_self_review": False, "reviewers": []}
        self._rechaza("SIN_REVISORES_OBLIGATORIOS", _entorno_valido(protection_rules=[regla]))

    def test_entorno_distinto_falla(self) -> None:
        self._rechaza("ENTORNO_DISTINTO", _entorno_valido(name="produccion"))

    def test_prevent_self_review_true_falla(self) -> None:
        datos = _entorno_valido()
        datos["protection_rules"][0]["prevent_self_review"] = True
        self._rechaza("PREVENT_SELF_REVIEW_DEBE_SER_FALSE", datos)

    def test_prevent_self_review_ausente_falla(self) -> None:
        datos = _entorno_valido()
        del datos["protection_rules"][0]["prevent_self_review"]
        self._rechaza("PREVENT_SELF_REVIEW_DEBE_SER_FALSE", datos)

    def test_segundo_revisor_obligatorio_falla(self) -> None:
        datos = _entorno_valido()
        datos["protection_rules"][0]["reviewers"].append({"type": "User", "reviewer": {"login": "tercero", "id": 1}})
        self._rechaza("REVISORES_NO_UNICOS", datos)

    def test_revisor_que_no_es_el_propietario_falla(self) -> None:
        datos = _entorno_valido()
        datos["protection_rules"][0]["reviewers"] = [{"type": "User", "reviewer": {"login": "tercero", "id": 1}}]
        self._rechaza("REVISOR_NO_ES_EL_PROPIETARIO", datos)

    def test_revisor_con_id_distinto_falla(self) -> None:
        datos = _entorno_valido()
        datos["protection_rules"][0]["reviewers"][0]["reviewer"]["id"] = 999
        self._rechaza("REVISOR_NO_ES_EL_PROPIETARIO", datos)

    def test_admins_con_bypass_falla(self) -> None:
        self._rechaza("CAN_ADMINS_BYPASS_DEBE_SER_FALSE", _entorno_valido(can_admins_bypass=True))

    def test_bypass_ausente_falla(self) -> None:
        datos = _entorno_valido()
        del datos["can_admins_bypass"]
        self._rechaza("CAN_ADMINS_BYPASS_DEBE_SER_FALSE", datos)

    def test_politica_de_ramas_no_personalizada_falla(self) -> None:
        datos = _entorno_valido(deployment_branch_policy={"protected_branches": True, "custom_branch_policies": False})
        r = self._run(datos)
        self.assertEqual(r.returncode, 1)
        self.assertIn("POLITICA_RAMAS_NO_PERSONALIZADA", r.stdout)
        self.assertIn("PROTECTED_BRANCHES_DEBE_SER_FALSE", r.stdout)

    def test_otra_rama_autorizada_falla(self) -> None:
        self._rechaza(
            "RAMAS_AUTORIZADAS_DISTINTAS_DE_MAIN", _entorno_valido(),
            _politicas_validas((("main", "branch"), ("dev", "branch"))),
        )

    def test_politica_de_tag_falla(self) -> None:
        r = self._run(_entorno_valido(), _politicas_validas((("main", "tag"),)))
        self.assertEqual(r.returncode, 1)
        self.assertIn("POLITICA_DE_TAG_NO_PERMITIDA", r.stdout)

    def test_sin_politicas_de_ramas_falla(self) -> None:
        self._rechaza("RAMAS_AUTORIZADAS_DISTINTAS_DE_MAIN", _entorno_valido(), _politicas_validas(()))

    def test_politicas_ilegibles_fallan(self) -> None:
        self._rechaza("POLITICAS_DE_RAMAS_ILEGIBLES", _entorno_valido(), {"sin": "lista"})

    def test_aviso_de_uso_con_un_solo_argumento(self) -> None:
        r = subprocess.run([sys.executable, str(ENTORNO), str(_json(_entorno_valido()))], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 2)


if __name__ == "__main__":
    unittest.main()
