"""Pruebas del ensayo de rotación de secretos H09 (sin AWS y sin secretos reales)."""

from __future__ import annotations

import base64
import json
import sys
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ / "herramientas"))

import ensayar_rotacion_secretos_h09 as rot  # noqa: E402


def _clave32(semilla: str) -> str:
    return base64.b64encode((semilla.encode("utf-8") * 32)[:32]).decode("ascii")


def _bundle(version: str = "v2", *, extra: dict | None = None, remove: tuple[str, ...] = (), app_env: str = "PRODUCTION") -> dict:
    variables = {
        "APP_ENV": app_env,
        "AWS_REGION": "us-east-2",
        "DYNAMODB_TABLE": "NEXUM_CORE_H08I",
        "REDIS_ADDR": "redis:6379",
        "REDIS_TLS": "true",
        "REDIS_USER": "nexum-app",
        "JWT_KEY_ID": "nexum-rsa-key-v1",
        "JWT_PRIVATE_KEY_PEM_B64": base64.b64encode(b"sintetico" * 4).decode("ascii"),
        "LOGIN_RATE_LIMIT_HMAC_KEY_B64": _clave32("login"),
        "NEXUM_PUSH_TOKEN_KEY_B64": _clave32("push"),
        "NEXUM_NOTIFICATION_CURSOR_KEY_B64": _clave32("cursor"),
        "PASSWORD_RESET_SEAL_KEY_B64": _clave32("seal"),
        "NEXUM_FCM_PROJECT_ID": "proyecto-sintetico",
        "NEXUM_FCM_CREDENTIALS_JSON": json.dumps({"type": "service_account", "project_id": "sintetico"}),
        "NEXUM_FCM_TIMEOUT_MS": "5000",
    }
    if extra:
        variables.update(extra)
    for clave in remove:
        variables.pop(clave, None)
    return {"version": version, "variables": variables}


def _contenido(datos: dict) -> bytes:
    return json.dumps(datos, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


class Esquema(unittest.TestCase):
    def test_bundle_valido(self) -> None:
        normalizado = rot.validar_bundle(_bundle())
        self.assertEqual(normalizado["version"], "v2")
        self.assertIn("APP_ENV", normalizado["variables"])

    def test_sin_app_env_falla(self) -> None:
        with self.assertRaises(rot.ErrorRotacion):
            rot.validar_bundle(_bundle(remove=("APP_ENV",)))

    def test_variables_vacias_falla(self) -> None:
        with self.assertRaises(rot.ErrorRotacion):
            rot.validar_bundle({"version": "v2", "variables": {}})

    def test_version_invalida_falla(self) -> None:
        with self.assertRaises(rot.ErrorRotacion):
            rot.validar_bundle({"version": "tres", "variables": {"APP_ENV": "PRODUCTION"}})

    def test_clave_invalida_falla(self) -> None:
        datos = _bundle(extra={"clave-minuscula": "x"})
        with self.assertRaises(rot.ErrorRotacion):
            rot.validar_bundle(datos)

    def test_valor_con_salto_falla(self) -> None:
        datos = _bundle(extra={"APP_ENV": "PRODUCTION\nINJECTED"})
        with self.assertRaises(rot.ErrorRotacion):
            rot.validar_bundle(datos)

    def test_base64_invalido_falla(self) -> None:
        datos = _bundle(extra={"LOGIN_RATE_LIMIT_HMAC_KEY_B64": "no-es-base64"})
        with self.assertRaises(rot.ErrorRotacion):
            rot.validar_bundle(datos)

    def test_clave_de_32_bytes_exigida(self) -> None:
        datos = _bundle(extra={"LOGIN_RATE_LIMIT_HMAC_KEY_B64": base64.b64encode(b"corta").decode("ascii")})
        with self.assertRaises(rot.ErrorRotacion):
            rot.validar_bundle(datos)

    def test_fcm_invalido_falla(self) -> None:
        datos = _bundle(extra={"NEXUM_FCM_CREDENTIALS_JSON": "{no-json"})
        with self.assertRaises(rot.ErrorRotacion):
            rot.validar_bundle(datos)

    def test_material_real_sintetico_detectado(self) -> None:
        datos = _bundle(extra={"NEXUM_FCM_PROJECT_ID": "AKIA" + "A" * 16})
        with self.assertRaises(rot.ErrorRotacion):
            rot.validar_bundle(datos)


class Rotacion(unittest.TestCase):
    def setUp(self) -> None:
        self.actual = rot.Bundle.desde_contenido("v2", _contenido(_bundle("v2")))
        self.nuevo = rot.Bundle.desde_contenido("v3", _contenido(_bundle("v3", extra={"NEXUM_FCM_PROJECT_ID": "nuevo"})))

    def test_comparacion_compatible(self) -> None:
        comparacion = rot.comparar_bundles(self.actual, self.nuevo)
        self.assertTrue(comparacion["compatible"])
        self.assertEqual(comparacion["variables_nuevas"], [])
        self.assertEqual(comparacion["variables_eliminadas"], [])
        self.assertIn("NEXUM_FCM_PROJECT_ID", comparacion["variables_cambiadas"])

    def test_rotacion_con_if_match_correcto(self) -> None:
        almacen = rot.AlmacenSimulado(self.actual)
        publicado = almacen.put(self.nuevo.contenido, version_id="v3", if_match=self.actual.etag)
        self.assertEqual(publicado.version, "v3")
        self.assertEqual(len(almacen.historial()), 2)
        self.assertEqual(almacen.actual.sha256, self.nuevo.sha256)

    def test_rotacion_con_if_match_obsoleto(self) -> None:
        almacen = rot.AlmacenSimulado(self.actual)
        with self.assertRaises(rot.ErrorRotacion) as contexto:
            almacen.put(self.nuevo.contenido, version_id="v3", if_match='"obsoleto"')
        self.assertIn("PRECONDICION_FALLIDA_412", str(contexto.exception))

    def test_sin_if_match_falla(self) -> None:
        almacen = rot.AlmacenSimulado(self.actual)
        with self.assertRaises(rot.ErrorRotacion) as contexto:
            almacen.put(self.nuevo.contenido, version_id="v3")
        self.assertIn("IF_MATCH_OBLIGATORIO", str(contexto.exception))

    def test_variable_eliminada_rechaza(self) -> None:
        nuevo = rot.Bundle.desde_contenido(
            "v3", _contenido(_bundle("v3", remove=("NEXUM_PUSH_TOKEN_KEY_B64",)))
        )
        comparacion = rot.comparar_bundles(self.actual, nuevo)
        self.assertFalse(comparacion["compatible"])
        self.assertIn("NEXUM_PUSH_TOKEN_KEY_B64", comparacion["variables_eliminadas"])

    def test_version_no_incrementa_rechaza(self) -> None:
        nuevo = rot.Bundle.desde_contenido("v2", _contenido(_bundle("v2", extra={"APP_ENV": "STAGING"})))
        comparacion = rot.comparar_bundles(self.actual, nuevo)
        self.assertFalse(comparacion["compatible"])
        self.assertTrue(any("VERSION_NO_INCREMENTA" in motivo for motivo in comparacion["motivos"]))

    def test_rollback_restaura_contenido(self) -> None:
        almacen = rot.AlmacenSimulado(self.actual)
        almacen.put(self.nuevo.contenido, version_id="v3", if_match=self.actual.etag)
        resultado = almacen.restaurar(
            version_id_objetivo="v2",
            version_id_nuevo="v4-rollback",
            if_match=almacen.actual.etag,
        )
        self.assertEqual(resultado["estado"], "ROLLBACK_SIMULADO")
        self.assertTrue(resultado["contenido_restaurado"])
        self.assertEqual(almacen.actual.version, "v2")
        self.assertEqual(almacen.actual.sha256, self.actual.sha256)

    def test_historial_no_expone_valores(self) -> None:
        almacen = rot.AlmacenSimulado(self.actual)
        almacen.put(self.nuevo.contenido, version_id="v3", if_match=self.actual.etag)
        texto = json.dumps(almacen.historial())
        self.assertNotIn("PRODUCTION", texto)
        self.assertNotIn(_clave32("login"), texto)
        self.assertIn("variables_nombres", texto)


class Rollout(unittest.TestCase):
    def test_plan_correcto(self) -> None:
        plan = rot.plan_rollout(nodos=2, maximo=3, min_healthy=100)
        self.assertTrue(plan["aceptado"])
        self.assertEqual(plan["estado"], "ROTACION_ROLLING_NO_DESTRUCTIVA")
        self.assertFalse(plan["interrupcion_servicio_esperada"])
        self.assertFalse(plan["reinicio_simultaneo"])
        self.assertTrue(plan["no_requiere_reinicio_destructivo"])

    def test_maximo_dos_rechaza(self) -> None:
        plan = rot.plan_rollout(nodos=2, maximo=2, min_healthy=100)
        self.assertFalse(plan["aceptado"])
        self.assertTrue(any("CAPACIDAD_TRANSITORIA_INSUFICIENTE" in p for p in plan["problemas"]))

    def test_reinicio_simultaneo_rechaza(self) -> None:
        plan = rot.plan_rollout(reinicio_simultaneo=True)
        self.assertFalse(plan["aceptado"])
        self.assertTrue(any("REINICIO_DESTRUCTIVO" in p for p in plan["problemas"]))

    def test_sin_instance_refresh_rechaza(self) -> None:
        plan = rot.plan_rollout(usa_instance_refresh=False)
        self.assertFalse(plan["aceptado"])
        self.assertTrue(any("MECANISMO_NO_VERIFICADO" in p for p in plan["problemas"]))


class Cli(unittest.TestCase):
    def test_validar_no_muestra_valores(self) -> None:
        carpeta = Path(tempfile.mkdtemp(prefix="h09-rot-cli-"))
        ruta = carpeta / "v3.json"
        ruta.write_text(json.dumps(_bundle("v3")), encoding="utf-8")
        codigo, resultado = rot.ejecutar(["validar", "--bundle", str(ruta)])
        self.assertEqual(codigo, 0)
        texto = json.dumps(resultado)
        self.assertNotIn(_clave32("login"), texto)
        self.assertIn("variables_nombres", texto)

    def test_rotar_cli_rechaza_if_match_obsoleto(self) -> None:
        carpeta = Path(tempfile.mkdtemp(prefix="h09-rot-cli-"))
        actual = carpeta / "v2.json"
        nuevo = carpeta / "v3.json"
        actual.write_text(json.dumps(_bundle("v2")), encoding="utf-8")
        nuevo.write_text(json.dumps(_bundle("v3")), encoding="utf-8")
        codigo, resultado = rot.ejecutar(
            [
                "rotar",
                "--actual",
                str(actual),
                "--nuevo",
                str(nuevo),
                "--version-id",
                "v3",
                "--if-match",
                '"obsoleto"',
            ]
        )
        self.assertEqual(codigo, 1)
        self.assertEqual(resultado["estado"], "ROTACION_RECHAZADA")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
