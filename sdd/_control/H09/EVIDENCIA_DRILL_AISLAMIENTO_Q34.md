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
| Script | ejecutado por Claude Code con permisos nativos; parada y re-registro automáticos ante 2 fallos consecutivos o si el target restante dejaba de estar `healthy` |

## Cronología (UTC, 2026-12-02)

| Hora | Evento |
|---|---|
| 02:36:53 | Línea base: ambos targets `healthy`; 15 sondeos 200 |
| 02:37:01 | `deregister-targets` de la instancia aislada |
| 02:37:02 | estado `draining`; el restante `healthy` |
| 02:37:33 | la instancia sale del target group (drenado en **33 s**, `deregistration_delay=30 s`) |
| 02:39:32 | `register-targets` (151 s de aislamiento) |
| 02:39:33 | estado `initial` |
| 02:39:35 | ambos `healthy` (recuperación en **5 s**, la instancia nunca dejó de estar sana) |

## Resultados medidos

- **Disponibilidad:** 207 sondeos por CloudFront (`health/live`, `health/ready`, `catalogs/categories`), **207 × HTTP 200, 0 no-200**.
- **Latencia (CloudFront → origen, un solo nodo sirviendo):** p50 167 ms, p95 228 ms, máx 367 ms.
- **Backend:** 0 eventos HTTP con `status ≥ 500` en la ventana 02:35–02:42Z (235 `http_request` registradas).
- **Estado final:** ASG 2/2/2, ambas instancias `InService`/`Healthy`; target group con 2 `healthy`. Sin cambios en Terraform (el registro de targets no está en el estado).
- **Abortado:** no.

## Limitaciones

Carga de tráfico baja (pruebas sintéticas y uso real mínimo): no es una prueba de capacidad. No simula fallo de instancia, de AZ ni terminación; `HealthCheckType=EC2` significa que el ASG no reemplaza por salud del target group. Valida el aislamiento y la recuperación con una sola instancia sirviendo, no la elasticidad. Un solo drill, una sola vez.
