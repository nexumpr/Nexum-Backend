"""Contrato del validador de CD asistido (Q31).

Casos:
  - positivo completo (fixture sintetico, claramente etiquetado como prueba);
  - datos reales de v0.23.0 leidos de `git`/`gh` en la sesion de autoria: el
    bloque de release (tag, commit, CI run, binario, SBOM, rollback) es valido;
  - el mismo release real SIN plan/apply/verificacion se rechaza (fallo cerrado);
  - negativas: SHA40 invalido, hash de binario no hex64, automatico sin OIDC,
    release sin rollback, apply sin plan verificado, campo desconocido, JSON
    ilegible, autorizacion con otro commit, verificacion con una instancia y
    rollback igual al release.

No consulta AWS ni ejecuta Terraform.
"""
from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import herramientas.verificar_cd_asistido as cd

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "cd_asistido"


def _sintetico() -> dict:
    return json.loads((FIXTURES / "completo_sintetico.json").read_text(encoding="utf-8"))


def _real() -> dict:
    return json.loads((FIXTURES / "v0230_release_real.json").read_text(encoding="utf-8"))


def _errores(datos: dict) -> list[str]:
    return cd.validar(datos)


def _tiene(errores: list[str], codigo: str) -> bool:
    return any(error == codigo or error.startswith(codigo + ":") for error in errores)


def _ejecutar(ruta: Path) -> tuple[int, str]:
    salida = io.StringIO()
    with contextlib.redirect_stdout(salida):
        codigo = cd.main([str(ruta)])
    return codigo, salida.getvalue()


class Positivos(unittest.TestCase):
    def test_fixture_sintetico_completo(self) -> None:
        self.assertEqual(_errores(_sintetico()), [])

    def test_datos_reales_v0230_bloque_de_release(self) -> None:
        self.assertEqual(cd.verificar_campos_de_release(_real()), [])

    def test_datos_reales_v0230_sin_plan_se_rechaza(self) -> None:
        errores = _errores(_real())
        for esperado in (
            "FALTA_AUTORIZACION_HUMANA",
            "FALTA_PLAN",
            "FALTA_GUARDIA",
            "FALTA_APPLY",
            "FALTA_VERIFICACION_POST",
        ):
            self.assertTrue(_tiene(errores, esperado), f"falta {esperado}: {errores}")

    def test_cli_positivo(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            ruta = Path(temporal) / "cd.json"
            ruta.write_text(json.dumps(_sintetico()), encoding="utf-8")
            codigo, salida = _ejecutar(ruta)
        self.assertEqual(codigo, 0, salida)
        self.assertIn("CD_ASISTIDO_OK", salida)


class Negativos(unittest.TestCase):
    def test_commit_no_sha40(self) -> None:
        datos = _sintetico()
        datos["commit_runtime"] = "abc"
        self.assertTrue(_tiene(_errores(datos), "COMMIT_INVALIDO"))

    def test_binario_hash_no_es_64_hex(self) -> None:
        datos = _sintetico()
        datos["binario"]["sha256"] = "f" * 63
        self.assertTrue(_tiene(_errores(datos), "BINARIO_SHA256_INVALIDO"))

    def test_cd_automatico_sin_oidc(self) -> None:
        datos = _sintetico()
        datos["cd_automatico"] = True
        self.assertTrue(_tiene(_errores(datos), "CD_AUTOMATICO_SIN_OIDC"))

    def test_release_sin_rollback(self) -> None:
        datos = _sintetico()
        del datos["rollback"]
        self.assertTrue(_tiene(_errores(datos), "FALTA_ROLLBACK"))

    def test_rollback_igual_al_release(self) -> None:
        datos = _sintetico()
        datos["rollback"]["release_previo"] = datos["release_id"]
        self.assertTrue(_tiene(_errores(datos), "ROLLBACK_IGUAL_AL_RELEASE"))

    def test_apply_sin_plan_verificado(self) -> None:
        datos = _sintetico()
        datos["guardia"]["resultado"] = "PLAN_RECHAZADO"
        errores = _errores(datos)
        self.assertTrue(_tiene(errores, "GUARDIA_NO_ACEPTADA"), errores)
        self.assertTrue(_tiene(errores, "APPLY_SIN_PLAN_VERIFICADO"), errores)

    def test_campo_desconocido(self) -> None:
        datos = _sintetico()
        datos["aprobado_por_ia"] = True
        self.assertTrue(any(e.startswith("CAMPO_DESCONOCIDO") for e in _errores(datos)))

    def test_autorizacion_con_otro_commit(self) -> None:
        datos = _sintetico()
        datos["autorizacion_humana"]["sha40"] = "9" * 40
        self.assertTrue(_tiene(_errores(datos), "AUTORIZACION_SHA_DISTINTO"))

    def test_verificacion_con_una_instancia(self) -> None:
        datos = _sintetico()
        datos["verificacion_post"]["instancias"] = 1
        self.assertTrue(_tiene(_errores(datos), "VERIFICACION_INSTANCIAS_INSUFICIENTES"))

    def test_json_ilegible(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            ruta = Path(temporal) / "roto.json"
            ruta.write_text("{no es json", encoding="utf-8")
            codigo, salida = _ejecutar(ruta)
        self.assertEqual(codigo, 2, salida)
        self.assertIn("CD_ASISTIDO_ILEGIBLE", salida)

    def test_cli_rechazo_devuelve_1(self) -> None:
        datos = _sintetico()
        datos["apply"]["resultado"] = "FALLIDO"
        with tempfile.TemporaryDirectory() as temporal:
            ruta = Path(temporal) / "cd.json"
            ruta.write_text(json.dumps(datos), encoding="utf-8")
            codigo, salida = _ejecutar(ruta)
        self.assertEqual(codigo, 1, salida)
        self.assertIn("APPLY_NO_APLICADO", salida)


if __name__ == "__main__":
    unittest.main()
