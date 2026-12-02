"""Q31-E3 (frente A): pruebas de COMPORTAMIENTO del verificador de claims OIDC y del sondeo de permisos.

Sin red, sin AWS y sin tokens reales: los JWT son sinteticos (firma ficticia) y el cliente HTTP se inyecta.
"""

from __future__ import annotations

import base64
import json
import subprocess
import sys
import time
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
HERRAMIENTAS = RAIZ / "herramientas"
sys.path.insert(0, str(HERRAMIENTAS))

import sondear_permisos_token as sondeo  # noqa: E402
import verificar_claims_oidc as claims  # noqa: E402

CLAIMS_CLI = HERRAMIENTAS / "verificar_claims_oidc.py"
WF = "nexumpr/Nexum-Backend/.github/workflows/cd-oidc-prueba.yml@refs/heads/main"


def _b64(datos: bytes) -> str:
    return base64.urlsafe_b64encode(datos).decode().rstrip("=")


def _jwt(payload: dict, cabecera: dict | None = None) -> str:
    cab = cabecera if cabecera is not None else {"alg": "RS256", "typ": "JWT"}
    return ".".join([_b64(json.dumps(cab).encode()), _b64(json.dumps(payload).encode()), _b64(b"firma-ficticia")])


def validos(**cambios) -> dict:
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
        "workflow_ref": WF,
        "job_workflow_ref": WF,
        "exp": time.time() + 600,
    }
    datos.update(cambios)
    return datos


def problemas(**cambios) -> list[str]:
    return claims.verificar(validos(**cambios), "aws-oidc-prueba", "cd-oidc-prueba.yml")


def sin(*nombres: str) -> dict:
    datos = validos()
    for n in nombres:
        datos.pop(n)
    return datos


class CoincidenciaExacta(unittest.TestCase):
    def test_token_valido_pasa(self) -> None:
        self.assertEqual(problemas(), [])

    def test_prefijos_y_sufijos_se_rechazan_en_cada_claim(self) -> None:
        casos = {
            "iss": ("https://token.actions.githubusercontent.com/extra", "ISS_DISTINTO"),
            "sub": (validos()["sub"] + "-x", "SUB_DISTINTO"),
            "repository": ("nexumpr/Nexum-Backend2", "REPOSITORIO_DISTINTO"),
            "repository_id": ("14476364330", "REPOSITORY_ID_DISTINTO"),
            "repository_owner_id": ("3496665110", "OWNER_ID_DISTINTO"),
            "environment": ("aws-oidc-prueba-2", "ENVIRONMENT_DISTINTO"),
            "ref": ("refs/heads/main-evil", "REF_NO_ES_MAIN"),
            "ref_type": ("branch2", "REF_TYPE_NO_ES_BRANCH"),
            "event_name": ("workflow_dispatch2", "EVENTO_NO_ES_WORKFLOW_DISPATCH"),
            "workflow_ref": (WF + "-x", "WORKFLOW_REF_DISTINTO"),
            "job_workflow_ref": (WF + "-x", "JOB_WORKFLOW_REF_DISTINTO"),
        }
        for nombre, (valor, codigo) in casos.items():
            with self.subTest(nombre):
                self.assertIn(codigo, problemas(**{nombre: valor}))

    def test_prefijo_del_workflow_en_otra_ref_o_ruta(self) -> None:
        for valor in (
            WF.replace("refs/heads/main", "refs/heads/main/otra"),
            WF.replace("cd-oidc-prueba.yml", "cd-oidc-prueba.yml.bak"),
            "otro/Nexum-Backend/.github/workflows/cd-oidc-prueba.yml@refs/heads/main",
            WF.replace("refs/heads/main", "refs/tags/v1"),
        ):
            with self.subTest(valor):
                self.assertIn("WORKFLOW_REF_DISTINTO", problemas(workflow_ref=valor))
                self.assertIn("JOB_WORKFLOW_REF_DISTINTO", problemas(job_workflow_ref=valor))

    def test_workflow_ref_y_job_workflow_ref_se_exigen_por_separado(self) -> None:
        otro = WF.replace("cd-oidc-prueba.yml", "otro.yml")
        self.assertEqual(problemas(workflow_ref=otro), ["WORKFLOW_REF_DISTINTO"])
        self.assertEqual(problemas(job_workflow_ref=otro), ["JOB_WORKFLOW_REF_DISTINTO"])

    def test_valores_no_cadena_no_se_coercionan(self) -> None:
        self.assertIn("REPOSITORY_ID_DISTINTO", problemas(repository_id=1447636433))
        self.assertIn("OWNER_ID_DISTINTO", problemas(repository_owner_id=349666511))
        self.assertIn("REF_NO_ES_MAIN", problemas(ref=["refs/heads/main"]))
        self.assertIn("EVENTO_NO_ES_WORKFLOW_DISPATCH", problemas(event_name=None))

    def test_audiencia_exacta(self) -> None:
        self.assertEqual(problemas(aud=["sts.amazonaws.com"]), [])
        for aud in ("sts.amazonaws.com.evil", ["sts.amazonaws.com", "otra"], [], None, 7):
            with self.subTest(aud=aud):
                self.assertIn("AUD_DISTINTA", problemas(aud=aud))

    def test_environment_de_despliegue_o_ci_no_valen(self) -> None:
        for env in ("aws-deploy", "ci-validation"):
            sub = f"repo:nexumpr@349666511/Nexum-Backend@1447636433:environment:{env}"
            codigos = problemas(sub=sub, environment=env)
            self.assertIn("SUB_DISTINTO", codigos)
            self.assertIn("ENVIRONMENT_DISTINTO", codigos)

    def test_sub_de_rama_o_sin_ids_inmutables(self) -> None:
        for sub in (
            "repo:nexumpr@349666511/Nexum-Backend@1447636433:ref:refs/heads/main",
            "repo:nexumpr/Nexum-Backend:environment:aws-oidc-prueba",
            "repo:*:environment:aws-oidc-prueba",
        ):
            self.assertIn("SUB_DISTINTO", problemas(sub=sub))


class ContextoDistinto(unittest.TestCase):
    def test_eventos_distintos(self) -> None:
        for evento in ("pull_request", "pull_request_target", "push", "schedule", "workflow_run", "repository_dispatch"):
            self.assertIn("EVENTO_NO_ES_WORKFLOW_DISPATCH", problemas(event_name=evento))

    def test_rama_tag_y_fork(self) -> None:
        self.assertIn("REF_NO_ES_MAIN", problemas(ref="refs/heads/feature"))
        codigos = problemas(ref="refs/tags/v1.0.0", ref_type="tag")
        self.assertIn("REF_NO_ES_MAIN", codigos)
        self.assertIn("REF_TYPE_NO_ES_BRANCH", codigos)
        codigos = problemas(repository="fork/Nexum-Backend", repository_id="9", repository_owner_id="8")
        for c in ("REPOSITORIO_DISTINTO", "REPOSITORY_ID_DISTINTO", "OWNER_ID_DISTINTO"):
            self.assertIn(c, codigos)

    def test_expirado_sin_exp_y_exp_invalido(self) -> None:
        self.assertIn("TOKEN_EXPIRADO_O_SIN_EXP", problemas(exp=time.time() - 1))
        self.assertIn("TOKEN_EXPIRADO_O_SIN_EXP", problemas(exp="9999999999"))
        self.assertIn("TOKEN_EXPIRADO_O_SIN_EXP", problemas(exp=True))
        self.assertIn("TOKEN_EXPIRADO_O_SIN_EXP", claims.verificar(sin("exp"), "aws-oidc-prueba", "cd-oidc-prueba.yml"))

    def test_expiracion_con_reloj_inyectado(self) -> None:
        base = validos(exp=1000.0)
        self.assertEqual(claims.verificar(base, "aws-oidc-prueba", "cd-oidc-prueba.yml", ahora=999.0), [])
        self.assertIn("TOKEN_EXPIRADO_O_SIN_EXP", claims.verificar(base, "aws-oidc-prueba", "cd-oidc-prueba.yml", ahora=1000.0))

    def test_nbf_futuro(self) -> None:
        self.assertIn("TOKEN_AUN_NO_VALIDO", problemas(nbf=time.time() + 3600))
        self.assertEqual(problemas(nbf=time.time() - 5), [])

    def test_claims_ausentes_se_reportan_uno_a_uno(self) -> None:
        for nombre in ("iss", "aud", "sub", "repository", "repository_id", "repository_owner_id", "environment",
                       "ref", "ref_type", "event_name", "workflow_ref", "job_workflow_ref"):
            with self.subTest(nombre):
                r = claims.verificar(sin(nombre), "aws-oidc-prueba", "cd-oidc-prueba.yml")
                self.assertIn(f"CLAIM_AUSENTE_{nombre}", r)

    def test_payload_vacio_falla_en_todo(self) -> None:
        r = claims.verificar({}, "aws-oidc-prueba", "cd-oidc-prueba.yml")
        self.assertGreaterEqual(len(r), 12)


def ejecutar(entrada: str, *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(CLAIMS_CLI), "--environment", "aws-oidc-prueba", "--workflow", "cd-oidc-prueba.yml", *extra],
        input=entrada, capture_output=True, text=True, timeout=60,
    )


class CliYTokensManipulados(unittest.TestCase):
    def _no_filtra(self, token: str, r: subprocess.CompletedProcess) -> None:
        salida = r.stdout + r.stderr
        self.assertNotIn(token, salida)
        for parte in token.split("."):
            self.assertNotIn(parte, salida)

    def test_pasa_y_no_imprime_el_token(self) -> None:
        token = _jwt(validos())
        r = ejecutar(token)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("CLAIMS_OIDC_PASS", r.stdout)
        self._no_filtra(token, r)

    def test_workflow_ref_manipulado_falla_cerrado(self) -> None:
        token = _jwt(validos(workflow_ref=WF.replace("main", "dev")))
        r = ejecutar(token)
        self.assertEqual(r.returncode, 1)
        self.assertIn("WORKFLOW_REF_DISTINTO", r.stdout)
        self._no_filtra(token, r)

    def test_workflow_esperado_distinto_del_del_token(self) -> None:
        r = subprocess.run(
            [sys.executable, str(CLAIMS_CLI), "--environment", "aws-oidc-prueba", "--workflow", "otro.yml"],
            input=_jwt(validos()), capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(r.returncode, 1)

    def test_algoritmo_none_o_distinto_se_rechaza(self) -> None:
        for alg in ("none", "HS256", None):
            token = _jwt(validos(), {"alg": alg} if alg else {"typ": "JWT"})
            r = ejecutar(token)
            self.assertEqual(r.returncode, 1, alg)
            self.assertIn("ALG_INESPERADO", r.stdout)
            self.assertNotIn("CLAIMS_OIDC_PASS", r.stdout)

    def test_tokens_malformados(self) -> None:
        for crudo in ("", "a.b", "a.b.c.d", "..", "%%.%%.%%", _b64(b"{}") + "." + _b64(b"[1]") + ".x"):
            with self.subTest(crudo):
                r = ejecutar(crudo)
                self.assertEqual(r.returncode, 1)
                self.assertNotIn("CLAIMS_OIDC_PASS", r.stdout)

    def test_payload_no_objeto_ni_json(self) -> None:
        cab = _b64(json.dumps({"alg": "RS256"}).encode())
        for cuerpo in (b"[1,2]", b"no es json", b'"cadena"'):
            r = ejecutar(f"{cab}.{_b64(cuerpo)}.firma")
            self.assertEqual(r.returncode, 1)

    def test_token_expirado_por_cli(self) -> None:
        r = ejecutar(_jwt(validos(exp=time.time() - 30)))
        self.assertEqual(r.returncode, 1)
        self.assertIn("TOKEN_EXPIRADO_O_SIN_EXP", r.stdout)

    def test_el_token_no_se_acepta_por_argv(self) -> None:
        r = subprocess.run(
            [sys.executable, str(CLAIMS_CLI), "--environment", "aws-oidc-prueba", "--workflow", "cd-oidc-prueba.yml", "--token", "x"],
            input="", capture_output=True, text=True, timeout=60,
        )
        self.assertNotEqual(r.returncode, 0)

    def test_resumen_publico_incluye_ambos_workflow_ref_y_no_el_token(self) -> None:
        resumen = claims.resumen_publico(validos())
        self.assertEqual(resumen["workflow_ref"], WF)
        self.assertEqual(resumen["job_workflow_ref"], WF)
        self.assertNotIn("exp", resumen)


class SondeoPermisosToken(unittest.TestCase):
    DIGEST = "5f058b28a25213c424a703d35459a80c441bff42156c272d42517f1ebf4035e3"

    def _get(self, respuestas: dict[str, tuple[int, bytes]], llamadas: list):
        def get(url: str, token: str):
            llamadas.append((url, token))
            for fragmento, resp in respuestas.items():
                if fragmento in url:
                    return resp
            return 404, b""
        return get

    def test_registra_status_por_sonda_y_encadena_el_run(self) -> None:
        llamadas: list = []
        get = self._get({
            "/environments/aws-deploy/deployment-branch-policies": (403, b""),
            "/environments/aws-deploy": (404, b""),
            "/workflows/go-backend.yml/runs": (200, json.dumps({"total_count": 9, "workflow_runs": [{"id": 77}]}).encode()),
            "/actions/runs/77/artifacts": (200, json.dumps({"total_count": 3, "artifacts": [{}]}).encode()),
            "/attestations/sha256:" + self.DIGEST: (200, json.dumps({"attestations": [{}, {}]}).encode()),
        }, llamadas)
        r = {x["sonda"]: x for x in sondeo.sondear("nexumpr/Nexum-Backend", "tok", self.DIGEST, get=get)}
        self.assertEqual(r["environment_despliegue"]["resultado"], "NO_ENCONTRADO")
        self.assertEqual(r["politicas_rama_despliegue"]["resultado"], "DENEGADO")
        self.assertEqual(r["politicas_rama_despliegue"]["http_status"], 403)
        self.assertEqual(r["runs_go_backend"]["conteo"], 9)
        self.assertEqual(r["artifacts_del_run"]["conteo"], 3)
        self.assertEqual(r["atestaciones_binario"]["conteo"], 2)
        self.assertEqual(len(llamadas), 5)

    def test_sin_run_se_omite_la_sonda_dependiente_y_no_se_falsea(self) -> None:
        llamadas: list = []
        get = self._get({"/workflows/go-backend.yml/runs": (403, b"")}, llamadas)
        r = {x["sonda"]: x for x in sondeo.sondear("nexumpr/Nexum-Backend", "tok", self.DIGEST, get=get)}
        self.assertEqual(r["artifacts_del_run"]["resultado"], "OMITIDA_SIN_RUN")
        self.assertIsNone(r["artifacts_del_run"]["http_status"])
        self.assertEqual(len(llamadas), 4)

    def test_solo_lecturas_a_api_github_y_digest_exacto(self) -> None:
        llamadas: list = []
        sondeo.sondear("nexumpr/Nexum-Backend", "tok", self.DIGEST, get=self._get({}, llamadas))
        for url, _ in llamadas:
            self.assertTrue(url.startswith("https://api.github.com/repos/nexumpr/Nexum-Backend/"), url)
        self.assertTrue(any(u.endswith("attestations/sha256:" + self.DIGEST) for u, _ in llamadas))

    def test_clasificacion_de_errores_no_se_oculta(self) -> None:
        self.assertEqual(sondeo.clasificar(200), "OK")
        self.assertEqual(sondeo.clasificar(401), "DENEGADO")
        self.assertEqual(sondeo.clasificar(403), "DENEGADO")
        self.assertEqual(sondeo.clasificar(404), "NO_ENCONTRADO")
        self.assertEqual(sondeo.clasificar(0), "ERROR_DE_RED")
        self.assertEqual(sondeo.clasificar(500), "OTRO")

    def test_entradas_invalidas_fallan_cerrado(self) -> None:
        for repo, token, digest in (
            ("../x", "t", self.DIGEST), ("a/b", "", self.DIGEST), ("a/b", "t", "XYZ"), ("a/b", "t", self.DIGEST.upper()),
        ):
            with self.assertRaises(ValueError):
                sondeo.sondear(repo, token, digest, get=lambda u, t: (200, b"{}"))

    def test_cli_no_imprime_el_token_ni_cuerpos(self) -> None:
        import os
        env = dict(os.environ, GITHUB_TOKEN="ghs_token_ficticio_no_real")
        r = subprocess.run(
            [sys.executable, str(HERRAMIENTAS / "sondear_permisos_token.py"), "--repo", "a/b", "--digest", "zz"],
            env=env, capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("ghs_token_ficticio_no_real", r.stdout + r.stderr)

    def test_codigo_solo_usa_get(self) -> None:
        fuente = (HERRAMIENTAS / "sondear_permisos_token.py").read_text(encoding="utf-8")
        self.assertIn('method="GET"', fuente)
        for prohibido in ('"POST"', '"PUT"', '"PATCH"', '"DELETE"', "data="):
            self.assertNotIn(prohibido, fuente)


if __name__ == "__main__":
    unittest.main()
