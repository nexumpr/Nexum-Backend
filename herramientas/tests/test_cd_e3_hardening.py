"""Pruebas de comportamiento del hardening del CD (Q31-E3). Todo con mocks y fixtures: sin AWS ni GitHub.

Cubre: bloqueo atomico compartido, titularidad, reconciliacion IaC, recuperacion forzada, guardia de los
wrappers, publicacion S3 clasificada y reanudable, decision de recuperacion (refresh propio vs ajeno, estado
previo real, destino prohibido) y el contrato estructural del workflow (rollback solo si esta ejecucion muto).
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

import yaml

RAIZ = Path(__file__).resolve().parents[2]
HERRAMIENTAS = RAIZ / "herramientas"
sys.path.insert(0, str(HERRAMIENTAS))

import bloqueo_promocion as bq  # noqa: E402
import decidir_recuperacion as dec  # noqa: E402
import estado_refresh as er  # noqa: E402
import publicar_s3_reanudable as s3  # noqa: E402
import verificar_entorno_protegido as entorno  # noqa: E402
import verificar_reconciliacion_iac as rec  # noqa: E402

RELEASE = "v0.25.0+0123456789ab"
RELEASE_PREVIO = "v0.24.0+abcdef012345"
PWSH = shutil.which("pwsh")


def reloj(*marcas: str):
    """Reloj determinista: devuelve las marcas en orden y repite la ultima."""
    pila = list(marcas)

    def _ahora() -> str:
        return pila.pop(0) if len(pila) > 1 else pila[0]

    return _ahora


def adquirir(backend: bq.Backend, run: str = "100-1", **kw) -> dict:
    datos = {"propietario": "nexumpr", "origen": "cd", "release_id": RELEASE, "lt_objetivo": "30"}
    datos.update(kw)
    return bq.adquirir(backend, run_id=run, **datos)


SECUENCIA = ("PREFLIGHT_OK", "S3_PUBLICANDO", "S3_COMPLETA", "ASG_MAX3", "ASG_LT_APLICADA", "REFRESH_INICIADO",
             "REFRESH_COMPLETADO", "VERIFICADO")


INACTIVO = {"InstanceRefreshes": [{"InstanceRefreshId": "ffffffff-0000-0000-0000-000000000002", "Status": "Successful"}]}


def lib(backend: bq.Backend, run: str, **kw) -> dict:
    """Liberacion del PROPIETARIO (run_id esperado, confirmacion y refreshes sin actividad)."""
    datos = {"confirmo_propietario": "nexumpr", "refreshes": INACTIVO, "antiguedad_refreshes_s": 10}
    datos.update(kw)
    return bq.liberar(backend, run, **datos)


def avanzar(backend: bq.Backend, run: str, hasta: str) -> None:
    """Lleva el bloqueo por la secuencia valida hasta `hasta` (inclusive)."""
    for fase in SECUENCIA:
        extra: dict = {}
        if fase == "PREFLIGHT_OK":
            extra = {"lt_previa": "29", "release_previo": RELEASE_PREVIO, "max_size_previo": 2}
        if fase == "S3_PUBLICANDO":
            extra = {"pendientes": ["releases/x/a", "releases/x/b"]}
        if fase == "REFRESH_INICIADO":
            extra = {"refresh_id": "11111111-aaaa-bbbb-cccc-000000000001"}
        r = bq.actualizar_fase(backend, run, fase, **extra)
        assert r["ok"], (fase, r)
        if fase == hasta:
            return
    raise AssertionError(hasta)


# ----------------------------------------------------------------------------------------------
# Bloqueo: adquisicion atomica, titularidad y fallo cerrado
# ----------------------------------------------------------------------------------------------
class AdquisicionAtomica(unittest.TestCase):
    def test_dos_adquisiciones_solo_la_primera_gana(self) -> None:
        b = bq.BackendMemoria()
        self.assertTrue(adquirir(b, "1-1")["ok"])
        segunda = adquirir(b, "2-1", origen="asistido")
        self.assertFalse(segunda["ok"])
        self.assertEqual(segunda["codigo"], "BLOQUEO_ACTIVO")
        self.assertEqual(segunda["bloqueo"]["run_id"], "1-1")
        self.assertEqual(json.loads(b.leer())["run_id"], "1-1")

    def test_la_adquisicion_rechazada_no_modifica_el_valor(self) -> None:
        b = bq.BackendMemoria()
        adquirir(b, "1-1")
        antes = b.leer()
        escrituras = b.escrituras
        adquirir(b, "2-1")
        self.assertEqual(b.leer(), antes)
        self.assertEqual(b.escrituras, escrituras)

    def test_carrera_de_hilos_un_unico_titular(self) -> None:
        b = bq.BackendMemoria()
        resultados: list[dict] = []
        puerta = threading.Barrier(24)

        def intentar(n: int) -> None:
            puerta.wait()
            resultados.append(adquirir(b, f"{n}-1"))

        hilos = [threading.Thread(target=intentar, args=(n,)) for n in range(24)]
        for h in hilos:
            h.start()
        for h in hilos:
            h.join()
        ganadores = [r for r in resultados if r["ok"]]
        self.assertEqual(len(ganadores), 1)
        self.assertEqual(sum(1 for r in resultados if r["codigo"] == "BLOQUEO_ACTIVO"), 23)

    def test_el_mismo_run_no_es_reentrante(self) -> None:
        b = bq.BackendMemoria()
        adquirir(b, "1-1")
        self.assertFalse(adquirir(b, "1-1")["ok"])

    def test_reconciliacion_pendiente_bloquea_nuevas_promociones(self) -> None:
        b = bq.BackendMemoria()
        adquirir(b, "1-1")
        avanzar(b, "1-1", "VERIFICADO")
        self.assertTrue(bq.pasar_a_reconciliacion(b, "1-1")["ok"])
        for origen in ("cd", "asistido"):
            r = adquirir(b, "2-1", origen=origen)
            self.assertEqual(r["codigo"], "BLOQUEO_RECONCILIACION_PENDIENTE")

    def test_valor_ilegible_falla_cerrado(self) -> None:
        b = bq.BackendMemoria("esto no es json")
        self.assertEqual(adquirir(b)["codigo"], "BLOQUEO_ILEGIBLE")
        self.assertEqual(b.leer(), "esto no es json")

    def test_ssm_inaccesible_falla_cerrado_sin_escribir(self) -> None:
        b = bq.BackendMemoria(fallo_acceso=True)
        r = adquirir(b)
        self.assertEqual(r["codigo"], "ERROR_ACCESO")
        self.assertEqual(b.escrituras, 0)

    def test_entradas_invalidas_se_rechazan(self) -> None:
        b = bq.BackendMemoria()
        self.assertEqual(adquirir(b, "a b")["codigo"], "RUN_ID_INVALIDO")
        self.assertEqual(adquirir(b, origen="otro")["codigo"], "ORIGEN_INVALIDO")
        self.assertEqual(adquirir(b, release_id="v1")["codigo"], "RELEASE_ID_INVALIDO")
        self.assertEqual(adquirir(b, lt_objetivo="x")["codigo"], "LT_OBJETIVO_INVALIDO")
        self.assertEqual(adquirir(b, propietario="a;b")["codigo"], "PROPIETARIO_INVALIDO")
        self.assertIsNone(b.leer())


class Titularidad(unittest.TestCase):
    def setUp(self) -> None:
        self.b = bq.BackendMemoria()
        adquirir(self.b, "1-1")

    def test_solo_el_titular_actualiza_pasa_a_reconciliacion_o_libera(self) -> None:
        for r in (
            bq.actualizar_fase(self.b, "9-9", "PREFLIGHT_OK"),
            bq.pasar_a_reconciliacion(self.b, "9-9"),
            lib(self.b, "9-9"),
            bq.verificar_titular(self.b, "9-9"),
            bq.registrar_evento(self.b, "9-9", "CANCELADO_POR_OPERADOR"),
        ):
            self.assertEqual(r["codigo"], "NO_ES_TITULAR", r)
        self.assertEqual(json.loads(self.b.leer())["fase"], "ADQUIRIDA")
        self.assertTrue(bq.verificar_titular(self.b, "1-1")["ok"])

    def test_sin_bloqueo_nadie_es_titular(self) -> None:
        vacio = bq.BackendMemoria()
        self.assertEqual(bq.verificar_titular(vacio, "1-1")["codigo"], "SIN_BLOQUEO")
        self.assertEqual(lib(vacio, "1-1")["codigo"], "SIN_BLOQUEO")

    def test_transiciones_invalidas(self) -> None:
        malas = [("ADQUIRIDA", "ASG_MAX3"), ("ADQUIRIDA", "S3_COMPLETA"), ("ADQUIRIDA", "VERIFICADO")]
        for _, destino in malas:
            r = bq.actualizar_fase(self.b, "1-1", destino)
            self.assertEqual(r["codigo"], "TRANSICION_INVALIDA", destino)
        self.assertEqual(bq.actualizar_fase(self.b, "1-1", "INVENTADA")["codigo"], "FASE_INVALIDA")

    def test_s3_parcial_no_avanza_a_mutar_el_asg(self) -> None:
        avanzar(self.b, "1-1", "S3_PUBLICANDO")
        self.assertTrue(bq.actualizar_fase(self.b, "1-1", "S3_PARCIAL", pendientes=["releases/x/b"])["ok"])
        self.assertEqual(bq.actualizar_fase(self.b, "1-1", "ASG_MAX3")["codigo"], "TRANSICION_INVALIDA")
        self.assertEqual(bq.actualizar_fase(self.b, "1-1", "S3_PUBLICANDO")["codigo"], "TRANSICION_INVALIDA")
        self.assertEqual(json.loads(self.b.leer())["pendientes_s3"], ["releases/x/b"])

    def test_s3_parcial_exige_pendientes(self) -> None:
        avanzar(self.b, "1-1", "S3_PUBLICANDO")
        b2 = bq.BackendMemoria()
        adquirir(b2, "2-1")
        avanzar(b2, "2-1", "PREFLIGHT_OK")
        bq.actualizar_fase(b2, "2-1", "S3_PUBLICANDO")
        self.assertEqual(bq.actualizar_fase(b2, "2-1", "S3_PARCIAL")["codigo"], "S3_PARCIAL_SIN_PENDIENTES")

    def test_preflight_exige_datos_previos_y_distintos_del_objetivo(self) -> None:
        self.assertEqual(bq.actualizar_fase(self.b, "1-1", "PREFLIGHT_OK")["codigo"], "FALTAN_DATOS_PREVIOS")
        r = bq.actualizar_fase(self.b, "1-1", "PREFLIGHT_OK", lt_previa="30", release_previo=RELEASE_PREVIO, max_size_previo=2)
        self.assertEqual(r["codigo"], "LT_PREVIA_IGUAL_A_OBJETIVO")

    def test_el_estado_previo_es_inmutable_y_solo_antes_de_mutar(self) -> None:
        avanzar(self.b, "1-1", "PREFLIGHT_OK")
        r = bq.actualizar_fase(self.b, "1-1", "PREFLIGHT_OK", lt_previa="28")
        self.assertEqual(r["codigo"], "LT_PREVIA_INMUTABLE")
        avanzar_b = bq.actualizar_fase(self.b, "1-1", "S3_PUBLICANDO", pendientes=["releases/x/a"])
        self.assertTrue(avanzar_b["ok"])
        self.assertEqual(bq.actualizar_fase(self.b, "1-1", "S3_PUBLICANDO", lt_previa="29")["codigo"], "LT_PREVIA_SOLO_ANTES_DE_MUTAR")

    def test_el_id_del_refresh_es_obligatorio_e_inmutable(self) -> None:
        avanzar(self.b, "1-1", "ASG_LT_APLICADA")
        self.assertEqual(bq.actualizar_fase(self.b, "1-1", "REFRESH_INICIADO")["codigo"], "REFRESH_ID_OBLIGATORIO")
        bq.actualizar_fase(self.b, "1-1", "REFRESH_INICIADO", refresh_id="22222222-aaaa-bbbb-cccc-000000000002")
        r = bq.actualizar_fase(self.b, "1-1", "REFRESH_INICIADO", refresh_id="33333333-aaaa-bbbb-cccc-000000000003")
        self.assertEqual(r["codigo"], "REFRESH_ID_INMUTABLE")
        self.assertEqual(bq.actualizar_fase(self.b, "1-1", "REFRESH_INICIADO", refresh_id="x")["codigo"], "REFRESH_ID_INVALIDO")

    def test_liberar_solo_sin_residuo_o_con_reconciliacion_verificada(self) -> None:
        # Sin mutacion: el titular libera.
        b = bq.BackendMemoria()
        adquirir(b, "1-1")
        self.assertTrue(lib(b, "1-1")["ok"])
        self.assertIsNone(b.leer())
        # Con S3 parcial o con el ASG mutado: no.
        for hasta in ("S3_PUBLICANDO", "ASG_MAX3", "REFRESH_COMPLETADO", "VERIFICADO"):
            b = bq.BackendMemoria()
            adquirir(b, "1-1")
            avanzar(b, "1-1", hasta)
            self.assertEqual(lib(b, "1-1")["codigo"], "FASE_NO_LIBERABLE", hasta)
            self.assertIsNotNone(b.leer())

    def test_s3_completa_y_s3_no_publicado_son_liberables(self) -> None:
        b = bq.BackendMemoria()
        adquirir(b, "1-1")
        avanzar(b, "1-1", "S3_COMPLETA")
        self.assertTrue(lib(b, "1-1")["ok"])

    def test_reconciliacion_solo_desde_verificado_o_recuperada(self) -> None:
        for hasta in ("ASG_MAX3", "REFRESH_COMPLETADO"):
            b = bq.BackendMemoria()
            adquirir(b, "1-1")
            avanzar(b, "1-1", hasta)
            self.assertEqual(bq.pasar_a_reconciliacion(b, "1-1")["codigo"], "FASE_NO_RECONCILIABLE")

    def test_el_valor_pendiente_sale_del_bloqueo_no_de_un_input(self) -> None:
        b = bq.BackendMemoria()
        adquirir(b, "1-1")
        avanzar(b, "1-1", "VERIFICADO")
        r = bq.pasar_a_reconciliacion(b, "1-1")
        self.assertEqual(r["bloqueo"]["reconciliacion"]["variable"], "asg_launch_template_version")
        self.assertEqual(r["bloqueo"]["reconciliacion"]["valor"], "30")
        self.assertFalse(r["bloqueo"]["reconciliacion"]["verificada"])
        # Recuperado: lo que AWS tiene es la version previa.
        c = bq.BackendMemoria()
        adquirir(c, "1-1")
        avanzar(c, "1-1", "ASG_MAX3")
        bq.actualizar_fase(c, "1-1", "RECUPERACION_EN_CURSO")
        bq.actualizar_fase(c, "1-1", "RECUPERADA")
        self.assertEqual(bq.pasar_a_reconciliacion(c, "1-1")["bloqueo"]["reconciliacion"]["valor"], "29")

    def test_la_recuperacion_solo_se_inicia_tras_mutar(self) -> None:
        r = bq.actualizar_fase(self.b, "1-1", "RECUPERACION_EN_CURSO")
        self.assertEqual(r["codigo"], "TRANSICION_INVALIDA")

    def test_perdida_de_titularidad_durante_la_escritura_se_detecta(self) -> None:
        class Pisado(bq.BackendMemoria):
            def sobrescribir(self, valor: str) -> None:  # simula que otro reemplazo el valor tras escribir
                super().sobrescribir(json.dumps({**json.loads(valor), "run_id": "ajeno-1"}))

        b = Pisado()
        adquirir(b, "1-1")
        self.assertEqual(bq.actualizar_fase(b, "1-1", "PREFLIGHT_OK", lt_previa="29", release_previo=RELEASE_PREVIO,
                                            max_size_previo=2)["codigo"], "PERDIDA_DE_TITULARIDAD")


# ----------------------------------------------------------------------------------------------
# Sin borrado por el CD, liberacion del propietario y deteccion de clobber
# ----------------------------------------------------------------------------------------------
class SinBorradoPorElCd(unittest.TestCase):
    def test_ninguna_operacion_del_cd_elimina_el_bloqueo(self) -> None:
        class Espia(bq.BackendMemoria):
            borrados = 0

            def eliminar(self) -> None:
                Espia.borrados += 1
                super().eliminar()

        b = Espia()
        adquirir(b, "1-1")
        avanzar(b, "1-1", "VERIFICADO")
        bq.registrar_evento(b, "1-1", "CANCELADO_POR_OPERADOR")
        bq.verificar_titular(b, "1-1")
        bq.pasar_a_reconciliacion(b, "1-1")
        bq.verificar_apply(b)
        self.assertEqual(Espia.borrados, 0)
        # El propietario si puede (tras reconciliar), y es la unica via.
        self.assertFalse(lib(b, "1-1")["ok"])
        self.assertEqual(Espia.borrados, 0)

    def test_una_ejecucion_antigua_no_puede_borrar_ni_escribir_en_el_bloqueo_nuevo(self) -> None:
        b = bq.BackendMemoria()
        adquirir(b, "1-1")
        self.assertTrue(lib(b, "1-1")["ok"])           # el propietario libera la promocion 1
        self.assertTrue(adquirir(b, "2-1")["ok"])      # nueva promocion
        nuevo = b.leer()
        for r in (lib(b, "1-1"), bq.actualizar_fase(b, "1-1", "PREFLIGHT_OK"), bq.pasar_a_reconciliacion(b, "1-1"),
                  bq.registrar_evento(b, "1-1", "CANCELADO_POR_OPERADOR")):
            self.assertEqual(r["codigo"], "NO_ES_TITULAR")
        self.assertEqual(b.leer(), nuevo)

    def test_liberar_exige_el_run_id_esperado_igual_al_titular(self) -> None:
        b = bq.BackendMemoria()
        adquirir(b, "1-1")
        self.assertEqual(lib(b, "2-1")["codigo"], "NO_ES_TITULAR")
        self.assertEqual(lib(b, "")["codigo"], "RUN_ID_ESPERADO_OBLIGATORIO")
        self.assertIsNotNone(b.leer())

    def test_liberar_exige_confirmacion_y_ausencia_de_refresh_activo_verificable(self) -> None:
        b = bq.BackendMemoria()
        adquirir(b, "1-1")
        self.assertEqual(lib(b, "1-1", confirmo_propietario="otro")["codigo"], "CONFIRMACION_PROPIETARIO_INVALIDA")
        self.assertEqual(lib(b, "1-1", refreshes=None)["codigo"], "REFRESHES_NO_VERIFICABLES")
        self.assertEqual(lib(b, "1-1", antiguedad_refreshes_s=9999)["codigo"], "REFRESHES_OBSOLETOS")
        activo = {"InstanceRefreshes": [{"InstanceRefreshId": "ffffffff-0000-0000-0000-00000000000a", "Status": "InProgress"}]}
        self.assertEqual(lib(b, "1-1", refreshes=activo)["codigo"], "REFRESH_ACTIVO_NO_SE_LIBERA")
        self.assertIsNotNone(b.leer())

    def test_liberar_no_borra_con_la_reconciliacion_sin_verificar_ni_tras_mutar(self) -> None:
        b = bq.BackendMemoria()
        adquirir(b, "1-1")
        avanzar(b, "1-1", "VERIFICADO")
        self.assertEqual(lib(b, "1-1")["codigo"], "FASE_NO_LIBERABLE")
        bq.pasar_a_reconciliacion(b, "1-1")
        self.assertEqual(lib(b, "1-1")["codigo"], "RECONCILIACION_NO_VERIFICADA")

    def test_la_liberacion_no_es_atomica_pero_detecta_cambios_y_verifica_despues(self) -> None:
        class Cambia(bq.BackendMemoria):
            lecturas = 0

            def leer(self):
                valor = super().leer()
                Cambia.lecturas += 1
                if Cambia.lecturas == 2:  # entre la lectura y el borrado alguien reemplazo el valor
                    super().sobrescribir(json.dumps({**json.loads(valor), "run_id": "9-9"}))
                    return super().leer()
                return valor

        b = Cambia()
        adquirir(b, "1-1")
        r = lib(b, "1-1")
        self.assertEqual(r["codigo"], "BLOQUEO_CAMBIO_DURANTE_LIBERACION")
        self.assertIsNotNone(b.leer())

        class NoBorra(bq.BackendMemoria):
            def eliminar(self) -> None:  # el borrado "no tuvo efecto"
                pass

        c = NoBorra()
        adquirir(c, "1-1")
        self.assertEqual(lib(c, "1-1")["codigo"], "POSTVERIFICACION_BLOQUEO_PRESENTE")

    def test_forzar_tambien_exige_el_run_id_del_titular(self) -> None:
        b = bq.BackendMemoria()
        adquirir(b, "1-1")
        d = Path(tempfile.mkdtemp(prefix="fz-"))
        try:
            base = {"motivo": "recuperacion autorizada tras caida del runner", "confirmo_propietario": "nexumpr",
                    "refreshes": INACTIVO, "antiguedad_refreshes_s": 1, "evidencia_dir": d}
            self.assertEqual(bq.forzar(b, run_id_esperado="2-1", **base)["codigo"], "RUN_ID_NO_COINCIDE")
            self.assertIsNotNone(b.leer())
            self.assertTrue(bq.forzar(b, run_id_esperado="1-1", **base)["ok"])
            ilegible = bq.BackendMemoria("???")
            self.assertEqual(bq.forzar(ilegible, run_id_esperado="1-1", **base)["codigo"], "RUN_ID_NO_COINCIDE")
            self.assertTrue(bq.forzar(ilegible, run_id_esperado="ILEGIBLE", **base)["ok"])
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_no_hay_takeover_automatico(self) -> None:
        b = bq.BackendMemoria()
        adquirir(b, "1-1")
        antes = b.leer()
        for origen in ("cd", "asistido"):
            self.assertFalse(adquirir(b, "2-1", origen=origen)["ok"])
        self.assertEqual(b.leer(), antes)


class DeteccionDeClobber(unittest.TestCase):
    def test_una_escritura_intercalada_incrementa_la_version_y_se_detecta(self) -> None:
        class Intercalada(bq.BackendMemoria):
            def sobrescribir(self, valor: str):
                super().sobrescribir(valor)  # otra escritura entre la relectura previa y la nuestra
                return super().sobrescribir(valor)

        b = Intercalada()
        adquirir(b, "1-1")
        r = bq.actualizar_fase(b, "1-1", "PREFLIGHT_OK", lt_previa="29", release_previo=RELEASE_PREVIO, max_size_previo=2)
        self.assertEqual(r["codigo"], "PERDIDA_DE_TITULARIDAD")
        self.assertIn("version", r["detalle"])

    def test_si_el_valor_deja_de_ser_nuestro_justo_antes_de_escribir_no_se_escribe(self) -> None:
        class Cambiado(bq.BackendMemoria):
            def __init__(self):
                super().__init__()
                self.pasos = 0

            def leer_versionado(self):
                valor, version = super().leer_versionado()
                self.pasos += 1
                if self.pasos == 1 and valor:  # la relectura previa a escribir ve una promocion nueva
                    nuevo = json.dumps({**json.loads(valor), "run_id": "2-1"})
                    return nuevo, version
                return valor, version

        b = Cambiado()
        adquirir(b, "1-1")
        escrituras = b.escrituras
        r = bq.actualizar_fase(b, "1-1", "PREFLIGHT_OK", lt_previa="29", release_previo=RELEASE_PREVIO, max_size_previo=2)
        self.assertEqual(r["codigo"], "PERDIDA_DE_TITULARIDAD")
        self.assertEqual(b.escrituras, escrituras, "no escribe si ya no es el titular")

    def test_el_valor_pisado_tras_escribir_se_detecta(self) -> None:
        class Pisado(bq.BackendMemoria):
            def sobrescribir(self, valor: str):
                return super().sobrescribir(json.dumps({**json.loads(valor), "run_id": "ajeno-1"}))

        b = Pisado()
        adquirir(b, "1-1")
        for r in (bq.registrar_evento(b, "1-1", "CANCELADO_POR_OPERADOR"),):
            self.assertEqual(r["codigo"], "PERDIDA_DE_TITULARIDAD")

    def test_todas_las_escrituras_del_cd_usan_la_escritura_verificada(self) -> None:
        codigo = (HERRAMIENTAS / "bloqueo_promocion.py").read_text(encoding="utf-8")
        cuerpo = codigo[codigo.index("def actualizar_fase"): codigo.index("def liberar")]
        self.assertNotIn("backend.sobrescribir", cuerpo.replace("def _escribir_verificado", ""))
        self.assertEqual(cuerpo.count("_escribir_verificado(backend"), 4)

    def test_el_backend_aws_expone_la_version_de_ssm(self) -> None:
        respuestas = [
            (0, json.dumps({"Parameter": {"Value": "{}", "Version": 4}}), ""),
            (0, json.dumps({"Version": 5, "Tier": "Standard"}), ""),
        ]

        def ejecutor(argumentos):
            rc, out, err = respuestas.pop(0)
            return subprocess.CompletedProcess(argumentos, rc, out, err)

        b = bq.BackendAws(ejecutor=ejecutor)
        self.assertEqual(b.leer_versionado(), ("{}", 4))
        self.assertEqual(b.sobrescribir("{}"), 5)


# ----------------------------------------------------------------------------------------------
# Release previo deducido del estado real (sin fijar ninguna version como unica valida)
# ----------------------------------------------------------------------------------------------
class ReleasePrevioDeducido(unittest.TestCase):
    OBJETIVO = "v0.30.0+0123456789ab"

    def test_otras_releases_distintas_de_la_prohibida_se_aceptan(self) -> None:
        for previo in ("v0.22.1+abcdef012345", "v0.24.0+abcdef012345", "v0.29.9+abcdef012345", "v0.23.1+abcdef012345"):
            self.assertEqual(dec.compatibilidad_release_previo(previo, self.OBJETIVO), [], previo)

    def test_la_prohibida_es_configurable_y_ninguna_otra_queda_fijada(self) -> None:
        self.assertEqual(dec.destinos_prohibidos(), ("0.23.0",))
        previo = "v0.23.0+abcdef012345"
        self.assertIn("DESTINO_DE_RECUPERACION_PROHIBIDO", dec.compatibilidad_release_previo(previo, self.OBJETIVO))
        anterior = os.environ.get("NEXUM_DESTINOS_PROHIBIDOS")
        try:
            os.environ["NEXUM_DESTINOS_PROHIBIDOS"] = "0.23.0, v0.22.5"
            self.assertTrue(dec.destino_prohibido("v0.22.5+abcdef012345"))
            self.assertTrue(dec.destino_prohibido(previo))
            self.assertFalse(dec.destino_prohibido("v0.24.0+abcdef012345"))
            os.environ["NEXUM_DESTINOS_PROHIBIDOS"] = ""
            self.assertFalse(dec.destino_prohibido(previo))
        finally:
            if anterior is None:
                os.environ.pop("NEXUM_DESTINOS_PROHIBIDOS", None)
            else:
                os.environ["NEXUM_DESTINOS_PROHIBIDOS"] = anterior

    def test_previo_igual_o_posterior_al_objetivo_o_desconocido_se_rechaza(self) -> None:
        self.assertIn("RELEASE_PREVIO_IGUAL_AL_OBJETIVO", dec.compatibilidad_release_previo(self.OBJETIVO, self.OBJETIVO))
        self.assertIn("RELEASE_PREVIO_POSTERIOR_AL_OBJETIVO", dec.compatibilidad_release_previo("v0.31.0+abcdef012345", self.OBJETIVO))
        self.assertIn("RELEASE_PREVIO_DESCONOCIDO", dec.compatibilidad_release_previo("", self.OBJETIVO))

    def test_la_decision_acepta_otro_previo_y_rechaza_solo_el_prohibido(self) -> None:
        for previo, esperado in (("v0.22.1+abcdef012345", "RECUPERAR"), ("v0.23.0+abcdef012345", "REQUIERE_PROPIETARIO")):
            d = dec.decidir(bloqueo_en("REFRESH_COMPLETADO", release_previo=previo), refreshes(), asg("30", 3, ("30", "30")))
            self.assertEqual(d["decision"], esperado, previo)

    def test_cli_extraer_release_con_objetivo(self) -> None:
        d = Path(tempfile.mkdtemp(prefix="lt2-"))
        try:
            casos = (("v0.22.1+abcdef012345", 0), ("v0.23.0+abcdef012345", 1), ("v0.31.0+abcdef012345", 1))
            for release, esperado in casos:
                ruta = d / "lt.json"
                ruta.write_text(json.dumps(ReleasePrevioDelLaunchTemplate.lt(release)), encoding="utf-8")
                r = subprocess.run([sys.executable, str(HERRAMIENTAS / "decidir_recuperacion.py"), "extraer-release", str(ruta),
                                    "--release-objetivo", self.OBJETIVO], capture_output=True, text=True)
                self.assertEqual(r.returncode, esperado, (release, r.stdout))
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_ningun_codigo_ni_documento_fija_una_release_como_unica_valida(self) -> None:
        archivos = [CD, HERRAMIENTAS / "bloqueo_promocion.py", HERRAMIENTAS / "decidir_recuperacion.py",
                    HERRAMIENTAS / "publicar_s3_reanudable.py", HERRAMIENTAS / "verificar_reconciliacion_iac.py",
                    HERRAMIENTAS / "guardia_bloqueo.ps1", RAIZ / "sdd" / "_control" / "H09" / "CD_E3_HARDENING.md"]
        for ruta in archivos:
            texto = ruta.read_text(encoding="utf-8")
            self.assertNotIn("0.24.0", texto, ruta.name)
            self.assertNotRegex(texto, r"referencia (de recuperaci\w+ )?vigente es v?\d", ruta.name)


# ----------------------------------------------------------------------------------------------
# Reconciliacion IaC
# ----------------------------------------------------------------------------------------------
class ReconciliacionIac(unittest.TestCase):
    def setUp(self) -> None:
        self.b = bq.BackendMemoria()
        adquirir(self.b, "1-1")
        avanzar(self.b, "1-1", "VERIFICADO")
        bq.pasar_a_reconciliacion(self.b, "1-1", ahora=reloj("2026-12-02T10:00:00Z"))

    def _verificar(self, contenido: str, **kw) -> dict:
        datos = {"generado_utc": "2026-12-02T10:05:00Z", "pin_declarado": "30", "confirmo_propietario": "nexumpr"}
        datos.update(kw)
        return rec.verificar(self.b, "1-1", contenido, **datos)

    def _json(self, **cambios) -> str:
        d = {"sin_cambios": True, "add": 0, "change": 0, "destroy": 0, "generado_utc": "2026-12-02T10:05:00Z"}
        d.update(cambios)
        return json.dumps(d)

    def test_sin_reconciliacion_verificada_no_se_libera(self) -> None:
        self.assertEqual(lib(self.b, "1-1")["codigo"], "RECONCILIACION_NO_VERIFICADA")

    def test_flujo_completo_habilita_liberar_y_una_nueva_promocion(self) -> None:
        r = self._verificar(self._json())
        self.assertTrue(r["ok"], r)
        self.assertTrue(lib(self.b, "1-1")["ok"])
        self.assertTrue(adquirir(self.b, "2-1")["ok"])

    def test_resumen_con_cambios_se_rechaza(self) -> None:
        r = self._verificar(self._json(sin_cambios=False, change=1))
        self.assertEqual(r["codigo"], "RESUMEN_RECHAZADO")
        self.assertEqual(lib(self.b, "1-1")["codigo"], "RECONCILIACION_NO_VERIFICADA")

    def test_un_no_changes_anterior_al_despliegue_no_vale(self) -> None:
        r = self._verificar(self._json(generado_utc="2026-12-02T09:00:00Z"))
        self.assertEqual(r["codigo"], "RESUMEN_ANTERIOR_A_LA_RECONCILIACION")

    def test_el_pin_declarado_debe_ser_el_pendiente(self) -> None:
        self.assertEqual(self._verificar(self._json(), pin_declarado="29")["codigo"], "PIN_DISTINTO_DEL_PENDIENTE")
        self.assertEqual(self._verificar(self._json(lt_pin="29"))["codigo"], "PIN_DEL_RESUMEN_DISTINTO")

    def test_requiere_confirmacion_del_propietario(self) -> None:
        self.assertEqual(self._verificar(self._json(), confirmo_propietario="otro")["codigo"], "CONFIRMACION_PROPIETARIO_INVALIDA")

    def test_resumen_de_texto_de_terraform(self) -> None:
        texto = "No changes. Your infrastructure matches the configuration.\n"
        self.assertTrue(self._verificar(texto)["ok"])

    def test_texto_con_plan_distinto_de_cero_o_error_o_irreconocible(self) -> None:
        self.assertEqual(self._verificar("Plan: 1 to add, 0 to change, 0 to destroy.")["codigo"], "RESUMEN_RECHAZADO")
        self.assertEqual(self._verificar("Error: algo fallo\nNo changes.")["codigo"], "RESUMEN_RECHAZADO")
        self.assertEqual(self._verificar("hola")["codigo"], "RESUMEN_RECHAZADO")

    def test_solo_el_titular_registra(self) -> None:
        r = rec.verificar(self.b, "9-9", self._json(), generado_utc=None, pin_declarado="30", confirmo_propietario="nexumpr")
        self.assertEqual(r["codigo"], "NO_ES_TITULAR")

    def test_no_hay_nada_que_reconciliar_si_la_promocion_esta_activa(self) -> None:
        b = bq.BackendMemoria()
        adquirir(b, "1-1")
        r = rec.verificar(b, "1-1", self._json(), generado_utc=None, pin_declarado="30", confirmo_propietario="nexumpr")
        self.assertEqual(r["codigo"], "NO_HAY_RECONCILIACION_PENDIENTE")

    def test_lecturas_y_recuperacion_siguen_disponibles_con_reconciliacion_pendiente(self) -> None:
        self.assertTrue(bq.verificar_apply(self.b, recuperacion_autorizada=True, motivo="recuperacion autorizada por el propietario")["ok"])
        self.assertEqual(bq.verificar_apply(self.b)["codigo"], "BLOQUEO_RECONCILIACION_PENDIENTE")


# ----------------------------------------------------------------------------------------------
# Recuperacion forzada por el propietario
# ----------------------------------------------------------------------------------------------
class ForzarRecuperacion(unittest.TestCase):
    ACTIVO = {"InstanceRefreshes": [{"InstanceRefreshId": "ffffffff-0000-0000-0000-000000000001", "Status": "InProgress"}]}
    INACTIVO = {"InstanceRefreshes": [{"InstanceRefreshId": "ffffffff-0000-0000-0000-000000000002", "Status": "Successful"}]}

    def setUp(self) -> None:
        self.b = bq.BackendMemoria()
        adquirir(self.b, "1-1")
        avanzar(self.b, "1-1", "REFRESH_INICIADO")
        self.dir = Path(tempfile.mkdtemp(prefix="forzar-"))

    def tearDown(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)

    def _forzar(self, **kw) -> dict:
        datos = {
            "motivo": "el runner desaparecio y ya se restauro la capacidad a mano", "confirmo_propietario": "nexumpr",
            "refreshes": self.INACTIVO, "antiguedad_refreshes_s": 10, "evidencia_dir": self.dir,
            "run_id_esperado": "1-1",
        }
        datos.update(kw)
        return bq.forzar(self.b, **datos)

    def test_exige_confirmacion_del_propietario_y_motivo(self) -> None:
        self.assertEqual(self._forzar(confirmo_propietario="LizPerz")["codigo"], "CONFIRMACION_PROPIETARIO_INVALIDA")
        self.assertEqual(self._forzar(motivo="corto")["codigo"], "MOTIVO_REQUERIDO")
        self.assertIsNotNone(self.b.leer())

    def test_nunca_libera_con_un_refresh_activo(self) -> None:
        for estado in ("Pending", "InProgress", "Cancelling", "Baking", "RollbackInProgress"):
            datos = {"InstanceRefreshes": [{"InstanceRefreshId": "ffffffff-0000-0000-0000-00000000000a", "Status": estado}]}
            r = self._forzar(refreshes=datos)
            self.assertEqual(r["codigo"], "REFRESH_ACTIVO_NO_SE_LIBERA", estado)
        self.assertIsNotNone(self.b.leer())
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_exige_el_dato_de_refreshes_verificable_y_reciente(self) -> None:
        self.assertEqual(self._forzar(refreshes=None)["codigo"], "REFRESHES_NO_VERIFICABLES")
        self.assertEqual(self._forzar(refreshes={"x": 1})["codigo"], "REFRESHES_NO_VERIFICABLES")
        self.assertEqual(self._forzar(antiguedad_refreshes_s=3600)["codigo"], "REFRESHES_OBSOLETOS")
        self.assertIsNotNone(self.b.leer())

    def test_forzar_autorizado_deja_rastro_y_libera(self) -> None:
        r = self._forzar()
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["advertencia_deriva"])
        self.assertIsNone(self.b.leer())
        archivos = list(self.dir.glob("bloqueo-forzar-*.json"))
        self.assertEqual(len(archivos), 1)
        registro = json.loads(archivos[0].read_text(encoding="utf-8"))
        self.assertEqual(registro["autorizado_por"], "nexumpr")
        self.assertEqual(registro["bloqueo_previo"]["run_id"], "1-1")
        self.assertIn("runner", registro["motivo"])

    def test_sin_bloqueo_no_hay_nada_que_forzar(self) -> None:
        self.b.eliminar()
        self.assertEqual(self._forzar()["codigo"], "SIN_BLOQUEO")

    def test_ssm_inaccesible_no_libera(self) -> None:
        self.b.fallo_acceso = True
        self.assertEqual(self._forzar()["codigo"], "ERROR_ACCESO")

    def test_cli_exige_el_json_de_refreshes(self) -> None:
        archivo = self.dir / "lock.json"
        subprocess.run([sys.executable, str(HERRAMIENTAS / "bloqueo_promocion.py"), "--backend", "archivo", "--archivo",
                        str(archivo), "--run-id", "1-1", "adquirir", "--propietario", "nexumpr", "--origen", "cd",
                        "--release-id", RELEASE, "--lt-objetivo", "30"], check=True, capture_output=True)
        base = [sys.executable, str(HERRAMIENTAS / "bloqueo_promocion.py"), "--backend", "archivo", "--archivo", str(archivo),
                "--run-id", "1-1", "forzar", "--motivo", "recuperacion autorizada tras caida del runner", "--confirmo-propietario", "nexumpr",
                "--evidencia-dir", str(self.dir / "ev")]
        sin = subprocess.run(base + ["--refreshes-json", str(self.dir / "no-existe.json")], capture_output=True, text=True)
        self.assertEqual(sin.returncode, 1)
        self.assertTrue(archivo.exists())
        refrescos = self.dir / "refreshes.json"
        refrescos.write_text(json.dumps(self.ACTIVO), encoding="utf-8")
        activo = subprocess.run(base + ["--refreshes-json", str(refrescos)], capture_output=True, text=True)
        self.assertEqual(activo.returncode, 1)
        self.assertIn("REFRESH_ACTIVO_NO_SE_LIBERA", activo.stdout)
        refrescos.write_text(json.dumps(self.INACTIVO), encoding="utf-8")
        bien = subprocess.run(base + ["--refreshes-json", str(refrescos)], capture_output=True, text=True)
        self.assertEqual(bien.returncode, 0, bien.stdout)
        self.assertFalse(archivo.exists())


# ----------------------------------------------------------------------------------------------
# Guardia de apply (wrappers)
# ----------------------------------------------------------------------------------------------
class GuardiaDeApply(unittest.TestCase):
    MOTIVO = "recuperacion autorizada por el propietario"

    def test_sin_parametro_continua(self) -> None:
        self.assertTrue(bq.verificar_apply(bq.BackendMemoria())["ok"])

    def test_promocion_activa_de_otro_titular_bloquea(self) -> None:
        for origen in ("cd", "asistido"):
            b = bq.BackendMemoria()
            adquirir(b, "1-1", origen=origen)
            r = bq.verificar_apply(b)
            self.assertEqual(r["codigo"], "BLOQUEO_ACTIVO_DE_OTRO_TITULAR")
            self.assertFalse(bq.verificar_apply(b, id_bloqueo="9-9")["ok"])

    def test_el_titular_asistido_con_su_id_puede_aplicar_pero_no_un_run_de_cd(self) -> None:
        b = bq.BackendMemoria()
        adquirir(b, "1-1", origen="asistido")
        self.assertTrue(bq.verificar_apply(b, id_bloqueo="1-1")["ok"])
        c = bq.BackendMemoria()
        adquirir(c, "1-1", origen="cd")
        self.assertFalse(bq.verificar_apply(c, id_bloqueo="1-1")["ok"])

    def test_reconciliacion_pendiente_bloquea_incluso_al_titular(self) -> None:
        b = bq.BackendMemoria()
        adquirir(b, "1-1", origen="asistido")
        avanzar(b, "1-1", "VERIFICADO")
        bq.pasar_a_reconciliacion(b, "1-1")
        self.assertEqual(bq.verificar_apply(b, id_bloqueo="1-1")["codigo"], "BLOQUEO_RECONCILIACION_PENDIENTE")

    def test_ssm_inaccesible_falla_cerrado(self) -> None:
        r = bq.verificar_apply(bq.BackendMemoria(fallo_acceso=True))
        self.assertEqual(r["codigo"], "ERROR_ACCESO")

    def test_valor_ilegible_bloquea(self) -> None:
        self.assertEqual(bq.verificar_apply(bq.BackendMemoria("???"))["codigo"], "BLOQUEO_ILEGIBLE")

    def test_recuperacion_autorizada_exige_motivo_y_nunca_se_bloquea_por_ssm(self) -> None:
        caido = bq.BackendMemoria(fallo_acceso=True)
        self.assertEqual(bq.verificar_apply(caido, recuperacion_autorizada=True, motivo="x")["codigo"], "MOTIVO_REQUERIDO")
        r = bq.verificar_apply(caido, recuperacion_autorizada=True, motivo=self.MOTIVO)
        self.assertTrue(r["ok"])
        b = bq.BackendMemoria()
        adquirir(b, "1-1")
        self.assertTrue(bq.verificar_apply(b, recuperacion_autorizada=True, motivo=self.MOTIVO)["ok"])
        self.assertIsNotNone(b.leer(), "la recuperacion no libera ni modifica el bloqueo")


# ----------------------------------------------------------------------------------------------
# Backend SSM por CLI (ejecutor simulado)
# ----------------------------------------------------------------------------------------------
class BackendAws(unittest.TestCase):
    def _backend(self, respuestas: list, **kw):
        llamadas: list[list[str]] = []

        def ejecutor(argumentos):
            llamadas.append(argumentos)
            rc, out, err = respuestas.pop(0)
            return subprocess.CompletedProcess(argumentos, rc, out, err)

        return bq.BackendAws(ejecutor=ejecutor, **kw), llamadas

    def test_la_creacion_nunca_sobrescribe(self) -> None:
        b, llamadas = self._backend([(0, "{}", "")])
        self.assertTrue(b.crear('{"a":1}'))
        args = llamadas[0]
        self.assertIn("--no-overwrite", args)
        self.assertNotIn("--overwrite", args)
        self.assertEqual(args[args.index("--type") + 1], "String")
        self.assertEqual(args[args.index("--tier") + 1], "Standard")
        self.assertEqual(args[args.index("--name") + 1], "/nexum/h08i/promocion/bloqueo")
        self.assertEqual(args[args.index("--region") + 1], "us-east-2")

    def test_parametro_existente_no_es_un_error_pero_no_adquiere(self) -> None:
        b, _ = self._backend([(254, "", "An error occurred (ParameterAlreadyExists) when calling the PutParameter operation")])
        self.assertFalse(b.crear("{}"))

    def test_acceso_denegado_y_otros_errores_fallan_cerrado(self) -> None:
        for err in ("An error occurred (AccessDeniedException) when calling the PutParameter operation: no", "boom"):
            b, _ = self._backend([(254, "", err)])
            with self.assertRaises(bq.ErrorAcceso):
                b.crear("{}")
            b, _ = self._backend([(254, "", err)])
            with self.assertRaises(bq.ErrorAcceso):
                b.leer()

    def test_lectura_inexistente_y_existente(self) -> None:
        b, _ = self._backend([(254, "", "An error occurred (ParameterNotFound) when calling the GetParameter operation")])
        self.assertIsNone(b.leer())
        b, _ = self._backend([(0, json.dumps({"Parameter": {"Value": "valor"}}), "")])
        self.assertEqual(b.leer(), "valor")
        b, _ = self._backend([(0, "no json", "")])
        with self.assertRaises(bq.ErrorAcceso):
            b.leer()

    def test_sobrescribir_y_eliminar(self) -> None:
        b, llamadas = self._backend([(0, "{}", ""), (0, "{}", ""), (254, "", "ParameterNotFound")], perfil="nexum")
        b.sobrescribir("{}")
        self.assertIn("--overwrite", llamadas[0])
        self.assertIn("--profile", llamadas[0])
        b.eliminar()
        self.assertEqual(llamadas[1][1], "delete-parameter")
        b.eliminar()  # idempotente

    def test_un_ejecutor_que_falla_es_error_de_acceso(self) -> None:
        def roto(argumentos):
            raise TimeoutError("lento")

        with self.assertRaises(bq.ErrorAcceso):
            bq.BackendAws(ejecutor=roto).leer()

    def test_los_mensajes_de_error_no_vuelcan_la_salida_de_la_cli(self) -> None:
        b, _ = self._backend([(254, "", "An error occurred (AccessDeniedException): arn:aws:iam::713797602090:user/x is not authorized")])
        with self.assertRaises(bq.ErrorAcceso) as ctx:
            b.leer()
        self.assertNotIn("713797602090", str(ctx.exception))


class CliBloqueo(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="cli-"))
        self.archivo = self.dir / "lock.json"

    def tearDown(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)

    def _cli(self, *args: str, run: str = "1-1", archivo: Path | None = None):
        comando = [sys.executable, str(HERRAMIENTAS / "bloqueo_promocion.py"), "--backend", "archivo", "--archivo",
                   str(archivo or self.archivo), "--run-id", run, *args]
        return subprocess.run(comando, capture_output=True, text=True, timeout=60)

    def test_ciclo_completo_por_cli_y_codigos_de_salida(self) -> None:
        adq = ("adquirir", "--propietario", "nexumpr", "--origen", "cd", "--release-id", RELEASE, "--lt-objetivo", "30")
        self.assertEqual(self._cli(*adq).returncode, 0)
        self.assertEqual(self._cli(*adq, run="2-1").returncode, 1)
        self.assertEqual(self._cli("verificar-titular").returncode, 0)
        self.assertEqual(self._cli("verificar-titular", run="2-1").returncode, 1)
        salida = self.dir / "estado.json"
        self.assertEqual(self._cli("estado", "--salida", str(salida)).returncode, 0)
        self.assertEqual(json.loads(salida.read_text(encoding="utf-8"))["run_id"], "1-1")
        self.assertEqual(self._cli("actualizar-fase", "--fase", "VERIFICADO").returncode, 1)
        refrescos = self.dir / "refreshes.json"
        refrescos.write_text(json.dumps(INACTIVO), encoding="utf-8")
        liberar = ("liberar", "--confirmo-propietario", "nexumpr", "--refreshes-json", str(refrescos))
        self.assertEqual(self._cli(*liberar, run="2-1").returncode, 1, "run_id esperado distinto del titular")
        self.assertTrue(self.archivo.exists())
        self.assertEqual(self._cli("liberar", "--confirmo-propietario", "otro", "--refreshes-json", str(refrescos)).returncode, 1)
        self.assertEqual(self._cli(*liberar).returncode, 0)
        self.assertFalse(self.archivo.exists())

    def test_error_de_acceso_devuelve_2(self) -> None:
        r = self._cli("estado", archivo=self.dir / "no" / "existe" / "x.json")
        self.assertEqual(r.returncode, 0)  # leer un archivo inexistente es "sin bloqueo"
        r = self._cli("adquirir", "--propietario", "nexumpr", "--origen", "cd", "--release-id", RELEASE,
                      "--lt-objetivo", "30", archivo=self.dir / "no" / "existe" / "x.json")
        self.assertEqual(r.returncode, 2, r.stdout)

    def test_uso_incorrecto_devuelve_3(self) -> None:
        self.assertEqual(self._cli("comando-inexistente").returncode, 3)

    def test_sin_run_id_las_operaciones_del_titular_se_rechazan(self) -> None:
        refrescos = self.dir / "refreshes.json"
        refrescos.write_text(json.dumps(INACTIVO), encoding="utf-8")
        r = self._cli("liberar", "--confirmo-propietario", "nexumpr", "--refreshes-json", str(refrescos), run="")
        self.assertEqual(r.returncode, 1)
        self.assertIn("RUN_ID_ESPERADO_OBLIGATORIO", r.stdout)
        r = self._cli("pasar-a-reconciliacion", run="")
        self.assertIn("RUN_ID_OBLIGATORIO", r.stdout)


# ----------------------------------------------------------------------------------------------
# Publicacion S3 clasificada y reanudable
# ----------------------------------------------------------------------------------------------
class FixtureS3(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="s3-"))
        self.bin = self.dir / "nexum-backend-linux-arm64"
        self.uni = self.dir / "nexum-backend.service"
        self.bin.write_bytes(b"binario-de-prueba" * 100)
        self.uni.write_bytes(b"[Unit]\nDescription=prueba\n")
        self.objetos = [
            s3.Objeto(f"releases/{RELEASE}/nexum-backend-linux-arm64", self.bin, hashlib.sha256(self.bin.read_bytes()).hexdigest()),
            s3.Objeto(f"releases/{RELEASE}/nexum-backend.service", self.uni, hashlib.sha256(self.uni.read_bytes()).hexdigest()),
        ]
        self.llamadas: list[tuple[list[str], str | None]] = []

    def tearDown(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)

    @staticmethod
    def cp(rc=0, out="", err=""):
        return subprocess.CompletedProcess([], rc, out, err)

    def ok_put(self, objeto: s3.Objeto):
        return self.cp(0, json.dumps({"ChecksumSHA256": objeto.sha256_b64, "ETag": '"x"'}))


class ClasificacionDePut(unittest.TestCase):
    def test_clases(self) -> None:
        self.assertEqual(s3.clasificar_put(0, ""), s3.PUBLICADO)
        self.assertEqual(s3.clasificar_put(1, "An error occurred (PreconditionFailed) when calling the PutObject operation"), s3.EXISTENTE)
        self.assertEqual(s3.clasificar_put(1, "An error occurred (412) when calling"), s3.EXISTENTE)
        self.assertEqual(s3.clasificar_put(1, "An error occurred (AccessDenied) when calling the PutObject operation"), s3.IDENTIDAD_NO_AUTORIZADA)
        self.assertEqual(s3.clasificar_put(1, "An error occurred (403) when calling"), s3.IDENTIDAD_NO_AUTORIZADA)
        self.assertEqual(s3.clasificar_put(1, "An error occurred (ConditionalRequestConflict)"), s3.CONFLICTO_CONCURRENTE)
        self.assertEqual(s3.clasificar_put(1, "Could not connect to the endpoint URL"), s3.ERROR)
        self.assertEqual(s3.clasificar_put(124, ""), s3.ERROR)


class PublicacionS3(FixtureS3):
    DENEGADO = "An error occurred (AccessDenied) when calling the GetObjectAttributes operation: Access Denied"

    def attrs(self, objeto: s3.Objeto, checksum="__ok__"):
        valor = objeto.sha256_b64 if checksum == "__ok__" else checksum
        cuerpo = {"Checksum": {"ChecksumSHA256": valor}} if valor else {"ETag": "abc", "ObjectSize": 1}
        return self.cp(0, json.dumps(cuerpo))

    def _publicar(self, comportamiento, verificar=None) -> dict:
        def ejecutor(args, perfil):
            self.llamadas.append((args, perfil))
            clave = args[args.index("--key") + 1]
            objeto = next(o for o in self.objetos if o.clave == clave)
            if args[1] == "get-object-attributes":
                return (verificar or (lambda o: self.cp(1, "", self.DENEGADO)))(objeto)
            return comportamiento(objeto)

        return s3.publicar(self.objetos, "bucket-prueba", ejecutor=ejecutor)

    def test_publicacion_completa(self) -> None:
        r = self._publicar(self.ok_put)
        self.assertEqual(r["resultado"], "COMPLETA")
        self.assertEqual(r["fase_bloqueo"], "S3_COMPLETA")
        self.assertEqual(r["pendientes"], [])
        self.assertEqual(len(self.llamadas), 2)

    def test_siempre_conserva_inmutabilidad_y_nunca_borra_ni_lista(self) -> None:
        self._publicar(self.ok_put)
        for args, _ in self.llamadas:
            self.assertEqual(args[:2], ["s3api", "put-object"])
            self.assertEqual(args[args.index("--if-none-match") + 1], "*")
            self.assertEqual(args[args.index("--server-side-encryption") + 1], "AES256")
            self.assertEqual(args[args.index("--checksum-algorithm") + 1], "SHA256")
            self.assertNotIn("delete-object", args)
            self.assertNotIn("list-objects-v2", args)

    def test_fallo_parcial_binario_ok_unidad_falla(self) -> None:
        def comportamiento(o):
            return self.ok_put(o) if o.clave.endswith("arm64") else self.cp(1, "", "An error occurred (PreconditionFailed) when calling the PutObject operation")

        r = self._publicar(comportamiento)
        self.assertEqual(r["resultado"], "PARCIAL")
        self.assertEqual(r["fase_bloqueo"], "S3_PARCIAL")
        self.assertEqual(r["publicados"], [self.objetos[0].clave])
        self.assertEqual(r["pendientes"], [self.objetos[1].clave])
        self.assertEqual(r["detalle"][1]["clase"], "VERIFICACION_DENEGADA")

    def test_412_en_el_primero_deja_ambos_pendientes_y_no_intenta_el_segundo(self) -> None:
        r = self._publicar(lambda o: self.cp(1, "", "An error occurred (PreconditionFailed)"))
        self.assertEqual(r["fase_bloqueo"], "S3_PARCIAL")
        self.assertEqual(r["pendientes"], [o.clave for o in self.objetos])
        self.assertEqual(len(self.llamadas), 2, "un put y la verificacion del 412; no se intenta el segundo objeto")
        self.assertEqual(r["detalle"][0]["clase"], "VERIFICACION_DENEGADA")
        permisos = r["PERMISOS_REQUERIDOS"][0]
        self.assertIn("s3:GetObject", permisos["accion"])
        self.assertIn(self.objetos[0].clave, permisos["recurso"])
        self.assertIn("cd-deploy", permisos["identidad"])
        self.assertIn("frente C", permisos["requiere"])
        self.assertEqual(permisos["resultado"], "FALLA_CERRADO")

    def test_412_coincidente_por_checksum_continua_con_el_objeto_pendiente(self) -> None:
        def comportamiento(o):
            return self.cp(1, "", "An error occurred (PreconditionFailed)") if o.clave.endswith("arm64") else self.ok_put(o)

        r = self._publicar(comportamiento, verificar=lambda o: self.attrs(o))
        self.assertEqual(r["resultado"], "COMPLETA")
        self.assertEqual(r["fase_bloqueo"], "S3_COMPLETA")
        self.assertEqual(r["verificados_existentes"], [self.objetos[0].clave])
        self.assertEqual(r["publicados"], [self.objetos[1].clave])
        self.assertNotIn("PERMISOS_REQUERIDOS", r)

    def test_412_con_checksum_discrepante_se_rechaza(self) -> None:
        r = self._publicar(lambda o: self.cp(1, "", "PreconditionFailed"), verificar=lambda o: self.attrs(o, "AAAA"))
        self.assertEqual(r["detalle"][0]["clase"], "DISCREPANTE_SHA256")
        self.assertEqual(r["fase_bloqueo"], "S3_PARCIAL")
        self.assertEqual(r["pendientes"], [o.clave for o in self.objetos])
        self.assertNotIn("PERMISOS_REQUERIDOS", r)

    def test_412_solo_con_etag_o_tamano_no_basta(self) -> None:
        r = self._publicar(lambda o: self.cp(1, "", "PreconditionFailed"), verificar=lambda o: self.attrs(o, None))
        self.assertEqual(r["detalle"][0]["clase"], "CHECKSUM_NO_DISPONIBLE")
        self.assertNotEqual(r["resultado"], "COMPLETA")

    def test_412_con_verificacion_imposible_falla_cerrado(self) -> None:
        for err, esperado in (("An error occurred (NoSuchKey)", "VERIFICACION_OBJETO_AUSENTE"), ("boom", "VERIFICACION_ERROR")):
            r = self._publicar(lambda o: self.cp(1, "", "PreconditionFailed"), verificar=lambda o, e=err: self.cp(1, "", e))
            self.assertEqual(r["detalle"][0]["clase"], esperado)
            self.assertEqual(r["fase_bloqueo"], "S3_PARCIAL")

    def test_la_verificacion_pide_solo_checksum_y_nunca_lista_ni_borra(self) -> None:
        self._publicar(lambda o: self.cp(1, "", "PreconditionFailed"))
        verificacion = [a for a, _ in self.llamadas if a[1] == "get-object-attributes"][0]
        self.assertEqual(verificacion[verificacion.index("--object-attributes") + 1], "Checksum")
        for args, _ in self.llamadas:
            self.assertNotIn("list-objects-v2", args)
            self.assertNotIn("delete-object", args)
            self.assertNotIn("head-object", args)

    def test_no_existe_ninguna_via_manual_para_omitir_la_publicacion(self) -> None:
        ayuda = subprocess.run([sys.executable, str(HERRAMIENTAS / "publicar_s3_reanudable.py"), "publicar", "--help"],
                               capture_output=True, text=True).stdout
        for omitir in ("omitir", "ya-publicado", "preverificado", "skip"):
            self.assertNotIn(omitir, ayuda.lower())
        codigo = (HERRAMIENTAS / "publicar_s3_reanudable.py").read_text(encoding="utf-8")
        self.assertNotIn("PREVERIFICADO", codigo)

    def test_403_no_se_interpreta_como_inexistencia_ni_como_existente(self) -> None:
        r = self._publicar(lambda o: self.cp(1, "", "An error occurred (AccessDenied) when calling the PutObject operation: Access Denied"))
        self.assertEqual(r["detalle"][0]["clase"], s3.IDENTIDAD_NO_AUTORIZADA)
        self.assertNotEqual(r["resultado"], "COMPLETA")
        self.assertEqual(r["publicados"], [])
        self.assertEqual(r["fase_bloqueo"], "S3_NO_PUBLICADO")  # nada se escribio: sin residuo, pero NO "ya existe"
        self.assertEqual(len(self.llamadas), 1, "un 403 no se reintenta con otra identidad ni se sondea")

    def test_403_tras_publicar_el_primero_es_parcial(self) -> None:
        def comportamiento(o):
            return self.ok_put(o) if o.clave.endswith("arm64") else self.cp(1, "", "AccessDenied")

        self.assertEqual(self._publicar(comportamiento)["fase_bloqueo"], "S3_PARCIAL")

    def test_error_ambiguo_deja_s3_parcial(self) -> None:
        r = self._publicar(lambda o: self.cp(1, "", "Connection reset by peer"))
        self.assertEqual(r["fase_bloqueo"], "S3_PARCIAL")

    def test_checksum_devuelto_distinto_falla_cerrado(self) -> None:
        r = self._publicar(lambda o: self.cp(0, json.dumps({"ChecksumSHA256": "AAAA"})))
        self.assertEqual(r["detalle"][0]["clase"], "CHECKSUM_DEVUELTO_DISTINTO")
        self.assertNotEqual(r["resultado"], "COMPLETA")

    def test_sha256_declarado_distinto_de_los_bytes_no_se_publica(self) -> None:
        malo = [s3.Objeto(self.objetos[0].clave, self.bin, "0" * 64), self.objetos[1]]
        r = s3.publicar(malo, "b", ejecutor=lambda a, p: self.fail("no debe llamar a AWS"))
        self.assertEqual(r["resultado"], "ENTRADA_INVALIDA")
        self.assertIn("SHA256_LOCAL_DISTINTO", r["detalle"][0]["clase"])

    def test_claves_fuera_de_releases_se_rechazan(self) -> None:
        malo = [s3.Objeto("otra/clave", self.bin, self.objetos[0].sha256)]
        self.assertEqual(s3.publicar(malo, "b", ejecutor=lambda a, p: self.fail("no"))["resultado"], "ENTRADA_INVALIDA")


class ReanudacionS3(FixtureS3):
    def _reanudar(self, existentes: dict, put=None, listado_rc=0, listado_err="") -> dict:
        def listar(args, perfil):
            self.llamadas.append((args, perfil))
            if listado_rc != 0:
                return self.cp(listado_rc, "", listado_err)
            clave = args[args.index("--prefix") + 1]
            contenido = [dict(v, Key=k) for k, v in existentes.items() if k.startswith(clave)]
            return self.cp(0, json.dumps({"Contents": contenido}) if contenido else "")

        def publicar(args, perfil):
            self.llamadas.append((args, perfil))
            clave = args[args.index("--key") + 1]
            objeto = next(o for o in self.objetos if o.clave == clave)
            return put(objeto) if put else self.ok_put(objeto)

        return s3.reanudar(self.objetos, "bucket", listar_ejecutor=listar, publicar_ejecutor=publicar,
                           perfil_listado="admin", perfil_publicador="publicador")

    def _remoto(self, objeto: s3.Objeto, **cambios) -> dict:
        datos = {"Size": objeto.archivo.stat().st_size, "ETag": '"%s"' % hashlib.md5(objeto.archivo.read_bytes()).hexdigest()}
        datos.update(cambios)
        return datos

    def test_412_coincidente_continua_con_el_pendiente(self) -> None:
        existentes = {self.objetos[0].clave: self._remoto(self.objetos[0])}
        r = self._reanudar(existentes)
        self.assertTrue(r["completa"], r)
        self.assertEqual(r["fase_bloqueo"], "S3_COMPLETA")
        clases = [d["clase"] for d in r["detalle"]]
        self.assertEqual(clases, ["YA_PRESENTE_COINCIDENTE", "PUBLICADO_AHORA"])
        # El listado usa la identidad de administracion; el put, la del publicador, con If-None-Match.
        for args, perfil in self.llamadas:
            if args[1] == "list-objects-v2":
                self.assertEqual(perfil, "admin")
                self.assertEqual(args[args.index("--prefix") + 1] in {o.clave for o in self.objetos}, True)
            else:
                self.assertEqual(perfil, "publicador")
                self.assertEqual(args[args.index("--if-none-match") + 1], "*")

    def test_la_reanudacion_se_etiqueta_como_verificacion_limitada_y_no_alimenta_al_cd(self) -> None:
        r = self._reanudar({o.clave: self._remoto(o) for o in self.objetos})
        self.assertEqual(r["verificacion"], s3.ETIQUETA_VERIFICACION_LIMITADA)
        self.assertIn("NO_CRIPTOGRAFICA", r["verificacion"])
        self.assertIs(r["alimenta_al_cd"], False)
        rechazada = self._reanudar({}, listado_rc=1, listado_err="AccessDenied")
        self.assertIs(rechazada["alimenta_al_cd"], False)
        # El flujo del CD no usa nunca la reanudacion ni el listado.
        cd = (RAIZ / ".github" / "workflows" / "cd-backend.yml").read_text(encoding="utf-8")
        self.assertNotIn("reanudar", "\n".join(l for l in cd.splitlines() if not l.lstrip().startswith("#")))
        self.assertNotIn("list-objects", cd)

    def test_todos_coincidentes_no_publica_nada(self) -> None:
        existentes = {o.clave: self._remoto(o) for o in self.objetos}
        r = self._reanudar(existentes, put=lambda o: self.fail("no debe publicar"))
        self.assertTrue(r["completa"])
        self.assertFalse(any(a[1] == "put-object" for a, _ in self.llamadas))

    def test_existente_discrepante_se_rechaza_sin_sobrescribir(self) -> None:
        existentes = {self.objetos[0].clave: self._remoto(self.objetos[0], ETag='"' + "0" * 32 + '"')}
        r = self._reanudar(existentes)
        self.assertFalse(r["completa"])
        self.assertEqual(r["detalle"][0]["clase"], "DISCREPANTE_ETAG")
        self.assertFalse(any(a[1] == "put-object" for a, _ in self.llamadas))

    def test_tamano_distinto_se_rechaza(self) -> None:
        existentes = {self.objetos[0].clave: self._remoto(self.objetos[0], Size=1)}
        r = self._reanudar(existentes)
        self.assertEqual(r["detalle"][0]["clase"], "DISCREPANTE_TAMANO")
        self.assertFalse(r["completa"])

    def test_etag_multiparte_no_vale_como_prueba_de_identidad(self) -> None:
        existentes = {self.objetos[0].clave: self._remoto(self.objetos[0], ETag='"d41d8cd98f00b204e9800998ecf8427e-3"')}
        r = self._reanudar(existentes)
        self.assertFalse(r["completa"])
        self.assertEqual(r["detalle"][0]["clase"], "ETAG_MULTIPARTE_NO_VALE_COMO_IDENTIDAD")

    def test_checksum_distinto_en_la_republicacion_se_rechaza(self) -> None:
        r = self._reanudar({}, put=lambda o: self.cp(0, json.dumps({"ChecksumSHA256": "AAAA"})))
        self.assertFalse(r["completa"])
        self.assertEqual(r["detalle"][0]["clase"], "CHECKSUM_DEVUELTO_DISTINTO")

    def test_listado_denegado_no_se_interpreta_como_inexistencia(self) -> None:
        r = self._reanudar({}, listado_rc=1, listado_err="An error occurred (AccessDenied) when calling the ListObjectsV2 operation")
        self.assertFalse(r["completa"])
        self.assertEqual(r["detalle"][0]["clase"], "LISTADO_NO_AUTORIZADO")
        self.assertFalse(any(a[1] == "put-object" for a, _ in self.llamadas), "no se publica si no se pudo listar")

    def test_el_prefijo_solo_acepta_la_clave_exacta(self) -> None:
        # Existe una clave MAS LARGA con el mismo prefijo: no es el objeto buscado.
        larga = self.objetos[0].clave + ".bak"
        r = self._reanudar({larga: self._remoto(self.objetos[0])})
        self.assertEqual([d["clase"] for d in r["detalle"]], ["PUBLICADO_AHORA", "PUBLICADO_AHORA"])

    def test_carrera_412_en_el_put_se_vuelve_a_comparar(self) -> None:
        estado = {"listados": 0}
        remoto = self._remoto(self.objetos[0])

        def listar(args, perfil):
            clave = args[args.index("--prefix") + 1]
            if clave == self.objetos[0].clave:
                estado["listados"] += 1
                if estado["listados"] > 1:
                    return self.cp(0, json.dumps({"Contents": [dict(remoto, Key=clave)]}))
            if clave == self.objetos[1].clave:
                return self.cp(0, json.dumps({"Contents": [dict(self._remoto(self.objetos[1]), Key=clave)]}))
            return self.cp(0, "")

        def publicar(args, perfil):
            return self.cp(1, "", "An error occurred (PreconditionFailed)")

        r = s3.reanudar(self.objetos, "b", listar_ejecutor=listar, publicar_ejecutor=publicar, perfil_listado="a", perfil_publicador="p")
        self.assertTrue(r["completa"], r)
        self.assertEqual(r["detalle"][0]["clase"], "CARRERA_COINCIDENTE")

    def test_carrera_412_con_contenido_distinto_se_rechaza(self) -> None:
        malo = self._remoto(self.objetos[0], ETag='"' + "1" * 32 + '"')

        def listar(args, perfil):
            clave = args[args.index("--prefix") + 1]
            if listar.n.get(clave, 0) >= 1:
                return self.cp(0, json.dumps({"Contents": [dict(malo, Key=clave)]}))
            listar.n[clave] = listar.n.get(clave, 0) + 1
            return self.cp(0, "")

        listar.n = {}
        r = s3.reanudar(self.objetos, "b", listar_ejecutor=listar,
                        publicar_ejecutor=lambda a, p: self.cp(1, "", "PreconditionFailed"), perfil_listado="a", perfil_publicador="p")
        self.assertFalse(r["completa"])
        self.assertEqual(r["detalle"][0]["clase"], "DISCREPANTE_ETAG")

    def test_put_denegado_en_la_reanudacion_se_rechaza(self) -> None:
        r = self._reanudar({}, put=lambda o: self.cp(1, "", "AccessDenied"))
        self.assertFalse(r["completa"])
        self.assertEqual(r["detalle"][0]["clase"], s3.IDENTIDAD_NO_AUTORIZADA)

    def test_la_reanudacion_actualiza_el_bloqueo_solo_si_completa(self) -> None:
        b = bq.BackendMemoria()
        adquirir(b, "1-1")
        avanzar(b, "1-1", "S3_PUBLICANDO")
        bq.actualizar_fase(b, "1-1", "S3_PARCIAL", pendientes=["releases/x/b"])
        self.assertEqual(lib(b, "1-1")["codigo"], "FASE_NO_LIBERABLE")
        self.assertTrue(bq.actualizar_fase(b, "1-1", "S3_COMPLETA")["ok"])
        self.assertEqual(json.loads(b.leer())["pendientes_s3"], [])
        self.assertTrue(lib(b, "1-1")["ok"])


# ----------------------------------------------------------------------------------------------
# Decision de recuperacion
# ----------------------------------------------------------------------------------------------
def bloqueo_en(fase: str, **cambios) -> dict:
    datos = {
        "estado": "ACTIVA", "fase": fase, "run_id": "1-1", "lt_previa": "29", "lt_objetivo": "30",
        "release_previo": RELEASE_PREVIO, "max_size_previo": 2, "refresh_id": "", "refresh_recuperacion_id": "",
    }
    datos.update(cambios)
    return datos


def asg(lt="30", max_size=3, versiones=("30", "30")) -> dict:
    return {"AutoScalingGroups": [{
        "MaxSize": max_size, "LaunchTemplate": {"Version": lt},
        "Instances": [{"LaunchTemplate": {"Version": v}, "LifecycleState": "InService"} for v in versiones],
    }]}


def refreshes(*entradas) -> dict:
    return {"InstanceRefreshes": [{"InstanceRefreshId": i, "Status": s} for i, s in entradas]}


PROPIO = "11111111-aaaa-bbbb-cccc-000000000001"
AJENO = "99999999-aaaa-bbbb-cccc-000000000009"


class DecisionDeRecuperacion(unittest.TestCase):
    def test_antes_de_mutar_no_hay_acciones_sobre_el_asg(self) -> None:
        for fase in ("ADQUIRIDA", "PREFLIGHT_OK", "S3_PUBLICANDO", "S3_PARCIAL", "S3_NO_PUBLICADO", "S3_COMPLETA"):
            d = dec.decidir(bloqueo_en(fase), refreshes(), asg("29", 2, ("29", "29")))
            self.assertEqual(d["decision"], "SIN_MUTACION", fase)
            self.assertEqual(d["acciones"], [], fase)
            self.assertIsNone(d["restaurar_lt"], fase)

    def test_s3_parcial_conserva_el_bloqueo_sin_rollback_de_asg(self) -> None:
        d = dec.decidir(bloqueo_en("S3_PARCIAL"), refreshes(), asg("29", 2, ("29", "29")))
        self.assertFalse(d["liberable_sin_reconciliacion"])
        self.assertTrue(any("S3_PARCIAL" in m for m in d["motivos"]))
        self.assertTrue(dec.decidir(bloqueo_en("PREFLIGHT_OK"), refreshes(), asg())["liberable_sin_reconciliacion"])

    def test_un_refresh_ajeno_activo_antes_de_mutar_no_se_toca(self) -> None:
        d = dec.decidir(bloqueo_en("PREFLIGHT_OK"), refreshes((AJENO, "InProgress")), asg())
        self.assertEqual(d["acciones"], [])
        self.assertIsNone(d["refresh_propio_a_cancelar"])

    def test_tras_mutar_max_size_sin_refresh(self) -> None:
        d = dec.decidir(bloqueo_en("ASG_MAX3"), refreshes(), asg("29", 3, ("29", "29")))
        self.assertEqual(d["decision"], "RECUPERAR")
        self.assertNotIn("RESTAURAR_LT_PREVIA", d["acciones"])
        self.assertNotIn("INICIAR_REFRESH_RECUPERACION", d["acciones"])
        self.assertEqual(d["condicionadas"]["RESTAURAR_MAX_SIZE"]["valor"], 2)
        self.assertEqual(d["max_size_recuperacion"], 3)
        self.assertTrue(d["convergido"])

    def test_lt_aplicada_sin_id_registrado_y_sin_refresh_restaura_la_previa(self) -> None:
        d = dec.decidir(bloqueo_en("ASG_LT_APLICADA"), refreshes(), asg("30", 3, ("29", "29")))
        self.assertEqual(d["acciones"][:3], ["RESTAURAR_LT_PREVIA", "INICIAR_REFRESH_RECUPERACION", "ESPERAR_REFRESH_RECUPERACION_PROPIO"])
        self.assertEqual(d["restaurar_lt"], "29")

    def test_refresh_propio_en_curso_se_cancela_con_su_id_exacto(self) -> None:
        d = dec.decidir(bloqueo_en("REFRESH_INICIADO", refresh_id=PROPIO), refreshes((PROPIO, "InProgress")), asg("30", 3, ("29", "30")))
        self.assertEqual(d["decision"], "RECUPERAR")
        self.assertEqual(d["acciones"][:2], ["CANCELAR_REFRESH_PROPIO", "ESPERAR_CANCELACION_PROPIA"])
        self.assertEqual(d["refresh_propio_a_cancelar"], PROPIO)
        self.assertEqual(d["refresh_propio_activo"], PROPIO)

    def test_nunca_se_cancela_un_refresh_ajeno_aunque_sea_el_ultimo_de_la_lista(self) -> None:
        lista = refreshes((AJENO, "InProgress"), (PROPIO, "Cancelled"))
        d = dec.decidir(bloqueo_en("REFRESH_INICIADO", refresh_id=PROPIO), lista, asg("30", 3, ("29", "30")))
        self.assertEqual(d["decision"], "REQUIERE_PROPIETARIO")
        self.assertIsNone(d["refresh_propio_a_cancelar"])
        self.assertNotIn("CANCELAR_REFRESH_PROPIO", d["acciones"])
        self.assertNotIn("INICIAR_REFRESH_RECUPERACION", d["acciones"])

    def test_propio_y_ajeno_activos_a_la_vez_exige_al_propietario(self) -> None:
        lista = refreshes((PROPIO, "InProgress"), (AJENO, "Pending"))
        d = dec.decidir(bloqueo_en("REFRESH_INICIADO", refresh_id=PROPIO), lista, asg())
        self.assertEqual(d["decision"], "REQUIERE_PROPIETARIO")
        self.assertEqual(d["acciones"], [])

    def test_refresh_activo_sin_id_registrado_es_no_atribuible(self) -> None:
        d = dec.decidir(bloqueo_en("ASG_LT_APLICADA"), refreshes((AJENO, "InProgress")), asg("30", 3, ("29", "29")))
        self.assertEqual(d["decision"], "REQUIERE_PROPIETARIO")
        self.assertIn("REFRESH_ACTIVO_AJENO_O_NO_ATRIBUIBLE", d["motivos"][0])

    def test_id_complementario_solo_aplica_si_el_runner_vive_y_falta_el_id(self) -> None:
        d = dec.decidir(bloqueo_en("ASG_LT_APLICADA"), refreshes((PROPIO, "InProgress")), asg("30", 3, ("29", "30")),
                        refresh_id_complementario=PROPIO)
        self.assertEqual(d["refresh_propio_a_cancelar"], PROPIO)
        d2 = dec.decidir(bloqueo_en("REFRESH_INICIADO", refresh_id=PROPIO), refreshes((AJENO, "InProgress")), asg(),
                         refresh_id_complementario=AJENO)
        self.assertEqual(d2["decision"], "REQUIERE_PROPIETARIO", "un id complementario no reemplaza al registrado")

    def test_cancelando_y_rollback_propio_solo_esperan(self) -> None:
        d = dec.decidir(bloqueo_en("REFRESH_INICIADO", refresh_id=PROPIO), refreshes((PROPIO, "Cancelling")), asg("30", 3, ("29", "30")))
        self.assertIn("ESPERAR_CANCELACION_PROPIA", d["acciones"])
        self.assertNotIn("CANCELAR_REFRESH_PROPIO", d["acciones"])
        d = dec.decidir(bloqueo_en("REFRESH_INICIADO", refresh_id=PROPIO), refreshes((PROPIO, "RollbackInProgress")), asg("30", 3, ("29", "30")))
        self.assertIn("ESPERAR_ROLLBACK_PROPIO", d["acciones"])
        self.assertIsNone(d["refresh_propio_a_cancelar"])

    def test_refresh_de_recuperacion_propio_se_espera_no_se_reinicia(self) -> None:
        rb = "55555555-aaaa-bbbb-cccc-000000000005"
        d = dec.decidir(bloqueo_en("RECUPERACION_EN_CURSO", refresh_recuperacion_id=rb), refreshes((rb, "InProgress")), asg("29", 3, ("29", "30")))
        self.assertIn("ESPERAR_REFRESH_RECUPERACION_PROPIO", d["acciones"])
        self.assertNotIn("INICIAR_REFRESH_RECUPERACION", d["acciones"])
        self.assertNotIn("CANCELAR_REFRESH_PROPIO", d["acciones"])

    def test_la_version_de_recuperacion_sale_del_bloqueo_no_de_un_input(self) -> None:
        import inspect

        self.assertNotIn("lt_previa", inspect.signature(dec.decidir).parameters)
        d = dec.decidir(bloqueo_en("REFRESH_COMPLETADO", lt_previa="27"), refreshes(), asg("30", 3, ("30", "30")))
        self.assertEqual(d["restaurar_lt"], "27")
        # Por CLI tampoco hay forma de imponer otra version.
        r = subprocess.run([sys.executable, str(HERRAMIENTAS / "decidir_recuperacion.py"), "decidir", "--lt-previa", "1"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 3)

    def test_estado_previo_ausente_o_inconsistente_exige_al_propietario(self) -> None:
        for cambios, motivo in (
            ({"lt_previa": ""}, "LT_PREVIA_AUSENTE_O_INVALIDA"),
            ({"lt_previa": "30"}, "LT_PREVIA_IGUAL_A_OBJETIVO"),
            ({"release_previo": ""}, "RELEASE_PREVIO_DESCONOCIDO"),
            ({"max_size_previo": None}, "MAX_SIZE_PREVIO_AUSENTE"),
        ):
            d = dec.decidir(bloqueo_en("ASG_LT_APLICADA", **cambios), refreshes(), asg())
            self.assertEqual(d["decision"], "REQUIERE_PROPIETARIO", cambios)
            self.assertIn(motivo, d["motivos"])
            self.assertEqual(d["acciones"], [])

    def test_v0230_nunca_es_destino_automatico(self) -> None:
        d = dec.decidir(bloqueo_en("REFRESH_COMPLETADO", release_previo="v0.23.0+0123456789ab"), refreshes(), asg())
        self.assertEqual(d["decision"], "REQUIERE_PROPIETARIO")
        self.assertIn("DESTINO_DE_RECUPERACION_PROHIBIDO", d["motivos"])
        self.assertIsNone(d["restaurar_lt"])
        self.assertTrue(dec.destino_prohibido("v0.23.0+abcdef012345"))
        self.assertFalse(dec.destino_prohibido("v0.23.1+abcdef012345"))
        self.assertFalse(dec.destino_prohibido("v0.24.0+abcdef012345"))

    def test_entradas_ausentes_fallan_cerrado(self) -> None:
        self.assertEqual(dec.decidir(bloqueo_en("ASG_MAX3"), {}, asg())["decision"], "REQUIERE_PROPIETARIO")
        self.assertEqual(dec.decidir(bloqueo_en("ASG_MAX3"), refreshes(), {})["decision"], "REQUIERE_PROPIETARIO")
        self.assertEqual(dec.decidir({}, refreshes(), asg())["decision"], "REQUIERE_PROPIETARIO")

    def test_promocion_verificada_no_se_revierte_por_un_fallo_administrativo(self) -> None:
        d = dec.decidir(bloqueo_en("VERIFICADO"), refreshes(), asg("30", 2, ("30", "30")))
        self.assertEqual(d["decision"], "PROMOCION_VERIFICADA")
        self.assertEqual(d["acciones"], [])

    def test_con_reconciliacion_pendiente_no_hay_recuperacion_automatica(self) -> None:
        d = dec.decidir(bloqueo_en("VERIFICADO", estado="RECONCILIACION_PENDIENTE"), refreshes(), asg())
        self.assertEqual(d["decision"], "NO_APLICA")

    def test_la_restauracion_de_max_size_esta_condicionada_a_evidencia(self) -> None:
        d = dec.decidir(bloqueo_en("REFRESH_COMPLETADO"), refreshes(), asg("30", 3, ("30", "30")))
        self.assertNotIn("RESTAURAR_MAX_SIZE", d["acciones"])
        self.assertIn("2 targets sanos", d["condicionadas"]["RESTAURAR_MAX_SIZE"]["condicion"])
        self.assertEqual(d["max_size_recuperacion"], 3)

    def test_cli_escribe_la_decision_y_codigos_de_salida(self) -> None:
        d = Path(tempfile.mkdtemp(prefix="dec-"))
        try:
            for nombre, datos in (("b.json", bloqueo_en("ASG_MAX3")), ("r.json", refreshes()), ("a.json", asg("29", 3, ("29", "29")))):
                (d / nombre).write_text(json.dumps(datos), encoding="utf-8")
            base = [sys.executable, str(HERRAMIENTAS / "decidir_recuperacion.py"), "decidir", "--bloqueo", str(d / "b.json"),
                    "--refreshes", str(d / "r.json"), "--asg", str(d / "a.json"), "--salida", str(d / "out.json")]
            self.assertEqual(subprocess.run(base, capture_output=True, text=True).returncode, 0)
            self.assertEqual(json.loads((d / "out.json").read_text(encoding="utf-8"))["decision"], "RECUPERAR")
            (d / "r.json").write_text(json.dumps(refreshes((AJENO, "InProgress"))), encoding="utf-8")
            self.assertEqual(subprocess.run(base, capture_output=True, text=True).returncode, 1)
            (d / "a.json").write_text("{", encoding="utf-8")
            self.assertEqual(subprocess.run(base, capture_output=True, text=True).returncode, 1)
        finally:
            shutil.rmtree(d, ignore_errors=True)


class ReleasePrevioDelLaunchTemplate(unittest.TestCase):
    @staticmethod
    def lt(release: str) -> dict:
        datos = f"#!/bin/bash\naws s3 cp s3://nexum-h08i-artefactos-713797602090/releases/{release}/nexum-backend-linux-arm64 /opt/nexum/\n"
        return {"LaunchTemplateVersions": [{"LaunchTemplateData": {"UserData": base64.b64encode(datos.encode()).decode()}}]}

    def test_extrae_el_release(self) -> None:
        self.assertEqual(dec.extraer_release_lt(self.lt(RELEASE_PREVIO)), RELEASE_PREVIO)

    def test_ausencias_y_ambiguedad(self) -> None:
        self.assertIsNone(dec.extraer_release_lt({}))
        self.assertIsNone(dec.extraer_release_lt({"LaunchTemplateVersions": [{"LaunchTemplateData": {}}]}))
        self.assertIsNone(dec.extraer_release_lt({"LaunchTemplateVersions": [{"LaunchTemplateData": {"UserData": "%%%"}}]}))
        dos = base64.b64encode(
            f"releases/{RELEASE}/nexum-backend-linux-arm64 releases/{RELEASE_PREVIO}/nexum-backend-linux-arm64".encode()
        ).decode()
        self.assertIsNone(dec.extraer_release_lt({"LaunchTemplateVersions": [{"LaunchTemplateData": {"UserData": dos}}]}))

    def test_cli_rechaza_destino_prohibido_y_desconocido(self) -> None:
        d = Path(tempfile.mkdtemp(prefix="lt-"))
        try:
            for release, esperado in ((RELEASE_PREVIO, 0), ("v0.23.0+0123456789ab", 1)):
                ruta = d / "lt.json"
                ruta.write_text(json.dumps(self.lt(release)), encoding="utf-8")
                r = subprocess.run([sys.executable, str(HERRAMIENTAS / "decidir_recuperacion.py"), "extraer-release", str(ruta)],
                                   capture_output=True, text=True)
                self.assertEqual(r.returncode, esperado, r.stdout)
            ruta.write_text("{}", encoding="utf-8")
            r = subprocess.run([sys.executable, str(HERRAMIENTAS / "decidir_recuperacion.py"), "extraer-release", str(ruta)],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 1)
        finally:
            shutil.rmtree(d, ignore_errors=True)


class SeguimientoDelRefreshPropio(unittest.TestCase):
    def test_solo_cuenta_el_id_exacto(self) -> None:
        lista = refreshes((AJENO, "Successful"), (PROPIO, "InProgress"))
        self.assertEqual(er.evaluar(lista, PROPIO, "promocion"), "ESPERAR")
        self.assertEqual(er.evaluar(lista, "otro", "promocion"), "ID_NO_ENCONTRADO")

    def test_un_exito_ajeno_no_da_por_buena_la_promocion(self) -> None:
        lista = refreshes((AJENO, "Successful"), (PROPIO, "Failed"))
        self.assertEqual(er.evaluar(lista, PROPIO, "promocion"), "PROMOCION_FALLIDA")

    def test_estados_terminales(self) -> None:
        self.assertEqual(er.evaluar(refreshes((PROPIO, "Successful")), PROPIO, "promocion"), "PROMOCION_OK")
        for estado in ("Failed", "Cancelled", "RollbackSuccessful", "RollbackFailed"):
            self.assertEqual(er.evaluar(refreshes((PROPIO, estado)), PROPIO, "promocion"), "PROMOCION_FALLIDA", estado)
        self.assertEqual(er.evaluar(refreshes((PROPIO, "RollbackInProgress")), PROPIO, "promocion"), "ROLLBACK_EN_PROGRESO")
        self.assertEqual(er.evaluar(refreshes((PROPIO, "Rareza")), PROPIO, "promocion"), "ESTADO_DESCONOCIDO")


# ----------------------------------------------------------------------------------------------
# Contrato estructural del workflow (analisis del YAML real)
# ----------------------------------------------------------------------------------------------
CD = RAIZ / ".github" / "workflows" / "cd-backend.yml"


def _pasos() -> list[dict]:
    return yaml.safe_load(CD.read_text(encoding="utf-8"))["jobs"]["despliegue"]["steps"]


def _indice(pasos: list[dict], fragmento: str) -> int:
    for i, p in enumerate(pasos):
        if fragmento in p.get("name", ""):
            return i
    raise AssertionError(fragmento)


class WorkflowRollbackCondicionado(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.pasos = _pasos()
        cls.crudo = CD.read_text(encoding="utf-8")
        cls.texto = "\n".join(l for l in cls.crudo.splitlines() if not l.lstrip().startswith("#"))

    def test_el_bloqueo_se_adquiere_tras_autenticacion_e_identidad_y_antes_de_cualquier_mutacion(self) -> None:
        i_auth = _indice(self.pasos, "Autenticacion OIDC")
        i_id = _indice(self.pasos, "identidad AWS")
        i_bq = _indice(self.pasos, "Adquirir el bloqueo")
        self.assertLess(i_auth, i_id)
        self.assertLess(i_id, i_bq)
        self.assertEqual(self.pasos[i_bq].get("id"), "bloqueo")
        for paso in self.pasos[: i_bq + 1]:
            run = paso.get("run", "")
            for escritura in ("update-auto-scaling-group", "start-instance-refresh", "put-object", "publicar_s3_reanudable"):
                self.assertNotIn(escritura, run, paso.get("name"))

    def test_los_pasos_de_preflight_aws_no_mutan_y_siguen_al_bloqueo(self) -> None:
        i_bq = _indice(self.pasos, "Adquirir el bloqueo")
        i_s3 = _indice(self.pasos, "Publicar binario y unidad")
        for paso in self.pasos[i_bq + 1 : i_s3]:
            run = paso.get("run", "")
            for escritura in ("update-auto-scaling-group", "start-instance-refresh", "cancel-instance-refresh"):
                self.assertNotIn(escritura, run, paso.get("name"))

    def test_cada_mutacion_registra_la_fase_antes_de_mutar(self) -> None:
        i_rb = _indice(self.pasos, "Rollback seguro")
        registradas: set[str] = set()
        for paso in self.pasos[:i_rb]:
            run = paso.get("run", "")
            for mutacion in ("update-auto-scaling-group", "start-instance-refresh"):
                if mutacion not in run:
                    continue
                if "--max-size 2" in run and "--max-size 3" not in run:
                    # Restaurar la capacidad es la salida del estado ya registrado (REFRESH_COMPLETADO): no abre uno nuevo.
                    self.assertIn("REFRESH_COMPLETADO", registradas)
                    continue
                if mutacion == "start-instance-refresh":
                    # El id del refresh solo existe tras iniciarlo; la intencion (ASG_LT_APLICADA) ya esta registrada.
                    self.assertIn("ASG_LT_APLICADA", registradas)
                    self.assertLess(run.index("start-instance-refresh"), run.index("--fase REFRESH_INICIADO"))
                else:
                    self.assertIn("actualizar-fase", run, paso.get("name"))
                    self.assertLess(run.index("actualizar-fase"), run.index(mutacion), paso.get("name"))
            registradas.update(re.findall(r"--fase (\w+)", run))
        pub = self.pasos[_indice(self.pasos, "Publicar binario y unidad")]["run"]
        self.assertLess(pub.index("--fase S3_PUBLICANDO"), pub.index("publicar_s3_reanudable.py publicar"))

    def test_fases_registradas_en_cada_hito(self) -> None:
        for fase in ("PREFLIGHT_OK", "S3_PUBLICANDO", "S3_PARCIAL", "ASG_MAX3", "ASG_LT_APLICADA", "REFRESH_INICIADO",
                     "REFRESH_COMPLETADO", "VERIFICADO", "RECUPERADA", "RECUPERACION_EN_CURSO", "RECUPERACION_FALLIDA"):
            self.assertIn(f"--fase {fase}", self.texto, fase)
            self.assertIn(fase, bq.FASES)

    def test_la_recuperacion_solo_corre_si_esta_ejecucion_adquirio_el_bloqueo(self) -> None:
        for fragmento in ("Renovar credenciales", "Rollback seguro"):
            condicion = self.pasos[_indice(self.pasos, fragmento)]["if"]
            self.assertIn("failure()", condicion)
            self.assertIn("steps.bloqueo.outcome == 'success'", condicion)

    def test_un_fallo_de_preflight_autenticacion_identidad_o_bloqueo_no_toca_el_asg(self) -> None:
        # Pasos que preceden al bloqueo no tienen ninguna accion de recuperacion asociada y la recuperacion exige
        # steps.bloqueo.outcome == success: si falla la autenticacion, la identidad o la adquisicion, se omite.
        i_bq = _indice(self.pasos, "Adquirir el bloqueo")
        condicion = self.pasos[_indice(self.pasos, "Rollback seguro")]["if"]
        self.assertIn("steps.bloqueo.outcome", condicion)
        for paso in self.pasos[: i_bq + 1]:
            self.assertNotIn("cancel-instance-refresh", paso.get("run", ""))
        self.assertEqual(self.pasos[i_bq]["id"], "bloqueo")

    def test_el_rollback_no_se_apoya_en_marcadores_del_runner(self) -> None:
        self.assertNotIn(".mutado", self.texto)
        rollback = self.pasos[_indice(self.pasos, "Rollback seguro")]["run"]
        self.assertIn("verificar-titular", rollback)
        self.assertIn("decidir_recuperacion.py decidir", rollback)
        self.assertIn("bloqueo-actual.json", rollback)

    def test_el_id_del_refresh_se_captura_de_la_respuesta_y_se_registra(self) -> None:
        paso = self.pasos[_indice(self.pasos, "Iniciar instance refresh")]["run"]
        self.assertIn("> inicio-refresh.json", paso)
        self.assertIn(".InstanceRefreshId", paso)
        self.assertIn('--fase REFRESH_INICIADO --refresh-id "$REFRESH_ID"', paso)
        self.assertLess(paso.index("start-instance-refresh"), paso.index("REFRESH_INICIADO"))

    def test_la_espera_sigue_el_id_propio_y_no_la_ultima_entrada(self) -> None:
        self.assertNotIn("InstanceRefreshes[0]", self.texto)
        espera = self.pasos[_indice(self.pasos, "Esperar el instance refresh propio")]["run"]
        self.assertIn('--instance-refresh-ids "$REFRESH_ID"', espera)
        self.assertIn("--espera promocion", espera)

    def test_la_cancelacion_exige_decision_con_id_propio_y_revalidacion(self) -> None:
        rollback = self.pasos[_indice(self.pasos, "Rollback seguro")]["run"]
        self.assertIn("tiene CANCELAR_REFRESH_PROPIO", rollback)
        pos_cancel = rollback.index("cancel-instance-refresh")
        self.assertLess(rollback.index("revalidacion previa a la cancelacion"), pos_cancel)
        self.assertLess(rollback.index('"$REFRESH_PROPIO"'), pos_cancel)
        self.assertEqual(rollback.count("cancel-instance-refresh"), 1)
        self.assertEqual(self.texto.count("cancel-instance-refresh"), 1)

    def test_la_restauracion_a_dos_va_despues_de_verificar_y_la_recuperacion_mantiene_tres(self) -> None:
        r = self.pasos[_indice(self.pasos, "Rollback seguro")]["run"]
        self.assertLess(r.index("--max-size 3"), r.index("--max-size 2"))
        self.assertLess(r.index('test "$SALUDABLES" -eq 2'), r.index("--max-size 2"))
        self.assertLess(r.index('test "$VERSION" = "$LT_ANTERIOR"'), r.index("--max-size 2"))
        self.assertLess(r.index('test "$AZS" -eq 2'), r.index("--max-size 2"))

    def test_la_version_de_recuperacion_sale_de_la_decision_no_de_inputs(self) -> None:
        r = self.pasos[_indice(self.pasos, "Rollback seguro")]["run"]
        self.assertIn("LT_ANTERIOR=$(jq -r '.restaurar_lt' recuperacion.json)", r)
        self.assertNotIn("IN_LT_PREVIA", r)
        self.assertNotIn("inputs.", r)

    def test_la_promocion_verificada_deja_el_bloqueo_en_reconciliacion(self) -> None:
        paso = self.pasos[_indice(self.pasos, "Registrar la promocion verificada")]
        self.assertEqual(paso["if"], "success()")
        self.assertIn("--fase VERIFICADO", paso["run"])
        self.assertIn("pasar-a-reconciliacion", paso["run"])
        self.assertLess(_indice(self.pasos, "Sondeo de disponibilidad sostenido"), _indice(self.pasos, "Registrar la promocion verificada"))

    def test_la_cancelacion_solo_anota_el_evento_sin_tocar_aws(self) -> None:
        paso = self.pasos[_indice(self.pasos, "Registrar la cancelacion")]
        self.assertIn("cancelled()", paso["if"])
        for accion in ("update-auto-scaling-group", "start-instance-refresh", "cancel-instance-refresh", "s3api"):
            self.assertNotIn(accion, paso["run"])

    def test_no_hay_input_ni_fase_para_omitir_la_publicacion_s3(self) -> None:
        datos = yaml.safe_load(self.crudo)
        entradas = datos.get("on", datos.get(True))["workflow_dispatch"]["inputs"]
        for nombre in entradas:
            self.assertNotIn("s3", nombre.lower(), nombre)
            self.assertNotIn("publicado", nombre.lower(), nombre)
        self.assertNotIn("S3_PREVERIFICADO", self.crudo)
        self.assertNotIn("S3_YA_PUBLICADO", self.crudo)
        run = self.pasos[_indice(self.pasos, "Publicar binario y unidad")]["run"]
        self.assertNotIn("exit 0", run)
        self.assertIn("PERMISOS_REQUERIDOS", run)
        self.assertIn("publicar_s3_reanudable.py publicar", run)
        self.assertNotIn("reanudar", run)

    def test_el_cd_no_tiene_ruta_de_borrado_ni_de_liberacion_del_bloqueo(self) -> None:
        for prohibido in ("delete-parameter", "bloqueo_promocion.py liberar", " liberar", "forzar", "eliminar"):
            self.assertNotIn(prohibido, self.texto, prohibido)
        # Tampoco en los pasos de recuperacion: el bloqueo se conserva y lo libera el propietario.
        rollback = self.pasos[_indice(self.pasos, "Rollback seguro")]["run"]
        self.assertIn("BLOQUEO_CONSERVADO", rollback)

    def test_el_cd_solo_necesita_get_y_put_sobre_ssm(self) -> None:
        usados = set(re.findall(r"bloqueo_promocion\.py (?:--\S+ \S+ )*([a-z-]+)", self.texto))
        self.assertTrue(usados <= {"adquirir", "verificar-titular", "actualizar-fase", "estado", "pasar-a-reconciliacion",
                                   "registrar-evento"}, usados)

    def test_sin_variable_booleana_ni_marcadores_de_aprobacion(self) -> None:
        self.assertNotIn("PROMOCION_ASISTIDA_ACTIVA", self.texto)
        self.assertNotIn("vars.PROMOCION", self.texto)

    def test_sin_terraform_ni_inputs_interpolados_en_run_ni_acciones_prohibidas(self) -> None:
        self.assertNotIn("terraform", self.texto.lower())
        for prohibido in ("--force", "delete-object", "--admin", "secrets.", "personal-access-token", "PAT"):
            self.assertNotIn(prohibido, self.texto, prohibido)
        for paso in self.pasos:
            run = paso.get("run", "")
            self.assertNotIn("${{ inputs.", run, paso.get("name"))
            self.assertNotIn("${{ github.actor", run, paso.get("name"))

    def test_estado_de_recuperacion_en_ssm_no_en_artefactos_del_runner(self) -> None:
        subidas = [p for p in self.pasos if "upload-artifact" in str(p.get("uses", ""))]
        for p in subidas:
            self.assertNotIn("bloqueo", str(p.get("with", {})))
            self.assertNotIn("recuperacion", str(p.get("with", {})))
        self.assertEqual(
            yaml.safe_load(self.crudo)["jobs"]["despliegue"]["env"]["NEXUM_BLOQUEO_PARAMETRO"], "/nexum/h08i/promocion/bloqueo"
        )

    def test_la_publicacion_s3_falla_cerrado_y_no_revierte_el_asg(self) -> None:
        paso = self.pasos[_indice(self.pasos, "Publicar binario y unidad")]["run"]
        self.assertIn("fase_bloqueo", paso)
        self.assertIn("ARTIFACT_PUBLISH_CONFLICT", paso)
        self.assertIn("sin rollback de ASG", paso)
        self.assertNotIn("update-auto-scaling-group", paso)
        self.assertNotIn("s3api delete", paso)


class WorkflowPermisosDelToken(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.datos = yaml.safe_load(CD.read_text(encoding="utf-8"))
        cls.texto = CD.read_text(encoding="utf-8")

    def test_permisos_de_cada_job_son_minimos_y_solo_lectura_salvo_oidc(self) -> None:
        self.assertEqual(self.datos["permissions"], {"contents": "read"})
        pre = self.datos["jobs"]["preflight"]["permissions"]
        self.assertEqual(pre, {"contents": "read", "actions": "read", "attestations": "read"})
        self.assertEqual(self.datos["jobs"]["despliegue"]["permissions"], {"contents": "read", "id-token": "write"})
        for job in self.datos["jobs"].values():
            for clave, valor in job["permissions"].items():
                self.assertTrue(valor == "read" or clave == "id-token", (clave, valor))

    def test_las_llamadas_reales_estan_cubiertas_por_permisos_declarados(self) -> None:
        # runs y artifacts (REST) y download-artifact entre runs -> actions: read; gh attestation verify -> attestations: read.
        pre = self.datos["jobs"]["preflight"]["permissions"]
        self.assertIn("actions/runs/$IN_RUN_ID", self.texto)
        self.assertEqual(pre["actions"], "read")
        self.assertIn("gh attestation verify", self.texto)
        self.assertEqual(pre["attestations"], "read")

    def test_las_llamadas_a_environments_no_tienen_un_permiso_del_token_documentado(self) -> None:
        # GITHUB_TOKEN no ofrece una clave `environments`/`administration`: la lectura de environments/aws-deploy y de
        # deployment-branch-policies debe verificarse empiricamente (cd-oidc-prueba). Falla cerrado si no hay acceso.
        self.assertIn("environments/aws-deploy", self.texto)
        self.assertIn("deployment-branch-policies", self.texto)
        self.assertNotIn("administration", self.texto.lower().replace("administracion", ""))
        self.assertNotIn("secrets.", self.texto)

    def test_el_verificador_de_cadena_de_suministro_acepta_el_workflow(self) -> None:
        r = subprocess.run([sys.executable, str(HERRAMIENTAS / "verificar_cadena_suministro_ci.py"), "--raiz", str(RAIZ),
                            "--directorio", ".github/workflows"], capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class AutonomiaDelPropietario(unittest.TestCase):
    """El CD complementa el procedimiento asistido: no introduce dependencias de terceros ni nuevos requisitos."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.texto = CD.read_text(encoding="utf-8")

    def _entorno(self, revisores: list[dict]) -> dict:
        return {
            "name": "aws-deploy", "can_admins_bypass": False,
            "protection_rules": [{"type": "required_reviewers", "prevent_self_review": False, "reviewers": revisores}],
            "deployment_branch_policy": {"custom_branch_policies": True, "protected_branches": False},
        }

    PROPIETARIO = {"type": "User", "reviewer": {"login": "nexumpr", "id": 349666511}}
    POLITICAS = {"branch_policies": [{"name": "main", "type": "branch"}]}

    def test_un_unico_revisor_propietario_es_la_configuracion_valida(self) -> None:
        self.assertEqual(entorno.validar(self._entorno([self.PROPIETARIO]), self.POLITICAS), [])

    def test_exigir_un_segundo_revisor_o_un_tercero_falla_la_verificacion(self) -> None:
        otro = {"type": "User", "reviewer": {"login": "LizPerz", "id": 1}}
        self.assertIn("REVISORES_NO_UNICOS", entorno.validar(self._entorno([self.PROPIETARIO, otro]), self.POLITICAS))
        self.assertIn("REVISOR_NO_ES_EL_PROPIETARIO", entorno.validar(self._entorno([otro]), self.POLITICAS))

    def test_el_workflow_no_menciona_a_terceros_ni_exige_aprobaciones_ajenas(self) -> None:
        for tercero in ("LizPerz", "required_approving_review_count", "CODEOWNERS", "reviewers:"):
            self.assertNotIn(tercero, self.texto, tercero)

    def test_no_hay_codeowners_ni_el_cd_es_requisito_de_merge(self) -> None:
        for ruta in (RAIZ / "CODEOWNERS", RAIZ / ".github" / "CODEOWNERS", RAIZ / "docs" / "CODEOWNERS"):
            self.assertFalse(ruta.exists(), ruta)
        # Ningun check obligatorio del ruleset (14) corresponde al CD: ningun otro workflow lo invoca ni depende de el.
        for otro in (RAIZ / ".github" / "workflows").glob("*.yml"):
            if otro.name == "cd-backend.yml":
                continue
            self.assertNotIn("needs: despliegue", otro.read_text(encoding="utf-8"), otro.name)
            self.assertNotIn("workflow_run", otro.read_text(encoding="utf-8"), otro.name)

    def test_el_cd_sigue_deshabilitado_por_variable_y_solo_manual(self) -> None:
        datos = yaml.safe_load(self.texto)
        disparadores = datos.get("on", datos.get(True))
        self.assertEqual(list(disparadores), ["workflow_dispatch"])
        self.assertIn("vars.CD_HABILITADO == 'true'", self.texto)

    def test_el_bloqueo_no_depende_de_terceros_ni_de_github(self) -> None:
        codigo = (HERRAMIENTAS / "bloqueo_promocion.py").read_text(encoding="utf-8")
        for ajeno in ("api.github.com", "gh api", "requests", "urllib"):
            self.assertNotIn(ajeno, codigo)
        self.assertEqual(bq.PROPIETARIO_REPOSITORIO, "nexumpr")


# ----------------------------------------------------------------------------------------------
# Wrappers PowerShell: guardia solo en modo mutante, con aws simulado
# ----------------------------------------------------------------------------------------------
GUARDIA_PS1 = HERRAMIENTAS / "guardia_bloqueo.ps1"
NEXUM_APPLY = HERRAMIENTAS / "nexum_apply.ps1"
PROCEDIMIENTO = HERRAMIENTAS / "procedimiento_apply_h09.ps1"


def _sin_ayuda(texto: str) -> str:
    return re.sub(r"<#.*?#>", "", texto, flags=re.S)


class WrappersEstaticos(unittest.TestCase):
    def test_nexum_apply_consulta_el_bloqueo_solo_antes_del_apply(self) -> None:
        t = _sin_ayuda(NEXUM_APPLY.read_text(encoding="utf-8"))
        self.assertEqual(t.count("Invoke-GuardiaBloqueo"), 1)
        self.assertLess(t.index("verificar_plan_h09.py"), t.index("Invoke-GuardiaBloqueo"))
        self.assertLess(t.index("Invoke-GuardiaBloqueo"), t.index("terraform apply"))
        for parametro in ("$IdBloqueo", "[switch]$RecuperacionAutorizada", "$Motivo", "$PerfilAws"):
            self.assertIn(parametro, t)
        self.assertIn("if ($rcBloqueo -ne 0)", t)
        self.assertIn(". (Join-Path $PSScriptRoot 'guardia_bloqueo.ps1')", t)

    def test_procedimiento_consulta_el_bloqueo_solo_en_modo_aplicar(self) -> None:
        t = _sin_ayuda(PROCEDIMIENTO.read_text(encoding="utf-8"))
        self.assertEqual(t.count("Invoke-GuardiaBloqueo"), 1)
        self.assertGreater(t.index("Invoke-GuardiaBloqueo"), t.index("# --- Modo aplicar"))
        self.assertLess(t.index("Invoke-GuardiaBloqueo"), t.index('terraform apply "$plan"'))
        modo_plan = t[t.index("if ($Modo -eq 'plan')"): t.index("# --- Modo aplicar")]
        self.assertNotIn("Invoke-GuardiaBloqueo", modo_plan)
        self.assertNotIn("bloqueo_promocion", modo_plan)

    def test_la_guardia_nunca_bloquea_plan_lecturas_ni_recuperacion(self) -> None:
        g = _sin_ayuda(GUARDIA_PS1.read_text(encoding="utf-8"))
        self.assertIn("'--recuperacion-autorizada'", g)
        for escritura in ("'liberar'", "'forzar'", "'adquirir'", "'actualizar-fase'", "'pasar-a-reconciliacion'", "'registrar-evento'"):
            self.assertNotIn(escritura, g, "la guardia de apply no modifica el bloqueo")
        self.assertIn("'verificar-apply'", g)

    def test_la_guardia_falla_cerrado_con_via_de_recuperacion(self) -> None:
        g = GUARDIA_PS1.read_text(encoding="utf-8")
        self.assertIn("BLOQUEO_PROMOCION_NO_CONSULTABLE", g)
        self.assertIn("-RecuperacionAutorizada -Motivo", g)
        self.assertIn("return 2", g)

    def test_no_aparecen_banderas_prohibidas_en_los_wrappers(self) -> None:
        for ruta in (NEXUM_APPLY, PROCEDIMIENTO, GUARDIA_PS1):
            codigo = _sin_ayuda(ruta.read_text(encoding="utf-8"))
            for linea in codigo.splitlines():
                limpia = linea.strip()
                if "-auto-approve" in limpia or "-target" in limpia:
                    self.assertTrue(limpia.startswith(("Write-Host", "#", "$prohibidas", "if", "foreach", "[", "Fallo")) or "prohibida" in limpia, limpia)


@unittest.skipIf(PWSH is None, "pwsh no disponible")
class WrappersConAwsSimulado(unittest.TestCase):
    """Ejecuta Invoke-GuardiaBloqueo con pwsh real y un `aws` falso en el PATH. Nada toca AWS."""

    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="guardia-"))
        self.bin = self.dir / "bin"
        self.bin.mkdir()
        if os.name == "nt":
            (self.bin / "aws.cmd").write_text(
                '@echo off\r\nif defined FAKE_AWS_STDOUT type "%FAKE_AWS_STDOUT%"\r\n'
                'if defined FAKE_AWS_STDERR type "%FAKE_AWS_STDERR%" 1>&2\r\nexit /b %FAKE_AWS_RC%\r\n', encoding="utf-8")
        else:
            falso = self.bin / "aws"
            falso.write_text('#!/bin/sh\n[ -n "$FAKE_AWS_STDOUT" ] && cat "$FAKE_AWS_STDOUT"\n'
                             '[ -n "$FAKE_AWS_STDERR" ] && cat "$FAKE_AWS_STDERR" >&2\nexit "${FAKE_AWS_RC:-0}"\n', encoding="utf-8")
            falso.chmod(0o755)

    def tearDown(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)

    def _guardia(self, *, stdout: str = "", stderr: str = "", rc: int = 0, extra: str = "") -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env["PATH"] = str(self.bin) + os.pathsep + env.get("PATH", "")
        env["FAKE_AWS_RC"] = str(rc)
        env.pop("FAKE_AWS_STDOUT", None)
        env.pop("FAKE_AWS_STDERR", None)
        if stdout:
            (self.dir / "out.txt").write_text(stdout, encoding="utf-8")
            env["FAKE_AWS_STDOUT"] = str(self.dir / "out.txt")
        if stderr:
            (self.dir / "err.txt").write_text(stderr, encoding="utf-8")
            env["FAKE_AWS_STDERR"] = str(self.dir / "err.txt")
        comando = (f". '{GUARDIA_PS1}'; $r = Invoke-GuardiaBloqueo -Raiz '{RAIZ}' -Region us-east-2 "
                   f"-EvidenciaDir '{self.dir / 'ev'}' {extra}; exit $r")
        return subprocess.run([PWSH, "-NoProfile", "-Command", comando], capture_output=True, text=True, env=env, timeout=180)

    @staticmethod
    def _param(b: bq.BackendMemoria) -> str:
        return json.dumps({"Parameter": {"Value": b.leer()}})

    def test_sin_parametro_continua(self) -> None:
        r = self._guardia(stderr="An error occurred (ParameterNotFound) when calling the GetParameter operation", rc=254)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("SIN_BLOQUEO", r.stdout)

    def test_promocion_activa_de_otro_titular_bloquea(self) -> None:
        b = bq.BackendMemoria()
        adquirir(b, "7-1")
        r = self._guardia(stdout=self._param(b))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("BLOQUEO_ACTIVO_DE_OTRO_TITULAR", r.stdout)

    def test_titular_asistido_con_su_id_continua(self) -> None:
        b = bq.BackendMemoria()
        adquirir(b, "7-1", origen="asistido")
        r = self._guardia(stdout=self._param(b), extra="-IdBloqueo '7-1'")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_reconciliacion_pendiente_bloquea_y_muestra_la_via(self) -> None:
        b = bq.BackendMemoria()
        adquirir(b, "7-1")
        avanzar(b, "7-1", "VERIFICADO")
        bq.pasar_a_reconciliacion(b, "7-1")
        r = self._guardia(stdout=self._param(b))
        self.assertEqual(r.returncode, 1)
        self.assertIn("BLOQUEO_RECONCILIACION_PENDIENTE", r.stdout)
        self.assertIn("-RecuperacionAutorizada -Motivo", r.stdout)

    def test_ssm_inaccesible_falla_cerrado_con_mensaje_claro(self) -> None:
        r = self._guardia(stderr="An error occurred (AccessDeniedException) when calling the GetParameter operation", rc=254)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("BLOQUEO_PROMOCION_NO_CONSULTABLE", r.stdout)
        self.assertIn("-RecuperacionAutorizada", r.stdout)

    def test_recuperacion_autorizada_continua_aun_sin_ssm_y_deja_evidencia(self) -> None:
        r = self._guardia(stderr="AccessDeniedException", rc=254,
                          extra="-RecuperacionAutorizada -Motivo 'restauracion autorizada por el propietario'")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(list((self.dir / "ev" / "bloqueo").glob("bloqueo-apply-recuperacion-*.json")))

    def test_recuperacion_sin_motivo_se_rechaza(self) -> None:
        r = self._guardia(stderr="AccessDeniedException", rc=254, extra="-RecuperacionAutorizada -Motivo 'x'")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)

    def test_resumen_de_plan_solo_conteos_y_aceptado_por_el_verificador(self) -> None:
        log = self.dir / "plan.log"
        destino = self.dir / "resumen.json"
        casos = [("\x1b[1mNo changes.\x1b[0m Your infrastructure matches.", True, True),
                 ("Plan: 1 to add, 0 to change, 0 to destroy.", True, False),
                 ("Error: boom", False, False)]
        for texto, escrito, sin_cambios in casos:
            log.write_text(texto, encoding="utf-8")
            if destino.exists():
                destino.unlink()
            r = subprocess.run([PWSH, "-NoProfile", "-Command",
                                f". '{GUARDIA_PS1}'; $x = Escribir-ResumenPlan -LogPath '{log}' -Destino '{destino}'; exit ([int]$x)"],
                               capture_output=True, text=True, timeout=120)
            self.assertEqual(destino.exists(), escrito, texto)
            if escrito:
                datos = json.loads(destino.read_text(encoding="utf-8"))
                self.assertEqual(datos["sin_cambios"], sin_cambios)
                self.assertNotIn("attribute", json.dumps(datos))
                _, problemas = rec.interpretar_resumen(destino.read_text(encoding="utf-8"), None)
                self.assertEqual(problemas == [], sin_cambios, problemas)
            del r

    def test_sintaxis_de_los_tres_scripts(self) -> None:
        for ruta in (GUARDIA_PS1, NEXUM_APPLY, PROCEDIMIENTO):
            comando = ("$e = $null; [void][System.Management.Automation.Language.Parser]::ParseFile("
                       f"'{ruta}', [ref]$null, [ref]$e); if ($e.Count -gt 0) {{ $e | ForEach-Object {{ $_.Message }}; exit 1 }}")
            r = subprocess.run([PWSH, "-NoProfile", "-Command", comando], capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, f"{ruta.name}: {r.stdout}{r.stderr}")


if __name__ == "__main__":
    unittest.main()
