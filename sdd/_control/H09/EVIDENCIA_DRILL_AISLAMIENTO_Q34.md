# Evidencia — drill de aislamiento de instancia (Q34) — 2026-12-02

Gate AWS del administrador (respuesta `Autorizo drill Q34`) con operación, recursos, impacto, coste y rollback declarados antes de ejecutar. Ejecución única.

| Campo | Valor |
|---|---|
| Cuenta / región | `713797602090` / `us-east-2` |
| Recurso | target group `nexum-h08i-tg-backend` (puerto 8080); ASG `nexum-h08i-asg-backend` (2/2/2, `HealthCheckType=EC2`, instancias protegidas, LT30) |
| Instancia aislada | `i-0ad17d87511600372` (us-east-2b) |
| Instancia que sirvió | `i-0ed0943454844ada2` (us-east-2a) |
| Acción | `elbv2 deregister-targets` → medición → `elbv2 register-targets` del mismo target |
| Fuera de alcance | ASG, Terraform, WAF, Redis, DynamoDB, IAM (no se tocaron); coste 0 |
| Ejecución | script de PowerShell ejecutado por Claude Code con permisos nativos |

## Comportamiento real del script (alcance de la «recuperación automática»)

- El **re-registro** del target se ejecuta al terminar el bucle de aislamiento, por el camino normal o tras abortarlo (ver los límites siguientes).
- Dentro del bucle de aislamiento se capturan las excepciones del propio script; ante una captura se pasa al re-registro.
- **Umbral de aborto:** `2` fallos de sondeo **acumulados** durante la ejecución (no necesariamente consecutivos), o que el target restante dejara de estar `healthy`. La línea base exigía 0 fallos (si no, el script no llegaba a aislar nada).
- **No se garantiza** la restauración ante terminación abrupta del proceso, pérdida de la sesión o interrupción del equipo entre `deregister-targets` y `register-targets`: en ese caso la instancia habría quedado fuera del target group hasta registrarla a mano. Las excepciones del bucle de recuperación posterior al re-registro no se capturaban.
- **El camino de aborto no se ejercitó ni se probó**: en esta ejecución no hubo degradación. Lo que consta es el resultado efectivo: el target se registró de nuevo y ambas instancias terminaron `Healthy`.

## Cronología (UTC, 2026-12-02)

| Hora | Evento |
|---|---|
| 02:36:53 | Línea base: ambos targets `healthy`; 15 sondeos 200 |
| 02:37:01 | `deregister-targets` de la instancia aislada |
| 02:37:02 | estado `draining`; el restante `healthy` |
| 02:37:33 | la instancia sale del target group (drenado en **33 s**, `deregistration_delay=30 s`) |
| 02:39:32 | `register-targets` (151 s desde el `deregister`) |
| 02:39:33 | estado `initial` |
| 02:39:35 | ambos `healthy` (**5 s** hasta `healthy`; la instancia nunca dejó de estar sana) |

## Resultados medidos

**Sondeos del cliente (toda la ejecución, no solo el aislamiento).** El script lanzó 207 sondeos por CloudFront (`health/live`, `health/ready`, `catalogs/categories`) abarcando **línea base, aislamiento y recuperación**; los 207 devolvieron HTTP 200 (0 no-200). El script no guardó contadores ni latencias por fase, por lo que **los 207 sondeos y la latencia (p50 167 ms, p95 228 ms, máx 367 ms, medida de extremo a extremo desde el cliente) corresponden al conjunto y no pueden atribuirse solo al periodo con una instancia atendiendo**.

**Registros del backend (CloudWatch Logs, `/nexum/h08i/backend`, repetidos el 2026-12-02T02:51Z para la ventana completa 02:35:00–02:42:00Z, filtro `{ $.msg = "http_request" }`, exit code 0).** La primera consulta (02:39:48Z, antes de cerrar la ventana y con ingesta incompleta) devolvió 235 solicitudes; la consulta repetida devuelve **253** y sustituye a la anterior. Resultado: 253 solicitudes HTTP, **todas con status 200**, 0 con `status ≥ 500`. Tiempo de los eventos = marca de CloudWatch; todos traen `instanceId`.

| Fase (UTC) | Solicitudes backend | `i-0ad17d87…` (aislada) | `i-0ed09434…` | 5xx | p95 latencia backend |
|---|---:|---:|---:|---:|---:|
| Base 02:35:00–02:37:01 | 29 | 14 | 15 | 0 | 30 ms |
| Aislamiento 02:37:01–02:39:32 | 186 | 3 | 183 | 0 | 11 ms |
| Recuperación y resto 02:39:32–02:42:00 | 38 | 10 | 28 | 0 | 11 ms |

Las 3 solicitudes de la instancia aislada durante el aislamiento ocurrieron a las 02:37:01.567, 02:37:01.817 y 02:37:06.197 (drenado de conexiones en vuelo); **desde 02:37:06 hasta el re-registro no atendió ninguna**. Estas cifras incluyen también el tráfico de los sondeos, los health checks del ALB y cualquier tráfico real, sin poder separarlos. La latencia del backend es el tiempo de servicio en el origen, no la latencia de extremo a extremo.

**Estado final:** ASG 2/2/2, ambas instancias `InService`/`Healthy`; target group con 2 `healthy`. Sin cambios en Terraform (el registro de targets no está en el estado).

## Limitaciones

Carga de tráfico baja (pruebas sintéticas y uso real mínimo): no es una prueba de capacidad. No simula fallo de instancia, de AZ ni terminación; `HealthCheckType=EC2` significa que el ASG no reemplaza por salud del target group. Valida el aislamiento y la recuperación con una sola instancia sirviendo, no la elasticidad. Un solo drill, una sola vez. La mecánica de aborto y recuperación automática descrita arriba no se probó.
