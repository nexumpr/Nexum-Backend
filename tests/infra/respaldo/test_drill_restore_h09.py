"""Contrato del drill PITR H09: aislado, sin Scan y sin mutar producción."""

from __future__ import annotations

import json
import re
import unittest
from datetime import datetime
from decimal import Decimal
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[3]
PLAN = RAIZ / "sdd" / "_control" / "H09" / "drill_restore_pitr_plan.json"
DOC = RAIZ / "sdd" / "_control" / "H09" / "DRILL_RESTORE_PITR.md"


def _plan() -> dict:
    return json.loads(PLAN.read_text(encoding="utf-8"))


class IdentidadYVentana(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.datos = _plan()

    def test_estado_no_ejecutado(self) -> None:
        self.assertEqual(self.datos["estado"], "PREPARADO_NO_EJECUTADO")
        texto = DOC.read_text(encoding="utf-8").lower()
        self.assertIn("preparado_no_ejecutado", texto)
        self.assertIn("no ejecutado", texto)
        self.assertIn("no se ejecuta", texto)

    def test_cuenta_region_perfil(self) -> None:
        self.assertEqual(self.datos["cuenta"], "713797602090")
        self.assertEqual(self.datos["region"], "us-east-2")
        self.assertEqual(self.datos["perfil"], "nexum")

    def test_destino_aislado(self) -> None:
        origen = self.datos["tabla_origen"]
        destino = self.datos["tabla_destino_ejemplo"]
        self.assertEqual(origen, "NEXUM_CORE_H08I")
        self.assertNotEqual(origen, destino)
        self.assertRegex(destino, self.datos["patron_destino"])
        self.assertRegex(destino, r"^NEXUM_CORE_RESTORE_[a-z0-9][a-z0-9_-]{3,40}$")
        self.assertNotIn(destino, ("NEXUM_CORE_H08I", "NEXUM_CORE_h08i"))

    def test_destino_generado_no_fijo(self) -> None:
        self.assertNotIn("tabla_destino", self.datos)
        self.assertIn("yyyyMMddHHmmss", self.datos["tabla_destino_formato"])
        for texto in (json.dumps(self.datos), DOC.read_text(encoding="utf-8")):
            self.assertNotRegex(texto, r"NEXUM_CORE_RESTORE_h09_20261201(?![0-9])")
            self.assertNotIn("RESTORE_h09f", texto)

    def test_ventana_coherente(self) -> None:
        inicio = datetime.strptime(self.datos["ventana"]["inicio_utc"], "%Y-%m-%dT%H:%M:%SZ")
        fin = datetime.strptime(self.datos["ventana"]["fin_utc"], "%Y-%m-%dT%H:%M:%SZ")
        self.assertLess(inicio, fin)
        self.assertLessEqual((fin - inicio).total_seconds() / 60, self.datos["ventana"]["duracion_max_min"])
        self.assertEqual(inicio.date(), fin.date())

    def test_instante_no_fijo_y_desde_pitr(self) -> None:
        self.assertNotIn("punto_restauracion_utc", self.datos)
        instante = self.datos["instante_restauracion"]
        self.assertIs(instante["fijo"], False)
        self.assertIn("describe-continuous-backups", instante["fuente"])
        self.assertIn("LatestRestorableDateTime", instante["regla"])
        self.assertGreater(instante["margen_s"], 0)
        self.assertIn("rpo_observado", self.datos["medicion"])
        self.assertIn("rto_observado", self.datos["medicion"])
        self.assertEqual(self.datos["medicion"]["ratificacion"], "RTO_RPO_PENDING_HUMAN_APPROVAL")

    def test_gate_solicitado(self) -> None:
        self.assertEqual(self.datos["gate_requerido"], "APRUEBO_DRILL_RESTORE_PITR_H09_20261201")
        texto = DOC.read_text(encoding="utf-8")
        self.assertIn("APRUEBO_DRILL_RESTORE_PITR_H09_20261201", texto)
        self.assertNotIn("APRUEBO_COSTE_RESTORE", texto)

    def test_gate_limpieza_separado(self) -> None:
        self.assertEqual(self.datos["gate_limpieza"], "APRUEBO_LIMPIEZA_RESTORE_PITR_H09_20261201")
        self.assertNotEqual(self.datos["gate_limpieza"], self.datos["gate_requerido"])
        self.assertTrue(self.datos["limpieza"]["gate_separado"])
        self.assertIn(self.datos["gate_limpieza"], DOC.read_text(encoding="utf-8"))


class Coste(unittest.TestCase):
    def test_coste_calculado_a_mano(self) -> None:
        coste = _plan()["coste"]
        self.assertEqual(Decimal(coste["gb_restauracion_conservador"]), Decimal("1"))
        self.assertEqual(Decimal(coste["precio_usd_gb"]), Decimal("0.15"))
        self.assertEqual(
            Decimal(coste["gb_restauracion_conservador"]) * Decimal(coste["precio_usd_gb"]),
            Decimal(coste["coste_estimado_conservador_usd"]),
        )
        self.assertEqual(Decimal(coste["coste_maximo_autorizado_usd"]), Decimal("1.00"))
        self.assertIn("MATRIZ_FINOPS_130", coste["fuente_precio"])
        self.assertIn("no se revalidó hoy", coste["supuesto"])

    def test_tamano_origen(self) -> None:
        coste = _plan()["coste"]
        self.assertEqual(coste["tamano_origen_bytes"], 668786)
        self.assertEqual(Decimal(coste["tamano_origen_gb"]), Decimal("0.000638"))


class ComandosSeguros(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.datos = _plan()
        cls.comandos = cls.datos["comandos"]

    def _todos(self) -> list[list[str]]:
        return list(self.comandos.values())

    def test_todos_incluyen_region_y_perfil(self) -> None:
        for nombre, comando in self.comandos.items():
            with self.subTest(comando=nombre):
                self.assertIn("--region", comando)
                self.assertIn("us-east-2", comando)
                self.assertIn("--profile", comando)
                self.assertIn("nexum", comando)

    def test_restore_solo_a_tabla_nueva(self) -> None:
        restore = self.comandos["restore"]
        self.assertIn("restore-table-to-point-in-time", restore)
        indice_origen = restore.index("--source-table-name") + 1
        indice_destino = restore.index("--target-table-name") + 1
        self.assertEqual(restore[indice_origen], self.datos["tabla_origen"])
        self.assertEqual(restore[indice_destino], "{DESTINO}")
        self.assertIn("--restore-date-time", restore)
        self.assertEqual(restore[restore.index("--restore-date-time") + 1], "{INSTANTE}")
        self.assertNotRegex(" ".join(restore), r"\d{4}-\d{2}-\d{2}T")
        self.assertIn("--sse-specification-override", restore)
        self.assertIn("--billing-mode-override", restore)
        # Flags inexistentes en restore-table-to-point-in-time (AWS CLI v2).
        self.assertNotIn("--billing-mode", restore)
        self.assertNotIn("--sse-specification-enabled", restore)
        for ruta in (DOC, DOC.parents[1] / "H08" / "COMANDOS_MANUALES_H09F.md"):
            texto = ruta.read_text(encoding="utf-8")
            self.assertNotRegex(texto, r"(?m)^\s*--(billing-mode|sse-specification-enabled)(?![-\w])", ruta.name)
            self.assertNotIn("dynamodb scan", texto, ruta.name)
            self.assertIn("--return-consumed-capacity", texto, ruta.name)

    def test_sin_scan(self) -> None:
        self.assertTrue(self.datos["consultas_sin_scan"])
        for nombre, comando in self.comandos.items():
            with self.subTest(comando=nombre):
                self.assertNotIn("scan", [parte.lower() for parte in comando])
                self.assertNotIn("Scan", comando)
        self.assertIn("Query", self.datos["consultas_permitidas"])

    def test_sin_mutacion_de_produccion(self) -> None:
        prohibidos = ("put-item", "update-item", "delete-item", "batch-write-item")
        for nombre, comando in self.comandos.items():
            with self.subTest(comando=nombre):
                for prohibido in prohibidos:
                    self.assertNotIn(prohibido, [parte.lower() for parte in comando])
        limpieza = self.comandos["limpieza"]
        self.assertIn("delete-table", limpieza)
        self.assertEqual(limpieza[limpieza.index("--table-name") + 1], "{DESTINO}")
        self.assertNotIn(self.datos["tabla_origen"], limpieza)
        proteccion = self.comandos["desactivar_proteccion_destino"]
        self.assertEqual(proteccion[proteccion.index("--table-name") + 1], "{DESTINO}")
        self.assertNotIn(self.datos["tabla_origen"], proteccion)
        for nombre in ("etiquetar_destino", "esperar_activa", "consulta_particion_sintetica", "verificar_sse_destino"):
            self.assertNotIn(self.datos["tabla_origen"], self.comandos[nombre], nombre)

    def test_consulta_por_particion(self) -> None:
        consulta = self.comandos["consulta_particion_sintetica"]
        self.assertIn("query", consulta)
        self.assertIn("--key-condition-expression", consulta)
        self.assertIn("--select", consulta)
        self.assertIn("COUNT", consulta)
        self.assertIn("--consistent-read", consulta)
        self.assertNotIn(self.datos["tabla_origen"], consulta)

    def test_confirmar_origen_intacto(self) -> None:
        comando = self.comandos["confirmar_origen_intacto"]
        self.assertIn("describe-table", comando)
        self.assertEqual(comando[comando.index("--table-name") + 1], self.datos["tabla_origen"])


class RtoRpo(unittest.TestCase):
    def test_trece_fases_en_orden(self) -> None:
        fases = _plan()["fases_rto_rpo"]
        esperadas = [
            "incidente",
            "contencion",
            "pausa_escrituras",
            "identificacion_respaldo",
            "verificacion",
            "revision_finops",
            "gate_humano",
            "restore_aislado",
            "validacion_financiera",
            "reconciliacion",
            "reanudacion",
            "monitoreo",
            "cierre",
        ]
        self.assertEqual(fases, esperadas)
        solicitud = _plan()["medicion_rto_rpo"]["solicitud"]
        self.assertEqual([fase["nombre"] for fase in solicitud["fases"]], esperadas)
        self.assertEqual(len(solicitud["fases"]), 13)

    def test_plantilla_no_acredita_medicion(self) -> None:
        solicitud = _plan()["medicion_rto_rpo"]["solicitud"]
        self.assertTrue(all(fase["duracion_min"] == 0 for fase in solicitud["fases"]))
        self.assertIn("plantilla", _plan()["medicion_rto_rpo"]["nota"].lower())
        self.assertIn("no acredita", _plan()["medicion_rto_rpo"]["nota"].lower())


class Prohibiciones(unittest.TestCase):
    def test_prohibiciones_explicitas(self) -> None:
        texto = " ".join(_plan()["prohibiciones"]).lower()
        self.assertIn("no restaurar sobre nexum_core_h08i", texto)
        self.assertIn("no usar scan", texto)
        self.assertIn("no conectar la tabla restaurada", texto)
        self.assertIn("no ejecutar sin gate humano", texto)

    def test_criterios_de_exito(self) -> None:
        criterios = _plan()["criterios_exito"]
        self.assertGreaterEqual(len(criterios), 8)
        texto = " ".join(criterios).lower()
        self.assertIn("active", texto)
        self.assertIn("resourcenotfound", texto.replace(" ", ""))
        self.assertIn("rto", texto)
        self.assertIn("rpo", texto)

    def test_documento_menciona_cleanup_y_aborto(self) -> None:
        texto = DOC.read_text(encoding="utf-8").lower()
        for marca in ("cleanup", "aborto", "nexum_core_restore_h09_<yyyymmddhhmmss>", "no ejecutado", "sustituye"):
            self.assertIn(marca, texto)


class UnicoProcedimiento(unittest.TestCase):
    def test_historico_remite_al_documento_unico(self) -> None:
        h08 = (RAIZ / "sdd" / "_control" / "H08" / "RESTORE_DRILL_H09F.md").read_text(encoding="utf-8")
        self.assertIn("SUSTITUIDO POR", h08)
        self.assertIn("sdd/_control/H09/DRILL_RESTORE_PITR.md", h08)
        self.assertNotIn("aws dynamodb restore-table-to-point-in-time \\", h08.split("## Historial", 1)[0])

    def test_doc_separa_rto_observado_de_objetivo_y_cita_filas(self) -> None:
        texto = DOC.read_text(encoding="utf-8")
        for marca in ("RTO observado", "RPO observado", "RTO_RPO_PENDING_HUMAN_APPROVAL", "Q20", "Q34",
                      "al menos un drill AWS", "disponibilidad integral", "ResourceNotFoundException",
                      "protección de eliminación", "NOT_VERIFIED"):
            self.assertIn(marca, texto)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
