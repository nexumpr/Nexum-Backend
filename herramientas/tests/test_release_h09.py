"""Pruebas de preparación y custodia de release H09 (sin red ni AWS)."""

from __future__ import annotations

import hashlib
import json
import struct
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ / "herramientas"))

import preparar_release_h09 as rel  # noqa: E402
import vincular_sbom_binario as sbom_binario  # noqa: E402

SHA = "a" * 40
OTRO_SHA = "b" * 40
UNIDAD = RAIZ / "infra" / "systemd" / "nexum-backend.service"


def _elf(machine: int = 183) -> bytes:
    datos = bytearray(64)
    datos[0:4] = b"\x7fELF"
    datos[4] = 2  # ELF64
    datos[5] = 1  # little-endian
    datos[6] = 1
    struct.pack_into("<H", datos, 18, machine)
    return bytes(datos)


def _zip(carpeta: Path, nombre: str, miembros: dict[str, bytes]) -> Path:
    ruta = carpeta / nombre
    with zipfile.ZipFile(ruta, "w") as archivo:
        for miembro, contenido in miembros.items():
            archivo.writestr(miembro, contenido)
    return ruta


def _fixture(
    carpeta: Path,
    *,
    sha: str = SHA,
    binario: bytes | None = None,
    digest_interno: str | None = None,
    sbom: dict | None = None,
    nombre_binario: str | None = None,
    nombre_sbom: str | None = None,
    digest_zip_incorrecto: bool = False,
    expirado: bool = False,
) -> tuple[Path, Path, Path, Path]:
    binario = binario if binario is not None else _elf()
    digest = digest_interno if digest_interno is not None else hashlib.sha256(binario).hexdigest()
    binario_zip = _zip(
        carpeta,
        "binario.zip",
        {
            "nexum-backend-linux-arm64": binario,
            "binario.sha256": f"{digest}  dist/nexum-backend-linux-arm64\n".encode(),
        },
    )
    sbom_datos = (
        sbom
        if sbom is not None
        else sbom_binario.vincular(
            {"spdxVersion": "SPDX-2.3", "name": "nexum", "packages": []},
            hashlib.sha256(binario).hexdigest(),
        )
    )
    sbom_zip = _zip(carpeta, "sbom.zip", {"sbom.spdx.json": json.dumps(sbom_datos).encode()})

    run = {
        "id": 123,
        "status": "completed",
        "conclusion": "success",
        "head_sha": sha,
        "head_branch": "main",
        "event": "push",
        "path": ".github/workflows/go-backend.yml",
        "repository": {"full_name": "nexumpr/Nexum-Backend"},
        "html_url": "https://example.invalid/run/123",
    }
    digest_bin = hashlib.sha256(binario_zip.read_bytes()).hexdigest()
    if digest_zip_incorrecto:
        digest_bin = "0" * 64
    digest_sbom = hashlib.sha256(sbom_zip.read_bytes()).hexdigest()
    artefactos = {
        "artifacts": [
            {
                "id": 1,
                "name": nombre_binario or f"binario-{sha}",
                "expired": expirado,
                "digest": f"sha256:{digest_bin}",
                "size_in_bytes": binario_zip.stat().st_size,
            },
            {
                "id": 2,
                "name": nombre_sbom or f"sbom-spdx-{sha}",
                "expired": expirado,
                "digest": f"sha256:{digest_sbom}",
                "size_in_bytes": sbom_zip.stat().st_size,
            },
        ]
    }
    run_json = carpeta / "run.json"
    arts_json = carpeta / "artefactos.json"
    run_json.write_text(json.dumps(run), encoding="utf-8")
    arts_json.write_text(json.dumps(artefactos), encoding="utf-8")
    return run_json, arts_json, binario_zip, sbom_zip


class ReleaseValido(unittest.TestCase):
    def test_v0_22_1_valido(self) -> None:
        carpeta = Path(tempfile.mkdtemp(prefix="h09-rel-"))
        run, arts, binario, sbom = _fixture(carpeta)
        destino = carpeta / "custodia"
        manifiesto = rel.preparar_release(
            run=json.loads(run.read_text(encoding="utf-8")),
            artefactos_json=json.loads(arts.read_text(encoding="utf-8")),
            sha40=SHA,
            version="v0.22.1",
            destino=destino,
            binario_zip=binario,
            sbom_zip=sbom,
            unidad=UNIDAD,
            run_id=123,
        )
        self.assertEqual(manifiesto["release_id"], f"v0.22.1+{SHA[:12]}")
        self.assertEqual(manifiesto["version"], "v0.22.1")
        self.assertEqual(manifiesto["sha40"], SHA)
        self.assertEqual(manifiesto["artefactos"]["binario"]["elf"]["arquitectura"], "AArch64")
        self.assertEqual(manifiesto["artefactos"]["unidad"]["sha256"], "16e0dbaa830bc16f5f3e05c6a3a4db168ec7ee0f86eb356cb5ddb40448a56e94")
        self.assertFalse(manifiesto["publicado_en_s3"])
        self.assertFalse(manifiesto["aws_consultado"])
        self.assertTrue((destino / "manifiesto_release.json").is_file())
        self.assertTrue((destino / "nexum-backend-linux-arm64").is_file())
        self.assertTrue((destino / "sbom.spdx.json").is_file())
        self.assertTrue((destino / "nexum-backend.service").is_file())

    def test_unidad_sha_esperado(self) -> None:
        carpeta = Path(tempfile.mkdtemp(prefix="h09-rel-"))
        run, arts, binario, sbom = _fixture(carpeta)
        manifiesto = rel.preparar_release(
            run=json.loads(run.read_text(encoding="utf-8")),
            artefactos_json=json.loads(arts.read_text(encoding="utf-8")),
            sha40=SHA,
            version="v0.22.1",
            destino=carpeta / "custodia",
            binario_zip=binario,
            sbom_zip=sbom,
            unidad=UNIDAD,
            unidad_sha256_esperado="16e0dbaa830bc16f5f3e05c6a3a4db168ec7ee0f86eb356cb5ddb40448a56e94",
        )
        self.assertEqual(manifiesto["artefactos"]["unidad"]["sha256"], "16e0dbaa830bc16f5f3e05c6a3a4db168ec7ee0f86eb356cb5ddb40448a56e94")


class Rechazos(unittest.TestCase):
    def _preparar(self, carpeta: Path, **cambios) -> None:
        run, arts, binario, sbom = _fixture(carpeta, **cambios)
        kwargs = dict(
            run=json.loads(run.read_text(encoding="utf-8")),
            artefactos_json=json.loads(arts.read_text(encoding="utf-8")),
            sha40=SHA,
            version="v0.22.1",
            destino=carpeta / "custodia",
            binario_zip=binario,
            sbom_zip=sbom,
            unidad=UNIDAD,
            run_id=123,
        )
        kwargs.update(cambios.get("kwargs", {}))
        rel.preparar_release(**kwargs)

    def test_run_de_otro_sha(self) -> None:
        carpeta = Path(tempfile.mkdtemp(prefix="h09-rel-"))
        with self.assertRaises(rel.ErrorRelease) as ctx:
            self._preparar(carpeta, sha=OTRO_SHA)
        self.assertIn("RUN_SHA_DISTINTO", str(ctx.exception))

    def test_artefacto_de_otro_sha(self) -> None:
        carpeta = Path(tempfile.mkdtemp(prefix="h09-rel-"))
        with self.assertRaises(rel.ErrorRelease) as ctx:
            self._preparar(carpeta, nombre_binario=f"binario-{OTRO_SHA}")
        self.assertIn("ARTEFACTO_AUSENTE_O_DUPLICADO", str(ctx.exception))

    def test_digest_zip_incorrecto(self) -> None:
        carpeta = Path(tempfile.mkdtemp(prefix="h09-rel-"))
        with self.assertRaises(rel.ErrorRelease) as ctx:
            self._preparar(carpeta, digest_zip_incorrecto=True)
        self.assertIn("ARTEFACTO_DIGEST_NO_COINCIDE", str(ctx.exception))

    def test_digest_interno_incorrecto(self) -> None:
        carpeta = Path(tempfile.mkdtemp(prefix="h09-rel-"))
        with self.assertRaises(rel.ErrorRelease) as ctx:
            self._preparar(carpeta, digest_interno="0" * 64)
        self.assertIn("DIGEST_INTERNO_NO_COINCIDE", str(ctx.exception))

    def test_binario_x86_rechazado(self) -> None:
        carpeta = Path(tempfile.mkdtemp(prefix="h09-rel-"))
        with self.assertRaises(rel.ErrorRelease) as ctx:
            self._preparar(carpeta, binario=_elf(62))
        self.assertIn("ARQUITECTURA_NO_ARM64", str(ctx.exception))

    def test_binario_no_elf(self) -> None:
        carpeta = Path(tempfile.mkdtemp(prefix="h09-rel-"))
        with self.assertRaises(rel.ErrorRelease) as ctx:
            self._preparar(carpeta, binario=b"MZ" + b"0" * 62)
        self.assertIn("BINARIO_NO_ES_ELF", str(ctx.exception))

    def test_sbom_no_spdx(self) -> None:
        carpeta = Path(tempfile.mkdtemp(prefix="h09-rel-"))
        with self.assertRaises(rel.ErrorRelease) as ctx:
            self._preparar(carpeta, sbom={"spdxVersion": "1.0", "name": "x", "packages": []})
        self.assertIn("SBOM_VERSION_NO_SPDX_2", str(ctx.exception))

    def test_sbom_sin_vinculo_binario(self) -> None:
        carpeta = Path(tempfile.mkdtemp(prefix="h09-rel-"))
        with self.assertRaises(rel.ErrorRelease) as ctx:
            self._preparar(carpeta, sbom={"spdxVersion": "SPDX-2.3", "name": "nexum", "packages": []})
        self.assertIn("SBOM_SIN_VINCULO_BINARIO", str(ctx.exception))

    def test_sbom_con_digest_de_otro_binario(self) -> None:
        carpeta = Path(tempfile.mkdtemp(prefix="h09-rel-"))
        sbom_ajeno = sbom_binario.vincular(
            {"spdxVersion": "SPDX-2.3", "name": "nexum", "packages": []}, "0" * 64
        )
        with self.assertRaises(rel.ErrorRelease) as ctx:
            self._preparar(carpeta, sbom=sbom_ajeno)
        self.assertIn("SBOM_SIN_VINCULO_BINARIO", str(ctx.exception))

    def test_artefacto_expirado(self) -> None:
        carpeta = Path(tempfile.mkdtemp(prefix="h09-rel-"))
        with self.assertRaises(rel.ErrorRelease) as ctx:
            self._preparar(carpeta, expirado=True)
        self.assertIn("ARTEFACTO_EXPIRADO", str(ctx.exception))

    def test_run_id_distinto(self) -> None:
        carpeta = Path(tempfile.mkdtemp(prefix="h09-rel-"))
        run, arts, binario, sbom = _fixture(carpeta)
        with self.assertRaises(rel.ErrorRelease) as ctx:
            rel.preparar_release(
                run=json.loads(run.read_text(encoding="utf-8")),
                artefactos_json=json.loads(arts.read_text(encoding="utf-8")),
                sha40=SHA,
                version="v0.22.1",
                destino=carpeta / "custodia",
                binario_zip=binario,
                sbom_zip=sbom,
                unidad=UNIDAD,
                run_id=999,
            )
        self.assertIn("RUN_ID_DISTINTO", str(ctx.exception))

    def test_destino_dentro_del_repositorio(self) -> None:
        carpeta = Path(tempfile.mkdtemp(prefix="h09-rel-"))
        run, arts, binario, sbom = _fixture(carpeta)
        with self.assertRaises(rel.ErrorUso):
            rel.preparar_release(
                run=json.loads(run.read_text(encoding="utf-8")),
                artefactos_json=json.loads(arts.read_text(encoding="utf-8")),
                sha40=SHA,
                version="v0.22.1",
                destino=RAIZ / "custodia-temporal",
                binario_zip=binario,
                sbom_zip=sbom,
                unidad=UNIDAD,
            )

    def test_version_invalida(self) -> None:
        carpeta = Path(tempfile.mkdtemp(prefix="h09-rel-"))
        run, arts, binario, sbom = _fixture(carpeta)
        with self.assertRaises(rel.ErrorUso):
            rel.preparar_release(
                run=json.loads(run.read_text(encoding="utf-8")),
                artefactos_json=json.loads(arts.read_text(encoding="utf-8")),
                sha40=SHA,
                version="0.22.0",
                destino=carpeta / "custodia",
                binario_zip=binario,
                sbom_zip=sbom,
                unidad=UNIDAD,
            )

    def test_unidad_ausente(self) -> None:
        carpeta = Path(tempfile.mkdtemp(prefix="h09-rel-"))
        run, arts, binario, sbom = _fixture(carpeta)
        with self.assertRaises(rel.ErrorRelease) as ctx:
            rel.preparar_release(
                run=json.loads(run.read_text(encoding="utf-8")),
                artefactos_json=json.loads(arts.read_text(encoding="utf-8")),
                sha40=SHA,
                version="v0.22.1",
                destino=carpeta / "custodia",
                binario_zip=binario,
                sbom_zip=sbom,
                unidad=carpeta / "no-existe.service",
            )
        self.assertIn("UNIDAD_AUSENTE", str(ctx.exception))

    def test_unidad_sha_incorrecto(self) -> None:
        carpeta = Path(tempfile.mkdtemp(prefix="h09-rel-"))
        run, arts, binario, sbom = _fixture(carpeta)
        with self.assertRaises(rel.ErrorRelease) as ctx:
            rel.preparar_release(
                run=json.loads(run.read_text(encoding="utf-8")),
                artefactos_json=json.loads(arts.read_text(encoding="utf-8")),
                sha40=SHA,
                version="v0.22.1",
                destino=carpeta / "custodia",
                binario_zip=binario,
                sbom_zip=sbom,
                unidad=UNIDAD,
                unidad_sha256_esperado="0" * 64,
            )
        self.assertIn("UNIDAD_SHA_NO_COINCIDE", str(ctx.exception))


class Cli(unittest.TestCase):
    def test_descargar_sin_run_id_es_uso_invalido(self) -> None:
        carpeta = Path(tempfile.mkdtemp(prefix="h09-rel-cli-"))
        run, arts, _, _ = _fixture(carpeta)
        with self.assertRaises(rel.ErrorUso):
            rel.ejecutar(
                [
                    "--run",
                    str(run),
                    "--artefactos",
                    str(arts),
                    "--sha",
                    SHA,
                    "--version",
                    "v0.22.1",
                    "--destino",
                    str(carpeta / "custodia"),
                    "--descargar",
                ]
            )

    def test_version_v0_22_1_construye_release_id(self) -> None:
        self.assertEqual(rel.construir_release_id("v0.22.1", SHA), f"v0.22.1+{SHA[:12]}")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
