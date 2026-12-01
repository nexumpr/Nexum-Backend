"""Pruebas de las herramientas de CI de RFC-008.

Cubren el detector de cambios, el Quality Gate (exito, fallo, cancelacion, omision
justificada e injustificada, resultado desconocido y artefacto ausente), el Hardening
Report, la evaluacion de mutation testing y las reglas SAST propias.

No ejecutan GitHub Actions ni invocan AWS.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

HERRAMIENTAS = Path(__file__).resolve().parents[1]
if str(HERRAMIENTAS) not in sys.path:
    sys.path.insert(0, str(HERRAMIENTAS))

import detectar_cambios_ci as detector
import evaluar_mutacion
import hardening_report
import quality_gate_ci as gate
import verificar_fixture_semgrep as fixture_semgrep

RAIZ = HERRAMIENTAS.parent
SHA = "a" * 40


def _crear_artefactos(base: Path, jobs: list[str], sha: str = SHA) -> Path:
    artefactos = base / "artefactos"
    mapa = {
        "calidad": [("cobertura-{sha}", "coverage.out"), ("binario-{sha}", "binario.sha256"), ("mutacion-{sha}", "mutacion.json")],
        "seguridad": [("dependencias-{sha}", "dependencias.txt")],
        "cadena-suministro": [("sbom-spdx-{sha}", "sbom.spdx.json")],
        "sast-semgrep": [("semgrep-{sha}", "semgrep.json")],
        "integracion": [("integracion-{sha}", "integracion.txt")],
        "iac": [("iac-devsecops-{sha}", "iac-devsecops.json")],
    }
    for job in jobs:
        for nombre, archivo in mapa.get(job, []):
            directorio = artefactos / nombre.format(sha=sha)
            directorio.mkdir(parents=True, exist_ok=True)
            contenido = '{"results": []}' if archivo.endswith(".json") else f"{job}: ok\n"
            (directorio / archivo).write_text(contenido, encoding="utf-8")
    artefactos.mkdir(parents=True, exist_ok=True)
    return artefactos


def _needs(resultados: dict[str, str]) -> dict:
    base = {
        "detectar": "success",
        "calidad": "success",
        "seguridad": "success",
        "secretos": "success",
        "iac": "success",
        "contratos": "success",
        "cadena-suministro": "success",
        "sast-semgrep": "success",
        "integracion": "success",
    }
    base.update(resultados)
    return {job: {"result": resultado, "outputs": {}} for job, resultado in base.items()}


PERFIL_COMPLETO = {"go": True, "api": True, "sdd": True, "infra": True, "completo": True}
PERFIL_SOLO_DOCS = {"go": False, "api": False, "sdd": False, "infra": False, "completo": False}


class DetectorDeCambios(unittest.TestCase):
    def test_cambio_go_activa_solo_go(self) -> None:
        perfil = detector.clasificar(["cmd/server/main.go", "internal/domain/money/money.go"])
        self.assertTrue(perfil["go"])
        self.assertFalse(perfil["api"])
        self.assertFalse(perfil["infra"])

    def test_cambio_de_workflow_activa_todo(self) -> None:
        perfil = detector.clasificar([".github/workflows/go-backend.yml"])
        self.assertEqual(perfil, detector.PERFIL_COMPLETO)

    def test_cambio_de_herramienta_activa_todo(self) -> None:
        self.assertEqual(detector.clasificar(["herramientas/quality_gate_ci.py"]), detector.PERFIL_COMPLETO)

    def test_dependencias_activan_todo(self) -> None:
        self.assertEqual(detector.clasificar(["go.mod"]), detector.PERFIL_COMPLETO)
        self.assertEqual(detector.clasificar(["go.sum"]), detector.PERFIL_COMPLETO)

    def test_solo_documentacion_no_activa_nada(self) -> None:
        self.assertEqual(detector.clasificar(["README.md", "memoria.md"]), PERFIL_SOLO_DOCS)

    def test_ruta_desconocida_activa_todo(self) -> None:
        self.assertEqual(detector.clasificar(["Makefile"]), detector.PERFIL_COMPLETO)

    def test_infra_y_contratos(self) -> None:
        self.assertTrue(detector.clasificar(["infra/terraform/main.tf"])["infra"])
        perfil = detector.clasificar(["sdd/03-endpoints/openapi/nexum-api-v1.json"])
        self.assertTrue(perfil["api"])
        self.assertTrue(perfil["sdd"])

    def test_sin_cambios_no_activa_nada(self) -> None:
        self.assertEqual(detector.clasificar([]), PERFIL_SOLO_DOCS)

    def test_workflow_dispatch_no_es_determinable(self) -> None:
        self.assertIsNone(detector.archivos_desde_git("workflow_dispatch", "", ""))

    def test_merge_usa_el_primer_padre_antes_que_git_show(self) -> None:
        # Reproduce el defecto D-01: en un merge, `git show --name-only` devuelve vacio.
        llamadas: list[list[str]] = []

        def falso(comando: list[str]) -> tuple[int, str]:
            llamadas.append(comando)
            if comando[1] == "diff" and comando[-2].endswith("^1"):
                return 0, "cmd/server/main.go\ninternal/system/context.go\n"
            return 0, ""

        rutas = detector.archivos_desde_git("push", "", "a441a0c", ejecutar=falso)
        self.assertEqual(rutas, ["cmd/server/main.go", "internal/system/context.go"])
        self.assertTrue(llamadas[0][-2].endswith("^1"), llamadas[0])
        self.assertTrue(detector.clasificar(rutas)["go"])

    def test_salida_vacia_no_se_acepta_como_sin_cambios(self) -> None:
        llamadas: list[list[str]] = []

        def falso(comando: list[str]) -> tuple[int, str]:
            llamadas.append(comando)
            return 0, ""

        self.assertIsNone(detector.archivos_desde_git("push", "", "a441a0c", ejecutar=falso))
        self.assertEqual(len(llamadas), len(detector.estrategias("push", "", "a441a0c")))

    def test_codigo_distinto_de_cero_no_se_acepta(self) -> None:
        def falso(comando: list[str]) -> tuple[int, str]:
            return 128, "fatal: bad revision\n"

        self.assertIsNone(detector.archivos_desde_git("push", "", "a441a0c", ejecutar=falso))

    def test_pull_request_usa_la_base_como_primera_estrategia(self) -> None:
        llamadas: list[list[str]] = []

        def falso(comando: list[str]) -> tuple[int, str]:
            llamadas.append(comando)
            return 0, "pkg/httputil/json.go\n"

        rutas = detector.archivos_desde_git("pull_request", "base123", "head456", ejecutar=falso)
        self.assertEqual(rutas, ["pkg/httputil/json.go"])
        self.assertIn("base123...head456", llamadas[0])

    def test_salida_en_formato_github(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            salida = Path(temporal) / "out.txt"
            detector.escribir_salidas(detector.PERFIL_COMPLETO, salida)
            lineas = salida.read_text(encoding="utf-8").splitlines()
            self.assertIn("go=true", lineas)
            self.assertIn("completo=true", lineas)
            self.assertEqual(len(lineas), 5)


class QualityGate(unittest.TestCase):
    def _evaluar(self, resultados: dict[str, str], perfil: dict, jobs_con_artefactos: list[str]):
        temporal = Path(tempfile.mkdtemp())
        artefactos = _crear_artefactos(temporal, jobs_con_artefactos)
        return gate.evaluar(_needs(resultados), perfil, artefactos, SHA)

    def test_todo_correcto_pasa(self) -> None:
        reporte = self._evaluar({}, PERFIL_COMPLETO, list(gate.ARTEFACTOS))
        self.assertEqual(reporte["estado"], "PASS", reporte["fallos"])
        self.assertEqual(reporte["fallos"], [])

    def test_fallo_bloquea(self) -> None:
        reporte = self._evaluar({"calidad": "failure"}, PERFIL_COMPLETO, list(gate.ARTEFACTOS))
        self.assertEqual(reporte["estado"], "FAIL")
        self.assertTrue(any("calidad" in fallo for fallo in reporte["fallos"]))

    def test_cancelacion_bloquea(self) -> None:
        reporte = self._evaluar({"seguridad": "cancelled"}, PERFIL_COMPLETO, list(gate.ARTEFACTOS))
        self.assertEqual(reporte["estado"], "FAIL")
        self.assertTrue(any("cancelled" in fallo for fallo in reporte["fallos"]))

    def test_omision_injustificada_bloquea(self) -> None:
        reporte = self._evaluar({"calidad": "skipped"}, PERFIL_COMPLETO, [])
        self.assertEqual(reporte["estado"], "FAIL")
        self.assertTrue(any("omitido injustificadamente" in fallo for fallo in reporte["fallos"]))

    def test_omision_justificada_pasa_y_se_registra(self) -> None:
        reporte = self._evaluar(
            {"calidad": "skipped", "seguridad": "skipped", "iac": "skipped", "contratos": "skipped",
             "cadena-suministro": "skipped", "sast-semgrep": "skipped", "integracion": "skipped"},
            PERFIL_SOLO_DOCS,
            [],
        )
        self.assertEqual(reporte["estado"], "PASS", reporte["fallos"])
        omitidos = {item["job"] for item in reporte["jobs_omitidos_justificados"]}
        self.assertIn("calidad", omitidos)

    def test_resultado_ausente_bloquea(self) -> None:
        needs = _needs({})
        needs.pop("iac")
        temporal = Path(tempfile.mkdtemp())
        artefactos = _crear_artefactos(temporal, list(gate.ARTEFACTOS))
        reporte = gate.evaluar(needs, PERFIL_COMPLETO, artefactos, SHA)
        self.assertEqual(reporte["estado"], "FAIL")
        self.assertTrue(any("sin resultado" in fallo for fallo in reporte["fallos"]))

    def test_resultado_desconocido_bloquea(self) -> None:
        reporte = self._evaluar({"contratos": "neutral"}, PERFIL_COMPLETO, list(gate.ARTEFACTOS))
        self.assertEqual(reporte["estado"], "FAIL")
        self.assertTrue(any("desconocido" in fallo for fallo in reporte["fallos"]))

    def test_artefacto_ausente_bloquea(self) -> None:
        reporte = self._evaluar({}, PERFIL_COMPLETO, ["calidad"])
        self.assertEqual(reporte["estado"], "FAIL")
        self.assertTrue(any("artefacto exigido" in fallo for fallo in reporte["fallos"]))

    def test_deteccion_fallida_bloquea(self) -> None:
        reporte = self._evaluar({"detectar": "failure"}, PERFIL_COMPLETO, list(gate.ARTEFACTOS))
        self.assertEqual(reporte["estado"], "FAIL")
        self.assertTrue(any("detectar" in fallo for fallo in reporte["fallos"]))

    def test_perfil_completo_exige_todos(self) -> None:
        reporte = self._evaluar(
            {job: "skipped" for job in gate.DEPENDENCIAS},
            PERFIL_COMPLETO,
            [],
        )
        self.assertEqual(reporte["estado"], "FAIL")
        self.assertEqual(len(reporte["fallos"]), len(gate.DEPENDENCIAS))

    def test_cli_devuelve_uno_ante_fallo(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            base = Path(temporal)
            (base / "needs.json").write_text(json.dumps(_needs({"calidad": "failure"})), encoding="utf-8")
            (base / "perfil.json").write_text(json.dumps(PERFIL_COMPLETO), encoding="utf-8")
            codigo = gate.main([
                "--needs", str(base / "needs.json"),
                "--perfil", str(base / "perfil.json"),
                "--artefactos", str(base / "nada"),
                "--sha", SHA,
            ])
            self.assertEqual(codigo, 1)

    def test_cli_falla_si_el_contexto_es_ilegible(self) -> None:
        self.assertEqual(
            gate.main([
                "--needs", "no-existe.json",
                "--perfil", "no-existe.json",
                "--artefactos", "nada",
                "--sha", SHA,
            ]),
            1,
        )


class HardeningReport(unittest.TestCase):
    def test_se_genera_aunque_todo_falte(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            base = Path(temporal)
            (base / "needs.json").write_text(
                json.dumps(_needs({"calidad": "failure", "seguridad": "skipped"})), encoding="utf-8"
            )
            (base / "perfil.json").write_text(json.dumps(PERFIL_COMPLETO), encoding="utf-8")
            (base / "artefactos").mkdir()
            codigo = hardening_report.main([
                "--needs", str(base / "needs.json"),
                "--perfil", str(base / "perfil.json"),
                "--artefactos", str(base / "artefactos"),
                "--sha", SHA,
                "--ref", "refs/pull/1/merge",
                "--pr", "1",
                "--salida", str(base / "reporte"),
            ])
            self.assertEqual(codigo, 0)
            markdown = (base / "reporte" / "hardening-report.md").read_text(encoding="utf-8")
            self.assertIn(SHA, markdown)
            self.assertIn("failure", markdown)
            self.assertIn("DAST", markdown)
            self.assertIn("Riesgos residuales", markdown)
            self.assertIn("NO_DISPONIBLE", markdown)

    def test_registra_el_bloqueo_de_mutacion(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            base = Path(temporal)
            (base / "needs.json").write_text(json.dumps(_needs({})), encoding="utf-8")
            (base / "perfil.json").write_text(json.dumps(PERFIL_COMPLETO), encoding="utf-8")
            artefactos = _crear_artefactos(base, ["calidad"])
            (artefactos / f"mutacion-{SHA}" / "mutacion.json").write_text(
                json.dumps({"estado": "BLOCKED_TECNICO_MUTACION", "motivos": ["pruebas_en_el_mismo_paquete"]}),
                encoding="utf-8",
            )
            reporte = hardening_report.construir(
                _needs({}), PERFIL_COMPLETO, artefactos, SHA, "refs/heads/x", ""
            )
            self.assertEqual(reporte["mutacion"]["estado"], "BLOCKED_TECNICO_MUTACION")
            self.assertFalse(reporte["mutacion"]["metricas_publicadas"])

    def test_no_declara_aws(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            artefactos = _crear_artefactos(Path(temporal), [])
            reporte = hardening_report.construir(_needs({}), PERFIL_COMPLETO, artefactos, SHA, "ref", "")
            self.assertFalse(reporte["aws_consultado"])
            self.assertEqual(reporte["dast"]["estado"], "NOT_RUN")


class Mutacion(unittest.TestCase):
    def test_no_publica_metricas_sin_condiciones(self) -> None:
        reporte = evaluar_mutacion.evaluar()
        self.assertIn(reporte["estado"], {"VIABLE", "BLOCKED_TECNICO_MUTACION"})
        self.assertFalse(reporte["metricas_publicadas"])
        if reporte["estado"] == "BLOCKED_TECNICO_MUTACION":
            self.assertTrue(reporte["motivos"])
            self.assertTrue(reporte["condiciones"])

    def test_los_paquetes_prioritarios_existen(self) -> None:
        for paquete in evaluar_mutacion.PAQUETES_PRIORITARIOS:
            self.assertTrue((RAIZ / paquete).is_dir(), paquete)


def _mutantes(estados: dict | None = None) -> list[dict]:
    """Mutantes individuales coherentes con `mutacion_go.MUTANTES`; `estados` fuerza resultados."""
    import mutacion_go

    estados = estados or {}
    salida = []
    for mid, descripcion, _buscar, _reemplazar in mutacion_go.MUTANTES:
        estado = estados.get(mid, "MUERTO")
        salida.append({
            "id": mid, "descripcion": descripcion, "estado": estado,
            "rc": 0 if estado == "SUPERVIVIENTE" else 1,
            "evidencia_fallo_de_prueba": estado == "MUERTO",
        })
    return salida


def _medicion(**cambios) -> dict:
    import hashlib

    base = {
        "objetivo": "internal/domain/money/money.go",
        "objetivo_sha256": hashlib.sha256((RAIZ / "internal/domain/money/money.go").read_bytes()).hexdigest(),
        "paquete_pruebas": "./tests/unit/domain",
        "linea_base": True,
        "mutantes": _mutantes(),
        "validos": 5,
        "muertos": 5,
        "puntuacion": 1.0,
        "umbral": 0.8,
        "supervivientes": [],
        "invalidos": [],
    }
    base.update(cambios)
    return base


class MutacionMedicionReal(unittest.TestCase):
    """La decision se basa en la medicion real de `mutacion_go.py`, sin relajar umbrales."""

    def _evaluar(self, datos) -> dict:
        with tempfile.TemporaryDirectory() as temporal:
            ruta = Path(temporal) / "medicion.json"
            if datos is not None:
                ruta.write_text(json.dumps(datos), encoding="utf-8")
            return evaluar_mutacion.evaluar_medicion(ruta)

    def test_medicion_completa_es_pass(self) -> None:
        decision = self._evaluar(_medicion())
        self.assertEqual(decision["estado"], "MUTACION_REAL_PASS")
        self.assertEqual(decision["motivos"], [])

    def test_objetivo_con_separadores_windows_se_normaliza(self) -> None:
        decision = self._evaluar(_medicion(objetivo="internal\\domain\\money\\money.go"))
        self.assertEqual(decision["estado"], "MUTACION_REAL_PASS")

    def _motivos(self, **cambios) -> list[str]:
        decision = self._evaluar(_medicion(**cambios))
        self.assertEqual(decision["estado"], "MUTACION_REAL_FAIL", decision)
        return decision["motivos"]

    def test_sin_linea_base_no_es_pass(self) -> None:
        self.assertIn("linea_base_no_verificada", self._motivos(linea_base=False))

    def test_sin_mutantes_individuales_no_es_pass(self) -> None:
        self.assertIn("mutantes_individuales_ausentes", self._motivos(mutantes=[]))

    def test_identificadores_duplicados_o_desconocidos_no_son_pass(self) -> None:
        duplicado = _mutantes()
        duplicado[1]["id"] = "M1"
        self.assertIn("identificadores_de_mutantes_incoherentes", self._motivos(mutantes=duplicado))
        ajeno = _mutantes()
        ajeno[0]["id"] = "M99"
        self.assertIn("identificadores_de_mutantes_incoherentes", self._motivos(mutantes=ajeno))
        self.assertIn("identificadores_de_mutantes_incoherentes", self._motivos(mutantes=_mutantes()[:4]))

    def test_totales_agregados_contradictorios_no_son_pass(self) -> None:
        motivos = self._motivos(validos=5, muertos=5, mutantes=_mutantes({"M3": "SUPERVIVIENTE"}))
        self.assertIn("totales_incoherentes_con_los_mutantes", motivos)
        self.assertIn("puntuacion_incoherente_con_los_mutantes", motivos)
        self.assertIn("listas_incoherentes_con_los_mutantes", motivos)

    def test_puntuacion_inflada_no_es_pass(self) -> None:
        motivos = self._motivos(mutantes=_mutantes({"M2": "SUPERVIVIENTE"}), validos=5, muertos=4, puntuacion=1.0,
                                supervivientes=["M2"])
        self.assertIn("puntuacion_incoherente_con_los_mutantes", motivos)

    def test_error_de_infraestructura_no_cuenta_como_eliminado(self) -> None:
        motivos = self._motivos(mutantes=_mutantes({"M4": "ERROR_INFRA"}), validos=4, muertos=4, puntuacion=1.0,
                                invalidos=["M4"])
        self.assertIn("error_de_infraestructura_no_cuenta_como_eliminado", motivos)
        self.assertIn("mutantes_validos_insuficientes", motivos)

    def test_muerto_sin_evidencia_de_fallo_de_prueba_no_es_pass(self) -> None:
        sin = _mutantes()
        sin[2]["evidencia_fallo_de_prueba"] = False
        self.assertIn("mutante_muerto_sin_evidencia_de_fallo_de_prueba", self._motivos(mutantes=sin))
        rc0 = _mutantes()
        rc0[2]["rc"] = 0
        self.assertIn("mutante_muerto_sin_evidencia_de_fallo_de_prueba", self._motivos(mutantes=rc0))

    def test_hash_del_codigo_evaluado_debe_coincidir(self) -> None:
        self.assertIn("objetivo_sha256_no_coincide_con_el_codigo_evaluado", self._motivos(objetivo_sha256="0" * 64))

    def test_cli_falla_con_exit_1_si_no_hay_pass(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            base = Path(temporal)
            (base / "m.json").write_text(json.dumps(_medicion(umbral=0.5)), encoding="utf-8")
            self.assertEqual(1, evaluar_mutacion.main(["--medicion", str(base / "m.json"), "--json", str(base / "o.json")]))
            self.assertEqual("MUTACION_REAL_FAIL", json.loads((base / "o.json").read_text(encoding="utf-8"))["estado"])
            self.assertEqual(1, evaluar_mutacion.main(["--medicion", str(base / "no-existe.json"), "--json", str(base / "o2.json")]))
            self.assertEqual("BLOCKED_TECNICO_MUTACION", json.loads((base / "o2.json").read_text(encoding="utf-8"))["estado"])

    def test_medicion_ausente_queda_bloqueada_no_pass(self) -> None:
        decision = self._evaluar(None)
        self.assertEqual(decision["estado"], "BLOCKED_TECNICO_MUTACION")

    def test_superviviente_falla(self) -> None:
        decision = self._evaluar(_medicion(muertos=4, puntuacion=0.8, supervivientes=["M3"]))
        self.assertEqual(decision["estado"], "MUTACION_REAL_FAIL")
        self.assertIn("mutantes_supervivientes", decision["motivos"])

    def test_umbral_rebajado_se_rechaza(self) -> None:
        decision = self._evaluar(_medicion(umbral=0.5))
        self.assertEqual(decision["estado"], "MUTACION_REAL_FAIL")
        self.assertIn("umbral_inferior_al_minimo", decision["motivos"])

    def test_pocos_mutantes_validos_se_rechaza(self) -> None:
        decision = self._evaluar(_medicion(validos=3, muertos=3))
        self.assertEqual(decision["estado"], "MUTACION_REAL_FAIL")
        self.assertIn("mutantes_validos_insuficientes", decision["motivos"])

    def test_mutantes_invalidos_se_rechazan(self) -> None:
        decision = self._evaluar(_medicion(invalidos=["M2"]))
        self.assertEqual(decision["estado"], "MUTACION_REAL_FAIL")
        self.assertIn("mutantes_invalidos", decision["motivos"])

    def test_objetivo_distinto_se_rechaza(self) -> None:
        decision = self._evaluar(_medicion(objetivo="internal/domain/otro.go"))
        self.assertEqual(decision["estado"], "MUTACION_REAL_FAIL")
        self.assertIn("objetivo_inesperado_o_inexistente", decision["motivos"])

    def test_puntuacion_baja_se_rechaza(self) -> None:
        decision = self._evaluar(_medicion(muertos=3, puntuacion=0.6))
        self.assertEqual(decision["estado"], "MUTACION_REAL_FAIL")
        self.assertIn("puntuacion_inferior_al_umbral", decision["motivos"])

    def test_cli_con_medicion_publica_alcance_y_conserva_la_via_alternativa(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            base = Path(temporal)
            (base / "m.json").write_text(json.dumps(_medicion()), encoding="utf-8")
            codigo = evaluar_mutacion.main(["--medicion", str(base / "m.json"), "--json", str(base / "out.json")])
            self.assertEqual(codigo, 0)
            salida = json.loads((base / "out.json").read_text(encoding="utf-8"))
            self.assertEqual(salida["estado"], "MUTACION_REAL_PASS")
            self.assertTrue(salida["metricas_publicadas"])
            self.assertIn("evaluacion_go_mutesting", salida)
            self.assertIn("NO se mutan", salida["alcance"])

    def test_hardening_reporta_la_medicion_y_su_alcance(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            base = Path(temporal)
            artefactos = _crear_artefactos(base, ["calidad"])
            salida = {"estado": "MUTACION_REAL_PASS", "motivos": [], "medicion": _medicion(),
                      "metricas_publicadas": True, "alcance": "solo money.go; los demas NO se mutan"}
            (artefactos / f"mutacion-{SHA}" / "mutacion.json").write_text(json.dumps(salida), encoding="utf-8")
            reporte = hardening_report.construir(_needs({}), PERFIL_COMPLETO, artefactos, SHA, "refs/heads/x", "")
            self.assertEqual(reporte["mutacion"]["estado"], "MUTACION_REAL_PASS")
            self.assertEqual(reporte["mutacion"]["medicion"]["muertos"], 5)
            self.assertTrue(any("solo sobre internal/domain/money/money.go" in r for r in reporte["riesgos_residuales"]))
            self.assertFalse(any("BLOCKED_TECNICO_MUTACION" in r for r in reporte["riesgos_residuales"]))


class ReglasSemgrep(unittest.TestCase):
    def test_fixture_valido_pasa(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            ruta = Path(temporal) / "semgrep.json"
            ruta.write_text(
                json.dumps({
                    "results": [
                        {"check_id": "herramientas.semgrep.nexum-tls-skip-verify", "path": "herramientas/semgrep/fixtures/inseguro/main.go"},
                        {"check_id": "herramientas.semgrep.nexum-hash-debil-md5", "path": "herramientas/semgrep/fixtures/inseguro/main.go"},
                        {"check_id": "herramientas.semgrep.nexum-hash-debil-sha1", "path": "herramientas/semgrep/fixtures/inseguro/main.go"},
                        {"check_id": "herramientas.semgrep.nexum-http-cliente-sin-timeout", "path": "herramientas/semgrep/fixtures/inseguro/main.go"},
                    ]
                }),
                encoding="utf-8",
            )
            correcto, problemas = fixture_semgrep.verificar(ruta, 1)
            self.assertTrue(correcto, problemas)

    def test_sin_hallazgos_falla(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            ruta = Path(temporal) / "semgrep.json"
            ruta.write_text(json.dumps({"results": []}), encoding="utf-8")
            correcto, _ = fixture_semgrep.verificar(ruta, 1)
            self.assertFalse(correcto)

    def test_codigo_cero_falla(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            ruta = Path(temporal) / "semgrep.json"
            ruta.write_text(json.dumps({"results": []}), encoding="utf-8")
            correcto, problemas = fixture_semgrep.verificar(ruta, 0)
            self.assertFalse(correcto)
            self.assertTrue(any("codigo de salida" in problema for problema in problemas))

    def test_regla_ausente_falla(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            ruta = Path(temporal) / "semgrep.json"
            ruta.write_text(
                json.dumps({"results": [
                    {"check_id": "x.nexum-tls-skip-verify", "path": "herramientas/semgrep/fixtures/inseguro/main.go"}
                ]}),
                encoding="utf-8",
            )
            correcto, problemas = fixture_semgrep.verificar(ruta, 1)
            self.assertFalse(correcto)
            self.assertTrue(any("no detectaron" in problema for problema in problemas))

    def test_fixture_python_valido_pasa(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            ruta = Path(temporal) / "semgrep-python.json"
            ruta.write_text(
                json.dumps({
                    "results": [
                        {"check_id": "nexum.nexum-python-subprocess-shell", "path": "herramientas/semgrep/fixtures-python/inseguro.py"},
                        {"check_id": "nexum.nexum-python-eval-exec", "path": "herramientas/semgrep/fixtures-python/inseguro.py"},
                        {"check_id": "nexum.nexum-python-yaml-loader-inseguro", "path": "herramientas/semgrep/fixtures-python/inseguro.py"},
                        {"check_id": "nexum.nexum-python-requests-sin-timeout", "path": "herramientas/semgrep/fixtures-python/inseguro.py"},
                    ]
                }),
                encoding="utf-8",
            )
            correcto, problemas = fixture_semgrep.verificar(ruta, 1)
            self.assertTrue(correcto, problemas)
            correcto, problemas = fixture_semgrep.verificar(ruta, 1, "python")
            self.assertTrue(correcto, problemas)

    def test_fixture_python_infiere_lenguaje(self) -> None:
        self.assertEqual(
            fixture_semgrep.inferir_lenguaje(
                ["herramientas/semgrep/fixtures-python/inseguro.py"]
            ),
            "python",
        )
        self.assertEqual(
            fixture_semgrep.inferir_lenguaje(["herramientas/semgrep/fixtures/inseguro/main.go"]),
            "go",
        )
        self.assertIsNone(fixture_semgrep.inferir_lenguaje(["a.py", "b.go"]))

    def test_fixture_python_con_reglas_go_falla(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            ruta = Path(temporal) / "semgrep-python.json"
            ruta.write_text(
                json.dumps({"results": [
                    {"check_id": "x.nexum-python-subprocess-shell", "path": "herramientas/semgrep/fixtures-python/inseguro.py"}
                ]}),
                encoding="utf-8",
            )
            correcto, problemas = fixture_semgrep.verificar(ruta, 1, "go")
            self.assertFalse(correcto)
            self.assertTrue(any("fixture esperado" in problema for problema in problemas))
            self.assertTrue(any("no detectaron" in problema for problema in problemas))

    def test_fixture_python_incompleto_falla(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            ruta = Path(temporal) / "semgrep.json"
            ruta.write_text(
                json.dumps({
                    "results": [
                        {"check_id": "nexum.nexum-python-subprocess-shell", "path": "herramientas/semgrep/fixtures-python/inseguro.py"},
                    ]
                }),
                encoding="utf-8",
            )
            correcto, problemas = fixture_semgrep.verificar(ruta, 1, "python")
            self.assertFalse(correcto)
            self.assertTrue(any("no detectaron" in problema for problema in problemas))

    def test_fixture_python_con_extension_ajena_falla(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            ruta = Path(temporal) / "semgrep.json"
            resultados = [
                {"check_id": f"nexum.{regla}", "path": "herramientas/semgrep/fixtures-python/inseguro.py"}
                for regla in fixture_semgrep.REGLAS_POR_LENGUAJE["python"]
            ]
            resultados.append(
                {"check_id": "nexum.nexum-python-eval-exec", "path": "herramientas/semgrep/fixtures/inseguro/main.go"}
            )
            ruta.write_text(json.dumps({"results": resultados}), encoding="utf-8")
            correcto, problemas = fixture_semgrep.verificar(ruta, 1, "python")
            self.assertFalse(correcto)
            self.assertTrue(any("extensiones" in problema for problema in problemas))


if __name__ == "__main__":
    unittest.main()
