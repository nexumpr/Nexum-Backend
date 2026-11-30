# Evidencia de observabilidad H09F (Q33)

| Campo | Valor |
|---|---|
| Documento | `sdd/_control/H08/EVIDENCIA_OBSERVABILIDAD_H09F.md` |
| Base | `main` `e81882c` · release `v0.23.0+db129eaa9b99` · LT29 |
| Cuenta / región | `713797602090` · `us-east-2` |
| Ventana | 2026-11-30T05:05Z – 2026-11-30T17:48Z |
| Veredicto | **Q33 = PASS con alcance declarado** |

> Lecturas de solo lectura (`describe-log-streams`, `get-log-events`, `describe-alarmas`,
> `get-metric-statistics`). `aws logs filter-log-events` está **denegado** por la política local:
> no se rodeó, se usó `get-log-events`. Las muestras están recortadas y sin datos personales.

## 1. Ingesta por instancia

| Instancia | AZ | Primer evento | Último evento | Eventos leídos | ERROR | WARN |
|---|---|---|---|---:|---:|---:|
| `i-0940f0ef95806b11d` | us-east-2a | 2026-11-30T05:05:24Z | 2026-11-30T17:24:42Z | 977 + 1 000 | **0** | 7 |
| `i-0c51cf0908942c8f3` | us-east-2b | 2026-11-30T05:30:08Z | 2026-11-30T17:33:56Z | 964 + 1 000 | **0** | 3 |

Log group `/nexum/h08i/backend`: **retención 7 días**, 12 metric filters, 1 832 467 bytes.

## 2. Contenido verificado

- **JSON estructurado** con `traceId`, `requestId`, `route`, `status`, `latencyMs`, `instanceId`.
- **Correlación**: `traceId`/`requestId` presentes en **427** eventos del nodo A y **415** del nodo B.
- **Heartbeats**: `scheduler_tick` 180 por nodo; `worker_heartbeat` 360 por nodo (purge, readall,
  fcm_outbox, scheduler).
- **Identidad de build**: `build_version=v0.23.0+db129eaa9b99`, `build_identity=COINCIDE` en ambos.
- **Latencia observada**: media 3.5 ms / máx 189 ms (A); media 3.3 ms / máx 264 ms (B).
- **Redis/DynamoDB**: solo referencias de arranque (`cache_provider:Redis`,
  `nosql_provider:DynamoDB`); **cero mensajes de error** en la ventana.

Muestra sanitizada (recortada):

```
{"level":"INFO","msg":"request","route":"/api/v1/...","status":200,
 "latencyMs":2,"traceId":"<32hex>","requestId":"<uuid>","instanceId":"i-0c51cf0908942c8f3"}
```

## 3. Métricas (22 datapoints por serie, 5 min)

| Métrica | Suma / valor | Lectura |
|---|---|---|
| `Errores5xx` | 0 | cero 5xx **con** datos |
| `Auth401` | 53 | esperado (pruebas de credenciales) |
| `SchedulerHeartbeat` | 2 223 | scheduler vivo en ambos nodos |
| `SchedulerLagSegundos` | 0 | sin retraso acumulado |
| `FcmWorkerHeartbeat` | 2 225 | worker FCM vivo |
| `FcmErroresEnvio` | 0 | sin errores de envío |
| `AccessDenied` | 0 | sin denegaciones |
| `ArranqueVersionEsperada` | 2 | ambos nodos en la versión esperada |
| `TargetResponseTime` p95 máx / p99 máx | 0.19 s / 2.16 s | latencia de borde |
| `HealthyHostCount` mín | 2 (288 dp) | dos targets sanos de forma sostenida |
| `IncomingLogEvents` | 97–197 / 5 min | ingesta continua |
| `ThrottledRequests` | **0 datapoints** | `NOT_VERIFIED`: no se afirma cero throttles |
| `CurrConnections` | 24 dp, media 0 | no prueba ausencia de conexiones |

**Regla aplicada:** cero datapoints **no** equivale a cero errores. Las series sin datos se
declaran `NOT_VERIFIED`, no `PASS`.

## 4. Alarmas

**16 alarmas, todas en `OK`**, y las 16 con `AlarmActions` apuntando a
`arn:aws:sns:us-east-2:713797602090:nexum-h08i-alertas`. La entrega SNS con CMK fue verificada
previamente (`actionState=Succeeded`, `error=null`) y su recepción fue confirmada por el
responsable, por lo que no se repite el drill.

## 5. Alcance y límites

- Se leyeron primeras y últimas páginas de cada stream, **no** un barrido exhaustivo de 7 días.
- No se acreditó la atribución de cada petición a una instancia concreta; se acredita que **ambas**
  instancias emiten logs y heartbeats de forma simultánea.
- WAF sigue **sin logging** (Q24 se aborda en la rama de logging opt-in, no aquí).

## 6. Conclusión Q33

Los logs, métricas y trazas son **operativos, estructurados, correlacionables, sin PII y de ambas
instancias**, con alarmas con acción y retención definida. **Q33 = PASS** con las limitaciones
declaradas en §5.
