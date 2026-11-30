# Android — estados vacíos y semántica E074 / E055

**Base:** `main` `24cf537605ad3d91f81b30c470ae117c3c4e88ae` · **Release de referencia:** `v0.22.1+eb77efa67bcf` · **Contrato:** `sdd/03-endpoints/openapi/nexum-api-v1.yaml` (75 operaciones).

> Este documento explica cómo debe interpretar Android dos respuestas que suelen
> confundirse con errores o con entornos de prueba. No modifica el contrato ni
> declara aceptación de la app móvil.

## 1. E074 — `GET /api/v1/demo/bootstrap`

### 1.1 Qué es

Endpoint **opcional** de arranque demostrativo. Requiere `Bearer` y devuelve un
objeto estable, independiente del titular:

```json
{ "enabled": false, "scope": "sandbox" }
```

- `enabled` procede de la variable de entorno `NEXUM_DEMO_ENABLED`, resuelta con
  **fail-closed**: si falta, está vacía o no es un booleano reconocido, vale
  `false`.
- `scope` es una **constante del contrato**: siempre `"sandbox"`. No depende de
  AWS, de la cuenta, de la región ni de SES.
- `Cache-Control: private, no-store`.

### 1.2 Qué NO significa `scope="sandbox"`

**No es SES Sandbox.** SES Sandbox es un estado de la cuenta de Amazon SES que
limita los destinatarios verificados. E074 no consulta SES, no envía correo y no
cambia el estado de SES. Tampoco es un entorno de staging ni una instancia
separada: la API es la misma de producción.

**No autoriza datos reales de demostración.** `enabled=true` solo indica que el
operador habilitó el modo demo; el GET no escribe datos, no toca DynamoDB y no
devuelve PII. Android no debe usar este endpoint para decidir si está en
“producción” o “pruebas”.

### 1.3 Respuesta efectiva esperada

| Situación | HTTP | Cuerpo |
|---|---|---|
| Demo deshabilitada (default) | `200` | `{"enabled":false,"scope":"sandbox"}` |
| Demo habilitada por configuración | `200` | `{"enabled":true,"scope":"sandbox"}` |
| Sin `Bearer` o sesión inválida | `401` | `ErrorEnvelope` (`UNAUTHORIZED`) |
| Método distinto de `GET` | `400` | `ErrorEnvelope` (`INVALID_REQUEST`) |
| Query string presente | `400` | `ErrorEnvelope` (`INVALID_REQUEST`) |
| Handler sin dependencias | `503` | `ErrorEnvelope` (`DEPENDENCY_UNAVAILABLE`) |

Android debe tratar `enabled=false` como “no cargar datos demo”, no como error.

## 2. E055 — `GET /api/v1/analytics/recommendations`

### 2.1 Condición real de `hasEnoughData`

El servidor calcula sobre los movimientos del titular en la ventana (90 días por
defecto; `period=YYYY-MM` la acota al mes):

1. Descarta movimientos con importe `<= 0`.
2. Exige al menos **12 movimientos útiles** (`MinimumSamples = 12`).
3. Exige al menos **2 categorías distintas** (`RecommendationMinimumCategories = 2`).
4. Exige que el artefacto K-Means tenga estructura cargada.

Si falla cualquiera de las cuatro condiciones:

```json
{ "items": [], "hasEnoughData": false }
```

No es un error HTTP: es `200`. Android debe mostrar “aún no hay historial
suficiente para recomendaciones”, no un mensaje de fallo.

### 2.2 Con historial suficiente

- `hasEnoughData=true`.
- Se muestrean de forma determinista hasta **500 movimientos**; si se limita, la
  razón lo declara.
- Solo se emiten grupos con al menos **3 movimientos** y **20 %** de la muestra
  (`RecommendationMinClusterSize=3`, `RecommendationMinClusterShare=0.20`).
- Si ningún grupo cumple esos mínimos, la respuesta es
  `{"items": [], "hasEnoughData": true}`. **No significa “sin datos”**: hay
  historial, pero no estructura suficiente para una recomendación.
- Cada ítem incluye `id`, `title`, `reason`, `disclaimer` y `modelVersion`. El
  `disclaimer` es obligatorio y no debe ocultarse; no es asesoría financiera
  profesional.
- `nextCursor` no se emite para E055; no inventar paginación.

### 2.3 Tabla para Android

| `hasEnoughData` | `items` | Interpretación UI |
|---|---|---|
| `false` | `[]` | Historial insuficiente (<12 movimientos o <2 categorías) o modelo no disponible. Mostrar estado vacío educativo. |
| `true` | `[]` | Hay datos, pero ningún grupo alcanzó el mínimo. Mostrar “sin patrones relevantes”, no “sin datos”. |
| `true` | no vacío | Mostrar recomendaciones con `disclaimer` y `modelVersion`. |

## 3. Otros estados vacíos relevantes

| Endpoint | Respuesta | Interpretación |
|---|---|---|
| E020 exportación | `movements: []`, `goals: []`, etc. | Cuenta sin esos elementos; no es error. |
| E027 movimientos | `items: []` + `nextCursor` ausente | Sin movimientos en el filtro/periodo. |
| E032 recurrentes | `items: []` | Sin recurrentes activos. |
| E038 metas | `items: []`, `totals.activeCount=0` | Sin metas; `totals` sí es válido. |
| E045 aportaciones | `items: []` | Sin aportaciones. |
| E048 presupuestos | `items: []` | Sin presupuestos configurados. |
| E061 notificaciones | `items: []`, `unreadCount=0` | Bandeja vacía; no es error. |
| E064 recordatorios | `items: []` | Sin recordatorios. |

Regla general: una lista vacía es un **estado de negocio válido**; solo un
`ErrorEnvelope` con código 4xx/5xx es error.

## 4. Trazabilidad

- Contrato: `sdd/03-endpoints/openapi/nexum-api-v1.yaml`.
- Código: `internal/application/demobootstrap/demobootstrap.go`,
  `internal/transport/http/demo_bootstrap_handler.go`,
  `internal/application/analytics/recommendations.go`.
- Matriz: `sdd/_control/H08/MATRIZ_INTEGRACION_ANDROID.md` (generada).
- Este documento no declara aceptación Android ni certificación formal.
