#!/usr/bin/env python3
"""Genera la matriz de integración Android desde el OpenAPI 3.1 aprobado.

Fuente autoritativa: sdd/03-endpoints/openapi/nexum-api-v1.yaml (75 operaciones).
Salida determinista: sdd/_control/H08/MATRIZ_INTEGRACION_ANDROID.md.

No usa red, no consulta AWS y no modifica el contrato. Falla cerrado si el
contrato no contiene exactamente E001..E075.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import yaml

RAIZ = Path(__file__).resolve().parents[1]
CONTRATO = RAIZ / "sdd" / "03-endpoints" / "openapi" / "nexum-api-v1.yaml"
SALIDA = RAIZ / "sdd" / "_control" / "H08" / "MATRIZ_INTEGRACION_ANDROID.md"
METODOS = ("get", "post", "put", "patch", "delete", "head", "options")
EID_RE = re.compile(r"^E(\d{3})$")
MONETARIOS = ("amount", "limitAmount", "usedAmount", "savedAmount", "targetAmount",
              "openingSaved", "monthlyEquivalent", "remaining", "net", "income",
              "expenses", "savings", "saved", "totalAmount", "unallocatedAmount")


def cargar_contrato(ruta: Path = CONTRATO) -> dict:
    with ruta.open("r", encoding="utf-8") as manejador:
        datos = yaml.safe_load(manejador)
    if not isinstance(datos, dict) or not isinstance(datos.get("paths"), dict):
        raise SystemExit("contrato invalido: falta paths")
    return datos


def resolver(esquema, componentes: dict):
    """Resuelve $ref de forma acotada (sin seguir ciclos infinitos)."""
    vistos = set()
    actual = esquema
    while isinstance(actual, dict) and "$ref" in actual:
        referencia = actual["$ref"]
        if not isinstance(referencia, str) or not referencia.startswith("#/components/schemas/"):
            return {}
        nombre = referencia.rsplit("/", 1)[-1]
        if nombre in vistos:
            return {}
        vistos.add(nombre)
        actual = componentes.get(nombre, {})
    if isinstance(actual, dict) and "allOf" in actual:
        fusion = {"type": "object", "properties": {}, "required": []}
        for parte in actual["allOf"]:
            resuelto = resolver(parte, componentes)
            fusion["properties"].update(resuelto.get("properties", {}))
            for campo in resuelto.get("required", []):
                if campo not in fusion["required"]:
                    fusion["required"].append(campo)
        return fusion
    return actual if isinstance(actual, dict) else {}


def tipo_de(esquema, componentes: dict) -> str:
    resuelto = resolver(esquema, componentes)
    if "$ref" in esquema and isinstance(esquema["$ref"], str):
        return esquema["$ref"].rsplit("/", 1)[-1]
    tipo = resuelto.get("type", "?")
    if tipo == "array":
        return "array<" + tipo_de(resuelto.get("items", {}), componentes) + ">"
    if "enum" in resuelto:
        return "enum[" + "|".join(str(v) for v in resuelto["enum"][:6]) + "]"
    if "oneOf" in resuelto or "anyOf" in resuelto:
        return "union"
    return str(tipo)


def campos(esquema, componentes: dict, limite: int = 8) -> tuple[list[str], list[str]]:
    resuelto = resolver(esquema, componentes)
    propiedades = resuelto.get("properties", {}) if isinstance(resuelto.get("properties"), dict) else {}
    requeridos = [str(x) for x in resuelto.get("required", []) if isinstance(x, str)]
    orden = requeridos + [n for n in propiedades if n not in requeridos]
    textos = []
    for nombre in orden[:limite]:
        marca = "*" if nombre in requeridos else ""
        textos.append(f"{nombre}{marca}:{tipo_de(propiedades[nombre], componentes)}")
    return requeridos, textos


def resumen_solicitud(operacion: dict, componentes: dict) -> str:
    partes = []
    cuerpo = operacion.get("requestBody")
    if isinstance(cuerpo, dict):
        contenido = cuerpo.get("content", {})
        esquema = None
        if isinstance(contenido, dict):
            for tipo in ("application/json", "application/merge-patch+json", "application/json-patch+json"):
                if tipo in contenido:
                    esquema = contenido[tipo].get("schema")
                    break
        if esquema is not None:
            _, textos = campos(esquema, componentes, 8)
            if textos:
                partes.append("body: " + ", ".join(textos))
    parametros = operacion.get("parameters", [])
    por_ubicacion: dict[str, list[str]] = {}
    if isinstance(parametros, list):
        for parametro in parametros:
            if not isinstance(parametro, dict) or not parametro.get("required"):
                continue
            nombre = str(parametro.get("name", ""))
            ubicacion = str(parametro.get("in", "?"))
            if nombre.lower() == "idempotency-key" or nombre.lower() == "if-match":
                continue
            por_ubicacion.setdefault(ubicacion, []).append(nombre)
    for ubicacion in ("path", "query", "header"):
        if por_ubicacion.get(ubicacion):
            partes.append(f"{ubicacion}: " + ", ".join(por_ubicacion[ubicacion]))
    return "; ".join(partes) if partes else "—"


def respuesta_exitosa(operacion: dict, componentes: dict) -> tuple[str, str]:
    respuestas = operacion.get("responses", {})
    codigos = sorted(str(c) for c in respuestas if str(c).startswith("2"))
    if not codigos:
        return "—", "—"
    codigo = codigos[0]
    respuesta = respuestas.get(codigo, {})
    contenido = respuesta.get("content", {}) if isinstance(respuesta, dict) else {}
    if not isinstance(contenido, dict) or not contenido:
        return codigo, "(sin cuerpo)"
    esquema = None
    for tipo in ("application/json", "application/merge-patch+json"):
        if tipo in contenido:
            esquema = contenido[tipo].get("schema")
            break
    if esquema is None:
        return codigo, "(sin cuerpo JSON)"
    _, textos = campos(esquema, componentes, 8)
    return codigo, (", ".join(textos) if textos else "(objeto)")


def codigos_error(operacion: dict) -> str:
    respuestas = operacion.get("responses", {})
    codigos = sorted(str(c) for c in respuestas if not str(c).startswith("2"))
    return ", ".join(codigos) if codigos else "—"


def parametros(operacion: dict) -> list[dict]:
    parametros = operacion.get("parameters", [])
    return [p for p in parametros if isinstance(p, dict)] if isinstance(parametros, list) else []


def tiene_parametro(operacion: dict, nombre: str) -> bool:
    return any(str(p.get("name", "")).lower() == nombre.lower() for p in parametros(operacion))


def tiene_cabecera_respuesta(operacion: dict, nombre: str) -> bool:
    for respuesta in operacion.get("responses", {}).values():
        if isinstance(respuesta, dict) and nombre in respuesta.get("headers", {}):
            return True
    return False


def es_publica(operacion: dict) -> bool:
    seguridad = operacion.get("security")
    return isinstance(seguridad, list) and len(seguridad) == 0


def paginacion(operacion: dict, campos_respuesta: str) -> str:
    señales = []
    if tiene_parametro(operacion, "limit"):
        señales.append("limit")
    if tiene_parametro(operacion, "cursor"):
        señales.append("cursor")
    if "nextCursor" in campos_respuesta:
        señales.append("nextCursor")
    if "cursor" in señales and "limit" in señales:
        return "cursor+limit"
    if "nextCursor" in señales and "cursor" not in señales:
        return "nextCursor (sin parámetro)"
    return ", ".join(señales) or "—"


def estado_certificacion(eid: str) -> str:
    # v0.22.1: 75/75 desplegadas; la certificacion 74/75 deja E015 como
    # CONTENT_MISMATCH (el endpoint responde, el aviso v2 no es conforme).
    if eid == "E015":
        return "DEPLOYED / CONTENT_MISMATCH"
    return "DEPLOYED"


def observaciones(eid: str, operacion: dict, publica: bool, soli: str, resp: str,
                  codigo_resp: str, errores: str, pag: str, idem: bool, etag: bool) -> str:
    notas: list[str] = []
    if publica:
        notas.append("Pública: no enviar Authorization")
    else:
        notas.append("Bearer; 401 -> renovar E003 o login")
    if idem:
        notas.append("Idempotency-Key obligatoria; reintentar con el mismo cuerpo")
    if etag:
        notas.append("If-Match obligatorio; manejar 428/412")
    if pag != "—":
        if "cursor" in pag:
            notas.append("cursor opaco; reenviar nextCursor")
        else:
            notas.append("nextCursor puede ser null; no hay parámetro cursor")
    if codigo_resp == "202":
        notas.append("202 asíncrono: no asumir efecto inmediato")
    if codigo_resp == "204":
        notas.append("204 sin cuerpo: no parsear JSON")
    if any(f" {m}:" in resp or f", {m}:" in resp or resp.startswith(f"{m}:") for m in MONETARIOS):
        notas.append("importes string decimal, nunca float")
    if eid == "E005" or eid == "E010":
        notas.append("SES: 202 no prueba recepción en buzón")
    if eid == "E014":
        notas.append("borrado: 202 y purga asíncrona; sesión revocada de inmediato")
    if eid == "E015":
        notas.append("aviso v2 no conforme; no tratar como definitivo")
    if eid == "E055":
        notas.append("hasEnoughData=false + items=[] = historial insuficiente")
    if eid == "E063":
        notas.append("202: consultar unreadCount; no asumir lectura inmediata")
    if eid == "E074":
        notas.append("scope=sandbox es literal del demo; NO es SES Sandbox")
    if eid == "E075":
        notas.append("solo texto es-MX; no envía audio ni crea movimientos")
    return "; ".join(notas[:4])


def operaciones(contrato: dict) -> list[dict]:
    componentes = contrato.get("components", {}).get("schemas", {}) or {}
    filas = []
    for ruta, item in contrato.get("paths", {}).items():
        if not isinstance(item, dict):
            continue
        for metodo, operacion in item.items():
            if metodo.lower() not in METODOS or not isinstance(operacion, dict):
                continue
            eid = str(operacion.get("x-nexum-catalog-id") or "")
            if not EID_RE.match(eid):
                # Los health probes pueden no declarar x-nexum-catalog-id; el
                # contrato H06 asigna E072/E073 por operationId.
                mapa = {"nexum_e072": "E072", "nexum_e073": "E073"}
                eid = mapa.get(str(operacion.get("operationId")), eid)
            if not EID_RE.match(eid):
                raise SystemExit(f"operacion sin E-ID valido: {metodo} {ruta}")
            publica = es_publica(operacion)
            soli = resumen_solicitud(operacion, componentes)
            codigo_resp, resp = respuesta_exitosa(operacion, componentes)
            errores = codigos_error(operacion)
            pag = paginacion(operacion, resp)
            idem = tiene_parametro(operacion, "Idempotency-Key")
            etag = tiene_parametro(operacion, "If-Match") or tiene_cabecera_respuesta(operacion, "ETag")
            filas.append({
                "eid": eid,
                "metodo": metodo.upper(),
                "ruta": ruta,
                "auth": "Pública" if publica else "Bearer",
                "solicitud": soli,
                "respuesta": f"{codigo_resp}: {resp}",
                "errores": errores,
                "paginacion": pag,
                "idempotencia": "Sí" if idem else "No",
                "etag": "Sí" if etag else "No",
                "estado": estado_certificacion(eid),
                "observaciones": observaciones(eid, operacion, publica, soli, resp, codigo_resp, errores, pag, idem, etag),
            })
    filas.sort(key=lambda f: int(f["eid"][1:]))
    return filas


def escapar(texto: str) -> str:
    return str(texto).replace("|", "\\|").replace("\n", " ")


def generar(contrato: dict | None = None) -> str:
    contrato = contrato or cargar_contrato()
    filas = operaciones(contrato)
    eids = [f["eid"] for f in filas]
    esperados = [f"E{i:03d}" for i in range(1, 76)]
    if len(filas) != 75:
        raise SystemExit(f"se esperaban 75 operaciones y hay {len(filas)}")
    if sorted(eids) != esperados:
        faltan = sorted(set(esperados) - set(eids))
        sobran = sorted(set(eids) - set(esperados))
        raise SystemExit(f"E-ID fuera del contrato E001-E075; faltan={faltan} sobran={sobran}")

    publicas = sum(1 for f in filas if f["auth"] == "Pública")
    bearer = len(filas) - publicas
    paginadas = sum(1 for f in filas if f["paginacion"] != "—")
    idempotentes = sum(1 for f in filas if f["idempotencia"] == "Sí")
    con_etag = sum(1 for f in filas if f["etag"] == "Sí")
    metodos: dict[str, int] = {}
    for fila in filas:
        metodos[fila["metodo"]] = metodos.get(fila["metodo"], 0) + 1
    resumen_metodos = " · ".join(f"{m} {metodos[m]}" for m in sorted(metodos))

    lineas = [
        "# Matriz de integración Android — 75 operaciones",
        "",
        "**Generado automáticamente** por `herramientas/generar_matriz_android.py` desde "
        "`sdd/03-endpoints/openapi/nexum-api-v1.yaml` (fuente autoritativa). **No editar a mano.**",
        "",
        "| Campo | Valor |",
        "|---|---|",
        f"| Operaciones | **{len(filas)}** (E001–E075, sin duplicados) |",
        f"| Autenticación | **{bearer} Bearer** · **{publicas} públicas** |",
        f"| Métodos | {resumen_metodos} |",
        f"| Paginación | {paginadas} operaciones con cursor/limit |",
        f"| Idempotencia | {idempotentes} operaciones con `Idempotency-Key` |",
        f"| ETag/If-Match | {con_etag} operaciones |",
        "| Estado | Producción `v0.22.1+eb77efa67bcf`; certificación **74/75** (E015 `CONTENT_MISMATCH`) |",
        "",
        "> **Regla de lectura:** `ESTADO` es el estado de despliegue/certificación según la memoria "
        "versionada; no implica que la app Android haya sido aceptada. Los importes se muestran como "
        "string decimal y el servidor los persiste en centavos `int64`.",
        "",
        "## 1. Tabla de operaciones",
        "",
        "| E-ID | Método | Ruta | Auth | Request (requeridos) | Response (clave) | Errores | Paginación | Idempotencia | ETag | Estado | Observaciones Android |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for fila in filas:
        lineas.append("| " + " | ".join(escapar(fila[c]) for c in (
            "eid", "metodo", "ruta", "auth", "solicitud", "respuesta", "errores",
            "paginacion", "idempotencia", "etag", "estado", "observaciones")) + " |")

    lineas += [
        "",
        "## 2. Autenticación, refresh y revocación",
        "",
        "- **Bearer obligatorio** salvo las operaciones marcadas `Pública`. El token va en "
        "`Authorization: Bearer <accessToken>`; no se envía en query string.",
        "- **Login (E002)** devuelve `accessToken`, `refreshToken`, `tokenType=Bearer`, `expiresIn=900` "
        "y `session.id` (alias exacto de `sessionId`). El access token vive 15 minutos.",
        "- **Refresh (E003)** rota el refresh token en una transacción atómica. Reglas Android:",
        "  1. Guardar el refresh **nuevo** y descartar el anterior; el anterior queda consumido.",
        "  2. Un `409` significa replay de un token ya consumido: la familia se revoca. No reintentar "
        "con el token viejo; forzar login.",
        "  3. Un `401` en refresh significa token inválido/expirado/revocado o sesión incoherente: "
        "borrar credenciales locales y volver a login.",
        "- **Logout (E004)** responde `204` sin cuerpo y revoca la sesión en DynamoDB; el access token "
        "deja de servir aunque no haya expirado. Un segundo logout con el mismo token devuelve `401`.",
        "- **Cambio de contraseña (E007)** incrementa la época de sesión y revoca todos los tokens "
        "anteriores (incluida la sesión actual). **Restablecimiento (E006)** hace lo mismo.",
        "- **No hay modo invitado** ni endpoints que acepten identidad declarada por el cliente.",
        "",
        "## 3. Montos: string decimal, nunca float",
        "",
        "- Todos los importes viajan como **string decimal** (`\"123.45\"`), no como número JSON. "
        "El servidor los convierte a **centavos `int64`** y rechaza floats crudos.",
        "- Android debe usar `BigDecimal`/enteros de centavos para sumar, restar y comparar. "
        "Nunca `double`/`float` para dinero.",
        "- Moneda: `MXN`; los importes llevan dos decimales. Un `0.00` puede ser rechazado por reglas "
        "de negocio (p. ej. E025) con `422`.",
        "- Previews (E043) y cálculos (E026/E050/E051) son del servidor: no recalcular saldos en el "
        "cliente ni confiar en totales locales.",
        "",
        "## 4. Fechas, horas y zonas IANA",
        "",
        "- Timestamps de contrato: **RFC3339 UTC** con sufijo `Z` (p. ej. `2026-11-30T18:04:05Z`).",
        "- Fechas sin hora: `YYYY-MM-DD`; periodos: `YYYY-MM`.",
        "- Zonas horarias: **IANA** (`America/Mexico_City`, `America/New_York`). No enviar offsets "
        "sueltos ni abreviaturas (`CST`).",
        "- La racha de ahorro (E056) y los recordatorios (E064–E067) resuelven la zona en servidor; "
        "si la zona es inválida, el servidor responde `422` o usa el fallback declarado.",
        "- Para mostrar “hoy”, usar la zona IANA del usuario, no la zona del dispositivo sin validar.",
        "",
        "## 5. Códigos HTTP por familia",
        "",
        "| Familia | Uso en Nexum |",
        "|---|---|",
        "| `200 OK` | Lectura o mutación con cuerpo. |",
        "| `201 Created` | Alta de recurso (E001, E017, E028, E033, E039, E044). |",
        "| `202 Accepted` | Trabajo asíncrono (E005, E010, E014, E063): **no** implica efecto inmediato. |",
        "| `204 No Content` | Éxito sin cuerpo (E004, E009, E031, E036, E042). No parsear JSON. |",
        "| `400 INVALID_REQUEST` | JSON malformado, campo desconocido, tipo incorrecto, query no permitida. |",
        "| `401 UNAUTHORIZED` | Token ausente/inválido/expirado o sesión revocada. Renovar o login. |",
        "| `403 FORBIDDEN` | Prohibición explícita; no reintentar. |",
        "| `404 NOT_FOUND` | Recurso inexistente o ajeno (no enumerable). |",
        "| `409 CONFLICT` | Idempotencia con payload distinto, replay de refresh o conflicto de estado. |",
        "| `412 PRECONDITION_FAILED` | `If-Match` obsoleto. Releer recurso y reintentar. |",
        "| `422 BUSINESS_RULE_VIOLATION` | Regla de negocio/válido sintácticamente pero no permitido. |",
        "| `428 PRECONDITION_REQUIRED` | Falta `If-Match` en escritura que lo exige. |",
        "| `429 RATE_LIMITED` | Cuota; respetar `Retry-After`. |",
        "| `500 INTERNAL_ERROR` | Error del servidor; no reintentar en bucle. |",
        "| `503 DEPENDENCY_UNAVAILABLE` | Dependencia caída o fail-closed; reintentar con backoff. |",
        "",
        "## 6. Reintentos seguros",
        "",
        "| Operación | ¿Reintento seguro? | Regla |",
        "|---|---|---|",
        "| `GET`/`HEAD` | Sí | Backoff exponencial + jitter; respetar `429`/`503`. |",
        "| `POST` con `Idempotency-Key` | Sí, con la **misma** clave y el **mismo** cuerpo | Si el cuerpo cambia, el servidor responde `409`. |",
        "| `POST` sin `Idempotency-Key` | No | No existe en operaciones de negocio; no inventar la cabecera. |",
        "| `PUT`/`PATCH` con `If-Match` | Sí, releyendo ETag si `412` | No reutilizar un ETag obsoleto. |",
        "| `DELETE` | Sí, es idempotente por diseño | `204` repetido es éxito; `404` puede ser éxito lógico. |",
        "| Refresh (E003) | **No** con el token consumido | Replay `409` revoca la familia; usar el token nuevo o login. |",
        "| Login/registro | Solo con la misma `Idempotency-Key` | Un `429` exige espera; no paralelizar. |",
        "",
        "## 7. Campos opcionales, nullable y estados vacíos",
        "",
        "- Los campos no listados como requeridos en `Request (requeridos)` son **opcionales**. "
        "`null` solo se envía cuando el contrato lo declare; si no, omitir el campo.",
        "- En respuestas, `items: []` es una lista vacía válida, no un error. `nextCursor` ausente "
        "significa fin de página; no inventar un cursor.",
        "- **E055**: `hasEnoughData=false` + `items=[]` = historial insuficiente (menos de 12 "
        "movimientos o menos de 2 categorías). `hasEnoughData=true` + `items=[]` = hay datos pero "
        "ningún grupo superó el mínimo; no mostrar “sin datos”.",
        "- **E020/E027/E032/E038/E045/E048/E061/E064**: lista vacía = cuenta sin elementos; mostrar "
        "estado vacío, no error.",
        "- **E074**: `enabled` es el interruptor `NEXUM_DEMO_ENABLED` (default `false`); `scope` es "
        "siempre `sandbox` y **no** significa SES Sandbox. Ver `ANDROID_ESTADOS_VACIOS.md`.",
        "",
        "## 8. Semántica E074 y E055 (resumen)",
        "",
        "### E074 — `GET /api/v1/demo/bootstrap`",
        "",
        "- Requiere Bearer. Respuesta `200 {\"enabled\": <bool>, \"scope\": \"sandbox\"}`; "
        "`Cache-Control: private, no-store`.",
        "- `scope=\"sandbox\"` es un **literal del modo demostración**, no un entorno AWS ni SES. "
        "No confundir con el sandbox de SES ni con un entorno de staging.",
        "- `enabled=false` (default) significa que la app no debe cargar datos de demostración. "
        "`enabled=true` solo si el servidor fue configurado explícitamente para demo.",
        "- El GET no escribe datos, no toca DynamoDB y no devuelve PII. Un método distinto de GET "
        "devuelve `400 INVALID_REQUEST`.",
        "",
        "### E055 — `GET /api/v1/analytics/recommendations`",
        "",
        "- Ventana por defecto: 90 días; `period=YYYY-MM` la acota al mes.",
        "- `hasEnoughData=false` si hay menos de 12 movimientos útiles, menos de 2 categorías o el "
        "modelo no tiene estructura. Respuesta `200` con `items=[]`.",
        "- Con datos suficientes, cada ítem incluye `id`, `title`, `reason`, `disclaimer` y "
        "`modelVersion`; no hay recomendaciones inventadas ni asesoría financiera profesional.",
        "- Android debe mostrar el `disclaimer` y no ocultar `modelVersion`.",
        "",
        "## 9. Trazabilidad",
        "",
        "- Fuente: `sdd/03-endpoints/openapi/nexum-api-v1.yaml`.",
        "- Generador: `herramientas/generar_matriz_android.py`.",
        "- Prueba: `herramientas/tests/test_generar_matriz_android.py` (falla si no hay 75 "
        "operaciones o falta E001–E075).",
        "- Certificación funcional: `sdd/_control/H08/MATRIZ_CERTIFICACION_75_FINAL.md`; "
        "74/75 PASS, E015 `CONTENT_MISMATCH`.",
        "- Esta matriz no declara aceptación Android, pentest ni certificación formal.",
        "",
    ]
    return "\n".join(lineas)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Genera la matriz Android desde el OpenAPI.")
    parser.add_argument("--salida", type=Path, default=SALIDA)
    parser.add_argument("--check", action="store_true", help="Solo valida 75 operaciones y E001-E075.")
    args = parser.parse_args(argv)
    contrato = cargar_contrato()
    if args.check:
        filas = operaciones(contrato)
        eids = [f["eid"] for f in filas]
        if len(filas) != 75 or sorted(eids) != [f"E{i:03d}" for i in range(1, 76)]:
            print(f"FALLO: {len(filas)} operaciones; E-ID={sorted(eids)[:5]}...", file=sys.stderr)
            return 1
        print(f"OK: {len(filas)} operaciones E001-E075")
        return 0
    texto = generar(contrato)
    args.salida.parent.mkdir(parents=True, exist_ok=True)
    args.salida.write_text(texto, encoding="utf-8", newline="\n")
    print(f"OK: {args.salida} ({len(texto)} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
