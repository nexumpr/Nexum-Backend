"""E015: el certificador exige el aviso autorizado (versión, SHA-256 del content y fecha).

Pruebas locales sin red: ejercitan la verificación con el contenido real del repositorio.
No sustituyen la certificación HTTP contra el runtime desplegado.
"""

from __future__ import annotations

import hashlib
import os
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

RAIZ = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(RAIZ / "herramientas" / "certificacion"))

import escenarios  # noqa: E402
import nucleo  # noqa: E402

PRIVACY = RAIZ / "internal" / "application" / "privacy"
FECHA = "2026-12-02T00:00:00Z"


def _referencia():
    fuente = (PRIVACY / "notice.go").read_text(encoding="utf-8")
    version = re.search(r'VersionAviso\s*=\s*"([^"]+)"', fuente).group(1)
    archivo = re.search(r"//go:embed\s+(aviso_[A-Za-z0-9_]+\.txt)", fuente).group(1)
    return version, (PRIVACY / archivo).read_text(encoding="utf-8")


def _verificar(version, efectivo, contenido, esperado=FECHA):
    r = nucleo.Resultado("E015", "aviso")
    entorno = {"NEXUM_E015_EFFECTIVE_AT_ESPERADO": esperado} if esperado is not None else {}
    with mock.patch.dict(os.environ, entorno, clear=False):
        if esperado is None:
            os.environ.pop("NEXUM_E015_EFFECTIVE_AT_ESPERADO", None)
        escenarios._verificar_aviso_autorizado(r, version, efectivo, contenido)
    return r


class AvisoAutorizado(unittest.TestCase):
    def test_el_runtime_del_repo_sirve_la_v3_autorizada(self):
        version, contenido = _referencia()
        self.assertEqual("2026-11-v3", version)
        self.assertEqual(
            "1d246b1c3855c4f34b5ec430b93474b039f7cbec2c64264db61fc6de57d11538",
            hashlib.sha256(contenido.encode("utf-8")).hexdigest(),
        )

    def test_contenido_version_y_fecha_correctos_pasan(self):
        version, contenido = _referencia()
        r = _verificar(version, FECHA, contenido)
        self.assertEqual(nucleo.PASS, r.estado_final(), r.checks)

    def test_contenido_antiguo_v2_es_content_mismatch(self):
        _, _ = _referencia()
        v2 = (PRIVACY / "aviso_2026_11_v2.txt").read_text(encoding="utf-8")
        r = _verificar("2026-11-v2", "2026-11-18T00:00:00Z", v2)
        self.assertEqual(nucleo.CONTENT_MISMATCH, r.estado_final(), r.checks)

    def test_contenido_alterado_un_byte_falla(self):
        version, contenido = _referencia()
        r = _verificar(version, FECHA, contenido + " ")
        self.assertEqual(nucleo.CONTENT_MISMATCH, r.estado_final(), r.checks)

    def test_version_distinta_falla(self):
        _, contenido = _referencia()
        r = _verificar("2026-11-v2", FECHA, contenido)
        self.assertEqual(nucleo.CONTENT_MISMATCH, r.estado_final(), r.checks)

    def test_fecha_distinta_de_la_autorizada_falla(self):
        version, contenido = _referencia()
        r = _verificar(version, "2026-11-18T00:00:00Z", contenido)
        self.assertEqual(nucleo.CONTENT_MISMATCH, r.estado_final(), r.checks)

    def test_fecha_con_zona_horaria_equivalente_pasa(self):
        version, contenido = _referencia()
        r = _verificar(version, "2026-12-01T18:00:00-06:00", contenido)
        self.assertEqual(nucleo.PASS, r.estado_final(), r.checks)

    def test_sin_fecha_esperada_queda_bloqueado_no_pass(self):
        version, contenido = _referencia()
        r = _verificar(version, FECHA, contenido, esperado=None)
        self.assertNotEqual(nucleo.PASS, r.estado_final(), r.checks)

    def test_fecha_servida_invalida_falla(self):
        version, contenido = _referencia()
        r = _verificar(version, "ayer", contenido)
        self.assertEqual(nucleo.CONTENT_MISMATCH, r.estado_final(), r.checks)

    def test_content_no_cadena_falla(self):
        version, _ = _referencia()
        r = _verificar(version, FECHA, None)
        self.assertNotEqual(nucleo.PASS, r.estado_final(), r.checks)


if __name__ == "__main__":
    unittest.main()
