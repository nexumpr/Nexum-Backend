"""Pruebas de las herramientas del CD de Q31-E2: claims OIDC, identidad AWS y sondeo de disponibilidad."""

from __future__ import annotations

import base64
import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
HERRAMIENTAS = RAIZ / "herramientas"
sys.path.insert(0, str(HERRAMIENTAS))

import sondear_api as sondeo  # noqa: E402
import verificar_claims_oidc as claims  # noqa: E402
import verificar_identidad_aws as identidad  # noqa: E402

CLAIMS = HERRAMIENTAS / "verificar_claims_oidc.py"


def _jwt(payload: dict) -> str:
    def b64(datos: bytes) -> str:
        return base64.urlsafe_b64encode(datos).decode().rstrip("=")

    return ".".join([b64(b'{"alg":"RS256"}'), b64(json.dumps(payload).encode()), b64(b"firma")])


def _claims_validos(**cambios) -> dict:
    datos = {
        "iss": "https://token.actions.githubusercontent.com",
        "aud": "sts.amazonaws.com",
        "sub": "repo:nexumpr@349666511/Nexum-Backend@1447636433:environment:aws-oidc-prueba",
        "repository": "nexumpr/Nexum-Backend",
        "repository_id": "1447636433",
        "repository_owner_id": "349666511",
        "environment": "aws-oidc-prueba",
        "ref": "refs/heads/main",
        "ref_type": "branch",
        "event_name": "workflow_dispatch",
        "workflow_ref": "nexumpr/Nexum-Backend/.github/workflows/cd-oidc-prueba.yml@refs/heads/main",
        "job_workflow_ref": "nexumpr/Nexum-Backend/.github/workflows/cd-oidc-prueba.yml@refs/heads/main",
        "exp": time.time() + 600,
    }
    datos.update(cambios)
    return datos


class ClaimsOidc(unittest.TestCase):
    def _problemas(self, **cambios) -> list[str]:
        return claims.verificar(_claims_validos(**cambios), "aws-oidc-prueba", "cd-oidc-prueba.yml")

    def test_claims_exactos_pasan(self) -> None:
        self.assertEqual(self._problemas(), [])

    def test_audiencia_en_lista_pasa(self) -> None:
        self.assertEqual(self._problemas(aud=["sts.amazonaws.com"]), [])

    def test_subject_del_entorno_de_despliegue_no_vale_para_la_prueba(self) -> None:
        sub = "repo:nexumpr@349666511/Nexum-Backend@1447636433:environment:aws-deploy"
        self.assertIn("SUB_DISTINTO", self._problemas(sub=sub))

    def test_subject_clasico_sin_ids_inmutables_se_rechaza(self) -> None:
        self.assertIn("SUB_DISTINTO", self._problemas(sub="repo:nexumpr/Nexum-Backend:environment:aws-oidc-prueba"))

    def test_fork_o_repositorio_distinto(self) -> None:
        self.assertIn("REPOSITORIO_DISTINTO", self._problemas(repository="otro/Nexum-Backend"))
        self.assertIn("REPOSITORY_ID_DISTINTO", self._problemas(repository_id="1"))
        self.assertIn("OWNER_ID_DISTINTO", self._problemas(repository_owner_id="2"))

    def test_ref_distinta_de_main_o_tag(self) -> None:
        self.assertIn("REF_NO_ES_MAIN", self._problemas(ref="refs/heads/dev"))
        self.assertIn("REF_NO_ES_MAIN", self._problemas(ref="refs/tags/v1"))
        self.assertIn("REF_TYPE_NO_ES_BRANCH", self._problemas(ref_type="tag"))

    def test_evento_distinto_de_workflow_dispatch(self) -> None:
        for evento in ("pull_request", "pull_request_target", "push"):
            self.assertIn("EVENTO_NO_ES_WORKFLOW_DISPATCH", self._problemas(event_name=evento))

    def test_workflow_distinto_o_en_otra_ref(self) -> None:
        otro = "nexumpr/Nexum-Backend/.github/workflows/otro.yml@refs/heads/main"
        self.assertIn("JOB_WORKFLOW_REF_DISTINTO", self._problemas(job_workflow_ref=otro))
        rama = "nexumpr/Nexum-Backend/.github/workflows/cd-oidc-prueba.yml@refs/heads/dev"
        self.assertIn("JOB_WORKFLOW_REF_DISTINTO", self._problemas(job_workflow_ref=rama))

    def test_audiencia_emisor_y_expiracion(self) -> None:
        self.assertIn("AUD_DISTINTA", self._problemas(aud="otra"))
        self.assertIn("ISS_DISTINTO", self._problemas(iss="https://evil.example"))
        self.assertIn("TOKEN_EXPIRADO_O_SIN_EXP", self._problemas(exp=time.time() - 5))

    def test_cli_no_imprime_el_token_y_falla_cerrado(self) -> None:
        token = _jwt(_claims_validos(sub="x"))
        r = subprocess.run(
            [sys.executable, str(CLAIMS), "--environment", "aws-oidc-prueba", "--workflow", "cd-oidc-prueba.yml"],
            input=token, capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(r.returncode, 1)
        self.assertNotIn(token, r.stdout + r.stderr)
        self.assertNotIn(token.split(".")[2], r.stdout + r.stderr)
        self.assertIn("SUB_DISTINTO", r.stdout)

    def test_cli_pasa_con_token_valido(self) -> None:
        token = _jwt(_claims_validos())
        r = subprocess.run(
            [sys.executable, str(CLAIMS), "--environment", "aws-oidc-prueba", "--workflow", "cd-oidc-prueba.yml"],
            input=token, capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("CLAIMS_OIDC_PASS", r.stdout)
        self.assertNotIn(token, r.stdout)

    def test_token_malformado(self) -> None:
        for crudo in ("", "a.b", "a.%%%.c"):
            r = subprocess.run(
                [sys.executable, str(CLAIMS), "--environment", "aws-oidc-prueba", "--workflow", "cd-oidc-prueba.yml"],
                input=crudo, capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(r.returncode, 1, crudo)


class IdentidadAws(unittest.TestCase):
    CUENTA = "713797602090"

    def _datos(self, rol="nexum-h08i-github-cd-deploy", sesion="cd-backend-abc", cuenta=None) -> dict:
        cuenta = cuenta or self.CUENTA
        return {"UserId": "X", "Account": cuenta, "Arn": f"arn:aws:sts::{cuenta}:assumed-role/{rol}/{sesion}"}

    def test_rol_y_cuenta_exactos_pasan(self) -> None:
        self.assertEqual(identidad.verificar(self._datos(), self.CUENTA, "nexum-h08i-github-cd-deploy", "cd-backend-"), [])

    def test_otro_rol_falla(self) -> None:
        r = identidad.verificar(self._datos(rol="AccountFullAccessRole"), self.CUENTA, "nexum-h08i-github-cd-deploy", "")
        self.assertIn("ROL_ASUMIDO_DISTINTO", r)

    def test_rol_de_prueba_no_equivale_al_de_despliegue(self) -> None:
        r = identidad.verificar(
            self._datos(rol="nexum-h08i-github-oidc-prueba-ro"), self.CUENTA, "nexum-h08i-github-cd-deploy", ""
        )
        self.assertIn("ROL_ASUMIDO_DISTINTO", r)

    def test_usuario_iam_no_es_un_rol_asumido(self) -> None:
        datos = {"Account": self.CUENTA, "Arn": f"arn:aws:iam::{self.CUENTA}:user/alguien"}
        self.assertIn("ROL_ASUMIDO_DISTINTO", identidad.verificar(datos, self.CUENTA, "nexum-h08i-github-cd-deploy", ""))

    def test_cuenta_distinta_falla(self) -> None:
        r = identidad.verificar(self._datos(cuenta="111111111111"), self.CUENTA, "nexum-h08i-github-cd-deploy", "")
        self.assertIn("CUENTA_DISTINTA", r)

    def test_sesion_con_prefijo_inesperado(self) -> None:
        r = identidad.verificar(self._datos(sesion="otra"), self.CUENTA, "nexum-h08i-github-cd-deploy", "cd-backend-")
        self.assertIn("SESION_CON_PREFIJO_INESPERADO", r)

    def test_cli(self) -> None:
        carpeta = Path(tempfile.mkdtemp(prefix="id-"))
        ruta = carpeta / "id.json"
        ruta.write_text(json.dumps(self._datos()), encoding="utf-8")
        r = subprocess.run(
            [sys.executable, str(HERRAMIENTAS / "verificar_identidad_aws.py"), str(ruta), "--cuenta", self.CUENTA,
             "--rol", "nexum-h08i-github-cd-deploy", "--prefijo-sesion", "cd-backend-"],
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class _Manejador(BaseHTTPRequestHandler):
    codigos: dict[str, int] = {}

    def do_GET(self) -> None:  # noqa: N802
        self.send_response(self.codigos.get(self.path, 200))
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *args) -> None:  # noqa: D401
        return


class SondeoApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.servidor = HTTPServer(("127.0.0.1", 0), _Manejador)
        cls.base = f"http://127.0.0.1:{cls.servidor.server_port}"
        threading.Thread(target=cls.servidor.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.servidor.shutdown()

    def setUp(self) -> None:
        _Manejador.codigos = {}

    def test_todo_200_pasa(self) -> None:
        r = sondeo.sondear(self.base, ["/a", "/b", "/c"], 2, 0, 5)
        self.assertEqual((r["total"], r["ok"], r["fallos"]), (6, 6, 0))

    def test_un_fallo_se_cuenta_y_no_basta_un_200(self) -> None:
        _Manejador.codigos = {"/b": 503}
        r = sondeo.sondear(self.base, ["/a", "/b"], 3, 0, 5)
        self.assertEqual(r["fallos"], 3)
        self.assertEqual(r["ok"], 3)

    def test_cli_falla_si_hay_fallos(self) -> None:
        _Manejador.codigos = {"/b": 500}
        r = subprocess.run(
            [sys.executable, str(HERRAMIENTAS / "sondear_api.py"), "--base-url", self.base, "--rutas", "/a,/b",
             "--intentos", "2", "--intervalo", "0", "--max-fallos", "0"],
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(r.returncode, 1, r.stdout)

    def test_servidor_caido_cuenta_como_fallo(self) -> None:
        r = sondeo.sondear("http://127.0.0.1:1", ["/a"], 1, 0, 1)
        self.assertEqual(r["fallos"], 1)

    def test_exige_https_salvo_loopback(self) -> None:
        self.assertFalse(sondeo.base_valida("http://api.example.com"))
        self.assertFalse(sondeo.base_valida("ftp://x"))
        self.assertTrue(sondeo.base_valida("https://api.example.com"))
        self.assertTrue(sondeo.base_valida("http://127.0.0.1:8080"))


if __name__ == "__main__":
    unittest.main()
