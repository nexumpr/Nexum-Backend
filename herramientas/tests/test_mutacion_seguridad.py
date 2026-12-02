"""Perfil `seguridad` de la mutacion (Q3 ampliado): catalogo, clasificacion estricta y evaluador.

Sin Go ni AWS: `go test` se sustituye por dobles. Comprueba rigor, no resultados de CI:
un error de compilacion no cuenta como muerto, solo cuentan mutantes alcanzables, los
equivalentes exigen justificacion y la evaluacion falla cerrada ante cualquier incoherencia.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ / "herramientas"))

import evaluar_mutacion  # noqa: E402
import mutacion_go  # noqa: E402


def _objetivo_falso(mutantes, archivo="internal/domain/money/money.go"):
    return {"paquete": "internal/domain/money", "archivo": archivo, "pruebas": ["./tests/unit/domain"], "mutantes": mutantes}


class Catalogo(unittest.TestCase):
    """El catalogo debe poder aplicarse al codigo real: sin `NO_APLICADO` silencioso en CI."""

    def test_todos_los_mutantes_son_unicos_y_aplicables_al_codigo_actual(self) -> None:
        objetivos = mutacion_go.objetivos_seguridad()
        self.assertGreaterEqual(len(objetivos), 10)
        archivos = [o["archivo"] for o in objetivos]
        self.assertEqual(len(archivos), len(set(archivos)), "archivo repetido en el catalogo")
        for objetivo in objetivos:
            ruta = RAIZ / objetivo["archivo"]
            self.assertTrue(ruta.is_file(), objetivo["archivo"])
            original = ruta.read_text(encoding="utf-8")
            ids = [m[0] for m in objetivo["mutantes"]]
            self.assertEqual(len(ids), len(set(ids)), f"id repetido en {objetivo['archivo']}")
            for mutante in objetivo["mutantes"]:
                mid, desc, buscar, reemplazar, opciones = mutacion_go._desempaquetar(mutante)
                with self.subTest(archivo=objetivo["archivo"], mutante=mid):
                    self.assertTrue(desc.strip())
                    self.assertNotEqual(buscar, reemplazar, "mutante identico al original")
                    self.assertIsNotNone(
                        mutacion_go.localizar(original, buscar, reemplazar, opciones.get("occ")),
                        "el patron no existe o es ambiguo en el archivo",
                    )
                    if "eq" in opciones:
                        self.assertGreater(len(opciones["eq"].strip()), 20, "equivalente sin justificacion")

    def test_cubre_las_areas_de_seguridad_exigidas(self) -> None:
        archivos = {o["archivo"] for o in mutacion_go.objetivos_seguridad()}
        for esperado in (
            "internal/infrastructure/security/hasher.go",
            "internal/infrastructure/security/token.go",
            "internal/transport/http/middleware/auth.go",
            "internal/application/identity/refresh.go",
            "internal/application/identity/session_revoke.go",
            "internal/adapters/dynamo/logout_store.go",
            "internal/application/movements/movements.go",
            "internal/domain/money/money.go",
            "internal/infrastructure/cache/rate_limiter.go",
        ):
            self.assertIn(esperado, archivos)

    def test_el_perfil_rapido_conserva_los_cinco_mutantes_de_money(self) -> None:
        self.assertEqual(["M1", "M2", "M3", "M4", "M5"], [m[0] for m in mutacion_go.MUTANTES])


class Localizar(unittest.TestCase):
    def test_mutante_unico_devuelve_texto_y_linea(self) -> None:
        texto, linea = mutacion_go.localizar("a\nif x > 1 {\nb\n", "if x > 1 {", "if x >= 1 {", None)
        self.assertEqual("a\nif x >= 1 {\nb\n", texto)
        self.assertEqual(2, linea)

    def test_ambiguo_sin_occ_no_se_aplica(self) -> None:
        self.assertIsNone(mutacion_go.localizar("x\nx\n", "x", "y", None))

    def test_occ_elige_la_enesima_aparicion(self) -> None:
        texto, linea = mutacion_go.localizar("x\nx\n", "x", "y", 2)
        self.assertEqual("x\ny\n", texto)
        self.assertEqual(2, linea)
        self.assertIsNone(mutacion_go.localizar("x\nx\n", "x", "y", 3))

    def test_linea_multilinea_es_la_de_la_primera_diferencia(self) -> None:
        original = "func f() {\n\treturn a\n}\n"
        _texto, linea = mutacion_go.localizar(original, "func f() {\n\treturn a", "func f() {\n\treturn a + 1", None)
        self.assertEqual(2, linea)

    def test_inexistente_no_se_aplica(self) -> None:
        self.assertIsNone(mutacion_go.localizar("abc", "zzz", "y", None))


class EjecutarMutante(unittest.TestCase):
    def _ejecutar(self, rc_salida, cubiertas, mutante, original="uno\ndos\ntres\n"):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            mutacion_go, "ejecutar_pruebas", return_value=rc_salida
        ) as ejecutar:
            resultado = mutacion_go._ejecutar_mutante(_objetivo_falso([mutante]), mutante, original, cubiertas, Path(tmp))
        return resultado, ejecutar

    def test_error_de_compilacion_es_invalido_y_no_cuenta_como_muerto(self) -> None:
        resultado, _ = self._ejecutar((1, "FAIL pkg [build failed]\nundefined: x"), {2}, ("X1", "d", "dos", "DOS"))
        self.assertEqual("INVALIDO", resultado["estado"])
        self.assertEqual(0, mutacion_go._resumen([resultado])["muertos"])
        self.assertEqual(["X1"], mutacion_go._resumen([resultado])["invalidos"])

    def test_linea_no_alcanzable_no_ejecuta_pruebas_ni_cuenta(self) -> None:
        resultado, ejecutar = self._ejecutar((0, "ok"), {1, 3}, ("X1", "d", "dos", "DOS"))
        self.assertEqual("NO_ALCANZABLE", resultado["estado"])
        ejecutar.assert_not_called()
        resumen = mutacion_go._resumen([resultado])
        self.assertEqual(0, resumen["validos"])
        self.assertEqual(["X1"], resumen["no_alcanzables"])

    def test_patron_inexistente_es_no_aplicado_e_invalida(self) -> None:
        resultado, _ = self._ejecutar((0, "ok"), {1, 2, 3}, ("X1", "d", "nada", "otro"))
        self.assertEqual("NO_APLICADO", resultado["estado"])
        self.assertEqual(["X1"], mutacion_go._resumen([resultado])["invalidos"])

    def test_fallo_de_prueba_real_es_muerto_con_evidencia(self) -> None:
        resultado, _ = self._ejecutar((1, "--- FAIL: TestX\nFAIL"), {2}, ("X1", "d", "dos", "DOS"))
        self.assertEqual("MUERTO", resultado["estado"])
        self.assertTrue(resultado["evidencia_fallo_de_prueba"])

    def test_superviviente_sin_justificacion_sigue_siendo_superviviente(self) -> None:
        resultado, _ = self._ejecutar((0, "ok"), {2}, ("X1", "d", "dos", "DOS"))
        self.assertEqual("SUPERVIVIENTE", resultado["estado"])
        self.assertEqual(["X1"], mutacion_go._resumen([resultado])["supervivientes"])

    def test_equivalente_declarado_que_sobrevive_se_excluye_del_denominador(self) -> None:
        resultado, _ = self._ejecutar((0, "ok"), {2}, ("X1", "d", "dos", "DOS", {"eq": "justificacion suficientemente larga"}))
        self.assertEqual("EQUIVALENTE", resultado["estado"])
        resumen = mutacion_go._resumen([resultado])
        self.assertEqual(0, resumen["validos"])
        self.assertEqual(["X1"], resumen["equivalentes"])
        self.assertEqual([], resumen["supervivientes"])

    def test_equivalente_declarado_que_una_prueba_mata_cuenta_como_muerto(self) -> None:
        resultado, _ = self._ejecutar((1, "--- FAIL: T"), {2}, ("X1", "d", "dos", "DOS", {"eq": "justificacion suficientemente larga"}))
        self.assertEqual("MUERTO", resultado["estado"])
        self.assertIn("nota", resultado)

    def test_error_de_infraestructura_no_cuenta_y_falla_cerrado(self) -> None:
        resultado, _ = self._ejecutar((-9, "INFRA: timeout de ejecucion (test timed out)"), {2}, ("X1", "d", "dos", "DOS"))
        self.assertEqual("ERROR_INFRA", resultado["estado"])
        self.assertEqual(["X1"], mutacion_go._resumen([resultado])["invalidos"])

    def test_el_mutante_no_toca_el_archivo_original(self) -> None:
        # El overlay apunta a una copia temporal: el original no se escribe nunca.
        with tempfile.TemporaryDirectory() as tmp:
            objetivo = _objetivo_falso([("X1", "d", "dos", "DOS")])
            with mock.patch.object(mutacion_go, "ejecutar_pruebas", return_value=(1, "--- FAIL: T")) as ejecutar:
                mutacion_go._ejecutar_mutante(objetivo, objetivo["mutantes"][0], "uno\ndos\n", {2}, Path(tmp))
            overlay = ejecutar.call_args.args[0]
            reemplazo = json.loads(Path(overlay).read_text(encoding="utf-8"))["Replace"]
            (destino,) = reemplazo.values()
            self.assertNotEqual(str(RAIZ / objetivo["archivo"]), destino)
            self.assertEqual("uno\nDOS\n", Path(destino).read_text(encoding="utf-8"))


class MainSeguridad(unittest.TestCase):
    def _args(self, salida):
        return argparse.Namespace(umbral=0.8, json_out=str(salida), perfil="seguridad", paralelo=1, solo="money.go")

    def _correr(self, rc_mutante, rc_cobertura=0):
        with tempfile.TemporaryDirectory() as tmp:
            salida = Path(tmp) / "s.json"
            cubiertas = set(range(1, 400))
            with mock.patch.object(mutacion_go, "lineas_cubiertas", return_value=(rc_cobertura, "", cubiertas)), mock.patch.object(
                mutacion_go, "ejecutar_pruebas", return_value=rc_mutante
            ):
                codigo = mutacion_go.main_seguridad(self._args(salida))
            informe = json.loads(salida.read_text(encoding="utf-8")) if salida.exists() else None
        return codigo, informe

    def test_todos_muertos_devuelve_0_y_publica_por_paquete(self) -> None:
        codigo, informe = self._correr((1, "--- FAIL: T\nFAIL"))
        self.assertEqual(0, codigo)
        entrada = informe["paquetes"][0]
        self.assertEqual("internal/domain/money", entrada["paquete"])
        self.assertEqual("internal/domain/money/money.go", entrada["archivo"])
        self.assertEqual(entrada["validos"], entrada["muertos"])
        self.assertEqual(1.0, informe["puntuacion"])
        self.assertIn("internal/domain/money", informe["resumen_por_paquete"])
        self.assertTrue(entrada["objetivo_intacto"])

    def test_cualquier_superviviente_devuelve_1(self) -> None:
        codigo, informe = self._correr((0, "ok"))
        self.assertEqual(1, codigo)
        self.assertGreater(informe["supervivientes"], 0)

    def test_linea_base_fallida_devuelve_2_y_no_puntua(self) -> None:
        codigo, informe = self._correr((1, "--- FAIL: T"), rc_cobertura=1)
        self.assertEqual(2, codigo)
        self.assertFalse(informe["paquetes"][0]["linea_base"])
        self.assertEqual(0, informe["validos"])

    def test_error_de_compilacion_hace_fallar_y_no_cuenta_como_muerto(self) -> None:
        codigo, informe = self._correr((1, "FAIL pkg [build failed]\nundefined: x"))
        self.assertEqual(1, codigo)
        self.assertEqual(0, informe["muertos"])
        self.assertGreater(informe["invalidos"], 0)


def _medicion_sintetica(muertos_todos=True):
    """Medicion sintetica coherente con el catalogo y los hashes del codigo actual."""
    paquetes = []
    for objetivo in mutacion_go.objetivos_seguridad():
        mutantes = []
        for mutante in objetivo["mutantes"]:
            mid, desc, _b, _r, opciones = mutacion_go._desempaquetar(mutante)
            entrada = {"id": mid, "descripcion": desc, "linea": 1}
            if "eq" in opciones:
                entrada.update(estado="EQUIVALENTE", rc=0, justificacion_equivalente=opciones["eq"])
            elif muertos_todos:
                entrada.update(estado="MUERTO", rc=1, evidencia_fallo_de_prueba=True)
            else:
                entrada.update(estado="SUPERVIVIENTE", rc=0, evidencia_fallo_de_prueba=False)
            mutantes.append(entrada)
        resumen = mutacion_go._resumen(mutantes)
        paquetes.append(
            {
                "paquete": objetivo["paquete"],
                "archivo": objetivo["archivo"],
                "pruebas": objetivo["pruebas"],
                "objetivo_sha256": hashlib.sha256((RAIZ / objetivo["archivo"]).read_bytes()).hexdigest(),
                "objetivo_intacto": True,
                "linea_base": True,
                "mutantes": mutantes,
                **resumen,
            }
        )
    validos = sum(p["validos"] for p in paquetes)
    muertos = sum(p["muertos"] for p in paquetes)
    return {
        "perfil": "seguridad",
        "umbral": 0.8,
        "paquetes": paquetes,
        "resumen_por_paquete": {},
        "validos": validos,
        "muertos": muertos,
        "puntuacion": round(muertos / validos, 4) if validos else 0.0,
        "equivalentes": sum(len(p["equivalentes"]) for p in paquetes),
    }


class EvaluarSeguridad(unittest.TestCase):
    def _evaluar(self, datos):
        with tempfile.TemporaryDirectory() as tmp:
            ruta = Path(tmp) / "m.json"
            ruta.write_text(json.dumps(datos), encoding="utf-8")
            return evaluar_mutacion.evaluar_medicion_seguridad(ruta)

    def test_medicion_completa_y_coherente_es_pass(self) -> None:
        decision = self._evaluar(_medicion_sintetica())
        self.assertEqual("MUTACION_SEGURIDAD_PASS", decision["estado"], decision["motivos"])
        self.assertIn("no_evaluado", decision["medicion"])

    def test_ausente_o_ilegible_bloquea(self) -> None:
        decision = evaluar_mutacion.evaluar_medicion_seguridad(Path("no-existe-seguridad.json"))
        self.assertEqual("BLOCKED_TECNICO_MUTACION", decision["estado"])

    def test_perfil_incorrecto_bloquea(self) -> None:
        datos = _medicion_sintetica()
        datos["perfil"] = "rapido"
        self.assertEqual("BLOCKED_TECNICO_MUTACION", self._evaluar(datos)["estado"])

    def test_un_superviviente_falla(self) -> None:
        datos = _medicion_sintetica()
        entrada = datos["paquetes"][1]
        mutante = next(m for m in entrada["mutantes"] if m["estado"] == "MUERTO")
        mutante.update(estado="SUPERVIVIENTE", rc=0, evidencia_fallo_de_prueba=False)
        resumen = mutacion_go._resumen(entrada["mutantes"])
        entrada.update(resumen)
        datos["validos"] = sum(p["validos"] for p in datos["paquetes"])
        datos["muertos"] = sum(p["muertos"] for p in datos["paquetes"])
        datos["puntuacion"] = round(datos["muertos"] / datos["validos"], 4)
        decision = self._evaluar(datos)
        self.assertEqual("MUTACION_SEGURIDAD_FAIL", decision["estado"])
        self.assertTrue(any("mutantes_supervivientes" in m for m in decision["motivos"]))

    def test_objetivo_ausente_del_informe_falla(self) -> None:
        datos = _medicion_sintetica()
        datos["paquetes"].pop()
        decision = self._evaluar(datos)
        self.assertIn("objetivos_incoherentes_con_el_catalogo", decision["motivos"])

    def test_hash_distinto_del_codigo_actual_falla(self) -> None:
        datos = _medicion_sintetica()
        datos["paquetes"][0]["objetivo_sha256"] = "0" * 64
        decision = self._evaluar(datos)
        self.assertTrue(any("objetivo_sha256_no_coincide" in m for m in decision["motivos"]))

    def test_equivalente_sin_justificacion_del_catalogo_falla(self) -> None:
        datos = _medicion_sintetica()
        for entrada in datos["paquetes"]:
            for mutante in entrada["mutantes"]:
                if mutante["estado"] == "EQUIVALENTE":
                    mutante["justificacion_equivalente"] = "inventada"
        decision = self._evaluar(datos)
        self.assertTrue(any("equivalente_sin_justificacion" in m for m in decision["motivos"]))

    def test_un_superviviente_no_puede_pasar_por_equivalente_no_declarado(self) -> None:
        datos = _medicion_sintetica()
        entrada = datos["paquetes"][0]
        entrada["mutantes"][0].update(estado="EQUIVALENTE", justificacion_equivalente="x" * 40)
        decision = self._evaluar(datos)
        self.assertEqual("MUTACION_SEGURIDAD_FAIL", decision["estado"])

    def test_no_alcanzable_invalido_o_infra_fallan(self) -> None:
        for estado in ("NO_ALCANZABLE", "INVALIDO", "ERROR_INFRA", "NO_APLICADO"):
            with self.subTest(estado=estado):
                datos = _medicion_sintetica()
                entrada = datos["paquetes"][0]
                entrada["mutantes"][0].update(estado=estado, rc=1, evidencia_fallo_de_prueba=False)
                decision = self._evaluar(datos)
                self.assertEqual("MUTACION_SEGURIDAD_FAIL", decision["estado"])

    def test_umbral_inferior_al_minimo_falla(self) -> None:
        datos = _medicion_sintetica()
        datos["umbral"] = 0.5
        self.assertIn("umbral_inferior_al_minimo", self._evaluar(datos)["motivos"])

    def test_muertos_sin_evidencia_de_fallo_de_prueba_falla(self) -> None:
        datos = _medicion_sintetica()
        datos["paquetes"][0]["mutantes"][0].update(evidencia_fallo_de_prueba=False)
        decision = self._evaluar(datos)
        self.assertTrue(any("muerto_sin_evidencia" in m for m in decision["motivos"]))

    def test_codigo_modificado_durante_la_medicion_falla(self) -> None:
        datos = _medicion_sintetica()
        datos["paquetes"][0]["objetivo_intacto"] = False
        decision = self._evaluar(datos)
        self.assertTrue(any("objetivo_modificado" in m for m in decision["motivos"]))

    def test_main_devuelve_1_si_la_seguridad_no_pasa_y_publica_el_alcance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "s.json").write_text(json.dumps(_medicion_sintetica(muertos_todos=False)), encoding="utf-8")
            codigo = evaluar_mutacion.main(["--medicion-seguridad", str(base / "s.json"), "--json", str(base / "o.json")])
            reporte = json.loads((base / "o.json").read_text(encoding="utf-8"))
        self.assertEqual(1, codigo)
        self.assertIn("No evaluado", reporte["alcance_seguridad"])
        self.assertEqual("MUTACION_SEGURIDAD_FAIL", reporte["seguridad"]["estado"])

    def test_main_devuelve_0_si_la_seguridad_pasa(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "s.json").write_text(json.dumps(_medicion_sintetica()), encoding="utf-8")
            codigo = evaluar_mutacion.main(["--medicion-seguridad", str(base / "s.json"), "--json", str(base / "o.json")])
        self.assertEqual(0, codigo)


if __name__ == "__main__":
    unittest.main()
