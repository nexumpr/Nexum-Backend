"""Contrato de la rotación en dos fases de la contraseña RBAC de Redis (H09).

Fase A: el usuario ElastiCache `nexum-app` mantiene a la vez la contraseña
antigua y la nueva (ElastiCache admite hasta 2 contraseñas activas por usuario).
Retirar la antigua es la fase D y queda fuera de este contrato.

No se ejecuta `terraform plan/apply` ni se toca AWS. Estas pruebas analizan la
**estructura** del módulo y del entorno y evalúan las condiciones realmente
declaradas (`validation` del módulo, `precondition` de `terraform_data` y
`validation` del entorno) con un intérprete mínimo del subconjunto HCL usado.
El fallback lista/individual se comprueba con un patrón estructural cerrado:
si la expresión cambia a una forma no reconocida, la prueba falla en lugar de
dar un falso PASS. La autoridad real es `terraform validate` y el plan
autorizado por Gate.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

from test_balanceo_contrato import _leer, atributos, bloque, bloques, recursos

RAIZ = Path(__file__).resolve().parents[3]
MODULO = RAIZ / "infra" / "terraform" / "modules" / "redis"
ENV = RAIZ / "infra" / "terraform" / "envs" / "h08i"

# Contraseñas sintéticas: ninguna es un secreto real ni se usa en AWS.
ANTERIOR = "A" * 32
NUEVA = "B" * 32
TERCERA = "C" * 32

# Forma exacta del local que resuelve lista vs. contraseña individual de I-050.
PATRON_EFECTIVAS = re.compile(
    r"^length\(var\.passwords_aplicacion\) > 0"
    r" \? var\.passwords_aplicacion"
    r" : compact\(\[var\.password_aplicacion\]\)$"
)


def _variable(texto: str, nombre: str) -> str:
    """Cuerpo del bloque `variable "<nombre>"` (con conteo de llaves)."""
    return bloque(texto, f'variable "{nombre}"')


def _guardas(cuerpo: str) -> list[tuple[str, str]]:
    """Pares (condition, error_message) de los bloques validation/precondition."""
    guardas: list[tuple[str, str]] = []
    for cabecera in ("validation", "precondition"):
        for interior in bloques(cuerpo, cabecera):
            coincidencia = re.search(
                r'condition\s*=\s*(.+?)\n\s*error_message\s*=\s*"(.*?)"',
                interior,
                re.S,
            )
            if coincidencia:
                condicion = " ".join(coincidencia.group(1).split())
                guardas.append((condicion, coincidencia.group(2)))
    return guardas


def _reemplazar_nombres(condicion: str) -> str:
    """Sustituye las referencias HCL por nombres Python y traduce operadores."""
    expresion = condicion
    expresion = re.sub(
        r"\[for\s+(\w+)\s+in\s+([A-Za-z_][\w.]*)\s*:\s*(.+?)\]",
        r"[\3 for \1 in \2]",
        expresion,
    )
    expresion = re.sub(r"(?<![=!<>])!(?!=)", " not ", expresion)
    expresion = expresion.replace("&&", " and ").replace("||", " or ")
    expresion = re.sub(r"\btrue\b", "True", expresion)
    expresion = re.sub(r"\bfalse\b", "False", expresion)
    for referencia, alias in (
        ("local.passwords_efectivas", "E"),
        ("var.passwords_aplicacion", "L"),
        ("var.password_aplicacion", "S"),
        ("var.redis_passwords_aplicacion", "L"),
        ("var.redis_password_aplicacion", "S"),
    ):
        expresion = expresion.replace(referencia, alias)
    return expresion.replace("alltrue(", "all(")


def _distinct(valores: list[str]) -> list[str]:
    """Equivalente de `distinct` de HCL: conserva el primer orden de aparición."""
    vistos: set[str] = set()
    salida: list[str] = []
    for valor in valores:
        if valor not in vistos:
            vistos.add(valor)
            salida.append(valor)
    return salida


def _efectivas(lista: list[str], individual: str) -> list[str]:
    """Espejo del local declarado; el patrón estructural lo valida en otra prueba."""
    if lista:
        return list(lista)
    return [individual] if individual else []


def _evaluar(condicion: str, lista: list[str], individual: str) -> bool:
    """Evalúa la condición HCL declarada (subconjunto: length/distinct/contains/alltrue)."""
    expresion = _reemplazar_nombres(condicion)
    contexto = {
        "length": len,
        "distinct": _distinct,
        "contains": lambda valores, valor: valor in valores,
        "all": all,
        "L": list(lista),
        "S": individual,
        "E": _efectivas(lista, individual),
    }
    return bool(eval(expresion, {"__builtins__": {}, **contexto}))  # noqa: S307 - expresión del propio repo


def _fallos(guardas: list[tuple[str, str]], lista: list[str], individual: str) -> list[str]:
    """Mensajes de error de las guardas que no se cumplen con el caso dado."""
    return [mensaje for condicion, mensaje in guardas if not _evaluar(condicion, lista, individual)]


class EmisionDelRecurso(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.main = _leer(MODULO / "main.tf")
        cls.vars = _leer(MODULO / "variables.tf")
        cls.recursos = recursos(cls.main)

    def test_recurso_emite_la_lista_resultante(self) -> None:
        usuario = self.recursos[("aws_elasticache_user", "aplicacion")]
        modo = atributos(bloque(usuario, "authentication_mode"))
        self.assertEqual(modo.get("type"), '"password"')
        self.assertEqual(modo.get("passwords"), "local.passwords_efectivas")
        self.assertEqual(self.main.count("passwords ="), 1)

    def test_local_declara_prioridad_y_fallback_cerrado(self) -> None:
        cuerpo = bloque(self.main, "locals")
        coincidencia = re.search(r"passwords_efectivas\s*=\s*(.+)$", cuerpo, re.M)
        self.assertIsNotNone(coincidencia, "falta el local passwords_efectivas")
        expresion = coincidencia.group(1).strip()
        self.assertRegex(expresion, PATRON_EFECTIVAS)

    def test_variable_del_modulo_es_sensible_y_acotada(self) -> None:
        cuerpo = _variable(self.vars, "passwords_aplicacion")
        self.assertIn("type        = list(string)", cuerpo)
        self.assertIn("sensitive   = true", cuerpo)
        self.assertIn("default     = []", cuerpo)
        for condicion, _ in _guardas(cuerpo):
            self.assertIn("length", condicion)

    def test_no_cambia_topologia_ni_acl(self) -> None:
        grupo = atributos(self.recursos[("aws_elasticache_replication_group", "redis")])
        self.assertEqual(grupo.get("multi_az_enabled"), "var.habilitar_failover")
        self.assertEqual(grupo.get("automatic_failover_enabled"), "var.habilitar_failover")
        self.assertEqual(grupo.get("num_cache_clusters"), "var.num_nodos")
        usuario = self.recursos[("aws_elasticache_user", "aplicacion")]
        self.assertIn("-@all +@read +@write +@keyspace +@scripting +@transaction +@connection", usuario)
        self.assertNotIn("+@all", usuario)
        tipos = {tipo for tipo, _ in self.recursos}
        self.assertNotIn("aws_elasticache_cluster", tipos)
        self.assertNotIn("aws_elasticache_serverless_cache", tipos)


class GuardasDelModulo(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        main = _leer(MODULO / "main.tf")
        variables = _leer(MODULO / "variables.tf")
        recurso = recursos(main)[("terraform_data", "validacion_redis")]
        precondiciones = _guardas(recurso)
        cls.guardas = [
            guarda
            for guarda in precondiciones
            if "passwords_efectivas" in guarda[0] or "var.password_aplicacion" in guarda[0]
        ] + _guardas(_variable(variables, "passwords_aplicacion"))

    def test_declara_las_cuatro_guardas_bloqueantes(self) -> None:
        precondiciones = _guardas(recursos(_leer(MODULO / "main.tf"))[("terraform_data", "validacion_redis")])
        bloqueantes = [
            guarda
            for guarda in precondiciones
            if "passwords_efectivas" in guarda[0] or "var.password_aplicacion" in guarda[0]
        ]
        self.assertGreaterEqual(len(bloqueantes), 4, "faltan preconditions de rotación")
        self.assertEqual(len(_guardas(_variable(_leer(MODULO / "variables.tf"), "passwords_aplicacion"))), 3)

    def test_una_y_dos_contrasenas_pasan(self) -> None:
        self.assertEqual(_fallos(self.guardas, [ANTERIOR], ""), [])
        self.assertEqual(_fallos(self.guardas, [ANTERIOR, NUEVA], ""), [])

    def test_tres_contrasenas_falla(self) -> None:
        fallos = _fallos(self.guardas, [ANTERIOR, NUEVA, TERCERA], "")
        self.assertTrue(any("máximo 2" in mensaje for mensaje in fallos), fallos)

    def test_contrasena_vacia_falla(self) -> None:
        fallos = _fallos(self.guardas, [ANTERIOR, ""], "")
        self.assertTrue(any("16 caracteres" in mensaje for mensaje in fallos), fallos)

    def test_duplicados_fallan(self) -> None:
        fallos = _fallos(self.guardas, [ANTERIOR, ANTERIOR], "")
        self.assertTrue(any("duplicados" in mensaje for mensaje in fallos), fallos)

    def test_sin_ninguna_contrasena_falla(self) -> None:
        fallos = _fallos(self.guardas, [], "")
        self.assertTrue(any("1 o 2" in mensaje for mensaje in fallos), fallos)

    def test_individual_fuera_de_la_lista_falla(self) -> None:
        fallos = _fallos(self.guardas, [ANTERIOR, NUEVA], TERCERA)
        self.assertTrue(any("debe figurar en la lista" in mensaje for mensaje in fallos), fallos)

    def test_retrocompatibilidad_solo_password_aplicacion(self) -> None:
        self.assertEqual(_fallos(self.guardas, [], ANTERIOR), [])
        self.assertEqual(_efectivas([], ANTERIOR), [ANTERIOR])
        self.assertEqual(_efectivas([], ""), [])

    def test_lista_tiene_prioridad_y_conserva_el_orden(self) -> None:
        # Fase A: el orden emitido es [antigua, nueva] y el proveedor lo modela
        # como conjunto; la contraseña individual sólo se tolera si está en la lista.
        self.assertEqual(_efectivas([ANTERIOR, NUEVA], ""), [ANTERIOR, NUEVA])
        self.assertEqual(_efectivas([NUEVA], ""), [NUEVA])
        self.assertEqual(_fallos(self.guardas, [ANTERIOR, NUEVA], ANTERIOR), [])


class ComposicionDelEntorno(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.env = _leer(ENV / "main.tf")
        cls.env_vars = _leer(ENV / "variables.tf")
        cls.variable = _variable(cls.env_vars, "redis_passwords_aplicacion")
        cls.guardas = _guardas(cls.variable)

    def test_modulo_recibe_lista_e_individual(self) -> None:
        modulo = bloque(self.env, 'module "redis"')
        self.assertRegex(modulo, r"password_aplicacion\s*=\s*var\.redis_password_aplicacion")
        self.assertRegex(modulo, r"passwords_aplicacion\s*=\s*var\.redis_passwords_aplicacion")

    def test_variable_del_entorno_sensible_y_sin_valor(self) -> None:
        self.assertIn("type        = list(string)", self.variable)
        self.assertIn("sensitive   = true", self.variable)
        self.assertIn("default     = []", self.variable)
        self.assertNotRegex(self.variable, r'default\s*=\s*\[\s*"[^"]{16,}"')

    def test_guardas_del_entorno_rechazan_los_casos_invalidos(self) -> None:
        self.assertEqual(len(self.guardas), 3)
        self.assertEqual(_fallos(self.guardas, [ANTERIOR, NUEVA], ""), [])
        self.assertTrue(any("máximo 2" in m for m in _fallos(self.guardas, [ANTERIOR, NUEVA, TERCERA], "")))
        self.assertTrue(any("16 caracteres" in m for m in _fallos(self.guardas, ["", ANTERIOR], "")))
        self.assertTrue(any("duplicados" in m for m in _fallos(self.guardas, [ANTERIOR, ANTERIOR], "")))


if __name__ == "__main__":
    unittest.main()
