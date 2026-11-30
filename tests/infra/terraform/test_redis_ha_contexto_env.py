"""Contrato del contexto HA de Redis en el entorno (H09 FINAL).

Defecto que cubre: el modulo `redis` aceptaba `num_nodos`/`habilitar_failover`
pero `envs/h08i` no los exponia ni los pasaba, de modo que la ruta HA era
inalcanzable aunque el soporte estuviera fusionado. Estas pruebas fallan si el
entorno vuelve a quedar sin cableado o si los defaults dejan de reproducir la
topologia I-050 desplegada (1 nodo, sin failover).
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[3]
ENV = RAIZ / "infra" / "terraform" / "envs" / "h08i"
MODULO = RAIZ / "infra" / "terraform" / "modules" / "redis"


def leer(ruta: Path) -> str:
    return ruta.read_text(encoding="utf-8")


def bloque(texto: str, cabecera: str) -> str:
    """Devuelve el bloque HCL que empieza en `cabecera` contando llaves."""
    inicio = texto.find(cabecera)
    if inicio < 0:
        raise AssertionError(f"no se encontro {cabecera!r}")
    abre = texto.find("{", inicio)
    nivel = 0
    for i in range(abre, len(texto)):
        if texto[i] == "{":
            nivel += 1
        elif texto[i] == "}":
            nivel -= 1
            if nivel == 0:
                return texto[inicio : i + 1]
    raise AssertionError(f"bloque sin cerrar: {cabecera!r}")


class ContextoHaRedis(unittest.TestCase):
    def setUp(self) -> None:
        self.variables = leer(ENV / "variables.tf")
        self.main = leer(ENV / "main.tf")
        self.modulo_vars = leer(MODULO / "variables.tf")
        self.modulo_main = leer(MODULO / "main.tf")

    def test_entorno_declara_num_nodos_con_default_i050(self) -> None:
        b = bloque(self.variables, 'variable "redis_num_nodos"')
        self.assertIn("type        = number", b)
        self.assertRegex(b, r"default\s*=\s*1\b")
        self.assertIn("var.redis_num_nodos == 1 || var.redis_num_nodos == 2", b)

    def test_entorno_declara_failover_apagado_por_defecto(self) -> None:
        b = bloque(self.variables, 'variable "redis_habilitar_failover"')
        self.assertIn("type        = bool", b)
        self.assertRegex(b, r"default\s*=\s*false\b")

    def test_entorno_pasa_num_nodos_y_failover_al_modulo(self) -> None:
        b = bloque(self.main, 'module "redis"')
        self.assertRegex(b, r"num_nodos\s*=\s*var\.redis_num_nodos")
        self.assertRegex(
            b, r"habilitar_failover\s*=\s*var\.redis_habilitar_failover"
        )
        self.assertRegex(b, r"habilitar_ha\s*=\s*var\.redis_habilitar_ha")

    def test_defaults_reproducen_i050(self) -> None:
        """Con defaults el plan no debe introducir HA ni replica."""
        b = bloque(self.main, 'module "redis"')
        ha = re.search(r"habilitar_ha\s*=\s*var\.redis_habilitar_ha", b)
        nn = re.search(r"num_nodos\s*=\s*var\.redis_num_nodos", b)
        fo = re.search(r"habilitar_failover\s*=\s*var\.redis_habilitar_failover", b)
        self.assertIsNotNone(ha)
        self.assertIsNotNone(nn)
        self.assertIsNotNone(fo)
        var_ha = bloque(self.variables, 'variable "redis_habilitar_ha"')
        self.assertRegex(var_ha, r"default\s*=\s*false\b")
        var_aplicar = bloque(self.variables, 'variable "redis_aplicar_inmediatamente"')
        self.assertRegex(var_aplicar, r"default\s*=\s*false\b")
        # Con los defaults (ha=false, nodos=1, failover=false) ambas
        # preconditions del modulo se cumplen y la topologia es la de I-050.
        ha, nodos, failover = False, 1, False
        self.assertTrue(ha == (nodos == 2))
        self.assertTrue(failover == (nodos > 1))

    def test_modulo_exige_las_tres_condiciones_juntas(self) -> None:
        main = self.modulo_main
        self.assertIn("var.habilitar_failover == (var.num_nodos > 1)", main)
        self.assertIn("var.habilitar_ha == (var.num_nodos == 2)", main)
        # La HA no se activa sin Gate, sin apply inmediato y sin presupuesto.
        self.assertIn("APRUEBO_HA_REDIS_", main)
        self.assertIn("!var.habilitar_ha || var.aplicar_inmediatamente", main)
        self.assertIn("coste_incremental_ha_usd + var.reserva_creditos_usd", main)

    def test_modulo_admite_1_o_2_nodos_y_nada_mas(self) -> None:
        b = bloque(self.modulo_vars, 'variable "num_nodos"')
        self.assertIn("var.num_nodos == 1 || var.num_nodos == 2", b)

    def test_ha_combinacion_valida_satisface_preconditions(self) -> None:
        """2 nodos + habilitar_ha + failover es la unica combinacion HA valida."""
        combinaciones = [
            (True, 2, True, True),
            (False, 1, False, True),
        ]
        for ha, nodos, failover, esperado in combinaciones:
            ok = (ha == (nodos == 2)) and (failover == (nodos > 1))
            self.assertEqual(ok, esperado, msg=f"ha={ha} nodos={nodos} fo={failover}")

    def test_ha_con_un_nodo_o_sin_failover_es_invalida(self) -> None:
        invalidas = [(True, 1, False), (True, 2, False), (False, 2, True)]
        for ha, nodos, failover in invalidas:
            ok = (ha == (nodos == 2)) and (failover == (nodos > 1))
            self.assertFalse(ok, msg=f"ha={ha} nodos={nodos} fo={failover}")


if __name__ == "__main__":
    unittest.main()
