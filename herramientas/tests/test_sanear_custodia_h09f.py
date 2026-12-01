"""Pruebas del inventario de exposicion de custodia H09 (Q6, v2).

Cada prueba reproduce uno de los defectos que el responsable señalo en la v1:
referencia vigente vacia, busqueda de bytes sobre `.tfplan`, clasificacion
optimista, falta de proteccion del contexto productivo, credenciales
coexistentes y ausencia de trazabilidad por hash.
"""

from __future__ import annotations

import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import sanear_custodia_h09f as sanear  # noqa: E402

ANTIGUA = "antigua-SINTETICA-aaaaaaaaaaaaaaaa"
VIGENTE = "vigente-SINTETICA-bbbbbbbbbbbbbbbb"


def escribir(ruta: Path, contenido: str) -> Path:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(contenido, encoding="utf-8", newline="\n")
    return ruta


class Referencias(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="nexum-sanear2-"))

    def test_vigente_sale_de_la_lista_cuando_el_singular_esta_vacio(self) -> None:
        # Defecto 1 de la v1: el singular de fase-base-faseD esta vacio.
        release = escribir(
            self.tmp / "release.tfvars",
            'redis_password_aplicacion  = ""\n'
            f'redis_passwords_aplicacion = ["{VIGENTE}"]\n',
        )
        bundle = escribir(self.tmp / "v4.json", f'{{"REDIS_PASSWORD": "{VIGENTE}"}}')
        cred, origen = sanear.credencial_vigente(release, bundle)
        self.assertEqual(cred, VIGENTE)
        self.assertIn("release", origen)

    def test_release_y_bundle_divergentes_fallan_cerrado(self) -> None:
        release = escribir(
            self.tmp / "release.tfvars",
            f'redis_passwords_aplicacion = ["{VIGENTE}"]\n',
        )
        bundle = escribir(self.tmp / "v4.json", '{"REDIS_PASSWORD": "otra-distinta"}')
        with self.assertRaises(SystemExit) as ctx:
            sanear.credencial_vigente(release, bundle)
        self.assertIn("REFERENCIA_INCONSISTENTE", str(ctx.exception))

    def test_sin_referencia_falla_cerrado(self) -> None:
        vacio = escribir(self.tmp / "vacio.tfvars", "# nada\n")
        with self.assertRaises(SystemExit) as ctx:
            sanear.credencial_vigente(vacio, vacio)
        self.assertIn("REFERENCIA_INCONSISTENTE", str(ctx.exception))

    def test_historica_ausente_falla_cerrado(self) -> None:
        with self.assertRaises(SystemExit) as ctx:
            sanear.credencial_historica(escribir(self.tmp / "h.tfvars", "x = 1\n"))
        self.assertIn("REFERENCIA_INCONSISTENTE", str(ctx.exception))


class Clasificacion(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="nexum-clasif-"))

    def f(self, nombre: str, contenido: str) -> Path:
        return escribir(self.tmp / nombre, contenido)

    def test_tfplan_no_se_clasifica_por_bytes(self) -> None:
        # Defecto 2 de la v1: buscar bytes en un binario no es evidencia.
        plan = self.f("x.tfplan", f"contenido {VIGENTE}")
        self.assertEqual(
            sanear.clasificar(plan, ANTIGUA, VIGENTE), "REQUIERE_TERRAFORM_SHOW"
        )

    def test_archivo_ilegible_es_not_verified_no_limpio(self) -> None:
        # Defecto 3: nunca LIMPIO cuando no se puede leer.
        self.assertEqual(
            sanear.clasificar(self.tmp, ANTIGUA, VIGENTE), "NOT_VERIFIED"
        )

    def test_detecta_antigua_y_vigente_por_separado(self) -> None:
        solo_a = self.f("a.json", ANTIGUA)
        solo_v = self.f("v.json", VIGENTE)
        self.assertEqual(sanear.clasificar(solo_a, ANTIGUA, VIGENTE), "CONTIENE_ANTIGUA")
        self.assertEqual(sanear.clasificar(solo_v, ANTIGUA, VIGENTE), "CONTIENE_VIGENTE")

    def test_detecta_coexistencia(self) -> None:
        # Defecto 6: ambas credenciales en el mismo archivo.
        ambos = self.f("ambos.json", f"{ANTIGUA} y {VIGENTE}")
        self.assertEqual(
            sanear.clasificar(ambos, ANTIGUA, VIGENTE),
            "CONTIENE_ANTIGUA_Y_VIGENTE",
        )

    def test_protegidos_nunca_se_proponen(self) -> None:
        # Defecto 4: contexto productivo, bundle y DPAPI.
        for nombre in ("fase-base-faseD.tfvars", "release-faseD.tfvars", "v4.secrets.json"):
            f = self.f(nombre, f"{ANTIGUA} {VIGENTE}")
            self.assertEqual(sanear.clasificar(f, ANTIGUA, VIGENTE), "PROTEGIDO")

    def test_limpio_cuando_no_contiene_ninguna(self) -> None:
        f = self.f("limpio.json", "sin credenciales")
        self.assertEqual(sanear.clasificar(f, ANTIGUA, VIGENTE), "LIMPIO")


class Inventario(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="nexum-inv-"))
        self.release = escribir(
            self.tmp / "release.tfvars", f'redis_passwords_aplicacion = ["{VIGENTE}"]\n'
        )
        self.bundle = escribir(self.tmp / "v4.json", f'{{"REDIS_PASSWORD": "{VIGENTE}"}}')
        self.hist = escribir(
            self.tmp / "fase-base.tfvars", f'redis_password_aplicacion = "{ANTIGUA}"\n'
        )
        escribir(self.tmp / "cand" / "viejo.json", ANTIGUA)
        escribir(self.tmp / "cand" / "plan.tfplan", VIGENTE)

    def inv(self):
        return sanear.inventariar(
            candidatos=[str(self.tmp / "cand" / "*")],
            release=str(self.release),
            bundle=str(self.bundle),
            historico=str(self.hist),
        )

    def test_emite_hash_por_archivo_para_atar_borrados_futuros(self) -> None:
        # Defecto 8: ruta exacta + hash.
        inv = self.inv()
        for fila in inv["archivos"]:
            self.assertRegex(fila["sha256"], r"^[0-9a-f]{64}$")
            self.assertTrue(Path(fila["ruta"]).is_absolute())

    def test_resumen_cuenta_estados(self) -> None:
        inv = self.inv()
        self.assertEqual(inv["resumen"].get("CONTIENE_ANTIGUA"), 1)
        self.assertEqual(inv["resumen"].get("REQUIERE_TERRAFORM_SHOW"), 1)

    def test_no_expone_credenciales_ni_en_json_ni_en_stdout(self) -> None:
        inv = self.inv()
        self.assertNotIn(ANTIGUA, repr(inv))
        self.assertNotIn(VIGENTE, repr(inv))
        salida = self.tmp / "inv.json"
        originales = (
            sanear.CANDIDATOS,
            sanear.RELEASE_ACTUAL,
            sanear.BUNDLE_V4,
            sanear.CONTEXTO_HISTORICO,
        )
        try:
            sanear.CANDIDATOS = [str(self.tmp / "cand" / "*")]
            sanear.RELEASE_ACTUAL = str(self.release)
            sanear.BUNDLE_V4 = str(self.bundle)
            sanear.CONTEXTO_HISTORICO = str(self.hist)
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = sanear.main(["inventario", "--json", str(salida)])
        finally:
            (
                sanear.CANDIDATOS,
                sanear.RELEASE_ACTUAL,
                sanear.BUNDLE_V4,
                sanear.CONTEXTO_HISTORICO,
            ) = originales
        self.assertEqual(rc, 0)
        contenido = salida.read_text(encoding="utf-8") + buf.getvalue()
        self.assertNotIn(ANTIGUA, contenido)
        self.assertNotIn(VIGENTE, contenido)

    def test_no_existe_funcion_de_borrado(self) -> None:
        # Defecto 9: nada de unlink ni de evadir permisos.
        self.assertFalse(hasattr(sanear, "borrar"))
        texto = Path(sanear.__file__).read_text(encoding="utf-8")
        self.assertNotIn("unlink(", texto)
        self.assertNotIn("rmtree(", texto)


class PlanesZip(unittest.TestCase):
    """Un .tfplan es un ZIP: la busqueda es en memoria sobre sus entradas; la ausencia no prueba limpieza."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="nexum-zip-"))

    def plan(self, nombre: str, entradas: dict[str, str], comprimir: bool = True) -> Path:
        import zipfile

        ruta = self.tmp / nombre
        modo = zipfile.ZIP_DEFLATED if comprimir else zipfile.ZIP_STORED
        with zipfile.ZipFile(ruta, "w", modo) as z:
            for k, v in entradas.items():
                z.writestr(k, v)
        return ruta

    def test_credencial_antigua_dentro_del_zip_comprimido_se_detecta(self) -> None:
        p = self.plan("a.tfplan", {"tfplan": "x" * 500 + ANTIGUA + "y" * 500, "tfconfig/m.json": "{}"})
        self.assertEqual(sanear.clasificar(p, ANTIGUA, VIGENTE), "CONTIENE_ANTIGUA")

    def test_credencial_vigente_dentro_del_zip(self) -> None:
        p = self.plan("v.tfplan", {"tfplan": f"..{VIGENTE}.."})
        self.assertEqual(sanear.clasificar(p, ANTIGUA, VIGENTE), "CONTIENE_VIGENTE")

    def test_ambas(self) -> None:
        p = self.plan("b.tfplan", {"tfplan": ANTIGUA, "tfstate": VIGENTE})
        self.assertEqual(sanear.clasificar(p, ANTIGUA, VIGENTE), sanear.ESTADOS_AMBOS)

    def test_sin_coincidencia_no_se_declara_limpio(self) -> None:
        p = self.plan("n.tfplan", {"tfplan": "nada relevante"})
        self.assertEqual(sanear.clasificar(p, ANTIGUA, VIGENTE), "SIN_COINCIDENCIA_EN_PLAN")
        self.assertNotEqual(sanear.clasificar(p, ANTIGUA, VIGENTE), "LIMPIO")

    def test_no_zip_conserva_requiere_terraform_show(self) -> None:
        p = escribir(self.tmp / "t.tfplan", f"texto plano {ANTIGUA}")
        self.assertEqual(sanear.clasificar(p, ANTIGUA, VIGENTE), "REQUIERE_TERRAFORM_SHOW")

    def test_zip_corrupto_no_es_limpio(self) -> None:
        p = self.tmp / "c.tfplan"
        p.write_bytes(b"PK\x03\x04" + b"\x00" * 40)
        self.assertEqual(sanear.clasificar(p, ANTIGUA, VIGENTE), "REQUIERE_TERRAFORM_SHOW")

    def test_protegidos_siguen_protegidos_aunque_contengan_la_credencial(self) -> None:
        p = escribir(self.tmp / "v4.secrets.json", f'{{"REDIS_PASSWORD": "{VIGENTE}"}}')
        self.assertEqual(sanear.clasificar(p, ANTIGUA, VIGENTE), "PROTEGIDO")

    def test_la_salida_nunca_incluye_los_valores(self) -> None:
        import io, json as _json

        p = self.plan("s.tfplan", {"tfplan": ANTIGUA + VIGENTE})
        inv = sanear.inventariar(candidatos=[str(p)], release=str(escribir(self.tmp / "r.tfvars", f'redis_passwords_aplicacion = ["{VIGENTE}"]\n')),
                                 bundle=str(escribir(self.tmp / "b.json", f'{{"REDIS_PASSWORD": "{VIGENTE}"}}')),
                                 historico=str(escribir(self.tmp / "h.tfvars", f'redis_password_aplicacion = "{ANTIGUA}"\n')))
        salida = _json.dumps(inv)
        self.assertNotIn(ANTIGUA, salida)
        self.assertNotIn(VIGENTE, salida)
        self.assertEqual(inv["archivos"][0]["estado"], sanear.ESTADOS_AMBOS)


if __name__ == "__main__":
    unittest.main()
