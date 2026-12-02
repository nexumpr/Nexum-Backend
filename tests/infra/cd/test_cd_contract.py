"""Contrato de CD de I-090 (INF-090-01..06).

Verifica el workflow real y su documentación sin ejecutar despliegues ni invocar AWS.
La ejecución real permanece NOT_RUN.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[3]
CD = RAIZ / ".github" / "workflows" / "cd-backend.yml"
CI = RAIZ / ".github" / "workflows" / "go-backend.yml"
CONTROL = RAIZ / "sdd" / "_control" / "H08"
POLITICA = CONTROL / "POLITICA_RELEASES.md"
ROLLBACK = CONTROL / "PLAN_ROLLBACK.md"
EVIDENCIA = CONTROL / "EVIDENCIA_DEPLOY.md"
AYUDA = RAIZ / "herramientas" / "verificar_autorizacion_despliegue.py"


def _leer(ruta: Path) -> str:
    return ruta.read_text(encoding="utf-8")


def _sin_comentarios(texto: str) -> str:
    return "\n".join(linea for linea in texto.splitlines() if not linea.lstrip().startswith("#"))


class DisparadorYVersion(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.crudo = _leer(CD)
        cls.texto = _sin_comentarios(cls.crudo)

    def test_solo_workflow_dispatch(self) -> None:
        self.assertIn("workflow_dispatch:", self.texto)
        for prohibido in ("pull_request:", "push:", "workflow_run:", "pull_request_target", "schedule:"):
            self.assertNotIn(prohibido, self.texto, prohibido)

    def test_ref_main_y_condicion_de_dispatch(self) -> None:
        self.assertIn("github.ref == 'refs/heads/main'", self.texto)
        self.assertIn("github.event_name == 'workflow_dispatch'", self.texto)

    def test_inputs_de_release_obligatorios(self) -> None:
        for entrada in ("release_id", "sha", "run_id", "sha256_binario", "autorizacion", "lt_version", "confirmar"):
            self.assertIn(f"{entrada}:", self.texto, entrada)
            bloque = self.texto.split(f"{entrada}:", 1)[1]
            self.assertIn("required: true", bloque.split("type:", 1)[0], entrada)
        self.assertIn("lt_version_previa:", self.texto)
        bloque = self.texto.split("lt_version_previa:", 1)[1]
        self.assertIn("required: false", bloque.split("type:", 1)[0])

    def test_inputs_no_se_interpolan_en_scripts(self) -> None:
        en_run = False
        for linea in self.crudo.splitlines():
            desnuda = linea.strip()
            if desnuda.startswith("run:"):
                en_run = desnuda.endswith("|")
                continue
            if en_run and linea.startswith("      - name:"):
                en_run = False
            if en_run:
                self.assertNotIn("${{ inputs.", linea, linea)
                self.assertNotIn("${{ github.actor }}", linea, linea)

    def test_concurrencia_sin_cancelar_despliegues(self) -> None:
        self.assertIn("cancel-in-progress: false", self.texto)


class SeguridadDelWorkflow(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.texto = _sin_comentarios(_leer(CD))

    def test_permisos_minimos(self) -> None:
        self.assertRegex(self.texto, r"(?m)^permissions:\s*\n\s+contents:\s*read\s*$")
        self.assertIn("actions: read", self.texto)
        self.assertIn("id-token: write", self.texto)
        self.assertNotIn("contents: write", self.texto)
        self.assertNotIn("pull-requests: write", self.texto)

    def test_sin_secretos_ni_credenciales_estaticas(self) -> None:
        for prohibido in ("${{ secrets.", "secrets.", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "access-key-id", "secret-access-key"):
            self.assertNotIn(prohibido, self.texto, prohibido)

    def test_oidc_con_rol_por_variable(self) -> None:
        self.assertIn("aws-actions/configure-aws-credentials@e1253824e5c10ff9df46874f81ed3ec929e19cfd", self.texto)
        self.assertIn("role-to-assume: ${{ vars.AWS_DEPLOY_ROLE_ARN }}", self.texto)
        self.assertIn("aws-region: us-east-2", self.texto)

    def test_acciones_fijadas_por_sha(self) -> None:
        usos = re.findall(r"(?m)^\s+uses:\s*(\S+)", self.texto)
        self.assertGreaterEqual(len(usos), 3)
        for uso in usos:
            self.assertRegex(uso, r"^[\w./-]+@[0-9a-f]{40}$", uso)

    def test_entorno_protegido(self) -> None:
        self.assertIn("environment: aws-deploy", self.texto)
        self.assertIn("vars.CD_HABILITADO == 'true'", self.texto)

    def test_sin_terraform_ni_docker(self) -> None:
        for prohibido in ("terraform", "docker", "aws cloudformation"):
            self.assertNotIn(prohibido, self.texto.lower())


class PromocionYAutorizacion(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.texto = _sin_comentarios(_leer(CD))
        cls.ci = _sin_comentarios(_leer(CI))

    def test_promueve_artefacto_verificado_por_sha(self) -> None:
        self.assertIn("binario-${{ inputs.sha }}", self.texto)
        self.assertIn("sbom-spdx-${{ inputs.sha }}", self.texto)
        self.assertIn("sha256sum", self.texto)
        self.assertIn('= "$IN_DIGEST"', self.texto)

    def test_ci_publica_el_binario(self) -> None:
        self.assertIn("name: binario-${{ github.sha }}", self.ci)
        self.assertIn("GOOS=linux GOARCH=arm64 go build", self.ci)
        self.assertIn("dist/binario.sha256", self.ci)

    def test_autorizacion_ligada_al_sha(self) -> None:
        self.assertIn("verificar_autorizacion_despliegue.py", self.texto)
        self.assertIn('--frase "$IN_AUTORIZACION"', self.texto)
        self.assertIn('--lt-version "$IN_LT_VERSION"', self.texto)
        ayuda = _leer(AYUDA)
        self.assertIn('f"AUTORIZO_DESPLIEGUE_{sha}"', ayuda)
        self.assertIn("CONFIRMACION_AUSENTE", ayuda)
        self.assertIn("CD_NO_HABILITADO", ayuda)
        self.assertIn("LT_VERSION_INVALIDA", ayuda)

    def test_entrega_a_ec2_verificable_y_falla_cerrado(self) -> None:
        self.assertIn("ARTIFACT_BUCKET", self.texto)
        self.assertIn("ARTIFACT_DELIVERY_BLOCKED", self.texto)
        # Q31-E3: la publicacion vive en una herramienta clasificada y probada por comportamiento
        # (herramientas/tests/test_cd_e3_hardening.py); el workflow solo la invoca y registra la fase.
        self.assertIn("publicar_s3_reanudable.py publicar", self.texto)
        herramienta = _leer(RAIZ / "herramientas" / "publicar_s3_reanudable.py")
        self.assertIn('"s3api", "put-object"', herramienta)
        self.assertIn('"--if-none-match", "*"', herramienta)
        self.assertIn('"--checksum-sha256"', herramienta)
        self.assertIn('"--server-side-encryption", "AES256"', herramienta)
        self.assertTrue((RAIZ / "herramientas" / "decidir_publicacion_s3.py").is_file())
        self.assertIn("verificar_lt_release.py", self.texto)
        self.assertIn("verificar_instancias_release.py", self.texto)
        self.assertIn("--launch-template LaunchTemplateName=\"$LT_NAME\",Version=\"$IN_LT_VERSION\"", self.texto)

    def test_inmutabilidad_s3_sin_sobrescritura(self) -> None:
        self.assertIn("ARTIFACT_IMMUTABILITY", _leer(RAIZ / "herramientas" / "decidir_publicacion_s3.py"))
        self.assertNotIn("s3api delete-object", self.texto)
        self.assertNotIn("--force", self.texto)

    def test_verifica_run_de_ci_verde(self) -> None:
        self.assertIn("verificar_run_ci.py", self.texto)
        self.assertIn("actions/runs/$IN_RUN_ID", self.texto)
        self.assertIn("--workflow-path .github/workflows/go-backend.yml", self.texto)
        self.assertIn("--evento push", self.texto)
        self.assertIn("--artefactos-json artefactos.json", self.texto)
        ayuda = _leer(RAIZ / "herramientas" / "verificar_run_ci.py")
        for marca in ("RUN_NO_VERDE", "RUN_SHA_DISTINTO", "RUN_RAMA_NO_AUTORIZADA", "RUN_REPOSITORIO_DISTINTO",
                      "RUN_WORKFLOW_NO_AUTORIZADO", "RUN_EVENTO_NO_AUTORIZADO", "ARTEFACTO_FALTANTE"):
            self.assertIn(marca, ayuda)

    def test_verifica_entorno_protegido_falla_cerrado(self) -> None:
        self.assertIn("verificar_entorno_protegido.py", self.texto)
        self.assertIn("ENVIRONMENT_PROTECTION_CONFIRMED", self.texto)
        self.assertIn("environments/aws-deploy", self.texto)
        ayuda = _leer(RAIZ / "herramientas" / "verificar_entorno_protegido.py")
        self.assertIn("SIN_REVISORES_OBLIGATORIOS", ayuda)
        self.assertIn("ENTORNO_DISTINTO", ayuda)

    def test_oidc_coincide_con_i060(self) -> None:
        self.assertIn("environment: aws-deploy", self.texto)
        iam = _leer(RAIZ / "infra" / "terraform" / "modules" / "iam" / "main.tf")
        self.assertIn("environment:aws-deploy", iam)
        self.assertNotIn("audience:", self.texto)
        self.assertNotIn("AWS_ACCESS_KEY_ID", self.texto)
        self.assertNotIn("AWS_SECRET_ACCESS_KEY", self.texto)


class CapacidadYReadiness(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.texto = _sin_comentarios(_leer(CD))
        cls.politica = _leer(POLITICA)
        cls.rollback = _leer(ROLLBACK)

    def test_capacidad_transitoria_max_3_y_restauracion(self) -> None:
        self.assertIn("--max-size 3", self.texto)
        self.assertIn("--max-size 2", self.texto)
        self.assertIn("max_size_actual", self.texto)
        self.assertIn("test \"$MAX\" -eq 2", self.texto)
        # El rollback también restaura max 2.
        rollback_step = self.texto.split("Rollback seguro", 1)[1]
        self.assertIn("--max-size 2", rollback_step)

    def test_documenta_coste_transitorio_y_bloqueo(self) -> None:
        for texto in (self.politica, self.rollback):
            self.assertIn("transitoria", texto.lower())
        self.assertIn("0.0084", self.politica)
        self.assertIn("BLOCKED", self.politica)

    def test_readiness_obligatoria_sin_variable_de_conveniencia(self) -> None:
        self.assertIn("/api/v1/health/ready", self.texto)
        self.assertIn('GET /api/v1/health/ready ->', self.texto)
        self.assertEqual(self.texto.count('test "$CODIGO" = "200"'), 2)
        # No hay variable opcional que convierta un despliegue incompleto en exitoso.
        self.assertNotIn("READINESS_REQUIRED", self.texto)
        self.assertNotIn("readiness_requerida", self.texto)

    def test_simulador_de_rollback_y_capacidad(self) -> None:
        simulador = RAIZ / "herramientas" / "simular_despliegue.py"
        self.assertTrue(simulador.is_file())
        texto = _leer(simulador)
        for marca in ("ABORTAR", "ROLLBACK", "DESPLEGAR", "MAX_SIZE_INESPERADO", "HTTP_READY_NO_200"):
            self.assertIn(marca, texto)


class EvidenciaIntegra(unittest.TestCase):
    def test_evidencia_deploy_campos_requeridos(self) -> None:
        texto = _leer(EVIDENCIA)
        for campo in ("Release ID", "SHA completo", "Run de CI", "sha256_binario", "Autorizador", "Nodos `InService`", "Health HTTP", "Coste observado", "Rollback ejecutado"):
            self.assertIn(campo, texto, campo)
        self.assertIn("NOT_RUN", texto)
        self.assertIn("No se declara `DEPLOYED_VERIFIED`", texto)


class DespliegueSanoyRollback(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.texto = _sin_comentarios(_leer(CD))

    def test_exige_dos_nodos_sanos_antes_y_despues(self) -> None:
        self.assertEqual(self.texto.count("estado_asg.py"), 3)
        self.assertEqual(self.texto.count("--nodos 2"), 3)
        self.assertGreaterEqual(self.texto.count("select(.TargetHealth.State==\"healthy\")"), 2)
        self.assertGreaterEqual(self.texto.count('test "$SALUDABLES" -eq 2'), 2)

    def test_instance_refresh_conserva_capacidad(self) -> None:
        self.assertIn('"MinHealthyPercentage":100', self.texto)
        self.assertIn("start-instance-refresh", self.texto)
        for estado in ("Failed", "Cancelled", "RollbackInProgress", "RollbackFailed"):
            self.assertIn(estado, self.texto)

    def test_health_http_https(self) -> None:
        self.assertIn("/api/v1/health/live", self.texto)
        self.assertIn("--proto '=https'", self.texto)
        self.assertIn('test "$CODIGO" = "200"', self.texto)

    def test_rollback_seguro_ordenado(self) -> None:
        self.assertIn("if: failure()", self.texto)
        self.assertIn("SIN_MUTACION_AWS", self.texto)
        # Q31-E3: el marcador local `.mutado` (se pierde con el runner) se sustituye por la fase del bloqueo SSM.
        self.assertNotIn(".mutado", self.texto)
        self.assertIn("steps.bloqueo.outcome == 'success'", self.texto)
        self.assertIn("decidir_recuperacion.py decidir", self.texto)
        self.assertIn("LT_ANTERIOR", self.texto)
        self.assertIn('--launch-template LaunchTemplateName="$LT_NAME",Version="$LT_ANTERIOR"', self.texto)
        self.assertIn("cancel-instance-refresh", self.texto)
        self.assertIn("estado_refresh.py", self.texto)
        self.assertIn("REFRESH_ID", self.texto)
        self.assertIn("ROLLBACK_BLOCKED_ACTIVE_REFRESH", self.texto)
        self.assertIn("ROLLBACK_FAILED", self.texto)
        self.assertIn("inicio-rollback.json", self.texto)
        self.assertIn("test \"$VERSION\" = \"$LT_ANTERIOR\"", self.texto)
        self.assertNotIn('Version="${{ inputs.lt_version_previa }}"', self.texto)
        # No se usa el JSON inicial ni el primer refresh de la lista para autorizar el rollback.
        rollback = self.texto.split("Rollback seguro", 1)[1]
        self.assertNotIn("InstanceRefreshes[0]", rollback)
        # No se restaura max 2 antes del refresh de rollback.
        self.assertLess(rollback.index("--max-size 3"), rollback.index("--max-size 2"))

    def test_evidencia_con_sha(self) -> None:
        self.assertIn("evidencia-deploy-${{ inputs.sha }}", self.texto)
        self.assertIn("desplegado_por", self.texto)
        self.assertIn("sha256_binario", self.texto)


class DocumentosDeCD(unittest.TestCase):
    def test_politica_de_releases(self) -> None:
        texto = _leer(POLITICA)
        for ancla in ("SemVer", "/api/v1", "+<sha12>", "workflow_dispatch", "aws-deploy", "CD_HABILITADO", "AUTORIZO_DESPLIEGUE_", "PENDIENTE_APLICACION_HUMANA", "NOT_RUN"):
            self.assertIn(ancla, texto, ancla)

    def test_plan_de_rollback(self) -> None:
        texto = _leer(ROLLBACK)
        for ancla in ("Launch Template", "MinHealthyPercentage=100", "compatibles hacia atrás", "independiente", "no se ha ensayado", "prevent_destroy"):
            self.assertIn(ancla, texto, ancla)

    def test_evidencia_deploy_sin_declarar_ejecucion(self) -> None:
        texto = _leer(EVIDENCIA)
        self.assertIn("NOT_RUN", texto)
        self.assertIn("DEPLOYED_VERIFIED", texto)
        self.assertIn("total_count: 0", _leer(POLITICA))
        self.assertIn("No se declara `DEPLOYED_VERIFIED`", texto)


if __name__ == "__main__":
    unittest.main()
# --- Q31-E2 ---

# --- Q31-E2 ---------------------------------------------------------------------------------
OIDC_PRUEBA = RAIZ / ".github" / "workflows" / "cd-oidc-prueba.yml"
ENTORNO_PROTEGIDO = RAIZ / "herramientas" / "verificar_entorno_protegido.py"


class CodigoOperativoYArtefactoSeparados(unittest.TestCase):
    """El codigo operativo sale de `github.sha` (main); el SHA del artefacto es un DATO."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.crudo = _leer(CD)
        cls.texto = _sin_comentarios(cls.crudo)

    def test_los_dos_jobs_toman_el_codigo_operativo_de_github_sha(self) -> None:
        self.assertGreaterEqual(self.texto.count("ref: ${{ github.sha }}"), 2)

    def test_el_sha_del_artefacto_solo_se_extrae_como_dato(self) -> None:
        bloques = re.findall(r"(?s)uses: actions/checkout@\S+[^\n]*\n\s+with:\n(.*?)(?=\n\n|\n      - )", self.texto)
        con_sha_artefacto = [b for b in bloques if "ref: ${{ inputs.sha }}" in b]
        self.assertEqual(len(con_sha_artefacto), 1)
        self.assertIn("path: fuente-artefacto", con_sha_artefacto[0])
        self.assertIn("sparse-checkout: infra/systemd/nexum-backend.service", con_sha_artefacto[0])

    def test_no_se_ejecuta_codigo_del_sha_del_artefacto(self) -> None:
        for linea in self.texto.splitlines():
            if "fuente-artefacto" in linea:
                for prohibido in ("python3 fuente-artefacto", "bash fuente-artefacto", "source fuente-artefacto", "sh fuente-artefacto", "./fuente-artefacto"):
                    self.assertNotIn(prohibido, linea, linea)

    def test_el_sha_del_artefacto_pertenece_al_historial_de_main(self) -> None:
        self.assertIn('git merge-base --is-ancestor "$IN_SHA" "$GITHUB_SHA"', self.texto)

    def test_el_codigo_operativo_se_despacha_solo_desde_main(self) -> None:
        self.assertIn("github.ref == 'refs/heads/main'", self.texto)
        self.assertNotIn("pull_request", self.texto)
        self.assertNotIn("schedule:", self.texto)
        self.assertNotIn("push:", self.texto)


class VerificacionesDeCadenaDeSuministro(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.texto = _sin_comentarios(_leer(CD))

    def test_atestaciones_slsa_del_binario_y_del_sbom_con_origen_exacto(self) -> None:
        self.assertIn("gh attestation verify", self.texto)
        self.assertIn("artefacto/nexum-backend-linux-arm64", self.texto)
        self.assertIn("artefacto/sbom/sbom.spdx.json", self.texto)
        self.assertIn('--repo "$GITHUB_REPOSITORY"', self.texto)
        self.assertIn('--signer-workflow "$GITHUB_REPOSITORY/.github/workflows/go-backend.yml"', self.texto)
        self.assertIn('--source-digest "$IN_SHA"', self.texto)
        self.assertIn("--source-ref refs/heads/main", self.texto)

    def test_trazabilidad_del_sbom(self) -> None:
        self.assertIn("sha256sum artefacto/sbom/sbom.spdx.json", self.texto)
        self.assertIn("spdxVersion", self.texto)

    def test_unidad_systemd_verificada_y_publicada_de_forma_inmutable(self) -> None:
        self.assertIn("sha256_unidad:", self.texto)
        self.assertIn('IN_DIGEST_UNIDAD', self.texto)
        self.assertIn('"$(sha256sum "$UNIDAD" | cut -d\' \' -f1)" = "$IN_DIGEST_UNIDAD"', self.texto)
        self.assertIn('releases/$IN_RELEASE_ID/nexum-backend.service', self.texto)
        self.assertIn('"$CLAVE_UNIDAD|release/nexum-backend.service|$IN_DIGEST_UNIDAD"', self.texto)
        herramienta = _leer(RAIZ / "herramientas" / "publicar_s3_reanudable.py")
        self.assertIn('"--checksum-sha256"', herramienta)
        self.assertIn('"--if-none-match", "*"', herramienta)

    def test_entorno_verificado_con_las_politicas_de_rama(self) -> None:
        self.assertIn("deployment-branch-policies", self.texto)
        self.assertIn("verificar_entorno_protegido.py entorno.json politicas-ramas.json", self.texto)

    def test_el_verificador_del_entorno_exige_prevent_self_review_false_expreso(self) -> None:
        codigo = _leer(ENTORNO_PROTEGIDO)
        self.assertIn('bloque.get("prevent_self_review") is not False', codigo)
        self.assertIn("PREVENT_SELF_REVIEW_DEBE_SER_FALSE", codigo)
        self.assertIn("CAN_ADMINS_BYPASS_DEBE_SER_FALSE", codigo)
        self.assertIn("REVISORES_NO_UNICOS", codigo)
        self.assertIn("unipersonal", codigo)


class PromocionGradualYRecuperacion(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.texto = _sin_comentarios(_leer(CD))

    def test_refresh_con_proteccion_de_escala_checkpoints_y_saltar_coincidentes(self) -> None:
        self.assertIn('"ScaleInProtectedInstances":"Refresh"', self.texto)
        self.assertIn('"CheckpointPercentages":[50,100]', self.texto)
        self.assertIn('"CheckpointDelay":120', self.texto)
        self.assertIn('"SkipMatching":true', self.texto)
        self.assertIn('"MinHealthyPercentage":100', self.texto)
        self.assertIn('"MaxHealthyPercentage":150', self.texto)

    def test_el_rollback_tambien_usa_proteccion_de_escala(self) -> None:
        trozo = self.texto[self.texto.index("Rollback seguro"):]
        self.assertIn('"ScaleInProtectedInstances":"Refresh"', trozo)
        self.assertIn("--max-size 3", trozo)

    def test_vigilancia_de_disponibilidad_con_parada_definida(self) -> None:
        self.assertIn("sondear_api.py", self.texto)
        self.assertIn('FALLOS_SEGUIDOS" -ge 2', self.texto)
        self.assertIn("DISPONIBILIDAD_DEGRADADA", self.texto)
        self.assertIn("--intentos 10 --intervalo 3 --max-fallos 0", self.texto)

    def test_no_basta_un_unico_http_200(self) -> None:
        self.assertIn("health/live", self.texto)
        self.assertIn("health/ready", self.texto)
        self.assertGreaterEqual(self.texto.count("sondear_api.py"), 2)

    def test_credenciales_renovadas_para_la_recuperacion(self) -> None:
        trozo = self.texto[self.texto.index("Renovar credenciales temporales"):self.texto.index("Rollback seguro")]
        self.assertIn("if: failure()", trozo)
        self.assertIn("configure-aws-credentials@e1253824e5c10ff9df46874f81ed3ec929e19cfd", trozo)
        self.assertIn("role-duration-seconds: 3600", trozo)

    def test_exclusion_mutua_con_la_promocion_asistida_y_capacidad(self) -> None:
        # Q31-E3: el cerrojo es un parametro SSM atomico compartido; ya no hay variable booleana de GitHub.
        self.assertNotIn("PROMOCION_ASISTIDA_ACTIVA", self.texto)
        self.assertIn("NEXUM_BLOQUEO_PARAMETRO: /nexum/h08i/promocion/bloqueo", self.texto)
        self.assertIn("bloqueo_promocion.py adquirir", self.texto)
        self.assertIn("BLOQUEO_NO_ADQUIRIDO", self.texto)
        self.assertIn("REFRESH_ACTIVO_EN_CURSO", self.texto)
        self.assertIn("InProgress", self.texto)
        self.assertIn('test "$AZS" -eq 2', self.texto)
        self.assertIn("cancel-in-progress: false", self.texto)

    def test_identidad_aws_efectiva_exacta(self) -> None:
        self.assertIn("aws sts get-caller-identity", self.texto)
        self.assertIn("verificar_identidad_aws.py", self.texto)
        self.assertIn("ROL_ESPERADO: nexum-h08i-github-cd-deploy", self.texto)
        self.assertIn('CUENTA_AWS: "713797602090"', self.texto)

    def test_reconciliacion_obligatoria_tras_el_despliegue(self) -> None:
        self.assertIn("RECONCILIACION_IAC_PENDIENTE", self.texto)
        self.assertIn("reconciliacion_iac_pendiente", self.texto)
        self.assertIn("asg_launch_template_version", self.texto)

    def test_id_token_solo_en_el_job_de_despliegue(self) -> None:
        preflight = self.texto[self.texto.index("  preflight:"):self.texto.index("  despliegue:")]
        self.assertNotIn("id-token", preflight)
        self.assertEqual(self.texto.count("id-token: write"), 1)


class PruebaOidcDeSoloLectura(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.crudo = _leer(OIDC_PRUEBA)
        cls.texto = _sin_comentarios(cls.crudo)

    def test_solo_workflow_dispatch_en_main_con_confirmacion_y_variable_propia(self) -> None:
        self.assertIn("workflow_dispatch:", self.texto)
        for prohibido in ("pull_request", "push:", "schedule:", "workflow_run", "repository_dispatch"):
            self.assertNotIn(prohibido, self.texto, prohibido)
        self.assertIn("github.ref == 'refs/heads/main'", self.texto)
        self.assertIn("inputs.confirmar == 'SI'", self.texto)
        self.assertIn("vars.OIDC_PRUEBA_HABILITADA == 'true'", self.texto)
        self.assertNotIn("CD_HABILITADO", self.texto)

    def test_environment_y_rol_aislados_del_despliegue(self) -> None:
        self.assertIn("environment: aws-oidc-prueba", self.texto)
        self.assertNotIn("aws-deploy", self.texto)
        self.assertNotIn("AWS_DEPLOY_ROLE_ARN", self.texto)
        self.assertIn("role-to-assume: ${{ vars.AWS_OIDC_PRUEBA_ROLE_ARN }}", self.texto)
        self.assertIn("ROL_ESPERADO: nexum-h08i-github-oidc-prueba-ro", self.texto)
        self.assertNotIn("cd-deploy", self.texto)

    def test_id_token_solo_en_el_job_y_permisos_minimos(self) -> None:
        cabeza = self.texto.split("jobs:", 1)[0]
        self.assertNotIn("id-token", cabeza)
        self.assertIn("contents: read", cabeza)
        self.assertEqual(self.texto.count("id-token: write"), 1)
        self.assertNotIn("contents: write", self.texto)

    def test_claims_reales_antes_de_asumir_el_rol_y_sin_exponer_el_token(self) -> None:
        self.assertLess(self.texto.index("verificar_claims_oidc.py"), self.texto.index("configure-aws-credentials"))
        self.assertIn("::add-mask::", self.texto)
        self.assertIn("audience=sts.amazonaws.com", self.texto)
        self.assertIn("--environment aws-oidc-prueba", self.texto)
        self.assertNotIn("echo \"$TOKEN\"", self.texto)

    def test_solo_lectura_sin_operaciones_de_escritura(self) -> None:
        for prohibido in (
            "put-object", "update-auto-scaling", "start-instance-refresh", "create-", "delete-", "terraform",
            "put-", "attach-", "run-instances", "terminate", "set-desired", "register-targets", "deregister-targets",
        ):
            self.assertNotIn(prohibido, self.texto, prohibido)
        self.assertIn("describe-auto-scaling-groups", self.texto)

    def test_identidad_y_evidencia_sin_credenciales(self) -> None:
        self.assertIn("verificar_identidad_aws.py", self.texto)
        self.assertIn('"credenciales_permanentes": False', self.texto)
        for prohibido in ("AWS_ACCESS_KEY", "AWS_SECRET", "secrets."):
            self.assertNotIn(prohibido, self.texto, prohibido)

    def test_acciones_fijadas_y_codigo_operativo_de_main(self) -> None:
        usos = re.findall(r"(?m)^\s+uses:\s*(\S+)", self.texto)
        self.assertGreaterEqual(len(usos), 3)
        for uso in usos:
            self.assertRegex(uso, r"^[\w./-]+@[0-9a-f]{40}$", uso)
        self.assertIn("ref: ${{ github.sha }}", self.texto)
        self.assertIn("cancel-in-progress: false", self.texto)


# --- Q31-E3 -----------------------------------------------------------------------------------
E3 = RAIZ / "sdd" / "_control" / "H09" / "CD_E3_HARDENING.md"
HERR = RAIZ / "herramientas"


class HardeningE3(unittest.TestCase):
    """El CD sigue siendo complementario: bloqueo compartido, S3 clasificada, reconciliacion y recuperacion asistida."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.texto = _sin_comentarios(_leer(CD))

    def test_herramientas_nuevas_existen_y_el_workflow_las_usa(self) -> None:
        for herramienta in ("bloqueo_promocion.py", "publicar_s3_reanudable.py", "decidir_recuperacion.py",
                            "verificar_reconciliacion_iac.py", "guardia_bloqueo.ps1"):
            self.assertTrue((HERR / herramienta).is_file(), herramienta)
        for uso in ("bloqueo_promocion.py adquirir", "publicar_s3_reanudable.py publicar", "decidir_recuperacion.py decidir",
                    "decidir_recuperacion.py extraer-release", "--espera promocion"):
            self.assertIn(uso, self.texto, uso)

    def test_bloqueo_en_ssm_sin_servicios_nuevos(self) -> None:
        codigo = _leer(HERR / "bloqueo_promocion.py")
        self.assertIn("/nexum/h08i/promocion/bloqueo", codigo)
        self.assertIn('"--no-overwrite"', codigo)
        for ajeno in ("dynamodb", "put-item", "sqs", "lambda"):
            self.assertNotIn(ajeno, codigo.lower())

    def test_documento_de_hardening_con_matriz_y_limitaciones(self) -> None:
        texto = _leer(E3)
        for ancla in ("RECONCILIACION_PENDIENTE", "S3_PARCIAL", "ssm:PutParameter", "ssm:GetParameter", "ssm:DeleteParameter",
                      "rollback-instance-refresh", "no se adopta", "if: failure()", "NOT_RUN", "forzar", "nexumpr",
                      "ListBucket", "bucket policy", "attestations: read", "v0.23.0"):
            self.assertIn(ancla, texto, ancla)
        self.assertIn("No se declara recuperación garantizada", texto)
        self.assertEqual(texto.count("recuperación garantizada"), 1)

    def test_no_se_introduce_dependencia_de_terceros(self) -> None:
        self.assertNotIn("LizPerz", self.texto)
        self.assertFalse((RAIZ / "CODEOWNERS").exists())
        self.assertFalse((RAIZ / ".github" / "CODEOWNERS").exists())
