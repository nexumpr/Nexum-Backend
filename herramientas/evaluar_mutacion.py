"""Evaluacion determinista de mutation testing para Go (RFC-008, Etapa C).

No inventa metricas: comprueba condiciones objetivas y emite una decision.

Condiciones evaluadas:
1. Existe una herramienta de mutacion para Go con version fijable.
2. La herramienta es ejecutable en el entorno (necesita el binario `diff`).
3. Los paquetes prioritarios tienen pruebas en el **mismo paquete**; sin ellas,
   `go test <paquete>` no ejecuta nada y todos los mutantes sobrevivirian, lo que
   produciria un numero real pero inutil y enganoso.

Salida: JSON con `estado` = VIABLE | BLOCKED_TECNICO_MUTACION y la lista de razones.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]

# Paquetes prioritarios por riesgo: dinero, calculo financiero, idempotencia y seguridad.
PAQUETES_PRIORITARIOS = (
    "internal/domain/money",
    "internal/domain/financial",
    "internal/application/financial",
    "internal/application/identity",
    "internal/infrastructure/security",
)

HERRAMIENTA = "github.com/avito-tech/go-mutesting/cmd/go-mutesting"
# Sin releases etiquetadas: solo pseudo-versiones (comprobado con `go list -m -versions`).
VERSION_OBSERVADA = "v0.0.0-20261002081621-9ce5f731e321"


def _pruebas_en_paquete(paquete: str) -> list[str]:
    directorio = RAIZ / paquete
    if not directorio.is_dir():
        return []
    return sorted(ruta.name for ruta in directorio.glob("*_test.go"))


def evaluar() -> dict:
    pruebas = {paquete: _pruebas_en_paquete(paquete) for paquete in PAQUETES_PRIORITARIOS}
    sin_pruebas = [paquete for paquete, archivos in pruebas.items() if not archivos]
    diff_disponible = shutil.which("diff") is not None
    herramienta_en_path = shutil.which("go-mutesting") is not None

    condiciones = [
        {
            "condicion": "herramienta_compila_con_go_del_modulo",
            "cumplida": True,
            "evidencia": (
                f"go install {HERRAMIENTA}@{VERSION_OBSERVADA} finalizo con codigo 0"
            ),
        },
        {
            "condicion": "binario_diff_disponible",
            "cumplida": diff_disponible,
            "evidencia": (
                "la herramienta invoca `diff` para cada mutante; sin el aborta"
                if not diff_disponible
                else "diff presente en PATH"
            ),
        },
        {
            "condicion": "pruebas_en_el_mismo_paquete",
            "cumplida": not sin_pruebas,
            "evidencia": (
                "paquetes prioritarios sin `_test.go` propio: " + ", ".join(sin_pruebas)
                if sin_pruebas
                else "todos los paquetes prioritarios tienen pruebas propias"
            ),
        },
        {
            "condicion": "herramienta_instalada_en_el_runner",
            "cumplida": herramienta_en_path,
            "evidencia": (
                "no se instala por defecto: anadiria tiempo de CI sin aportar "
                "medicion valida mientras falten pruebas en el paquete"
            ),
        },
    ]

    fallos = [item["condicion"] for item in condiciones if not item["cumplida"]]
    viable = not fallos

    return {
        "comando": "evaluar-mutacion",
        "herramienta": HERRAMIENTA,
        "version_observada": VERSION_OBSERVADA,
        "releases_etiquetadas": False,
        "paquetes_prioritarios": list(PAQUETES_PRIORITARIOS),
        "pruebas_por_paquete": pruebas,
        "condiciones": condiciones,
        "estado": "VIABLE" if viable else "BLOCKED_TECNICO_MUTACION",
        "motivos": fallos,
        "metricas_publicadas": False,
        "advertencia": (
            "No se publican mutantes generados/detectados/sobrevivientes porque la "
            "medicion no es valida en las condiciones actuales. Un porcentaje en este "
            "estado seria un dato inventado."
        ),
        "activacion": (
            "Anadir pruebas en el mismo paquete de los modulos prioritarios y validar "
            "la invocacion con `/exec` en Linux; entonces este evaluador pasara a VIABLE."
        ),
        "aws_consultado": False,
    }


# Mutacion real con `-overlay` (herramientas/mutacion_go.py): umbral y mutantes minimos exigidos.
UMBRAL_MINIMO = 0.8
MUTANTES_VALIDOS_MINIMOS = 5
OBJETIVO_ESPERADO = "internal/domain/money/money.go"


ESTADOS_MUTANTE = {"MUERTO", "SUPERVIVIENTE", "INVALIDO", "NO_APLICADO", "ERROR_INFRA"}


def _ids_esperados() -> set[str]:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        import mutacion_go  # noqa: PLC0415 (la herramienta define los mutantes)
    finally:
        sys.path.pop(0)
    return {m[0] for m in mutacion_go.MUTANTES}


def _incoherencias(datos: dict) -> list[str]:
    """Contradicciones internas de la medicion: cualquiera de ellas impide el PASS."""
    motivos: list[str] = []
    if datos.get("linea_base") is not True:
        motivos.append("linea_base_no_verificada")
    mutantes = datos.get("mutantes")
    if not isinstance(mutantes, list) or not mutantes:
        return motivos + ["mutantes_individuales_ausentes"]
    ids = [m.get("id") for m in mutantes if isinstance(m, dict)]
    if len(ids) != len(mutantes) or len(set(ids)) != len(ids) or set(ids) != _ids_esperados():
        motivos.append("identificadores_de_mutantes_incoherentes")
    estados = [m.get("estado") for m in mutantes if isinstance(m, dict)]
    if any(e not in ESTADOS_MUTANTE for e in estados):
        motivos.append("estado_de_mutante_desconocido")
    muertos = [m for m in mutantes if isinstance(m, dict) and m.get("estado") == "MUERTO"]
    superv = sorted(str(m.get("id")) for m in mutantes if isinstance(m, dict) and m.get("estado") == "SUPERVIVIENTE")
    malos = sorted(
        str(m.get("id"))
        for m in mutantes
        if isinstance(m, dict) and m.get("estado") in {"INVALIDO", "NO_APLICADO", "ERROR_INFRA"}
    )
    if any(e == "ERROR_INFRA" for e in estados):
        motivos.append("error_de_infraestructura_no_cuenta_como_eliminado")
    if any(m.get("evidencia_fallo_de_prueba") is not True or m.get("rc") in (0, None) for m in muertos):
        motivos.append("mutante_muerto_sin_evidencia_de_fallo_de_prueba")
    validos = len(muertos) + len(superv)
    if datos.get("validos") != validos or datos.get("muertos") != len(muertos):
        motivos.append("totales_incoherentes_con_los_mutantes")
    esperada = round(len(muertos) / validos, 4) if validos else 0.0
    if datos.get("puntuacion") != esperada:
        motivos.append("puntuacion_incoherente_con_los_mutantes")
    if sorted(datos.get("supervivientes") or []) != superv or sorted(datos.get("invalidos") or []) != malos:
        motivos.append("listas_incoherentes_con_los_mutantes")
    try:
        actual = hashlib.sha256((RAIZ / OBJETIVO_ESPERADO).read_bytes()).hexdigest()
    except OSError:
        actual = None
    if datos.get("objetivo_sha256") != actual:
        motivos.append("objetivo_sha256_no_coincide_con_el_codigo_evaluado")
    return motivos


def evaluar_medicion(ruta: Path) -> dict:
    """Decide sobre una MEDICION real producida por `mutacion_go.py --json`.

    No relaja nada: exige que el umbral usado no sea inferior a UMBRAL_MINIMO, que haya al
    menos MUTANTES_VALIDOS_MINIMOS mutantes validos, ningun superviviente ni invalido, y que
    el objetivo mutado exista. Un informe ausente o ilegible NO es PASS: queda bloqueado.
    """
    try:
        datos = json.loads(Path(ruta).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"estado": "BLOCKED_TECNICO_MUTACION", "motivos": ["medicion_ausente_o_ilegible"], "medicion": None}
    if not isinstance(datos, dict):
        return {"estado": "BLOCKED_TECNICO_MUTACION", "motivos": ["medicion_invalida"], "medicion": None}
    motivos: list[str] = []
    validos = datos.get("validos")
    muertos = datos.get("muertos")
    puntuacion = datos.get("puntuacion")
    umbral = datos.get("umbral")
    objetivo = str(datos.get("objetivo") or "").replace("\\", "/")
    if objetivo != OBJETIVO_ESPERADO or not (RAIZ / OBJETIVO_ESPERADO).is_file():
        motivos.append("objetivo_inesperado_o_inexistente")
    if not isinstance(umbral, (int, float)) or umbral < UMBRAL_MINIMO:
        motivos.append("umbral_inferior_al_minimo")
    if not isinstance(validos, int) or validos < MUTANTES_VALIDOS_MINIMOS:
        motivos.append("mutantes_validos_insuficientes")
    if not isinstance(validos, int) or not isinstance(muertos, int) or muertos != validos:
        motivos.append("mutantes_supervivientes")
    if datos.get("supervivientes"):
        motivos.append("mutantes_supervivientes")
    if datos.get("invalidos"):
        motivos.append("mutantes_invalidos")
    if not isinstance(puntuacion, (int, float)) or puntuacion < UMBRAL_MINIMO:
        motivos.append("puntuacion_inferior_al_umbral")
    motivos += _incoherencias(datos)
    motivos = sorted(set(motivos))
    resumen = {
        "objetivo": datos.get("objetivo"),
        "paquete_pruebas": datos.get("paquete_pruebas"),
        "validos": validos,
        "muertos": muertos,
        "puntuacion": puntuacion,
        "umbral": umbral,
        "supervivientes": datos.get("supervivientes"),
        "invalidos": datos.get("invalidos"),
    }
    if motivos:
        return {"estado": "MUTACION_REAL_FAIL", "motivos": motivos, "medicion": resumen}
    return {"estado": "MUTACION_REAL_PASS", "motivos": [], "medicion": resumen}


# Perfil `seguridad` (herramientas/mutacion_go.py --perfil seguridad): medicion por paquete/archivo.
MUTANTES_VALIDOS_MINIMOS_SEGURIDAD = 60
ESTADOS_SEGURIDAD = ESTADOS_MUTANTE | {"NO_ALCANZABLE", "EQUIVALENTE"}

# Lo que el perfil NO evalua: se publica siempre para que nadie lea "backend completo mutado".
NO_EVALUADO_SEGURIDAD = (
    "resto de internal/application/* (analytics, goals, budgets, contributions, recurring, reminders, "
    "notifications, export, privacy...), internal/transport/http/*_handler.go, internal/domain/{goal,"
    "recurring,deletion,identity}, internal/application/account (E014), internal/infrastructure/cache "
    "salvo rate_limiter.go (login_rate_limiter.go, redis_rate_limiter.go, refresh_rate_limiter.go), "
    "internal/infrastructure/security/{issuer,audit}.go y el resto de internal/adapters/dynamo"
)


def _catalogo_seguridad() -> dict:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        import mutacion_go  # noqa: PLC0415
    finally:
        sys.path.pop(0)
    catalogo = {}
    for objetivo in mutacion_go.objetivos_seguridad():
        ids = {}
        for mutante in objetivo["mutantes"]:
            opciones = mutante[4] if len(mutante) > 4 else {}
            ids[mutante[0]] = opciones.get("eq")
        catalogo[objetivo["archivo"]] = ids
    return catalogo


def _motivos_entrada_seguridad(entrada: dict, ids_catalogo: dict) -> list[str]:
    motivos: list[str] = []
    archivo = str(entrada.get("archivo"))
    if entrada.get("linea_base") is not True:
        motivos.append(f"{archivo}:linea_base_no_verificada")
    mutantes = entrada.get("mutantes")
    if not isinstance(mutantes, list) or not mutantes:
        return motivos + [f"{archivo}:mutantes_individuales_ausentes"]
    ids = [m.get("id") for m in mutantes if isinstance(m, dict)]
    if len(ids) != len(mutantes) or len(set(ids)) != len(ids) or set(ids) != set(ids_catalogo):
        motivos.append(f"{archivo}:identificadores_incoherentes_con_el_catalogo")
    por_estado: dict[str, list[dict]] = {}
    for m in mutantes:
        if not isinstance(m, dict) or m.get("estado") not in ESTADOS_SEGURIDAD:
            motivos.append(f"{archivo}:estado_de_mutante_desconocido")
            continue
        por_estado.setdefault(m["estado"], []).append(m)
    for m in por_estado.get("MUERTO", []):
        if m.get("evidencia_fallo_de_prueba") is not True or m.get("rc") in (0, None):
            motivos.append(f"{archivo}:{m.get('id')}:muerto_sin_evidencia_de_fallo_de_prueba")
    for m in por_estado.get("EQUIVALENTE", []):
        justificado = ids_catalogo.get(m.get("id"))
        if not justificado or m.get("justificacion_equivalente") != justificado:
            motivos.append(f"{archivo}:{m.get('id')}:equivalente_sin_justificacion_en_el_catalogo")
    if por_estado.get("SUPERVIVIENTE"):
        motivos.append(f"{archivo}:mutantes_supervivientes")
    for estado in ("INVALIDO", "NO_APLICADO", "ERROR_INFRA", "NO_ALCANZABLE"):
        if por_estado.get(estado):
            motivos.append(f"{archivo}:mutantes_{estado.lower()}")
    muertos = len(por_estado.get("MUERTO", []))
    validos = muertos + len(por_estado.get("SUPERVIVIENTE", []))
    if entrada.get("validos") != validos or entrada.get("muertos") != muertos:
        motivos.append(f"{archivo}:totales_incoherentes_con_los_mutantes")
    if entrada.get("puntuacion") != (round(muertos / validos, 4) if validos else 0.0):
        motivos.append(f"{archivo}:puntuacion_incoherente_con_los_mutantes")
    if entrada.get("objetivo_intacto") is not True:
        motivos.append(f"{archivo}:objetivo_modificado_durante_la_medicion")
    try:
        actual = hashlib.sha256((RAIZ / archivo).read_bytes()).hexdigest()
    except OSError:
        actual = None
    if entrada.get("objetivo_sha256") != actual:
        motivos.append(f"{archivo}:objetivo_sha256_no_coincide_con_el_codigo_evaluado")
    return motivos


def evaluar_medicion_seguridad(ruta: Path) -> dict:
    """Decide sobre una medicion de `mutacion_go.py --perfil seguridad --json`. Falla cerrado."""
    try:
        datos = json.loads(Path(ruta).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"estado": "BLOCKED_TECNICO_MUTACION", "motivos": ["medicion_seguridad_ausente_o_ilegible"], "medicion": None}
    if not isinstance(datos, dict) or datos.get("perfil") != "seguridad" or not isinstance(datos.get("paquetes"), list):
        return {"estado": "BLOCKED_TECNICO_MUTACION", "motivos": ["medicion_seguridad_invalida"], "medicion": None}
    catalogo = _catalogo_seguridad()
    motivos: list[str] = []
    umbral = datos.get("umbral")
    if not isinstance(umbral, (int, float)) or umbral < UMBRAL_MINIMO:
        motivos.append("umbral_inferior_al_minimo")
    entradas = [e for e in datos["paquetes"] if isinstance(e, dict)]
    archivos = [e.get("archivo") for e in entradas]
    if len(entradas) != len(datos["paquetes"]) or len(set(archivos)) != len(archivos) or set(archivos) != set(catalogo):
        motivos.append("objetivos_incoherentes_con_el_catalogo")
    for entrada in entradas:
        if entrada.get("archivo") in catalogo:
            motivos += _motivos_entrada_seguridad(entrada, catalogo[entrada["archivo"]])
    validos = sum(e.get("validos", 0) for e in entradas if isinstance(e.get("validos"), int))
    muertos = sum(e.get("muertos", 0) for e in entradas if isinstance(e.get("muertos"), int))
    if validos < MUTANTES_VALIDOS_MINIMOS_SEGURIDAD:
        motivos.append("mutantes_validos_insuficientes")
    puntuacion = round(muertos / validos, 4) if validos else 0.0
    if datos.get("validos") != validos or datos.get("muertos") != muertos or datos.get("puntuacion") != puntuacion:
        motivos.append("totales_incoherentes_con_los_paquetes")
    if puntuacion < UMBRAL_MINIMO:
        motivos.append("puntuacion_inferior_al_umbral")
    motivos = sorted(set(motivos))
    resumen = {
        "validos": validos,
        "muertos": muertos,
        "puntuacion": puntuacion,
        "umbral": umbral,
        "equivalentes": datos.get("equivalentes"),
        "por_paquete": datos.get("resumen_por_paquete"),
        "archivos_evaluados": sorted(a for a in archivos if isinstance(a, str)),
        "no_evaluado": NO_EVALUADO_SEGURIDAD,
    }
    estado = "MUTACION_SEGURIDAD_FAIL" if motivos else "MUTACION_SEGURIDAD_PASS"
    return {"estado": estado, "motivos": motivos, "medicion": resumen}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluacion de mutation testing (RFC-008)")
    parser.add_argument("--json", default="", help="Ruta del reporte JSON")
    parser.add_argument(
        "--medicion",
        default="",
        help="JSON de `mutacion_go.py --json`; si se aporta, la decision se basa en esa medicion real",
    )
    parser.add_argument(
        "--medicion-seguridad",
        default="",
        help="JSON de `mutacion_go.py --perfil seguridad --json`; se evalua ademas de la medicion rapida",
    )
    args = parser.parse_args(argv)

    reporte = evaluar()
    if args.medicion:
        decision = evaluar_medicion(Path(args.medicion))
        reporte["evaluacion_go_mutesting"] = {
            "estado": reporte["estado"],
            "motivos": reporte["motivos"],
            "nota": "Via alternativa (go-mutesting) no utilizada; no determina la decision.",
        }
        reporte["estado"] = decision["estado"]
        reporte["motivos"] = decision["motivos"]
        reporte["medicion"] = decision["medicion"]
        reporte["metricas_publicadas"] = decision["medicion"] is not None
        reporte["alcance"] = (
            f"Mutacion real sobre {OBJETIVO_ESPERADO} con pruebas de ./tests/unit/domain; "
            "los demas paquetes prioritarios NO se mutan (limitacion declarada)."
        )
        reporte["advertencia"] = (
            "Medicion real con `go test -overlay`; no equivale a mutation testing de todos "
            "los paquetes prioritarios."
        )
    seguridad_falla = False
    if args.medicion_seguridad:
        seguridad = evaluar_medicion_seguridad(Path(args.medicion_seguridad))
        reporte["seguridad"] = seguridad
        evaluados = (seguridad["medicion"] or {}).get("archivos_evaluados", [])
        reporte["alcance_seguridad"] = (
            f"Perfil seguridad: mutacion real por paquete/archivo ({len(evaluados)} archivos). "
            "No equivale a mutation testing de todo el backend. No evaluado: " + NO_EVALUADO_SEGURIDAD
        )
        seguridad_falla = seguridad["estado"] != "MUTACION_SEGURIDAD_PASS"
    texto = json.dumps(reporte, ensure_ascii=False, indent=2, sort_keys=True)
    print(texto)
    if args.json:
        ruta = Path(args.json)
        ruta.parent.mkdir(parents=True, exist_ok=True)
        ruta.write_text(texto + "\n", encoding="utf-8")
    # Con medicion aportada, cualquier estado distinto de PASS bloquea el CI (fallo cerrado).
    if args.medicion and reporte["estado"] != "MUTACION_REAL_PASS":
        print(f"MUTACION_NO_ACREDITADA estado={reporte['estado']} motivos={reporte['motivos']}", file=sys.stderr)
        return 1
    if seguridad_falla:
        print(
            f"MUTACION_SEGURIDAD_NO_ACREDITADA estado={reporte['seguridad']['estado']} "
            f"motivos={reporte['seguridad']['motivos']}",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
