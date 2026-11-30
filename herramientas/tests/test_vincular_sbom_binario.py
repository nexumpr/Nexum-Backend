"""Pruebas del vinculo SBOM <-> binario (H09-1). Sin red y sin syft."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

HERRAMIENTAS = Path(__file__).resolve().parents[1]
if str(HERRAMIENTAS) not in sys.path:
    sys.path.insert(0, str(HERRAMIENTAS))

import vincular_sbom_binario as vinculo  # noqa: E402

DIGEST = "a" * 64
OTRO = "b" * 64


def _sbom() -> dict:
    return {
        "spdxVersion": "SPDX-2.3",
        "name": "nexum",
        "packages": [{"SPDXID": "SPDXRef-Package-otro", "name": "otro"}],
    }


class Vincular(unittest.TestCase):
    def test_anade_paquete_y_verifica(self) -> None:
        datos = vinculo.vincular(_sbom(), DIGEST, "v0.22.1+abc")
        self.assertEqual(vinculo.verificar_vinculo(datos, DIGEST), [])
        self.assertEqual(len(datos["packages"]), 2)
        paquete = datos["packages"][-1]
        self.assertEqual(paquete["SPDXID"], vinculo.SPDXID)
        self.assertEqual(paquete["checksums"][0]["algorithm"], "SHA256")
        self.assertEqual(paquete["checksums"][0]["checksumValue"], DIGEST)
        self.assertEqual(paquete["versionInfo"], "v0.22.1+abc")

    def test_es_idempotente(self) -> None:
        datos = vinculo.vincular(_sbom(), DIGEST)
        datos = vinculo.vincular(datos, OTRO)
        self.assertEqual(len([p for p in datos["packages"] if p["SPDXID"] == vinculo.SPDXID]), 1)
        self.assertEqual(vinculo.verificar_vinculo(datos, OTRO), [])

    def test_conserva_paquetes_previos(self) -> None:
        datos = vinculo.vincular(_sbom(), DIGEST)
        self.assertEqual(datos["packages"][0]["name"], "otro")

    def test_digest_invalido_rechazado(self) -> None:
        with self.assertRaises(vinculo.ErrorSbom):
            vinculo.vincular(_sbom(), "no-es-sha256")

    def test_spdx_invalido_rechazado(self) -> None:
        with self.assertRaises(vinculo.ErrorSbom):
            vinculo.vincular({"spdxVersion": "1.0", "packages": []}, DIGEST)

    def test_sin_packages_rechazado(self) -> None:
        with self.assertRaises(vinculo.ErrorSbom):
            vinculo.vincular({"spdxVersion": "SPDX-2.3"}, DIGEST)

    def test_packages_no_lista_rechazado(self) -> None:
        with self.assertRaises(vinculo.ErrorSbom):
            vinculo.vincular({"spdxVersion": "SPDX-2.3", "packages": {}}, DIGEST)

    def test_spdxid_ocupado_por_otro_paquete_rechazado(self) -> None:
        datos = _sbom()
        datos["packages"].append({"SPDXID": vinculo.SPDXID, "name": "intruso"})
        with self.assertRaises(vinculo.ErrorSbom):
            vinculo.vincular(datos, DIGEST)

    def test_verificar_sin_paquete_falla(self) -> None:
        problemas = vinculo.verificar_vinculo(_sbom(), DIGEST)
        self.assertTrue(any("falta el paquete" in p for p in problemas))

    def test_verificar_digest_distinto_falla(self) -> None:
        problemas = vinculo.verificar_vinculo(vinculo.vincular(_sbom(), DIGEST), OTRO)
        self.assertTrue(any("no declara el SHA-256" in p for p in problemas))

    def test_cli_vincula_y_verifica(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            ruta = Path(temporal) / "sbom.spdx.json"
            ruta.write_text(json.dumps(_sbom()), encoding="utf-8")
            codigo = vinculo.main([str(ruta), "--sha256", DIGEST, "--version", "v0.22.1", "--salida", str(ruta)])
            self.assertEqual(codigo, 0)
            datos = json.loads(ruta.read_text(encoding="utf-8"))
            self.assertEqual(vinculo.verificar_vinculo(datos, DIGEST), [])
            self.assertEqual(vinculo.main([str(ruta), "--sha256", DIGEST, "--verificar"]), 0)
            self.assertEqual(vinculo.main([str(ruta), "--sha256", OTRO, "--verificar"]), 1)

    def test_cli_verificar_falla_con_digest_invalido(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            ruta = Path(temporal) / "sbom.spdx.json"
            ruta.write_text(json.dumps(_sbom()), encoding="utf-8")
            self.assertEqual(vinculo.main([str(ruta), "--sha256", "xyz", "--verificar"]), 1)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
