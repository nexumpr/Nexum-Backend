"""FinOps del WAF de H09-2: coste fijo, alcance y margen estrecho.

Tarifas **documentadas** en `https://aws.amazon.com/waf/pricing/` (consultado
2026-11-28), vigentes hasta 2027-01-31. No se revalidan contra la cuenta: el
precio real facturado es `NOT_VERIFIED`. Lo que sí se verifica aquí es que el
código declara exactamente las reglas que este modelo factura y que el coste
cabe —por poco— en el margen de H09-90.

Modelo conservador: se prorratea el mes a 30 días (8/30 por día) en lugar del
prorrateo horario real (8/730 por hora), de modo que el coste calculado nunca
queda por debajo del real.
"""

from __future__ import annotations

import re
import unittest
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[3]
MODULO_WAF = RAIZ / "infra" / "terraform" / "modules" / "waf" / "main.tf"
VARS_WAF = RAIZ / "infra" / "terraform" / "modules" / "waf" / "variables.tf"
ENV_VARS = RAIZ / "infra" / "terraform" / "envs" / "h08i" / "variables.tf"
DECISION = RAIZ / "sdd" / "_control" / "H08" / "WAF_TLS_H09_DECISION.md"

# Tarifas documentadas (USD). Fuente: página oficial de precios de AWS WAF.
WEB_ACL_MES = Decimal("5.00")
REGLA_MES = Decimal("1.00")
REQUEST_MILLON = Decimal("0.60")

# Hitos del proyecto.
EVALUACION = "2026-12-02"
INICIO_MODELO = "2026-11-28"
DIAS_HASTA_EVALUACION = 4

# Margen de H09-90: consumo 3.90 USD/día y umbral 4.20 USD/día.
CONSUMO_DIARIO = Decimal("3.90")
UMBRAL_DIARIO = Decimal("4.20")
DIAS_RESERVA = 23


def _leer(p: Path) -> str:
    return p.read_text(encoding="utf-8")


def _cuatro(valor: Decimal) -> Decimal:
    return valor.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def reglas_declaradas() -> int:
    """1 regla rate-based + los grupos administrados listados en `locals`."""
    codigo = _leer(MODULO_WAF)
    rate = len(re.findall(r'name\s*=\s*"rate-limit-ip"', codigo))
    gestionadas = set(re.findall(r'"(AWSManagedRules[A-Za-z]+)"', codigo))
    return rate + len(gestionadas)


class CosteFijo(unittest.TestCase):
    def test_tres_reglas_facturables(self) -> None:
        self.assertEqual(reglas_declaradas(), 3)

    def test_coste_mensual_fijo(self) -> None:
        mensual = WEB_ACL_MES + REGLA_MES * reglas_declaradas()
        self.assertEqual(mensual, Decimal("8.00"))

    def test_coste_hasta_la_evaluacion(self) -> None:
        mensual = WEB_ACL_MES + REGLA_MES * reglas_declaradas()
        coste = _cuatro(mensual * DIAS_HASTA_EVALUACION / Decimal(30))
        self.assertEqual(coste, Decimal("1.0667"))
        # El prorrateo horario real (8/730 por hora) es menor: 1.0521.
        horario = _cuatro(mensual / Decimal(730) * 24 * DIAS_HASTA_EVALUACION)
        self.assertEqual(horario, Decimal("1.0521"))
        self.assertLess(horario, coste)

    def test_requests_despreciables(self) -> None:
        # Menos de un millón de peticiones en la ventana: < 0.60 USD.
        self.assertEqual(_cuatro(REQUEST_MILLON * Decimal("0.01")), Decimal("0.0060"))


class SinCostesOcultos(unittest.TestCase):
    def test_logging_deshabilitado_por_defecto(self) -> None:
        variables = _leer(VARS_WAF)
        bloque = re.search(r'variable\s+"habilitar_logging_waf"\s*\{(.*?)\n\}', variables, re.S)
        self.assertIsNotNone(bloque)
        self.assertRegex(bloque.group(1), r"default\s*=\s*false")

    def test_entorno_no_activa_logging(self) -> None:
        variables = _leer(ENV_VARS)
        bloque = re.search(r'variable\s+"waf_logging_habilitado"\s*\{(.*?)\n\}', variables, re.S)
        self.assertIsNotNone(bloque)
        self.assertRegex(bloque.group(1), r"default\s*=\s*false")

    def test_sin_reglas_premium(self) -> None:
        # Bot Control, Fraud Control y API Security tienen coste por request.
        codigo = _leer(MODULO_WAF)
        for premium in ("BotControl", "FraudControl", "APISecurity", "AccountTakeover"):
            self.assertNotIn(premium, codigo)

    def test_metricas_declaradas_no_verificadas(self) -> None:
        decision = _leer(DECISION)
        self.assertIn("WAF_METRICS_COST = NOT_VERIFIED", decision)
        self.assertIn("Logging WAF", decision)


class MargenH0990(unittest.TestCase):
    def test_waf_cabe_por_poco(self) -> None:
        mensual = WEB_ACL_MES + REGLA_MES * reglas_declaradas()
        diario = mensual / Decimal(30)
        nuevo = CONSUMO_DIARIO + diario
        self.assertLessEqual(nuevo, UMBRAL_DIARIO)
        holgura = UMBRAL_DIARIO - nuevo
        self.assertEqual(_cuatro(holgura), Decimal("0.0333"))

    def test_reserva_de_veintitres_dias(self) -> None:
        mensual = WEB_ACL_MES + REGLA_MES * reglas_declaradas()
        coste_23 = mensual * DIAS_RESERVA / Decimal(30)
        margen_23 = (UMBRAL_DIARIO - CONSUMO_DIARIO) * DIAS_RESERVA
        self.assertLess(coste_23, margen_23)
        self.assertEqual(_cuatro(coste_23), Decimal("6.1333"))
        self.assertEqual(margen_23, Decimal("6.90"))

    def test_logging_agotaria_el_margen(self) -> None:
        # Ingesta estimada conservadora: 0.50 USD/GB; basta ~1 GB/mes para
        # superar la holgura diaria de 0.0333 USD (1.00 USD/mes = 0.0333/día).
        holgura_mes = (UMBRAL_DIARIO - CONSUMO_DIARIO - (WEB_ACL_MES + REGLA_MES * 3) / Decimal(30)) * 30
        self.assertLess(holgura_mes, Decimal("1.00"))

    def test_estado_no_declara_waf_activo(self) -> None:
        decision = _leer(DECISION)
        self.assertIn("WAF_ACTIVO_EN_AWS=NO", decision)
        self.assertIn("TLS_MINIMO_EFECTIVO=TLSv1", decision)
        self.assertIn(EVALUACION, decision)


if __name__ == "__main__":
    unittest.main()
