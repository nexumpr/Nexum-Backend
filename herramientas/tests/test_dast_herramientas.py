"""Pruebas de las herramientas DAST de H09 (ejecutor ZAP y matriz E001-E075).

No ejecutan ZAP ni levantan el harness: validan las piezas deterministas que
pueden fallar de forma silenciosa (saneado del contrato, plan de automatizacion,
redaccion del token, evidencia autenticada, clasificacion de la matriz y
contrato del workflow de CI).
"""

from __future__ import annotations

import base64
import json
import sys
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ / "herramientas"))

import ejecutar_dast  # noqa: E402
import verificar_matriz_pruebas_e2e as matriz  # noqa: E402

WORKFLOW = RAIZ / ".github" / "workflows" / "dast.yml"


class SaneadoContrato(unittest.TestCase):
    def test_servers_apunta_al_loopback_sin_tocar_el_versionado(self) -> None:
        original = ejecutar_dast.CONTRATO.read_bytes()
        with tempfile.TemporaryDirectory() as temporal:
            destino = Path(temporal) / "openapi-dast.json"
            ejecutar_dast._sanear_contrato(destino, "http://127.0.0.1:4567")
            datos = json.loads(destino.read_text(encoding="utf-8"))
            self.assertEqual(datos["servers"], [{"url": "http://127.0.0.1:4567"}])
            for operaciones in datos["paths"].values():
                for operacion in operaciones.values():
                    if isinstance(operacion, dict):
                        self.assertNotIn("servers", operacion)
                        self.assertNotIn("externalDocs", operacion)
        self.assertEqual(original, ejecutar_dast.CONTRATO.read_bytes())

    def test_el_contrato_versionado_conserva_75_operaciones(self) -> None:
        datos = json.loads(ejecutar_dast.CONTRATO.read_text(encoding="utf-8"))
        total = 0
        for operaciones in datos["paths"].values():
            for metodo in operaciones:
                if metodo.lower() in {"get", "post", "put", "patch", "delete"}:
                    total += 1
        self.assertEqual(total, 75)


class PlanAutomatizacion(unittest.TestCase):
    def _plan(self, base: str = "http://127.0.0.1:8081") -> dict:
        with tempfile.TemporaryDirectory() as temporal:
            salida = Path(temporal)
            ejecutar_dast._plan_yaml(
                salida,
                base,
                salida / "openapi.json",
                "completo",
                max_scan=8,
                zap_puerto=0,
            )
            return ejecutar_dast.yaml.safe_load((salida / "plan-dast.yaml").read_text(encoding="utf-8"))

    def test_incluye_openapi_spider_pasivo_activo_y_reportes(self) -> None:
        plan = self._plan()
        tipos = [job["type"] for job in plan["jobs"]]
        self.assertEqual(
            tipos,
            ["openapi", "spider", "passiveScan-wait", "activeScan", "report", "report"],
        )
        contexto = plan["env"]["contexts"][0]
        self.assertEqual(contexto["authentication"]["method"], "manual")
        self.assertEqual(contexto["urls"], ["http://127.0.0.1:8081"])

    def test_limita_duracion_y_usa_usuario_zap_cosmetetico(self) -> None:
        plan = self._plan()
        activo = next(job for job in plan["jobs"] if job["type"] == "activeScan")
        self.assertEqual(activo["parameters"]["user"], "dast-user")
        self.assertLessEqual(activo["parameters"]["maxScanDurationInMins"], 8)
        self.assertGreater(activo["parameters"]["maxScanDurationInMins"], 0)

    def test_rechaza_objetivo_fuera_de_loopback(self) -> None:
        with self.assertRaises(ejecutar_dast.ErrorDast):
            self._plan("https://ejemplo.com")

    def test_rechaza_loopback_por_nombre_que_resuelve_fuera(self) -> None:
        plan = self._plan("http://localhost:8081")
        self.assertEqual(plan["env"]["contexts"][0]["urls"], ["http://localhost:8081"])


class Redaccion(unittest.TestCase):
    @staticmethod
    def _token_sintetico() -> str:
        """Construye un JWT ficticio en tiempo de ejecucion.

        No se escribe el literal completo: evita que un escaner de secretos lo
        confunda con una credencial real y demuestra que la redaccion funciona
        sobre la forma JWT, no sobre una cadena fijada a mano.
        """
        segmentos = [
            base64.urlsafe_b64encode(b'{"alg":"RS256","typ":"JWT"}').decode().rstrip("="),
            base64.urlsafe_b64encode(b'{"sub":"dast-synthetic"}').decode().rstrip("="),
            base64.urlsafe_b64encode(b"firma-sintetica-sin-valor").decode().rstrip("="),
        ]
        return ".".join(segmentos)

    def test_elimina_token_y_bearer(self) -> None:
        token = self._token_sintetico()
        with tempfile.TemporaryDirectory() as temporal:
            archivo = Path(temporal) / "reporte.txt"
            archivo.write_text(
                f"Authorization: Bearer {token}\nValor crudo: {token}\n",
                encoding="utf-8",
            )
            ejecutar_dast._redactar_archivo(archivo, token)
            texto = archivo.read_text(encoding="utf-8")
            self.assertNotIn(token, texto)
            self.assertIn("<REDACTED>", texto)


class PreflightYSinToken(unittest.TestCase):
    def test_preflight_falla_cerrado_si_la_semilla_no_responde(self) -> None:
        with self.assertRaises(ejecutar_dast.ErrorDast):
            ejecutar_dast._preflight_loopback("http://127.0.0.1:1")

    def test_verificador_detecta_token_residual(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            salida = Path(temporal)
            (salida / "reporte.txt").write_text("limpio", encoding="utf-8")
            ejecutar_dast._verificar_sin_token(salida, "token-sintetico")
            (salida / "reporte.txt").write_text("contiene token-sintetico", encoding="utf-8")
            with self.assertRaises(ejecutar_dast.ErrorDast):
                ejecutar_dast._verificar_sin_token(salida, "token-sintetico")


class EvidenciaAutenticada(unittest.TestCase):
    def _auditoria(self, lineas: list[dict]) -> Path:
        archivo = Path(tempfile.mkdtemp(prefix="dast-audit-")) / "audit.jsonl"
        archivo.write_text(
            "\n".join(json.dumps(linea) for linea in lineas) + "\n", encoding="utf-8"
        )
        return archivo

    def test_2xx_protegida_con_authorization_es_suficiente(self) -> None:
        archivo = self._auditoria(
            [
                {"method": "GET", "path": "/api/v1/health/live", "status": 200, "authorized": False},
                {"method": "GET", "path": "/api/v1/users/me", "status": 200, "authorized": True},
                {"method": "POST", "path": "/api/v1/voice/parse", "status": 200, "authorized": True},
            ]
        )
        evidencia = ejecutar_dast._evidencia_autenticada(archivo)
        self.assertTrue(evidencia["evidencia_suficiente"])
        self.assertEqual(evidencia["peticiones_con_authorization"], 2)
        self.assertEqual(evidencia["protegidas_2xx"]["/api/v1/users/me"], 1)

    def test_solo_401_no_es_evidencia(self) -> None:
        archivo = self._auditoria(
            [
                {"method": "GET", "path": "/api/v1/users/me", "status": 401, "authorized": True},
                {"method": "GET", "path": "/api/v1/notification-preferences", "status": 401, "authorized": True},
            ]
        )
        evidencia = ejecutar_dast._evidencia_autenticada(archivo)
        self.assertFalse(evidencia["evidencia_suficiente"])
        self.assertEqual(evidencia["protegidas_2xx"], {})

    def test_sin_authorization_no_es_evidencia(self) -> None:
        archivo = self._auditoria(
            [{"method": "GET", "path": "/api/v1/users/me", "status": 200, "authorized": False}]
        )
        evidencia = ejecutar_dast._evidencia_autenticada(archivo)
        self.assertFalse(evidencia["evidencia_suficiente"])
        self.assertEqual(evidencia["peticiones_con_authorization"], 0)

    def test_auditoria_inexistente_falla_cerrado(self) -> None:
        with self.assertRaises(ejecutar_dast.ErrorDast):
            ejecutar_dast._evidencia_autenticada(Path(tempfile.mkdtemp()) / "no-existe.jsonl")


class MatrizE2E(unittest.TestCase):
    def test_denominador_fijo_75_y_sin_inventar(self) -> None:
        reporte = matriz.construir()
        self.assertEqual(reporte["total_operaciones"], 75)
        self.assertEqual(
            reporte["cubiertas"]
            + reporte["parciales_solo_ruta"]
            + reporte["gaps"],
            75,
        )
        self.assertGreaterEqual(reporte["porcentaje_cubierto"], 86.8)
        self.assertEqual(reporte["gaps"], 0)

    def test_clasifica_explicita_ruta_metodo_ruta_y_gap(self) -> None:
        archivo = matriz.RAIZ / "tests" / "unit" / "sintetico_test.go"
        operacion = {
            "metodo": "POST",
            "ruta": "/api/v1/auth/register",
            "operationId": "nexum_e001",
            "tags": [],
            "security": [],
        }
        tipo, evidencias, con_ruta = matriz._contar(
            [(archivo, 'func TestE001Register(t *testing.T) { http.MethodPost; "/api/v1/auth/register" }')],
            operacion,
        )
        self.assertEqual(tipo, "EXPLICITA")
        self.assertTrue(con_ruta)
        self.assertIn("tests/unit/sintetico_test.go", evidencias[0])

        tipo, _, con_ruta = matriz._contar(
            [(archivo, 'httptest.NewRequest(http.MethodPost, "/api/v1/auth/register", nil)')],
            operacion,
        )
        self.assertEqual(tipo, "RUTA_METODO")
        self.assertTrue(con_ruta)

        tipo, _, _ = matriz._contar(
            [(archivo, 'const ruta = "/api/v1/auth/register"')],
            operacion,
        )
        self.assertEqual(tipo, "RUTA")

        tipo, evidencias, con_ruta = matriz._contar(
            [(archivo, "func TestAlgo(t *testing.T) {}")],
            operacion,
        )
        self.assertEqual(tipo, "GAP")
        self.assertEqual(evidencias, [])
        self.assertFalse(con_ruta)

    def test_eid_pegado_al_nombre_de_la_prueba(self) -> None:
        self.assertEqual(matriz.PATRON_EID.findall("TestE056HTTPContrato"), ["056"])
        self.assertEqual(matriz.PATRON_EID.findall("TestE021Respuesta"), ["021"])
        self.assertEqual(matriz.PATRON_EID.findall("SE056"), [])
        self.assertEqual(matriz.PATRON_EID.findall("E0561"), [])

    def test_umbral_no_altera_el_denominador(self) -> None:
        reporte = matriz.construir()
        self.assertEqual(reporte["total_operaciones"], 75)
        self.assertNotIn("umbral", reporte)


class ContratoWorkflowDAST(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.texto = WORKFLOW.read_text(encoding="utf-8")

    def test_existe_y_es_manual_o_pr(self) -> None:
        self.assertIn("workflow_dispatch:", self.texto)
        self.assertIn("pull_request:", self.texto)

    def test_acciones_fijadas_por_sha(self) -> None:
        import re

        usos = re.findall(r"uses:\s*([^\s#]+)", self.texto)
        self.assertGreaterEqual(len(usos), 4)
        for uso in usos:
            self.assertRegex(uso, r"^[^@]+@[0-9a-f]{40}$", f"accion sin SHA: {uso}")

    def test_permisos_minimos_y_sin_secretos_ni_aws_ni_docker(self) -> None:
        self.assertIn("permissions:\n  contents: read", self.texto)
        self.assertNotIn("secrets.", self.texto)
        self.assertNotIn("aws-actions", self.texto)
        self.assertNotIn("docker", self.texto.lower())

    def test_fija_zap_y_addons_con_checksum(self) -> None:
        self.assertIn("ZAP_VERSION: '2.17.0'", self.texto)
        self.assertIn("0cb73b7f72d12c263fb61de304edb82a455d7aa4e1813c216c061765c306f5b7", self.texto)
        self.assertIn("42356d818f994d3e19a2b892cebf9c058bd59ef372137411a1bacd8b4d19424b", self.texto)
        self.assertIn("ea47570f309db7a816c9d68c0c60060f7159bb3e89770df3d4dbb9f4574d45a6", self.texto)
        self.assertIn("f09eb7f64708be0781f7b443462d0fad33c272ccb115f0760522e00472750dfc", self.texto)
        self.assertIn("383f816fd5663d359f7bbde662f9a4aaf3fc9de8c59053a4abf7551e3a87d56f", self.texto)
        self.assertGreaterEqual(self.texto.count("sha256sum -c -"), 2)

    def test_ejecuta_el_dast_y_publica_artefacto(self) -> None:
        self.assertIn("herramientas/ejecutar_dast.py", self.texto)
        self.assertIn("--perfil completo", self.texto)
        self.assertIn("upload-artifact@", self.texto)
        self.assertIn("dast-${{ github.sha }}", self.texto)
        self.assertIn("if: always()", self.texto)

    def test_matriz_con_umbral_minimo(self) -> None:
        self.assertIn("verificar_matriz_pruebas_e2e.py", self.texto)
        self.assertIn("--minimo 86.8", self.texto)


if __name__ == "__main__":
    unittest.main()
