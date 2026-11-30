"""Contrato de la ruta opt-in de alta disponibilidad de Redis (H09).

Contexto verificado en el código, no supuesto:

* el recurso administrado es ``aws_elasticache_replication_group`` (no
  ``aws_elasticache_cluster``), por lo que primario + réplica, failover
  automático y Multi-AZ son **modificaciones in-place** y el endpoint primario
  no cambia;
* con ``habilitar_ha = false`` (default del módulo y del entorno) las
  expresiones del recurso son las de I-050, de modo que el plan por defecto no
  cambia: no se añaden recursos ni atributos que alteren el estado.

Estas pruebas analizan estructura y evalúan las condiciones **realmente
declaradas** (coherencia de topología y presupuesto) con un intérprete mínimo
del subconjunto HCL usado. No se ejecuta ``terraform plan/apply`` ni se
consulta AWS: la ejecución de preconditions y la verificación en la nube son
``NOT_RUN``. La autoridad final es `terraform validate` (ejecutado) más el plan
autorizado por Gate.
"""

from __future__ import annotations

import json
import re
import unittest
from datetime import date
from pathlib import Path

from test_balanceo_contrato import _leer, atributos, bloque, bloques, recursos

RAIZ = Path(__file__).resolve().parents[3]
MODULO = RAIZ / "infra" / "terraform" / "modules" / "redis"
ENV = RAIZ / "infra" / "terraform" / "envs" / "h08i"
CATALOGO = RAIZ / "infra" / "finops" / "precios_us-east-2.json"
DOC_HA = RAIZ / "sdd" / "_control" / "H08" / "REDIS_HA_H09.md"
DOC_CIFRADO = RAIZ / "sdd" / "_control" / "H08" / "INVENTARIO_CIFRADO_H09.md"

# Periodo del Gate: del 2026-11-30 al 2026-12-18 (fecha límite acordada).
INICIO = date(2026, 11, 30)
FIN = date(2026, 12, 18)


def _precondiciones(texto: str) -> list[tuple[str, str]]:
    """(condition, error_message) de cada `precondition` del archivo."""
    guardas: list[tuple[str, str]] = []
    for interior in bloques(texto, "precondition"):
        coincidencia = re.search(
            r'condition\s*=\s*(.+?)\n\s*error_message\s*=\s*"(.*?)"',
            interior,
            re.S,
        )
        if coincidencia:
            guardas.append((" ".join(coincidencia.group(1).split()), coincidencia.group(2)))
    return guardas


def _buscar(texto: str, fragmento: str) -> tuple[str, str]:
    """Primera precondition cuya condición contiene `fragmento`."""
    for condicion, mensaje in _precondiciones(texto):
        if fragmento in condicion:
            return condicion, mensaje
    raise AssertionError(f"falta una precondition que contenga {fragmento!r}")


def _evaluar(condicion: str, valores: dict[str, object]) -> bool:
    """Evalúa una condición HCL del subconjunto usado (bool/num/&&/||/!)."""
    expresion = condicion
    for nombre in sorted(valores, key=len, reverse=True):
        expresion = expresion.replace(nombre, repr(valores[nombre]))
    expresion = re.sub(r"(?<![=!<>])!(?!=)", " not ", expresion)
    expresion = expresion.replace("&&", " and ").replace("||", " or ")
    expresion = re.sub(r"\btrue\b", "True", expresion)
    expresion = re.sub(r"\bfalse\b", "False", expresion)
    return bool(eval(expresion, {"__builtins__": {}}))  # noqa: S307 - condición del propio repo


class TipoDeRecurso(unittest.TestCase):
    """La HA sólo es in-place si el recurso es un replication group."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.main = _leer(MODULO / "main.tf")
        cls.recursos = recursos(cls.main)

    def test_es_replication_group_y_no_cluster(self) -> None:
        tipos = {tipo for tipo, _ in self.recursos}
        self.assertIn("aws_elasticache_replication_group", tipos)
        self.assertNotIn("aws_elasticache_cluster", tipos)
        self.assertNotIn("aws_elasticache_serverless_cache", tipos)
        self.assertEqual(sum(1 for tipo, _ in self.recursos if tipo == "aws_elasticache_replication_group"), 1)

    def test_endpoint_primario_y_topologia_expuestos(self) -> None:
        outs = _leer(MODULO / "outputs.tf")
        self.assertIn("primary_endpoint_address", outs)
        self.assertIn("output \"endpoint_primario\"", outs)
        self.assertIn("endpoint_estable    = true", outs)


class SinCambiosPorDefecto(unittest.TestCase):
    """Con `habilitar_ha = false` el plan debe ser idéntico a I-050."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.main = _leer(MODULO / "main.tf")
        cls.vars = _leer(MODULO / "variables.tf")
        cls.env = _leer(ENV / "main.tf")
        cls.env_vars = _leer(ENV / "variables.tf")
        cls.grupo = atributos(recursos(cls.main)[("aws_elasticache_replication_group", "redis")])

    def test_recurso_sigue_leyendo_las_variables_de_i050(self) -> None:
        self.assertEqual(self.grupo.get("num_cache_clusters"), "var.num_nodos")
        self.assertEqual(self.grupo.get("automatic_failover_enabled"), "var.habilitar_failover")
        self.assertEqual(self.grupo.get("multi_az_enabled"), "var.habilitar_failover")
        self.assertIn("var.num_nodos == 1 || var.num_nodos == 2", self.vars)

    def test_defaults_apagados_en_modulo_y_entorno(self) -> None:
        for archivo, nombre in (
            (self.vars, "habilitar_ha"),
            (self.vars, "aplicar_inmediatamente"),
            (self.env_vars, "redis_habilitar_ha"),
            (self.env_vars, "redis_aplicar_inmediatamente"),
        ):
            cuerpo = bloque(archivo, f'variable "{nombre}"')
            self.assertIn("default     = false", cuerpo, nombre)
        self.assertIn("default     = 1", bloque(self.vars, 'variable "num_nodos"'))

    def test_no_se_anaden_recursos_ni_servicios(self) -> None:
        tipos = {tipo for tipo, _ in recursos(self.main)}
        self.assertEqual(
            tipos,
            {
                "terraform_data",
                "aws_elasticache_subnet_group",
                "aws_elasticache_parameter_group",
                "aws_elasticache_user",
                "aws_elasticache_user_group",
                "aws_elasticache_replication_group",
            },
        )

    def test_apply_immediately_no_se_fuerza_al_planificar(self) -> None:
        """El default `false` conserva I-050; la HA exige true por precondition."""
        self.assertEqual(self.grupo.get("apply_immediately"), "var.aplicar_inmediatamente")

    def test_atributos_forcenew_no_dependen_de_la_ha(self) -> None:
        """Si un atributo ForceNew cambiara con la HA, el apply recrearía el grupo."""
        for atributo in (
            "replication_group_id",
            "engine",
            "port",
            "at_rest_encryption_enabled",
            "transit_encryption_enabled",
        ):
            valor = self.grupo.get(atributo, "")
            self.assertNotIn("habilitar_ha", valor, atributo)
            self.assertNotIn("num_nodos", valor, atributo)
        # Sin CMK propia: añadirla sería ForceNew y recrearía la caché.
        self.assertNotIn("kms_key_id", self.main)

    def test_entorno_pasa_las_variables_sin_cambiar_defaults(self) -> None:
        modulo = bloque(self.env, 'module "redis"')
        for variable in (
            "habilitar_ha",
            "autorizacion_ha",
            "aplicar_inmediatamente",
            "horas_proyeccion_ha",
            "creditos_disponibles_usd",
            "reserva_creditos_usd",
            "precio_nodo_hora_usd",
            "gb_interaz_proyectados",
            "precio_interaz_gb_usd",
        ):
            self.assertIn(f"{variable}", modulo)
            self.assertRegex(modulo, rf"{variable}\s*=\s*var\.redis_{variable}")


class GuardasDeLaRutaHa(unittest.TestCase):
    """Un solo estado coherente, Gate explícito, verificación y presupuesto."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.main = _leer(MODULO / "main.tf")
        cls.vars = _leer(MODULO / "variables.tf")

    def test_coherencia_de_topologia_no_admite_estados_intermedios(self) -> None:
        condicion, mensaje = _buscar(self.main, "var.habilitar_ha == (var.num_nodos == 2)")
        self.assertIn("estado intermedio", mensaje)
        for ha, nodos, esperado in (
            (False, 1, True),
            (True, 2, True),
            (True, 1, False),
            (False, 2, False),
        ):
            self.assertEqual(
                _evaluar(condicion, {"var.habilitar_ha": ha, "var.num_nodos": nodos}),
                esperado,
                f"habilitar_ha={ha} num_nodos={nodos}",
            )

    def test_failover_exige_mas_de_un_nodo(self) -> None:
        condicion, _ = _buscar(self.main, "var.habilitar_failover == (var.num_nodos > 1)")
        self.assertTrue(_evaluar(condicion, {"var.habilitar_failover": False, "var.num_nodos": 1}))
        self.assertTrue(_evaluar(condicion, {"var.habilitar_failover": True, "var.num_nodos": 2}))
        self.assertFalse(_evaluar(condicion, {"var.habilitar_failover": True, "var.num_nodos": 1}))

    def test_exige_frase_de_gate_humano(self) -> None:
        condicion, _ = _buscar(self.main, "APRUEBO_HA_REDIS_")
        self.assertIn("can(regex(", condicion)
        self.assertIn("var.autorizacion_ha", condicion)
        patron = re.search(r'can\(regex\("(\^APRUEBO_HA_REDIS_[^"]+)"', condicion)
        self.assertIsNotNone(patron)
        validador = re.compile(patron.group(1))
        self.assertTrue(validador.match("APRUEBO_HA_REDIS_2NODOS_MULTIAZ_20261130"))
        for rechazado in ("", "apruebo", "APRUEBO_HA_REDIS_", "APRUEBO_OTRA_COSA_12345678"):
            self.assertIsNone(validador.match(rechazado), rechazado)

    def test_exige_aplicacion_inmediata(self) -> None:
        condicion, mensaje = _buscar(self.main, "var.aplicar_inmediatamente")
        self.assertIn("!var.habilitar_ha", condicion)
        self.assertIn("ventana", mensaje)
        self.assertTrue(_evaluar(condicion, {"var.habilitar_ha": False, "var.aplicar_inmediatamente": False}))
        self.assertTrue(_evaluar(condicion, {"var.habilitar_ha": True, "var.aplicar_inmediatamente": True}))
        self.assertFalse(_evaluar(condicion, {"var.habilitar_ha": True, "var.aplicar_inmediatamente": False}))

    def test_presupuesto_falla_cerrado(self) -> None:
        condicion, mensaje = _buscar(self.main, "local.creditos_ha_usd")
        self.assertIn("reserva_creditos_usd", condicion)
        self.assertIn("horas_proyeccion_ha", mensaje)

        def caso(ha: bool, horas: float, creditos: float, coste: float, reserva: float = 25) -> bool:
            return _evaluar(
                condicion,
                {
                    "var.habilitar_ha": ha,
                    "local.horas_ha": horas,
                    "local.creditos_ha_usd": -1 if creditos is None else creditos,
                    "local.coste_incremental_ha_usd": coste,
                    "var.reserva_creditos_usd": reserva,
                },
            )

        self.assertTrue(caso(False, 0, None, 7.012))
        self.assertTrue(caso(True, 432, 113.55, 7.012))
        self.assertFalse(caso(True, 432, 30.0, 7.012), "30 < 7.012 + 25 de reserva")
        self.assertFalse(caso(True, 0, 113.55, 7.012), "sin horas declaradas")
        self.assertFalse(caso(True, 432, None, 7.012), "sin créditos verificados")

    def test_local_de_creditos_no_asume_saldo(self) -> None:
        """Sin créditos declarados el local vale -1, nunca un saldo histórico."""
        cuerpo = bloque(self.main, "locals")
        self.assertIn("creditos_ha_usd          = coalesce(var.creditos_disponibles_usd, -1)", cuerpo)
        self.assertIn("horas_ha                 = coalesce(var.horas_proyeccion_ha, 0)", cuerpo)

    def test_dos_az_reales_y_de_la_region(self) -> None:
        cuerpo = bloque(self.vars, 'variable "subnet_ids"')
        self.assertIn(r"^[a-z]{2}-[a-z]+-[0-9][a-z]$", cuerpo)
        condicion, mensaje = _buscar(self.main, "startswith(az, var.region)")
        self.assertIn("región", mensaje)
        # La condición usa `alltrue([for az in keys(...) : startswith(...)])`,
        # que queda fuera del intérprete mínimo. Se verifica su forma y se
        # reproduce la semántica con el mismo criterio (prefijo de región).
        self.assertIn("alltrue([for az in keys(var.subnet_ids) : startswith(az, var.region)])", condicion)

        def todas_en_region(azs: list[str], region: str) -> bool:
            return all(az.startswith(region) for az in azs)

        self.assertTrue(todas_en_region(["us-east-2a", "us-east-2b"], "us-east-2"))
        self.assertFalse(todas_en_region(["us-east-2a", "us-west-2b"], "us-east-2"))
        self.assertFalse(todas_en_region(["us-east-2a", "2a"], "us-east-2"))

    def test_tipo_de_nodo_y_seguridad_siguen_siendo_incondicionales(self) -> None:
        """La HA no puede activarse relajando TLS, RBAC, puerto, SG o motor."""
        self.assertIn('var.tipo_nodo == "cache.t4g.micro"', self.vars)
        self.assertIn("var.cifrado_en_transito && var.cifrado_en_reposo", self.main)
        self.assertIn("var.sg_redis_id != var.sg_backend_id && var.cifrado_en_transito", self.main)
        self.assertIn("var.motor == \"redis\"", self.vars)
        self.assertIn("var.puerto == 6379", self.vars)


class CosteIncremental(unittest.TestCase):
    """Recalcula el coste desde el catálogo del repositorio, sin inventar precios."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.catalogo = json.loads(_leer(CATALOGO))["items"]
        cls.doc = _leer(DOC_HA)

    def test_precios_del_catalogo_estan_verificados(self) -> None:
        nodo = self.catalogo["ELASTICACHE_REDIS_T4G_MICRO_HORA"]
        interaz = self.catalogo["ELASTICACHE_INTERAZ_GB"]
        self.assertEqual(nodo["precio_usd"], "0.016")
        self.assertEqual(nodo["estado"], "VERIFIED_AWS")
        self.assertEqual(interaz["precio_usd"], "0.01")
        self.assertEqual(interaz["estado"], "VERIFIED_AWS")

    def test_defaults_del_modulo_coinciden_con_el_catalogo(self) -> None:
        vars_modulo = _leer(MODULO / "variables.tf")
        self.assertEqual(
            float(self.catalogo["ELASTICACHE_REDIS_T4G_MICRO_HORA"]["precio_usd"]),
            float(re.search(r'variable "precio_nodo_hora_usd"[\s\S]*?default     = ([0-9.]+)', vars_modulo).group(1)),
        )
        self.assertEqual(
            float(self.catalogo["ELASTICACHE_INTERAZ_GB"]["precio_usd"]),
            float(re.search(r'variable "precio_interaz_gb_usd"[\s\S]*?default     = ([0-9.]+)', vars_modulo).group(1)),
        )

    def test_calculo_del_periodo_hasta_18_diciembre(self) -> None:
        dias = (FIN - INICIO).days
        self.assertEqual(dias, 18)
        horas = dias * 24
        self.assertEqual(horas, 432)
        nodo = float(self.catalogo["ELASTICACHE_REDIS_T4G_MICRO_HORA"]["precio_usd"])
        interaz = float(self.catalogo["ELASTICACHE_INTERAZ_GB"]["precio_usd"])
        coste = horas * nodo + 10 * interaz
        self.assertAlmostEqual(coste, 7.012, places=3)
        # El documento debe publicar la misma cifra y el mismo periodo.
        self.assertIn("432", self.doc)
        self.assertIn("7.0120", self.doc)
        self.assertIn("18 días", self.doc)

    def test_el_incremento_es_un_nodo_y_no_dos(self) -> None:
        self.assertIn("un nodo adicional", self.doc)
        self.assertIn("0.016", self.doc)
        self.assertIn("10 GB", self.doc)

    def test_el_coste_real_no_se_declara_verificado(self) -> None:
        self.assertIn("NOT_VERIFIED", self.doc)
        self.assertNotIn("AWS_VERIFIED", self.doc)
        outs = _leer(MODULO / "outputs.tf")
        self.assertIn('coste_real_facturado             = "NOT_VERIFIED"', outs)
        self.assertIn("verificado_en_aws                = false", outs)


class DocumentoDeDiseno(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.doc = _leer(DOC_HA)

    def test_declara_el_tipo_de_recurso_y_el_endpoint(self) -> None:
        for fragmento in (
            "aws_elasticache_replication_group",
            "primary_endpoint_address",
            "aws_elasticache_cluster",
        ):
            self.assertIn(fragmento, self.doc)

    def test_demuestra_que_el_cluster_no_tendria_conversion(self) -> None:
        self.assertIn("no existe conversión in-place", self.doc)

    def test_rollback_y_runbook_presentes(self) -> None:
        for seccion in ("Runbook", "Rollback", "Riesgos"):
            self.assertRegex(self.doc, rf"(?m)^## \d+\. {seccion}")

    def test_no_declara_estado_aws(self) -> None:
        self.assertIn("AWS_NOT_RUN", self.doc)
        self.assertIn("PLAN_NOT_RUN", self.doc)


class InventarioDeCifrado(unittest.TestCase):
    """El inventario debe coincidir con el código, no con una suposición."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.doc = _leer(DOC_CIFRADO)

    def test_cubre_los_siete_recursos(self) -> None:
        for recurso in (
            "`NEXUM_CORE_<ENV>`",
            "ElastiCache Redis OSS",
            "EBS",
            "S3 de **secretos**",
            "S3 del **state**",
            "S3 de **artefactos**",
            "CloudWatch Logs",
        ):
            self.assertIn(recurso, self.doc)

    def test_usa_el_vocabulario_acordado(self) -> None:
        for termino in ("AWS-owned", "AWS-managed", "SSE-S3", "SSE-KMS", "CMK propia"):
            self.assertIn(termino, self.doc)

    def test_no_afirma_lecturas_aws(self) -> None:
        self.assertIn("AWS_NOT_RUN", self.doc)
        self.assertIn("no se ejecutó `aws`", self.doc)
        self.assertNotIn("Lectura AWS |", self.doc)

    def test_dynamodb_declara_sse_sin_cmk(self) -> None:
        dynamodb = _leer(RAIZ / "infra" / "terraform" / "modules" / "dynamodb" / "main.tf")
        sse = bloque(dynamodb, "server_side_encryption")
        self.assertIn("enabled = true", sse)
        self.assertNotIn("kms_key_arn", sse)

    def test_redis_sin_kms_key_id_y_con_tls(self) -> None:
        redis = _leer(MODULO / "main.tf")
        self.assertNotIn("kms_key_id", redis)
        self.assertIn("at_rest_encryption_enabled = var.cifrado_en_reposo", redis)
        self.assertIn("transit_encryption_enabled = var.cifrado_en_transito", redis)

    def test_ebs_cifrado_por_defecto_sin_cmk(self) -> None:
        computo = _leer(RAIZ / "infra" / "terraform" / "modules" / "computo" / "main.tf")
        ebs = bloque(computo, "ebs")
        self.assertRegex(ebs, r"encrypted\s*=\s*true")
        self.assertNotIn("kms_key_id", ebs)

    def test_tres_buckets_sse_s3_y_ninguno_sse_kms(self) -> None:
        rutas = {
            "secretos": RAIZ / "infra" / "terraform" / "modules" / "secretos" / "main.tf",
            "state": RAIZ / "infra" / "terraform" / "bootstrap" / "main.tf",
            "artefactos": RAIZ / "infra" / "terraform" / "modules" / "artefactos" / "main.tf",
        }
        for nombre, ruta in rutas.items():
            texto = _leer(ruta)
            self.assertIn('sse_algorithm = "AES256"', texto, nombre)
            self.assertNotIn("aws:kms", texto, nombre)
            self.assertNotIn("kms_master_key_id", texto, nombre)

    def test_log_group_sin_cmk_y_cmk_solo_para_alertas(self) -> None:
        observabilidad = _leer(RAIZ / "infra" / "terraform" / "modules" / "observabilidad" / "main.tf")
        log_group = recursos(observabilidad)[("aws_cloudwatch_log_group", "backend")]
        self.assertNotIn("kms_key_id", log_group)
        tipos = {(tipo, nombre) for tipo, nombre in recursos(observabilidad)}
        self.assertIn(("aws_kms_key", "alertas"), tipos)
        self.assertIn("alias/<proyecto>-<entorno>-alertas", self.doc)

    def test_separacion_de_evidencia(self) -> None:
        self.assertIn("Terraform", self.doc)
        self.assertIn("Estado documentado", self.doc)
        self.assertIn("Lectura AWS", self.doc)

    def test_mejoras_no_afirman_que_redis_sea_in_place(self) -> None:
        fila_redis = [linea for linea in self.doc.splitlines() if linea.startswith("| M2 |")]
        self.assertEqual(len(fila_redis), 1)
        self.assertIn("ForceNew", fila_redis[0])
        self.assertIn("Rechazada", fila_redis[0])

    def test_ninguna_mejora_aplicada_por_defecto(self) -> None:
        self.assertIn("ninguna aplicada", self.doc)
        self.assertIn("NOT_VERIFIED", self.doc)


if __name__ == "__main__":
    unittest.main()
