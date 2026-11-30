# Cierre H09F — congelación, paquete Android y comandos manuales pendientes

| Campo | Valor |
|---|---|
| Documento | `sdd/_control/H08/CIERRE_H09F.md` |
| Fecha | 2026-11-30 |
| Release productiva | `v0.23.0+db129eaa9b99` · commit runtime `db129eaa9b99caeea2b47b0d99f023d0932a4852` |
| Binario | 23 553 164 B · SHA-256 `e7c2d2672d3df8d09238c8569ff662f82d7bd7154d133afb8301b6efdd7f071c` |
| Unidad systemd | 1 697 B · SHA-256 `16e0dbaa830bc16f5f3e05c6a3a4db168ec7ee0f86eb356cb5ddb40448a56e94` |
| GitHub Release | **PUBLICADA** 2026-11-30T15:54:52Z, 4 assets verificados |
| Infraestructura | ASG 2/2/2 · LT29 · 2 AZ · 2 targets healthy · bundle v4 |
| URL productiva | `https://d2lpmqy5w6x9es.cloudfront.net/api/v1` |

## 1. BACKEND_FUNCTIONAL_FREEZE_H09

A partir de este documento el backend queda **congelado funcionalmente** durante la preparación de
Android y la exposición.

**Se mantiene:** API disponible, URL, 75 contratos, autenticación, funcionalidades financieras,
datos y configuración.

**Prohibido sin autorización independiente:** añadir endpoints, modificar DTO, desplegar cambios
documentales, `instance refresh` innecesario, activar reglas WAF de bloqueo, migraciones y cambios
de infraestructura de alto riesgo.

**Permitido:** correcciones críticas de seguridad o defectos productivos demostrados, con Gate
propio.

## 2. Estado de controles (honesto)

| Control | Estado | Evidencia / límite |
|---|---|---|
| Q8 wrapper de apply | **PASS local** | `nexum_apply.ps1` + 14 pruebas; pendiente de merge |
| Q27 DAST obligatorio | **PASS** | ruleset 28272257: 14 required checks incl. DAST, `strict=true`, `bypass=[]` |
| Q31 CD asistido | **PASS parcial** | cadena formalizada + verificador (15 pruebas); OIDC denegado por SCP |
| Q33 observabilidad | **PASS** | ambas EC2 con logs estructurados, trazas, heartbeats, 0 ERROR, 0 5xx |
| Q17 limitadores | **PASS local** | 75/75 con control; 18 rutas corregidas; suite Go completa PASS |
| Q24 WAF | **código listo, sin aplicar** | logging opt-in default false; reglas siguen en Count |
| Q20/Q34 restore y drills | **NO EJECUTADO** | preflight OK; `aws dynamodb restore-table-to-point-in-time` denegado por política |
| Q6 inventario | **parcial** | inventario y evidencia listos; borrado denegado por política |
| Q23 TLS | **FAIL** | el borde acepta TLS 1.0/1.1 (sonda .NET sobre el dominio productivo) |
| Q28 certificación 75 | **PARTIAL** | E015 requiere aprobación legal; 2 escenarios Android ajenos al backend |

## 3. Comandos manuales exactos (permiso denegado en la sesión)

### 3.1 Borrado de los 2 planes derivados (Q6)

Verificar el hash antes de borrar; si no coincide, **no borrar**:

```powershell
(Get-FileHash 'C:\Nexum-Custodia\H09-90-20261128\plan.json' -Algorithm SHA256).Hash
# esperado: 40B87C8C1AD2CE6435B53D0255CFFC876458FFF75E3AF508C694A1053EA0D430
Remove-Item 'C:\Nexum-Custodia\H09-90-20261128\plan.json'

(Get-FileHash 'C:\Proyectos\Nexum\Nexum-Backend\dist\h09\h09-v0221-plan.json' -Algorithm SHA256).Hash
# esperado: B855112CE2E93C0783554AADEF223BBDD178673A6307C6200057B87B2CBB9848
Remove-Item 'C:\Proyectos\Nexum\Nexum-Backend\dist\h09\h09-v0221-plan.json'
```

`dist\h09\state-eb77efa.json` **no se borra**: su forma corresponde a un export de STATE y el Gate
excluye artefactos de recuperación. Requiere decisión separada.

### 3.2 Drill de restore (Q20 + Q34)

Preflight ya verificado: cuenta `713797602090`, PITR `ENABLED` 35 días, ventana
`2026-11-10T20:18:36-06:00` → `2026-11-30T12:26:55-06:00`, destino inexistente, salud 200/200.

```powershell
$inicio = Get-Date
aws dynamodb restore-table-to-point-in-time `
  --source-table-name NEXUM_CORE_H08I `
  --target-table-name NEXUM_CORE_RESTORE_h09f `
  --restore-date-time 2026-11-30T18:21:55Z `
  --billing-mode-override PAY_PER_REQUEST `
  --region us-east-2
# esperar TableStatus=ACTIVE y registrar (Get-Date) - $inicio  -> RTO

# integridad: SOLO conteos y estructura (sin leer contenido financiero)
aws dynamodb scan --table-name NEXUM_CORE_RESTORE_h09f --select COUNT --region us-east-2
aws dynamodb describe-table --table-name NEXUM_CORE_RESTORE_h09f --query 'Table.{sse:SSEDescription.Status,keys:KeySchema}' --region us-east-2

# borrado de la tabla temporal
aws dynamodb delete-table --table-name NEXUM_CORE_RESTORE_h09f --region us-east-2
```

**Corrección importante:** `herramientas/verificar_backup_restore.py verificar-restore` **no** acepta
`--tabla` ni `--punto`; valida un dataset/fixture sintético con sus 16 códigos. Por tanto la
integridad de una tabla viva se acredita con **conteo de ítems y estructura de claves**, y el
verificador de 16 códigos se usa sobre el fixture, no sobre la tabla restaurada.

## 4. Paquete de integración Android

### 4.1 Fuente de verdad

`OpenAPI` vigente (`sdd/03-endpoints/openapi/nexum-api-v1.yaml` y `.json`): **75 operaciones**,
**13 públicas**, **62 con Bearer**. Documentos de apoyo ya versionados:
`MATRIZ_INTEGRACION_ANDROID.md`, `ANDROID_ESTADOS_VACIOS.md`, `CONTRATO_INTEGRACION_ANDROID.md`,
`herramientas/smoke_android_api.ps1`.

### 4.2 Autenticación y sesión

- `POST /auth/register` (público, `Idempotency-Key` obligatoria) → `201`.
- `POST /auth/login` (público) → `200` con `accessToken`, `refreshToken`, `tokenType=Bearer`,
  `expiresIn=900`, `sessionId` y `session.id` (alias exacto).
- `POST /auth/refresh` (público) → `200` con **rotación**; el refresh anterior queda inutilizable.
  Reutilizar uno consumido devuelve **409** y **revoca toda la familia** (el refresh vigente pasa a
  **401**).
- `POST /auth/logout` (Bearer, **sin cuerpo**) → **204**; el access y el refresh de esa sesión pasan
  a **401**. Borrar el token en el cliente **no** sustituye al logout.
- Revocación de sesiones: `GET /sessions` y `DELETE /sessions/{id}` (204).
- Un cambio de contraseña (E006/E007) incrementa la época de sesión: **todos** los tokens previos
  pasan a 401, incluida la sesión actual. El cliente debe reautenticar.

### 4.3 Reglas de datos

- **Dinero:** siempre string decimal (`"123.45"`), **nunca** número JSON. Enviar float produce 400.
  Centavos enteros en servidor.
- **Fechas:** RFC3339 con zona. **Zonas horarias:** IANA (`America/Mexico_City`).
- **Paginación:** cursor opaco en `nextCursor` + cabeceras `X-Cursor-Next` / `X-Has-More`. El cursor
  **no es transferible** entre usuarios ni entre filtros.
- **Concurrencia:** `PATCH` exige `If-Match` con el ETag (`"vN"`). Sin cabecera → **428**; versión
  obsoleta → **412**.
- **Idempotencia:** mutaciones financieras exigen `Idempotency-Key` (16–128). Misma clave + mismo
  payload → replay estable; misma clave + payload distinto → **409**.
- **Errores:** `{"error":{"code","message","details","traceId"}}`. Enviar `X-Request-ID` o
  `traceparent` válidos para correlación.

### 4.4 Aclaraciones solicitadas

- **E074 SANDBOX ≠ SES Sandbox.** E074 es un *modo de arranque de demostración* del backend
  (`NEXUM_DEMO_ENABLED`, por defecto `false`, `scope=sandbox`, sin escritura). No tiene relación con
  el sandbox de Amazon SES.
- **E055 `hasEnoughData`:** `false` + `items=[]` = historial insuficiente (<12 movimientos, <2
  categorías o silueta <0.35). `true` + `[]` = hay datos pero no se encontraron patrones. `true` +
  items = recomendaciones. El cliente **no** debe interpretar `hasEnoughData=false` como “sin
  patrones”.
- **Pagos recurrentes “duplicados”:** el contrato devuelve **registros distintos** con `id` propio.
  Antes de asumir un defecto, el cliente debe comparar `id`, `createdAt` y `Idempotency-Key`. El
  backend no crea dos recursos con la misma clave e idéntico payload; si el cliente reintenta con
  una clave nueva, obtiene un recurso nuevo **por diseño**.

### 4.5 Limitaciones conocidas

- SES está **fuera de sandbox** pero la entrega a buzones concretos depende de supresión/bounce.
- WAF en **Count** (sin bloqueo): no debe asumirse que el tráfico malicioso se bloquea.
- `GET /health/ready` puede devolver **503** durante el drenado; no usar como liveness.
- No se declara aceptación Android: el equipo móvil no ha certificado push real ni dispositivo
  revocado.

## 5. Riesgos residuales

1. **Q23 TLS:** el borde acepta TLS 1.0/1.1. Mitigación real requiere dominio + ACM; no se compra.
2. **Q6:** 17 `.tfplan` y un export de state sin sanear; borrado pendiente de permiso.
3. **Q20/Q34:** restore y drills AWS no ejecutados; RTO/RPO siguen `PENDING_HUMAN_APPROVAL`.
4. **Redis HA:** soporte y cableado listos, **no aplicados**; Redis sigue con un nodo.
5. **WAF:** logging preparado, no activo; reglas en Count.
6. **Gobierno:** 0 revisiones obligatorias (limitación declarada del gobierno unipersonal).

## 6. Declaración

Este documento **no** declara 90/100, certificación PCI/ISO/SOC/ASVS ni aceptación Android.
Declara el estado verificado, el límite externo de Q23/Q28/Q31 y las acciones manuales exactas que
faltan para cerrar Q6 y Q20/Q34.
