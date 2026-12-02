"""Clasificacion estricta de mutantes (Q3): solo un fallo de prueba real cuenta como eliminado."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ / "herramientas"))

import mutacion_go  # noqa: E402


class Clasificar(unittest.TestCase):
    def test_pruebas_que_pasan_es_superviviente(self) -> None:
        self.assertEqual("SUPERVIVIENTE", mutacion_go.clasificar(0, "ok"))

    def test_fallo_de_prueba_real_es_muerto(self) -> None:
        salida = "--- FAIL: TestAdd (0.00s)\nFAIL\nFAIL\tgithub.com/x/y\t0.1s"
        self.assertEqual("MUERTO", mutacion_go.clasificar(1, salida))

    def test_error_de_compilacion_es_invalido_no_muerto(self) -> None:
        self.assertEqual("INVALIDO", mutacion_go.clasificar(1, "FAIL\tpkg [build failed]\nundefined: x"))
        self.assertEqual("INVALIDO", mutacion_go.clasificar(1, "syntax error: unexpected }"))

    def test_fallo_de_prueba_con_texto_de_compilacion_en_la_salida_es_muerto(self) -> None:
        # El paquete compilo (hay `--- FAIL:`): mencionar `invalid`/`undefined` en un panic no lo invalida.
        salida = "--- FAIL: TestX (0.01s)\n    msg: undefined: algo\nFAIL\tpkg"
        self.assertEqual("MUERTO", mutacion_go.clasificar(1, salida))

    def test_timeout_no_es_muerto_aunque_aparezca_un_fail(self) -> None:
        salida = "panic: test timed out after 10m0s\n--- FAIL: TestLento (running)\nFAIL"
        self.assertEqual("ERROR_INFRA", mutacion_go.clasificar(1, salida))

    def test_marcas_de_infraestructura_no_son_muerto(self) -> None:
        for salida in (
            "INFRA: timeout de ejecucion (test timed out)",
            "FAIL pkg [setup failed]\n--- FAIL: X",
            "signal: killed",
            "no required module provides package",
            "dial tcp: i/o timeout",
        ):
            self.assertEqual("ERROR_INFRA", mutacion_go.clasificar(1, salida), salida)

    def test_rc_distinto_de_cero_sin_fallo_de_prueba_no_cuenta(self) -> None:
        self.assertEqual("ERROR_INFRA", mutacion_go.clasificar(2, "algo raro sin marcas de prueba"))
        self.assertEqual("ERROR_INFRA", mutacion_go.clasificar(-1, ""))


class Ejecutar(unittest.TestCase):
    def test_timeout_se_convierte_en_marca_de_infraestructura(self) -> None:
        import subprocess

        with mock.patch("subprocess.run", side_effect=subprocess.TimeoutExpired(cmd="go", timeout=1)):
            rc, salida = mutacion_go.ejecutar_pruebas(None)
        self.assertNotEqual(0, rc)
        self.assertEqual("ERROR_INFRA", mutacion_go.clasificar(rc, salida))

    def test_go_ausente_se_convierte_en_marca_de_infraestructura(self) -> None:
        with mock.patch("subprocess.run", side_effect=FileNotFoundError("go")):
            rc, salida = mutacion_go.ejecutar_pruebas(None)
        self.assertEqual("ERROR_INFRA", mutacion_go.clasificar(rc, salida))


class LineaBase(unittest.TestCase):
    def test_linea_base_fallida_aborta_con_codigo_2_y_no_puntua(self) -> None:
        with mock.patch.object(mutacion_go, "ejecutar_pruebas", return_value=(1, "--- FAIL: TestRoto")):
            codigo = mutacion_go.main([])
        self.assertEqual(2, codigo)

    def test_todos_los_mutantes_muertos_con_linea_base_sana_devuelve_0(self) -> None:
        def falso(overlay):
            return (0, "ok") if overlay is None else (1, "--- FAIL: TestX\nFAIL")

        with mock.patch.object(mutacion_go, "ejecutar_pruebas", side_effect=falso):
            self.assertEqual(0, mutacion_go.main([]))

    def test_un_error_de_infraestructura_hace_fallar_el_mutante_no_lo_cuenta(self) -> None:
        def falso(overlay):
            return (0, "ok") if overlay is None else (1, "signal: killed")

        with mock.patch.object(mutacion_go, "ejecutar_pruebas", side_effect=falso):
            self.assertEqual(1, mutacion_go.main([]))


if __name__ == "__main__":
    unittest.main()
