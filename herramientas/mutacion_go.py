#!/usr/bin/env python3
"""Mutacion real en Go con `-overlay` (Q3), sin modificar el repositorio.

Cada mutante se aplica a una copia temporal de `internal/domain/money/money.go`
y se inyecta con `go test -overlay=...`, de modo que el arbol de trabajo nunca
se altera. Un mutante **muerto** hace fallar las pruebas; uno **superviviente**
pasa y revela una laguna de cobertura.

Reglas:
  - Si el mutante no compila se clasifica `INVALIDO` y NO cuenta como muerto.
  - Se falla cerrado: cualquier superviviente o mutante no aplicado devuelve
    codigo 1.
  - Sin red, sin AWS, sin escritura fuera del directorio temporal.

Perfiles:
  rapido     (por defecto) 5 mutantes sobre internal/domain/money/money.go; es el que valida
             `evaluar_mutacion.py --medicion`.
  seguridad  catalogo ampliado (`mutantes_seguridad.py`) por paquete y archivo: autenticacion
             (hash, JWT, middleware), sesiones/refresh/revocacion, autorizacion y propiedad,
             idempotencia, dinero/redondeo y concurrencia (CAS y limitadores). Solo cuentan
             mutantes VALIDOS: compilan y estan en codigo que las pruebas del paquete ejecutan
             (cobertura real medida en cada ejecucion). Un error de compilacion es INVALIDO y
             nunca cuenta como muerto; los equivalentes declarados se justifican uno a uno.

Uso:
  python herramientas/mutacion_go.py [--umbral 0.8] [--json salida.json]
  python herramientas/mutacion_go.py --perfil seguridad [--paralelo N] [--solo TEXTO] --json s.json
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
OBJETIVO = RAIZ / "internal" / "domain" / "money" / "money.go"
PAQUETE_PRUEBAS = "./tests/unit/domain"

# (id, descripcion, buscar, reemplazar) — cadenas unicas del archivo objetivo.
MUTANTES = [
    (
        "M1",
        "Add suma en vez de restar",
        "amount:   m.amount + other.amount,",
        "amount:   m.amount - other.amount,",
    ),
    (
        "M2",
        "New acepta divisas de 4 letras",
        "if len(curr) != 3 {",
        "if len(curr) != 4 {",
    ),
    (
        "M3",
        "New no valida el limite superior A-Z",
        "if ch < 'A' || ch > 'Z' {",
        "if ch < 'A' {",
    ),
    (
        "M4",
        "New no normaliza a mayusculas",
        "curr := strings.TrimSpace(strings.ToUpper(currency))",
        "curr := strings.TrimSpace(currency)",
    ),
    (
        "M5",
        "Amount devuelve un centavo de mas",
        "func (m Money) Amount() int64 {\n\treturn m.amount",
        "func (m Money) Amount() int64 {\n\treturn m.amount + 1",
    ),
]


def ejecutar_pruebas(overlay: "Path | None", pruebas: "list[str] | None" = None) -> tuple[int, str]:
    """Ejecuta `go test`; sin overlay es la linea base (codigo sin mutar).

    Un timeout o la ausencia de la herramienta NO se tratan como prueba fallida: devuelven
    marcas de infraestructura que `clasificar` nunca cuenta como mutante eliminado.
    """
    orden = ["go", "test"]
    if overlay is not None:
        orden.append(f"-overlay={overlay}")
    orden += list(pruebas) if pruebas else [PAQUETE_PRUEBAS]
    orden += ["-count=1"]
    if pruebas:
        # Un mutante que provoque un bucle infinito debe acabar como INFRA, no colgar el CI.
        orden += ["-timeout", "240s"]
    try:
        proc = subprocess.run(
            orden,
            cwd=RAIZ,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=600,
            env={**os.environ, "GOFLAGS": ""},
        )
    except subprocess.TimeoutExpired:
        return -9, "INFRA: timeout de ejecucion (test timed out)"
    except OSError as exc:
        return -1, f"INFRA: no se pudo ejecutar go ({type(exc).__name__})"
    return proc.returncode, proc.stdout


# Marcas de fallo de infraestructura: un mutante con estas marcas NUNCA cuenta como eliminado.
MARCAS_INFRA = (
    "INFRA:",
    "test timed out",
    "[setup failed]",
    "signal: killed",
    "signal: interrupt",
    "cannot find module",
    "no required module",
    "connection refused",
    "i/o timeout",
)


def clasificar(rc: int, salida: str) -> str:
    """SUPERVIVIENTE | INVALIDO | MUERTO | ERROR_INFRA.

    MUERTO exige un fallo de prueba real (`--- FAIL:` con codigo de salida distinto de cero) y
    ausencia de marcas de infraestructura o de compilacion. Cualquier otro caso no cuenta.
    """
    if rc == 0:
        return "SUPERVIVIENTE"
    if any(m in salida for m in MARCAS_INFRA):
        return "ERROR_INFRA"
    if "--- FAIL:" in salida:
        # Un paquete que no compila no ejecuta ninguna prueba: si hay `--- FAIL:` el mutante
        # compilo y una prueba real lo detecto (aunque el texto mencione `invalid`/`undefined`).
        return "MUERTO"
    if es_error_de_compilacion(salida):
        return "INVALIDO"
    return "ERROR_INFRA"


def es_error_de_compilacion(salida: str) -> bool:
    marcas = (
        "[build failed]",
        "cannot use",
        "undefined:",
        "syntax error",
        "declared and not used",
        "invalid operation",
    )
    return any(m in salida for m in marcas)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Mutacion Go con overlay")
    ap.add_argument("--umbral", type=float, default=0.8)
    ap.add_argument("--json", dest="json_out")
    ap.add_argument("--perfil", choices=("rapido", "seguridad"), default="rapido")
    ap.add_argument("--paralelo", type=int, default=1, help="mutantes simultaneos (perfil seguridad)")
    ap.add_argument("--solo", default="", help="solo objetivos cuyo archivo contenga este texto (diagnostico)")
    args = ap.parse_args(argv)
    if args.perfil == "seguridad":
        return main_seguridad(args)

    if not OBJETIVO.is_file():
        print(f"FALTA_OBJETIVO {OBJETIVO}", file=sys.stderr)
        return 2
    original = OBJETIVO.read_text(encoding="utf-8")

    # Linea base: sin mutar, las pruebas DEBEN pasar. Si ya fallan, "matar" mutantes no prueba nada.
    rc_base, salida_base = ejecutar_pruebas(None)
    linea_base = rc_base == 0
    if not linea_base:
        print(f"LINEA_BASE_FALLIDA rc={rc_base}", file=sys.stderr)
        if args.json_out:
            Path(args.json_out).write_text(
                json.dumps(
                    {
                        "objetivo": str(OBJETIVO.relative_to(RAIZ)),
                        "paquete_pruebas": PAQUETE_PRUEBAS,
                        "linea_base": False,
                        "mutantes": [],
                        "validos": 0,
                        "muertos": 0,
                        "puntuacion": 0.0,
                        "umbral": args.umbral,
                        "supervivientes": [],
                        "invalidos": [],
                    },
                    indent=2,
                    ensure_ascii=False,
                )
                + "\n",
                encoding="utf-8",
                newline="\n",
            )
        return 2

    resultados = []
    with tempfile.TemporaryDirectory(prefix="nexum-mutacion-") as tmp:
        tmpdir = Path(tmp)
        for mid, desc, buscar, reemplazar in MUTANTES:
            if original.count(buscar) != 1:
                resultados.append(
                    {
                        "id": mid,
                        "descripcion": desc,
                        "estado": "NO_APLICADO",
                        "detalle": f"ocurrencias={original.count(buscar)}",
                    }
                )
                continue
            mutado = tmpdir / f"{mid}.go"
            mutado.write_text(original.replace(buscar, reemplazar), encoding="utf-8")
            overlay = tmpdir / f"{mid}.json"
            overlay.write_text(
                json.dumps({"Replace": {str(OBJETIVO): str(mutado)}}), encoding="utf-8"
            )
            rc, salida = ejecutar_pruebas(overlay)
            estado = clasificar(rc, salida)
            resultados.append(
                {
                    "id": mid,
                    "descripcion": desc,
                    "estado": estado,
                    "rc": rc,
                    "evidencia_fallo_de_prueba": estado == "MUERTO",
                }
            )

    validos = [r for r in resultados if r["estado"] in {"MUERTO", "SUPERVIVIENTE"}]
    muertos = sum(1 for r in validos if r["estado"] == "MUERTO")
    puntuacion = (muertos / len(validos)) if validos else 0.0
    # ERROR_INFRA e INVALIDO/NO_APLICADO no son mutantes eliminados: se reportan y fallan cerrado.
    invalidos = [
        r["id"] for r in resultados if r["estado"] in {"INVALIDO", "NO_APLICADO", "ERROR_INFRA"}
    ]
    supervivientes = [r["id"] for r in validos if r["estado"] == "SUPERVIVIENTE"]

    informe = {
        "objetivo": str(OBJETIVO.relative_to(RAIZ)),
        "objetivo_sha256": hashlib.sha256(OBJETIVO.read_bytes()).hexdigest(),
        "paquete_pruebas": PAQUETE_PRUEBAS,
        "linea_base": True,
        "mutantes": resultados,
        "validos": len(validos),
        "muertos": muertos,
        "puntuacion": round(puntuacion, 4),
        "umbral": args.umbral,
        "supervivientes": supervivientes,
        "invalidos": invalidos,
    }
    if args.json_out:
        Path(args.json_out).write_text(
            json.dumps(informe, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
            newline="\n",
        )
    print(
        json.dumps(
            {
                "validos": len(validos),
                "muertos": muertos,
                "puntuacion": informe["puntuacion"],
                "supervivientes": supervivientes,
                "invalidos": invalidos,
            }
        )
    )
    if invalidos or supervivientes or puntuacion < args.umbral:
        return 1
    return 0


# ---------------------------------------------------------------------------------------------
# Perfil `seguridad`: catalogo ampliado por paquete/archivo
# ---------------------------------------------------------------------------------------------

ESTADOS_VALIDOS = {"MUERTO", "SUPERVIVIENTE"}


def objetivos_seguridad() -> list[dict]:
    """Catalogo completo: money (rapido + ampliacion) y el resto de `mutantes_seguridad.OBJETIVOS`."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        import mutantes_seguridad  # noqa: PLC0415
    finally:
        sys.path.pop(0)
    money = {
        "paquete": "internal/domain/money",
        "archivo": "internal/domain/money/money.go",
        "pruebas": [PAQUETE_PRUEBAS],
        "mutantes": list(MUTANTES) + list(mutantes_seguridad.MONEY_EXTRA),
    }
    return [money] + list(mutantes_seguridad.OBJETIVOS)


def _desempaquetar(m: tuple) -> tuple[str, str, str, str, dict]:
    opciones = m[4] if len(m) > 4 else {}
    return m[0], m[1], m[2], m[3], opciones


def localizar(original: str, buscar: str, reemplazar: str, occ: "int | None") -> "tuple[str, int] | None":
    """Aplica el mutante a la `occ`-esima aparicion (unica si `occ` es None). Devuelve (texto, linea)."""
    total = original.count(buscar)
    if total == 0 or (occ is None and total != 1) or (occ is not None and total < occ):
        return None
    posicion = -1
    for _ in range(occ or 1):
        posicion = original.index(buscar, posicion + 1)
    prefijo = 0
    while prefijo < min(len(buscar), len(reemplazar)) and buscar[prefijo] == reemplazar[prefijo]:
        prefijo += 1
    linea = original.count("\n", 0, posicion + prefijo) + 1
    texto = original[:posicion] + reemplazar + original[posicion + len(buscar):]
    return texto, linea


def lineas_cubiertas(archivo_rel: str, pruebas: list[str], tmpdir: Path) -> "tuple[int, str, set[int]]":
    """Cobertura real del archivo con las pruebas del objetivo: (rc, salida, lineas ejecutadas)."""
    perfil = tmpdir / f"cov-{hashlib.sha1(archivo_rel.encode()).hexdigest()[:8]}.out"
    directorio = "./" + archivo_rel.rsplit("/", 1)[0]
    orden = ["go", "test", f"-coverpkg={directorio}", f"-coverprofile={perfil}", *pruebas, "-count=1", "-timeout", "240s"]
    try:
        proc = subprocess.run(
            orden, cwd=RAIZ, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            timeout=600, env={**os.environ, "GOFLAGS": ""},
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        return -1, f"INFRA: {type(exc).__name__}", set()
    cubiertas: set[int] = set()
    if proc.returncode == 0 and perfil.is_file():
        patron = re.compile(r"^(.+?):(\d+)\.\d+,(\d+)\.\d+ \d+ (\d+)$")
        for linea in perfil.read_text(encoding="utf-8").splitlines():
            m = patron.match(linea)
            if m and m.group(1).endswith(archivo_rel) and int(m.group(4)) > 0:
                cubiertas.update(range(int(m.group(2)), int(m.group(3)) + 1))
    return proc.returncode, proc.stdout, cubiertas


def _ejecutar_mutante(objetivo: dict, mutante: tuple, original: str, cubiertas: set[int], tmpdir: Path) -> dict:
    mid, desc, buscar, reemplazar, opciones = _desempaquetar(mutante)
    resultado: dict = {"id": mid, "descripcion": desc}
    ubicado = localizar(original, buscar, reemplazar, opciones.get("occ"))
    if ubicado is None:
        resultado.update(estado="NO_APLICADO", detalle=f"ocurrencias={original.count(buscar)}")
        return resultado
    texto, linea = ubicado
    resultado["linea"] = linea
    if linea not in cubiertas:
        resultado.update(estado="NO_ALCANZABLE", detalle="la linea no es ejecutada por las pruebas del objetivo")
        return resultado
    objetivo_abs = RAIZ / objetivo["archivo"]
    sufijo = hashlib.sha1((objetivo["archivo"] + mid).encode()).hexdigest()[:10]
    mutado = tmpdir / f"{sufijo}.go"
    mutado.write_text(texto, encoding="utf-8", newline="\n")
    overlay = tmpdir / f"{sufijo}.json"
    overlay.write_text(json.dumps({"Replace": {str(objetivo_abs): str(mutado)}}), encoding="utf-8")
    rc, salida = ejecutar_pruebas(overlay, objetivo["pruebas"])
    estado = clasificar(rc, salida)
    resultado.update(rc=rc, estado=estado, evidencia_fallo_de_prueba=estado == "MUERTO")
    if "eq" in opciones:
        resultado["justificacion_equivalente"] = opciones["eq"]
        if estado == "SUPERVIVIENTE":
            resultado["estado"] = "EQUIVALENTE"
        elif estado == "MUERTO":
            resultado["nota"] = "declarado equivalente pero una prueba lo mata: se cuenta como muerto"
    return resultado


def _resumen(resultados: list[dict]) -> dict:
    validos = [r for r in resultados if r["estado"] in ESTADOS_VALIDOS]
    muertos = sum(1 for r in validos if r["estado"] == "MUERTO")
    return {
        "validos": len(validos),
        "muertos": muertos,
        "supervivientes": [r["id"] for r in validos if r["estado"] == "SUPERVIVIENTE"],
        "invalidos": [r["id"] for r in resultados if r["estado"] in {"INVALIDO", "NO_APLICADO", "ERROR_INFRA"}],
        "equivalentes": [r["id"] for r in resultados if r["estado"] == "EQUIVALENTE"],
        "no_alcanzables": [r["id"] for r in resultados if r["estado"] == "NO_ALCANZABLE"],
        "puntuacion": round(muertos / len(validos), 4) if validos else 0.0,
    }


def medir_objetivo(objetivo: dict, tmpdir: Path, paralelo: int) -> dict:
    inicio = time.monotonic()
    ruta = RAIZ / objetivo["archivo"]
    entrada = {
        "paquete": objetivo["paquete"],
        "archivo": objetivo["archivo"],
        "pruebas": objetivo["pruebas"],
    }
    if not ruta.is_file():
        return {**entrada, "linea_base": False, "mutantes": [], "motivo": "FALTA_OBJETIVO", **_resumen([])}
    original = ruta.read_text(encoding="utf-8")
    digest_inicial = hashlib.sha256(ruta.read_bytes()).hexdigest()
    rc, _salida, cubiertas = lineas_cubiertas(objetivo["archivo"], objetivo["pruebas"], tmpdir)
    if rc != 0:
        return {**entrada, "objetivo_sha256": digest_inicial, "linea_base": False,
                "mutantes": [], "motivo": f"LINEA_BASE_FALLIDA rc={rc}", **_resumen([])}
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, paralelo)) as pool:
        resultados = list(
            pool.map(lambda m: _ejecutar_mutante(objetivo, m, original, cubiertas, tmpdir), objetivo["mutantes"])
        )
    digest_final = hashlib.sha256(ruta.read_bytes()).hexdigest()
    return {
        **entrada,
        "objetivo_sha256": digest_final,
        "objetivo_intacto": digest_inicial == digest_final,
        "linea_base": True,
        "duracion_s": round(time.monotonic() - inicio, 1),
        "mutantes": resultados,
        **_resumen(resultados),
    }


def main_seguridad(args: argparse.Namespace) -> int:
    inicio = time.monotonic()
    objetivos = [o for o in objetivos_seguridad() if args.solo in o["archivo"]]
    if not objetivos:
        print("SIN_OBJETIVOS", file=sys.stderr)
        return 2
    entradas = []
    with tempfile.TemporaryDirectory(prefix="nexum-mutacion-seg-") as tmp:
        for objetivo in objetivos:
            entrada = medir_objetivo(objetivo, Path(tmp), args.paralelo)
            entradas.append(entrada)
            print(
                f"{entrada['archivo']}: validos={entrada['validos']} muertos={entrada['muertos']} "
                f"superv={entrada['supervivientes']} inval={entrada['invalidos']} "
                f"eq={entrada['equivalentes']} noalc={entrada['no_alcanzables']} "
                f"punt={entrada['puntuacion']} ({entrada.get('duracion_s', 0)}s)",
                flush=True,
            )
    por_paquete: dict[str, dict] = {}
    for entrada in entradas:
        acum = por_paquete.setdefault(
            entrada["paquete"],
            {"archivos": [], "validos": 0, "muertos": 0, "supervivientes": [], "invalidos": [],
             "equivalentes": [], "no_alcanzables": []},
        )
        acum["archivos"].append(entrada["archivo"])
        acum["validos"] += entrada["validos"]
        acum["muertos"] += entrada["muertos"]
        nombre = entrada["archivo"].rsplit("/", 1)[1]
        for clave in ("supervivientes", "invalidos", "equivalentes", "no_alcanzables"):
            acum[clave] += [f"{nombre}:{i}" for i in entrada[clave]]
    for acum in por_paquete.values():
        acum["puntuacion"] = round(acum["muertos"] / acum["validos"], 4) if acum["validos"] else 0.0
    validos = sum(e["validos"] for e in entradas)
    muertos = sum(e["muertos"] for e in entradas)
    puntuacion = round(muertos / validos, 4) if validos else 0.0
    informe = {
        "perfil": "seguridad",
        "fecha_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "duracion_s": round(time.monotonic() - inicio, 1),
        "paralelo": args.paralelo,
        "umbral": args.umbral,
        "paquetes": entradas,
        "resumen_por_paquete": por_paquete,
        "validos": validos,
        "muertos": muertos,
        "puntuacion": puntuacion,
        "equivalentes": sum(len(e["equivalentes"]) for e in entradas),
        "invalidos": sum(len(e["invalidos"]) for e in entradas),
        "no_alcanzables": sum(len(e["no_alcanzables"]) for e in entradas),
        "supervivientes": sum(len(e["supervivientes"]) for e in entradas),
    }
    if args.json_out:
        Path(args.json_out).write_text(
            json.dumps(informe, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
        )
    claves = ("validos", "muertos", "puntuacion", "supervivientes", "invalidos", "no_alcanzables", "equivalentes", "duracion_s")
    print(json.dumps({k: informe[k] for k in claves}))
    if any(not e["linea_base"] for e in entradas):
        return 2
    if informe["supervivientes"] or informe["invalidos"] or informe["no_alcanzables"] or puntuacion < args.umbral:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
