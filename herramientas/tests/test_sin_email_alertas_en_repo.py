"""Política PII: el destinatario de alarmas SNS no puede estar en el repo.

Regla humana (2026-11-28): el valor va SOLO en el tfvars de custodia o en una
variable sin default. La prueba construye el literal en tiempo de ejecución para
no volver a escribirlo en el árbol y falla si aparece en cualquier archivo
**nuevo o modificado**.

Deuda histórica tolerada (allowlist explícita, no ampliable):
  * avisos de privacidad ya aprobados y publicados (v2/v3),
  * la identidad remitente de SES (misma dirección, uso distinto),
  * evidencias/gates anteriores y la memoria, y el baseline de gitleaks.

Cualquier archivo fuera de esa lista que contenga el literal hace fallar el
test. No se imprime el valor, solo la ruta.
"""

from __future__ import annotations

import subprocess
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]

# Se compone en runtime: el literal completo no debe existir en este archivo.
_PARTES = ("nexum", "proyectomov", "@", "gmail", ".", "com")
VALOR = "".join(_PARTES).encode("utf-8")

LEGADO = frozenset(
    {
        ".gitleaks-baseline.json",
        "infra/terraform/modules/iam/ses.tf",
        "internal/application/privacy/aviso_2026_11_v2.txt",
        "internal/application/privacy/aviso_2026_11_v3.txt",
        "memoria.md",
        "sdd/_control/H08/AVISO_PRIVACIDAD_2026_11_V3_PROPUESTA.md",
        "sdd/_control/H08/DISENO_OLEADA_1.md",
        "sdd/_control/H08/GATE_H08E_E005_A10.md",
        "sdd/_control/H08/GATE_H08E_E005_DESPLIEGUE_AWS.md",
        "sdd/_control/H08/GATE_H08E_OLEADA_1.md",
        "sdd/_control/H08/PROPUESTA_AVISO_E015_OLEADA_2.md",
    }
)


def _archivos_rastreados() -> list[str]:
    resultado = subprocess.run(
        ["git", "-C", str(RAIZ), "ls-files", "-z"],
        capture_output=True,
        check=False,
    )
    if resultado.returncode != 0:
        raise AssertionError("git ls-files fallo: no se puede aplicar la politica PII (fail-closed)")
    return [ruta.decode("utf-8") for ruta in resultado.stdout.split(b"\0") if ruta]


class DestinatarioDeAlarmas(unittest.TestCase):
    def test_no_aparece_fuera_de_la_deuda_historica(self) -> None:
        ofensores: list[str] = []
        for relativo in _archivos_rastreados():
            if relativo in LEGADO:
                continue
            ruta = RAIZ / relativo
            try:
                contenido = ruta.read_bytes()
            except OSError:
                continue
            if VALOR in contenido:
                ofensores.append(relativo)
        self.assertEqual(
            ofensores,
            [],
            "El destinatario de alarmas SNS aparece en archivos nuevos/modificados; "
            "debe ir solo en tfvars de custodia. Archivos: " + ", ".join(sorted(ofensores)),
        )

    def test_ningun_tfvars_rastreado(self) -> None:
        rastreados = _archivos_rastreados()
        tfvars = [ruta for ruta in rastreados if ruta.endswith(".tfvars") or "/terraform.tfstate" in ruta]
        self.assertEqual(tfvars, [], f"tfvars/tfstate no deben versionarse: {tfvars}")

    def test_variable_sin_default_en_el_modulo(self) -> None:
        variables = (RAIZ / "infra" / "terraform" / "modules" / "observabilidad" / "variables.tf").read_text(
            encoding="utf-8"
        )
        bloque = variables.split('variable "email_alertas"')[1].split("}")[0]
        self.assertIn("sensitive   = true", bloque)
        self.assertNotRegex(bloque, r"(?m)^\s*default\s*=")

    def test_allowlist_solo_contiene_rutas_del_repositorio(self) -> None:
        for relativo in LEGADO:
            self.assertTrue((RAIZ / relativo).is_file(), f"ruta de allowlist inexistente: {relativo}")


if __name__ == "__main__":
    unittest.main()
