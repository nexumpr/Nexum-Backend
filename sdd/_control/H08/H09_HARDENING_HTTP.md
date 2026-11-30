# H09 — Endurecimiento HTTP: correlación y cabeceras (2026-11-29)

| Campo | Valor |
|---|---|
| Rama | `fix/h09-hardening-http` |
| Base | `origin/main` `7724ca92fab87dad5889d63c64582235815a5d6b` |
| Alcance | D-110-01 (cabeceras de traza), límite de cabeceras y cabeceras de seguridad |
| AWS / Terraform | `NOT_RUN` — sin plan, apply, despliegue ni mutación |
| Contrato OpenAPI | **sin cambios** |
| Merge | pendiente de `APRUEBO_MERGE_PR_<N>_SHA_<SHA40>` |

## 1. D-110-01 — `traceparent` y `X-Request-ID` sin validación

**Defecto demostrado por la prueba de caracterización previa**
(`tests/unit/telemetry/tracing_headers_test.go`): sólo se comprobaban longitudes.
Un `trace-id` con `z` se propagaba, un `X-Request-ID` de 10 000 caracteres se
devolvía en la respuesta y el `traceparent` aceptaba versiones y flags no
hexadecimales. Eso permite contaminar logs, falsificar la correlación y amplificar
la respuesta con datos controlados por el cliente.

**Política aplicada (D-110-01):**

| Elemento | Regla |
|---|---|
| `version` | exactamente `00`; `ff` y versiones futuras se rechazan |
| `trace-id` | 32 hex minúscula, no nulo |
| `parent-id` | 16 hex minúscula, no nulo |
| `trace-flags` | 2 hex minúscula |
| `X-Request-ID` | 1–128 caracteres de `[A-Za-z0-9._:-]`; sin espacios internos ni controles |
| Entrada inválida | se genera un contexto raíz nuevo; nunca se propaga el valor hostil |
| Respuesta | sólo se emiten `traceparent` y `X-Request-ID` saneados |

La misma política se aplica al fallback de `TraceIDForResponse` y al `traceID`
de los errores de E001, para que un `ErrorEnvelope` no refleje una cabecera no
segura cuando el middleware global no se ejecutó.

El identificador generado conserva la forma canónica
`00-<32 hex>-<16 hex>-<2 hex>`; si el sistema no entregara entropía, un fallback
con SHA-256, tiempo y secuencia garantiza que no se emitan identificadores nulos.

## 2. Límite de cabeceras

`ServerConfig.MaxHeaderBytes` pasa a **65 536 bytes (64 KiB)** y se aplica al
`http.Server`. Una configuración parcial con valor `0` ya no delega en el default
de 1 MiB de Go: `NewHTTPServer` restablece el límite endurecido del proyecto.
El tamaño es holgado para JWT, trazas y cabeceras de CloudFront/ALB.

## 3. Cabeceras de seguridad

Además de `nosniff`, `DENY`, `X-XSS-Protection: 0` y `no-store`, toda respuesta
incorpora:

- `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'`
- `Referrer-Policy: no-referrer`
- `Permissions-Policy: accelerometer=(), camera=(), geolocation=(), gyroscope=(), magnetometer=(), microphone=(), payment=(), usb=()`

`Strict-Transport-Security` se mantiene condicionado a TLS en el origen. En
producción el tramo visor→CloudFront es HTTPS y la política de cabeceras del
borde sigue pendiente de apply (H09-90 §3); este cambio no la sustituye.

## 4. Pruebas ejecutadas (evidencia real)

| Comprobación | Resultado |
|---|---|
| `go build ./...` | PASS |
| `go vet ./...` | PASS |
| `go test ./... -count=1 -timeout 900s` | PASS (todos los paquetes) |
| `go test ./tests/unit/telemetry ./tests/security ./internal/transport/http -count=1` | PASS |
| Pruebas nuevas de traza | versión, hexadecimalidad, ceros, mayúsculas, flags, longitudes, espacios, controles y middleware |
| `go test -race` | `NOT_RUN_LOCAL` (Windows sin gcc/cgo); autoridad CI Linux |

No se modificó `opencode.json`; se conserva la configuración local y el permiso
`question` del agente orquestador.

## 5. Prerrequisito de CI: falso positivo de la rama `fix/h09-plan-guard`

El job de secretos escanea el historial de todas las refs. La rama pendiente
`fix/h09-plan-guard` (PR #177) contiene un var-file sintético de prueba con
`redis_password_aplicacion` relleno secuencial; sin su excepción, cualquier PR
desde `main` hereda **2 hallazgos** `generic-api-key` aunque no toque ese archivo.
Se replicó en `.gitleaks.toml` la misma excepción ya revisada en #177: dentro de
la regla, con `condition = "AND"`, ruta exacta y valor exacto. No es una allowlist
global. Cuando #177 se fusione, este bloque puede deduplicarse sin cambiar su
alcance.

## 6. Límites y pendientes

- D-100-01/D-100-02: el `middleware.RateLimiter` heredado sigue **sin cablearse**
  en la cadena del servidor; los límites vivos son los distribuidos por ruta
  (`LimitadorRuta`, Redis) corregidos en D-429. No se declara el limitador
  heredado como control productivo.
- HSTS/TLS moderno en el borde y WAF en modo Block siguen sujetos a sus Gates de
  apply.
- Este documento acredita implementación y pruebas locales, **no** despliegue:
  `AWS_NOT_RUN`, `DEPLOY_NOT_RUN`.
