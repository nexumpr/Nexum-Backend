"""Q31-E3 (frente A): contrato del workflow `cd-oidc-prueba.yml` con modos `claims` y `completo`.

Pruebas locales sobre el YAML (sin ejecutar GitHub Actions ni AWS). Que el workflow funcione en GitHub
queda `NOT_RUN` hasta la corrida real bajo Gate.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[3]
WORKFLOW = RAIZ / ".github" / "workflows" / "cd-oidc-prueba.yml"
SONDEO = RAIZ / "herramientas" / "sondear_permisos_token.py"


def _sin_comentarios(texto: str) -> str:
    return "\n".join(re.sub(r"(?m)(^|\s)#.*$", "", linea) for linea in texto.splitlines())


def _pasos(texto: str) -> list[str]:
    """Bloques de `- name:` del job, en orden."""
    cuerpo = texto.split("steps:", 1)[1]
    return [b for b in re.split(r"(?m)^      - name: ", cuerpo) if b.strip()]


class WorkflowModos(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.crudo = WORKFLOW.read_text(encoding="utf-8")
        cls.texto = _sin_comentarios(cls.crudo)
        cls.pasos = _pasos(cls.texto)

    def _paso(self, fragmento: str) -> str:
        halladas = [p for p in self.pasos if fragmento in p.splitlines()[0]]
        self.assertEqual(len(halladas), 1, fragmento)
        return halladas[0]

    def test_input_modo_choice_claims_por_defecto(self) -> None:
        bloque = self.texto.split("      modo:", 1)[1].split("permissions:", 1)[0]
        self.assertIn("default: claims", bloque)
        self.assertIn("type: choice", bloque)
        self.assertRegex(bloque, r"options:\s*\n\s*- claims\s*\n\s*- completo")
        self.assertIn("required: false", bloque)

    def test_disparador_y_guardas_se_mantienen(self) -> None:
        self.assertIn("workflow_dispatch:", self.texto)
        for prohibido in ("pull_request", "push:", "schedule:", "workflow_run", "repository_dispatch"):
            self.assertNotIn(prohibido, self.texto, prohibido)
        if_job = re.search(r"(?m)^    if: (.+)$", self.texto).group(1)
        for guarda in ("github.event_name == 'workflow_dispatch'", "github.ref == 'refs/heads/main'",
                       "inputs.confirmar == 'SI'", "vars.OIDC_PRUEBA_HABILITADA == 'true'"):
            self.assertIn(guarda, if_job)

    def test_modo_invalido_se_rechaza(self) -> None:
        paso = self._paso("Validar el modo solicitado")
        self.assertIn("claims|completo", paso)
        self.assertIn("exit 1", paso)
        self.assertIn("MODO: ${{ inputs.modo }}", self.texto)
        # la entrada no se interpola en shell: solo por variable de entorno
        self.assertNotIn("${{ inputs.modo }}\"", self.texto.replace("MODO: ${{ inputs.modo }}", ""))

    def test_modo_claims_no_toca_aws(self) -> None:
        # Pasos sin condicion o condicionados a `claims`: ninguno usa AWS ni el ARN del rol.
        for paso in self.pasos:
            cabecera = paso.split("run:", 1)[0].split("uses:", 1)[0]
            if "inputs.modo == 'completo'" in cabecera:
                continue
            for prohibido in ("configure-aws-credentials", "AWS_OIDC_PRUEBA_ROLE_ARN", "aws sts", "aws autoscaling",
                              "role-to-assume", "ASG_NAME"):
                self.assertNotIn(prohibido, paso, f"{prohibido} en paso comun/claims: {paso.splitlines()[0]}")

    def test_pasos_aws_solo_en_modo_completo(self) -> None:
        for nombre in ("Rol de prueba esperado", "Autenticacion OIDC con credenciales temporales",
                       "Comprobar la identidad AWS efectiva", "Consulta de solo lectura autorizada",
                       "Registrar evidencia sanitizada (sin token ni credenciales)"):
            self.assertIn("if: ${{ inputs.modo == 'completo' }}", self._paso(nombre), nombre)

    def test_pasos_claims_solo_en_modo_claims(self) -> None:
        for nombre in ("Sondeo de permisos efectivos", "Registrar evidencia sanitizada del modo claims"):
            self.assertIn("if: ${{ inputs.modo == 'claims' }}", self._paso(nombre), nombre)

    def test_verificacion_de_claims_siempre_y_antes_de_aws(self) -> None:
        paso = self._paso("Verificar los claims reales del token OIDC")
        self.assertNotIn("if:", paso.split("run:", 1)[0])
        self.assertIn("--environment aws-oidc-prueba --workflow cd-oidc-prueba.yml", paso)
        self.assertIn("set -euo pipefail", paso)
        self.assertIn("::add-mask::", paso)
        self.assertIn("audience=sts.amazonaws.com", paso)
        self.assertLess(self.texto.index("verificar_claims_oidc.py"), self.texto.index("configure-aws-credentials"))
        self.assertLess(self.texto.index("verificar_claims_oidc.py"), self.texto.index("sondear_permisos_token.py"))

    def test_el_jwt_nunca_se_imprime(self) -> None:
        for patron in (r"echo\s+\"?\$TOKEN", r"printf[^|\n]*\$TOKEN[^|\n]*$", r"cat\s+.*token", r"set -x", r"--token"):
            self.assertIsNone(re.search(patron, self.texto, re.M), patron)
        # el unico uso del JWT es entrar por stdin al verificador
        self.assertIn("printf '%s' \"$TOKEN\" | python3 herramientas/verificar_claims_oidc.py", self.texto)

    def test_sondeo_solo_get_y_con_digest_de_la_release(self) -> None:
        paso = self._paso("Sondeo de permisos efectivos")
        self.assertIn("sondear_permisos_token.py", paso)
        self.assertIn('--digest "$DIGEST_BINARIO_V0240"', paso)
        self.assertIn("GITHUB_TOKEN: ${{ github.token }}", paso)
        self.assertIn("DIGEST_BINARIO_V0240: 5f058b28a25213c424a703d35459a80c441bff42156c272d42517f1ebf4035e3", self.texto)
        self.assertNotIn("continue-on-error", self.texto)
        self.assertNotIn("curl -X", self.texto)
        fuente = SONDEO.read_text(encoding="utf-8")
        self.assertIn('method="GET"', fuente)
        for sonda in ("environments/aws-deploy", "deployment-branch-policies", "go-backend.yml/runs",
                      "/artifacts", "attestations/sha256:"):
            self.assertIn(sonda, fuente)

    def test_el_workflow_no_nombra_el_environment_ni_el_rol_de_despliegue(self) -> None:
        # El nombre del environment de despliegue vive solo en el sondeo (lectura), no en el workflow.
        for prohibido in ("aws-deploy", "AWS_DEPLOY_ROLE_ARN", "cd-deploy", "CD_HABILITADO"):
            self.assertNotIn(prohibido, self.texto, prohibido)

    def test_permisos_minimos_e_id_token_solo_en_el_job(self) -> None:
        cabeza, job = self.texto.split("jobs:", 1)
        self.assertNotIn("id-token", cabeza)
        self.assertIn("contents: read", cabeza)
        bloque = job.split("permissions:", 1)[1].split("env:", 1)[0]
        permisos = dict(re.findall(r"(?m)^\s+([a-z-]+): (read|write|none)\s*$", bloque))
        self.assertEqual(permisos, {"contents": "read", "actions": "read", "id-token": "write"})
        self.assertEqual(self.texto.count("id-token: write"), 1)
        self.assertNotIn(": write", self.texto.replace("id-token: write", ""))

    def test_sin_secretos_ni_claves_y_acciones_fijadas(self) -> None:
        for prohibido in ("secrets.", "AWS_ACCESS_KEY", "AWS_SECRET", "AWS_SESSION_TOKEN"):
            self.assertNotIn(prohibido, self.texto, prohibido)
        usos = re.findall(r"(?m)^\s+uses:\s*(\S+)", self.texto)
        self.assertGreaterEqual(len(usos), 3)
        for uso in usos:
            self.assertRegex(uso, r"^[\w./-]+@[0-9a-f]{40}$", uso)

    def test_evidencia_por_modo_sin_credenciales(self) -> None:
        claims = self._paso("Registrar evidencia sanitizada del modo claims")
        self.assertIn('"rol_aws_asumido": False', claims)
        self.assertIn('"credenciales_permanentes": False', claims)
        self.assertIn("NO_ES_CD_COMPLETO", claims)
        completo = self._paso("Registrar evidencia sanitizada (sin token ni credenciales)")
        self.assertIn('"modo": "completo"', completo)
        self.assertIn('"credenciales_permanentes": False', completo)
        self.assertIn("NO_ES_CD_COMPLETO", completo)
        self.assertIn("if-no-files-found: error", self.texto)

    def test_no_se_desactivan_verificaciones(self) -> None:
        for prohibido in ("|| true", "continue-on-error", "set +e", "--insecure", "-k "):
            self.assertNotIn(prohibido, self.texto, prohibido)

    def test_solo_lectura_en_aws(self) -> None:
        for prohibido in ("put-", "update-auto-scaling", "start-instance-refresh", "create-", "delete-", "terminate",
                          "set-desired", "register-targets", "run-instances", "attach-", "terraform"):
            self.assertNotIn(prohibido, self.texto, prohibido)
        self.assertEqual(len(re.findall(r"aws autoscaling [a-z-]+", self.texto)), 1)
        self.assertIn("aws autoscaling describe-auto-scaling-groups", self.texto)

    def test_concurrencia_sin_cancelar(self) -> None:
        self.assertIn("cancel-in-progress: false", self.texto)


if __name__ == "__main__":
    unittest.main()
