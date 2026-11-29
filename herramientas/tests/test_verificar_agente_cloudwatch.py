"""Pruebas del verificador de pin y firma del CloudWatch agent (H09-2).

No descargan nada ni requieren gpg: la verificacion real de firma se ejecuta en
CI con `gpg --verify`. Aqui se prueban el lock, el hash, el parseo de huellas y
el flujo completo con un runner simulado.
"""

from __future__ import annotations

import base64
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ / "herramientas"))

import verificar_agente_cloudwatch as v  # noqa: E402

LOCK = RAIZ / "infra" / "terraform" / "agents" / "cloudwatch-agent.lock.json"


class LockReal(unittest.TestCase):
    def test_lock_oficial_es_coherente(self) -> None:
        datos = v.cargar_lock(LOCK)
        self.assertEqual(datos["arch"], "aarch64")
        self.assertEqual(datos["sha256_base64"], base64.b64encode(bytes.fromhex(datos["sha256"])).decode())
        self.assertEqual(len(datos["sha256"]), 64)

    def test_lock_con_sha_base64_incoherente_falla(self) -> None:
        with tempfile.TemporaryDirectory() as directorio:
            datos = json.loads(LOCK.read_text(encoding="utf-8"))
            datos["sha256_base64"] = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="
            ruta = Path(directorio) / "lock.json"
            ruta.write_text(json.dumps(datos), encoding="utf-8")
            with self.assertRaises(v.ErrorVerificacion):
                v.cargar_lock(ruta)

    def test_lock_sin_campos_falla(self) -> None:
        with tempfile.TemporaryDirectory() as directorio:
            datos = json.loads(LOCK.read_text(encoding="utf-8"))
            datos.pop("clave_gpg_fingerprint")
            ruta = Path(directorio) / "lock.json"
            ruta.write_text(json.dumps(datos), encoding="utf-8")
            with self.assertRaises(v.ErrorVerificacion):
                v.cargar_lock(ruta)

    def test_huella_con_formato_invalido_falla(self) -> None:
        with tempfile.TemporaryDirectory() as directorio:
            datos = json.loads(LOCK.read_text(encoding="utf-8"))
            datos["clave_gpg_fingerprint"] = "NO-ES-UNA-HUELLA"
            ruta = Path(directorio) / "lock.json"
            ruta.write_text(json.dumps(datos), encoding="utf-8")
            with self.assertRaises(v.ErrorVerificacion):
                v.cargar_lock(ruta)


class Utilidades(unittest.TestCase):
    def test_sha256_archivo(self) -> None:
        with tempfile.TemporaryDirectory() as directorio:
            ruta = Path(directorio) / "x.bin"
            ruta.write_bytes(b"nexum")
            self.assertEqual(v.sha256_archivo(ruta), hashlib.sha256(b"nexum").hexdigest())

    def test_parsea_huella_solo_de_clave_primaria(self) -> None:
        salida = (
            "pub:u:2048:1:D58167303B789C72:1510686059:::-:::scESC::::::23::0:\n"
            "fpr:::::::::937616F3450B7D806CBD9725D58167303B789C72:\n"
            "uid:u::::1510686059::hash::Amazon CloudWatch Agent::::::::::0:\n"
            "sub:u:2048:1:1111111111111111:1510686059::::::-::::::23:\n"
            "fpr:::::::::AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA:\n"
        )
        self.assertEqual(v.huella_importada(salida), ["937616F3450B7D806CBD9725D58167303B789C72"])

    def test_parsea_salida_vacia(self) -> None:
        self.assertEqual(v.huella_importada(""), [])


def _lock_temporal(directorio: Path, contenido: bytes) -> Path:
    datos = json.loads(LOCK.read_text(encoding="utf-8"))
    datos["sha256"] = hashlib.sha256(contenido).hexdigest()
    datos["sha256_base64"] = base64.b64encode(bytes.fromhex(datos["sha256"])).decode()
    datos["bytes"] = len(contenido)
    ruta = directorio / "lock.json"
    ruta.write_text(json.dumps(datos), encoding="utf-8")
    return ruta


class FlujoConRunnerSimulado(unittest.TestCase):
    @staticmethod
    def _runner(comando, **kwargs):
        if "--with-colons" in comando:
            salida = (
                "pub:u:2048:1:D58167303B789C72:1510686059:::-:::scESC::::::23::0:\n"
                "fpr:::::::::937616F3450B7D806CBD9725D58167303B789C72:\n"
            )
            return subprocess.CompletedProcess(comando, 0, salida, "")
        if "--verify" in comando:
            return subprocess.CompletedProcess(comando, 0, "[GNUPG:] GOODSIG D58167303B789C72 Amazon CloudWatch Agent\n", "")
        return subprocess.CompletedProcess(comando, 0, "", "")

    def _offline(self, directorio: Path, contenido: bytes) -> Path:
        offline = directorio / "offline"
        offline.mkdir()
        (offline / "amazon-cloudwatch-agent.rpm").write_bytes(contenido)
        (offline / "amazon-cloudwatch-agent.rpm.sig").write_bytes(b"firma")
        (offline / "amazon-cloudwatch-agent.gpg").write_bytes(b"clave")
        return offline

    def test_flujo_verificado(self) -> None:
        with tempfile.TemporaryDirectory() as directorio:
            base = Path(directorio)
            contenido = b"rpm-real-simulado"
            offline = self._offline(base, contenido)
            lock = _lock_temporal(base, contenido)
            with mock.patch.object(v.shutil, "which", return_value="/usr/bin/gpg"):
                evidencia = v.verificar(lock, base / "work", offline, runner=self._runner)
            self.assertEqual(evidencia["resultado"], "AGENTE_CLOUDWATCH_VERIFICADO")
            self.assertEqual(evidencia["firma"], "GOODSIG")
            self.assertEqual(evidencia["sha256"], hashlib.sha256(contenido).hexdigest())
            self.assertTrue(evidencia["verificado"])

    def test_sha_distinto_falla(self) -> None:
        with tempfile.TemporaryDirectory() as directorio:
            base = Path(directorio)
            offline = self._offline(base, b"otro-contenido")
            lock = _lock_temporal(base, b"contenido-del-lock")
            with mock.patch.object(v.shutil, "which", return_value="/usr/bin/gpg"):
                with self.assertRaises(v.ErrorVerificacion):
                    v.verificar(lock, base / "work", offline, runner=self._runner)

    def test_firma_mala_falla(self) -> None:
        def runner_malo(comando, **kwargs):
            if "--verify" in comando:
                return subprocess.CompletedProcess(comando, 1, "", "BAD signature")
            return self._runner(comando, **kwargs)

        with tempfile.TemporaryDirectory() as directorio:
            base = Path(directorio)
            contenido = b"rpm-ok"
            offline = self._offline(base, contenido)
            lock = _lock_temporal(base, contenido)
            with mock.patch.object(v.shutil, "which", return_value="/usr/bin/gpg"):
                with self.assertRaises(v.ErrorVerificacion):
                    v.verificar(lock, base / "work", offline, runner=runner_malo)

    def test_huella_distinta_falla(self) -> None:
        with tempfile.TemporaryDirectory() as directorio:
            base = Path(directorio)
            contenido = b"rpm-ok"
            offline = self._offline(base, contenido)
            datos = json.loads(LOCK.read_text(encoding="utf-8"))
            datos["sha256"] = hashlib.sha256(contenido).hexdigest()
            datos["sha256_base64"] = base64.b64encode(bytes.fromhex(datos["sha256"])).decode()
            datos["bytes"] = len(contenido)
            datos["clave_gpg_fingerprint"] = "A" * 40
            lock = base / "lock.json"
            lock.write_text(json.dumps(datos), encoding="utf-8")
            with mock.patch.object(v.shutil, "which", return_value="/usr/bin/gpg"):
                with self.assertRaises(v.ErrorVerificacion):
                    v.verificar(lock, base / "work", offline, runner=self._runner)

    def test_sin_gpg_falla_cerrado(self) -> None:
        with tempfile.TemporaryDirectory() as directorio:
            base = Path(directorio)
            contenido = b"rpm-ok"
            offline = self._offline(base, contenido)
            lock = _lock_temporal(base, contenido)
            with mock.patch.object(v.shutil, "which", return_value=None):
                with self.assertRaises(v.ErrorVerificacion):
                    v.verificar(lock, base / "work", offline, runner=self._runner)


if __name__ == "__main__":
    unittest.main()
