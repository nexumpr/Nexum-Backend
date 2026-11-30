"""Contrato de la matriz Android: 75 operaciones y cobertura completa E001-E075."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))

from herramientas import generar_matriz_android as matriz  # noqa: E402


class MatrizAndroidTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.contrato = matriz.cargar_contrato()
        cls.filas = matriz.operaciones(cls.contrato)
        cls.texto = matriz.generar(cls.contrato)

    def test_contrato_tiene_75_operaciones_y_ninguna_falta(self) -> None:
        eids = [fila["eid"] for fila in self.filas]
        esperados = [f"E{i:03d}" for i in range(1, 76)]
        self.assertEqual(len(self.filas), 75, f"operaciones observadas: {len(self.filas)}")
        self.assertEqual(sorted(eids), esperados)
        self.assertEqual(len(set(eids)), 75, "hay E-ID duplicados")

    def test_tabla_markdown_tiene_75_filas_y_cada_eid_una_vez(self) -> None:
        filas_tabla = [
            linea for linea in self.texto.splitlines()
            if linea.startswith("| E0") and linea.count("|") >= 12
        ]
        self.assertEqual(len(filas_tabla), 75)
        for i in range(1, 76):
            eid = f"E{i:03d}"
            self.assertEqual(
                sum(1 for linea in filas_tabla if linea.startswith(f"| {eid} |")),
                1,
                f"{eid} debe aparecer exactamente una vez",
            )

    def test_generacion_determinista(self) -> None:
        self.assertEqual(self.texto, matriz.generar(self.contrato))

    def test_secciones_android_obligatorias(self) -> None:
        for titulo in (
            "## 2. Autenticación, refresh y revocación",
            "## 3. Montos: string decimal, nunca float",
            "## 4. Fechas, horas y zonas IANA",
            "## 5. Códigos HTTP por familia",
            "## 6. Reintentos seguros",
            "## 7. Campos opcionales, nullable y estados vacíos",
            "## 8. Semántica E074 y E055",
        ):
            self.assertIn(titulo, self.texto)

    def test_e055_y_e074_documentados(self) -> None:
        self.assertIn("hasEnoughData=false", self.texto)
        self.assertIn("scope=\"sandbox\"", self.texto)
        self.assertIn("SES Sandbox", self.texto)
        self.assertIn("sandbox", self.texto.lower())

    def test_conteo_de_publicas_y_bearer_desde_el_yaml(self) -> None:
        publicas = sum(1 for fila in self.filas if fila["auth"] == "Pública")
        self.assertEqual(publicas, 13)
        self.assertEqual(len(self.filas) - publicas, 62)


if __name__ == "__main__":
    unittest.main()
