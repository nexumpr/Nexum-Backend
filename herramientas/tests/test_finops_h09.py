"""Pruebas de la proyección FinOps H09 con valores calculados a mano."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ / "herramientas"))

import proyeccion_finops_h09 as fin  # noqa: E402


class Base(unittest.TestCase):
    def test_default_calculado_a_mano(self) -> None:
        r = fin.evaluar()
        # 117.008736 - 3.03 * 19 = 59.438736
        self.assertEqual(r["nivel"], "OK")
        self.assertEqual(r["dias_calendario_hasta_horizonte"], 19)
        self.assertEqual(r["consumo_proyectado_usd"], "57.570000")
        self.assertEqual(r["restante_proyectado_usd"], "59.438736")
        self.assertEqual(r["restante_con_incremental_usd"], "49.438736")
        self.assertEqual(r["colchon_sobre_reserva_usd"], "34.438736")
        self.assertEqual(r["colchon_con_incremental_usd"], "24.438736")
        # 92.008736 / 3.03 = 30.365919... ; 117.008736 / 3.03 = 38.616744...
        self.assertEqual(r["dias_hasta_reserva"], "30.365919")
        self.assertEqual(r["dias_hasta_cero"], "38.616745")
        self.assertEqual(r["fecha_agotamiento_reserva"], "2026-12-29T13:49:55Z")
        self.assertEqual(r["fecha_agotamiento_credito"], "2027-01-06T19:51:07Z")
        self.assertFalse(r["bloquea_gasto_incremental"])
        self.assertFalse(r["autoriza_ejecucion_real"])
        self.assertFalse(r["aws_consultado"])

    def test_partidas_pendientes_no_se_suman(self) -> None:
        r = fin.evaluar()
        self.assertEqual(len(r["partidas_pendientes"]), 5)
        nombres = {p["nombre"] for p in r["partidas_pendientes"]}
        self.assertIn("SNS + CMK de alertas (RFC-007)", nombres)
        self.assertIn("WAF de CloudFront", nombres)
        self.assertIn("Restauracion PITR del drill", nombres)
        self.assertIn("Capacidad transitoria del instance refresh", nombres)
        for partida in r["partidas_pendientes"]:
            self.assertIsNone(partida["monto_usd"])
            self.assertFalse(partida["incluido_en_proyeccion"])
        self.assertTrue(r["proyeccion_incompleta_por_partidas"])
        self.assertEqual(r["partidas_verificadas_usd"], "0.000000")

    def test_parte_verificada_se_resta(self) -> None:
        r = fin.evaluar(
            partidas=[
                {"nombre": "WAF", "monto_usd": "1.00", "fuente": "cotizacion verificada", "verificado": True}
            ]
        )
        self.assertEqual(r["partidas_verificadas_usd"], "1.000000")
        self.assertEqual(r["restante_neto_usd"], "58.438736")
        self.assertEqual(r["restante_neto_con_incremental_usd"], "48.438736")
        self.assertEqual(r["nivel"], "OK")

    def test_parte_sin_verificar_se_rechaza(self) -> None:
        with self.assertRaises(fin.ErrorProyeccion):
            fin.evaluar(partidas=[{"nombre": "WAF", "monto_usd": "1.00", "fuente": "x", "verificado": False}])

    def test_parte_sin_fuente_se_rechaza(self) -> None:
        with self.assertRaises(fin.ErrorProyeccion):
            fin.evaluar(partidas=[{"nombre": "WAF", "monto_usd": "1.00", "verificado": True}])


class Alertas(unittest.TestCase):
    def test_burn_alto_incumple_reserva(self) -> None:
        # 117.008736 - 6.00 * 19 = 3.008736 < 25
        r = fin.evaluar(burn_usd_dia="6.00")
        self.assertEqual(r["nivel"], "INCUMPLE_RESERVA")
        self.assertTrue(r["bloquea_gasto_incremental"])

    def test_incremental_incumple_reserva(self) -> None:
        # 87.008736 - 3.00 * 19 = 30.008736; 30.008736 - 10 = 20.008736 < 25
        r = fin.evaluar(baseline_usd="87.008736", burn_usd_dia="3.00")
        self.assertEqual(r["nivel"], "INCUMPLE_RESERVA_CON_INCREMENTAL")
        self.assertTrue(r["bloquea_gasto_incremental"])

    def test_baseline_bajo_reserva(self) -> None:
        r = fin.evaluar(baseline_usd="20", burn_usd_dia="1.00")
        self.assertEqual(r["nivel"], "SIN_COLCHON")
        self.assertTrue(r["bloquea_gasto_incremental"])

    def test_baseline_cero_es_sin_creditos(self) -> None:
        r = fin.evaluar(baseline_usd="0", burn_usd_dia="1.00")
        self.assertEqual(r["nivel"], "SIN_CREDITOS")

    def test_horizonte_anterior_es_error(self) -> None:
        with self.assertRaises(fin.ErrorProyeccion):
            fin.evaluar(horizonte="2026-11-01")

    def test_nan_y_negativos_rechazados(self) -> None:
        for valor in ("NaN", "Infinity", "-1", "inf"):
            with self.subTest(valor=valor):
                with self.assertRaises(fin.ErrorProyeccion):
                    fin.evaluar(baseline_usd=valor)
        with self.assertRaises(fin.ErrorProyeccion):
            fin.evaluar(burn_usd_dia="0")


class Cli(unittest.TestCase):
    def test_cli_default_devuelve_0(self) -> None:
        self.assertEqual(fin.main([]), 0)

    def test_cli_alerta_devuelve_1(self) -> None:
        self.assertEqual(fin.main(["--burn-usd-dia", "6.00"]), 1)

    def test_cli_invalido_devuelve_2(self) -> None:
        self.assertEqual(fin.main(["--baseline-usd", "NaN"]), 2)

    def test_cli_salida_json(self) -> None:
        carpeta = Path(tempfile.mkdtemp(prefix="h09-fin-"))
        salida = carpeta / "proyeccion.json"
        codigo, _ = fin.ejecutar(["--salida", str(salida)])
        self.assertEqual(codigo, 0)
        datos = json.loads(salida.read_text(encoding="utf-8"))
        self.assertEqual(datos["nivel"], "OK")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
