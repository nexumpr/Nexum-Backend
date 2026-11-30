# Redis HA — ruta opt-in de alta disponibilidad (H09)

| Campo | Valor |
|---|---|
| Documento | `sdd/_control/H08/REDIS_HA_H09.md` |
| Fecha | 2026-11-30 |
| Base | `origin/main` `b576029d508af5ab54d3d65f9dc05632e0bbe81a` |
| Módulo | `infra/terraform/modules/redis` |
| Entorno | `infra/terraform/envs/h08i` |
| Alcance | Diseño y guardas locales. **No** se ejecutó `terraform plan/apply`, no se consultó AWS y no se abrió PR ni merge |
| Autorización | Ninguna concede HA en producción: `habilitar_ha` está apagado por defecto y exige frase de Gate, créditos verificados y presupuesto declarado |

## 1. Resumen

La alta disponibilidad de Redis se consigue **sin recrear el clúster y sin cambiar el endpoint** porque el recurso
administrado ya es un `aws_elasticache_replication_group`, no un `aws_elasticache_cluster`. La ruta está apagada por
defecto: con `habilitar_ha = false` las expresiones del recurso son idénticas a I-050 y el plan no cambia.

## 2. Análisis del recurso actual

| Elemento | Valor verificado en el código | Fuente |
|---|---|---|
| Tipo de recurso | `aws_elasticache_replication_group` (1 instancia) | `modules/redis/main.tf` línea `resource "aws_elasticache_replication_group" "redis"` |
| Nodos | `num_cache_clusters = var.num_nodos` → `1` | `modules/redis/main.tf`, default de `variables.tf` |
| Endpoint que consumen las EC2 | `primary_endpoint_address` | `modules/redis/outputs.tf` |
| Motor / versión | Redis OSS `7.1`, familia `redis7` | `variables.tf` (`motor`, `version_motor`) |
| RBAC | Usuario `nexum-app` con contraseña rotable + usuario `default` deshabilitado (`off ~* -@all`) | `modules/redis/main.tf` |
| TLS | `transit_encryption_enabled = var.cifrado_en_transito` (true obligatorio) | `modules/redis/main.tf` |
| Cifrado en reposo | `at_rest_encryption_enabled = var.cifrado_en_reposo` (true obligatorio), sin CMK propia | `modules/redis/main.tf` |
| Subnet group | Las 2 subredes privadas de I-010, claves = nombres de AZ | `modules/redis/main.tf`, `variables.tf` |
| Security group | SG `redis` de I-010, 6379 sólo desde el SG del backend | `modules/redis/main.tf` + `modules/red/main.tf` |
| Snapshots | `snapshot_retention_limit = 0` (DynamoDB es la fuente de verdad) | `modules/redis/main.tf` |

Ninguno de estos valores se modifica en esta unidad: la única expresión que cambia de forma es
`apply_immediately = false` → `apply_immediately = var.aplicar_inmediatamente`, cuyo default es `false`.

## 3. Por qué no hay conversión desde `aws_elasticache_cluster`

Si el recurso hubiera sido `aws_elasticache_cluster` (**no lo es**; la prueba
`test_redis_ha_contrato.TipoDeRecurso.test_es_replication_group_y_no_cluster` lo verifica y falla si alguien lo
introduce), **no existe conversión in-place**: son tipos de recurso distintos de la API de ElastiCache y del
proveedor AWS. Pasar de `cluster` a `replication_group` obligaría a crear un grupo nuevo con otro nombre DNS,
reapuntar `REDIS_ADDR` en el bundle RFC-004 y reiniciar las dos instancias, con pérdida de caché y una ventana de
error. Por eso la comprobación del tipo de recurso es la primera prueba del contrato: si el tipo cambia, la ruta de
HA deja de ser válida y la prueba falla en lugar de asumirlo.

## 4. Diseño de la ruta HA (opt-in)

| Variable (módulo) | Default | Efecto |
|---|---|---|
| `habilitar_ha` | `false` | Autoriza la topología HA; sin ella el resto no se aplica |
| `num_nodos` | `1` | `2` sólo con HA: primario + réplica |
| `habilitar_failover` | `false` | `true` sólo con 2 nodos: `automatic_failover_enabled` y `multi_az_enabled` |
| `autorizacion_ha` | `""` | Frase de Gate `APRUEBO_HA_REDIS_<alcance>`; obligatoria con HA |
| `aplicar_inmediatamente` | `false` | `apply_immediately`; la HA exige `true` |
| `horas_proyeccion_ha` | `null` | Horas del periodo a cubrir; obligatoria con HA |
| `creditos_disponibles_usd` | `null` | Créditos verificados por lectura read-only; obligatorios con HA |
| `reserva_creditos_usd` | `25` | Reserva que debe permanecer intacta |
| `precio_nodo_hora_usd` | `0.016` | `ELASTICACHE_REDIS_T4G_MICRO_HORA` del catálogo del repo |
| `gb_interaz_proyectados` | `10` | GB modelados de replicación (no medidos) |
| `precio_interaz_gb_usd` | `0.01` | `ELASTICACHE_INTERAZ_GB` del catálogo del repo |

### Estados admitidos

La precondition de coherencia deja **un solo estado posible en cada extremo**:

| `habilitar_ha` | `num_nodos` | `habilitar_failover` | Resultado |
|---|---|---|---|
| `false` | `1` | `false` | I-050 desplegado. Plan por defecto: **cero cambios** |
| `true` | `2` | `true` | HA completa: primario + réplica, failover y Multi-AZ |
| `true` | `1` | cualquiera | **Rechazado**: declara HA sin réplica |
| `false` | `2` | cualquiera | **Rechazado**: paga una réplica que no se promueve |

### Guardas que fallan cerrado

1. **Coherencia de topología** (`habilitar_ha == (num_nodos == 2)`): impide los dos estados intermedios de la tabla.
2. **Failover con más de un nodo** (`habilitar_failover == (num_nodos > 1)`): ya existía en I-050.
3. **Gate humano**: `habilitar_ha` exige `autorizacion_ha` con el patrón `^APRUEBO_HA_REDIS_[A-Za-z0-9_.:-]{8,}$`.
4. **Aplicación inmediata**: sin `apply_immediately = true`, ElastiCache difiere el cambio a la ventana de
   mantenimiento; el plan diría «ok» y la topología seguiría teniendo un nodo. La HA exige verificarla en el mismo
   apply.
5. **Presupuesto**: `creditos_disponibles_usd >= coste_incremental + reserva_creditos_usd`, con
   `horas_proyeccion_ha > 0`. Si faltan horas o créditos, el local de créditos vale `-1` y la condición es falsa: no
   se asume el saldo histórico de I-000.
6. **Dos AZ reales de la región**: las claves de `subnet_ids` deben tener forma de AZ y pertenecer a `var.region`.

TLS, cifrado en reposo, RBAC, tipo de nodo (`cache.t4g.micro`), puerto 6379, motor Redis y SG distinto se validan de
forma **incondicional** desde I-050: no existe variable que permita relajarlos, así que la HA no puede activarse
degradando la seguridad.

## 5. Impacto en el plan y estabilidad del endpoint

| Atributo | ¿Fuerza reemplazo? | Uso en la HA |
|---|---|---|
| `num_cache_clusters` | No | `1 → 2` in-place |
| `automatic_failover_enabled` | No | `false → true` in-place |
| `multi_az_enabled` | No | `false → true` in-place |
| `apply_immediately` | No (parámetro de petición) | `false → true` |
| `replication_group_id`, `engine`, `port` | Sí | **No se tocan** |
| `at_rest_encryption_enabled`, `transit_encryption_enabled` | Sí | **No se tocan** |
| `kms_key_id` | Sí | **No se añade**: una CMK obligaría a recrear la caché |

El endpoint `primary_endpoint_address` es el del grupo de replicación y **no cambia** al añadir una réplica: es la
razón por la que la ruta es no disruptiva para `REDIS_ADDR`. La prueba
`test_atributos_forcenew_no_dependen_de_la_ha` falla si un atributo ForceNew empieza a depender de la HA.

**Límite no verificado en local:** si el proveedor AWS aplica en una sola llamada el aumento de nodos y la
habilitación de failover, o si requiere dos applies (el `ModifyReplicationGroup` no acepta `NumCacheClusters` y el
proveedor usa `IncreaseReplicaCount`), no puede comprobarse sin `terraform plan`. El runbook cubre ambos casos: si el
primer apply falla con error de combinación, se repite **el mismo** apply (idempotente) una vez creada la réplica; no
se muta la topología por CLI ni se cambia el código para forzarlo.

## 6. Coste incremental hasta el 18 de diciembre de 2026

Precios del catálogo del repositorio `infra/finops/precios_us-east-2.json` (Price List API, 2026-11-06):

| Concepto | Precio | Cantidad | Subtotal |
|---|---|---|---|
| Nodo `cache.t4g.micro` Redis OSS (un nodo adicional) | `0.016` USD/nodo-hora | 432 h (18 días × 24) | 6.9120 USD |
| Transferencia inter-AZ (modelada) | `0.01` USD/GB | 10 GB | 0.1000 USD |
| **Total incremental** | | | **7.0120 USD** |

- El incremento es **un nodo adicional** (de 1 a 2); el primario ya está presupuestado en I-000 (17.2800 USD/45 d).
- Los 10 GB de tráfico inter-AZ son un valor **modelado**, no medido: el coste real depende de la replicación y del
  tráfico de lectura.
- `coste_incremental_proyectado_usd` se expone como output del módulo para que el Gate compare la cifra aprobada con
  la calculada; el output declara `coste_real_facturado = "NOT_VERIFIED"` y `verificado_en_aws = false`.
- El precio de una CMK de KMS **no está en el catálogo del repositorio**: cualquier mejora que la requiera queda
  `NOT_VERIFIED` y fuera de este total.

## 7. Runbook (cuando exista Gate)

1. Lectura read-only de créditos y de la tabla de precios; anotar `creditos_disponibles_usd` y la fecha.
2. Calcular `horas_proyeccion_ha` hasta la fecha límite (432 h del 2026-11-30 al 2026-12-18) y el coste con el
   catálogo; si falta un precio, detenerse (`NOT_VERIFIED`).
3. `terraform plan` con el tfvars de custodia **y** un `-var-file` de override (nunca sólo `TF_VAR_*`: el `-var-file`
   tiene precedencia y puede degradar el resto de la release).
4. Revisar el plan: **1 update** del `aws_elasticache_replication_group`, `0 add`, `0 destroy`, `0 replace`; el
   `user_data` del Launch Template y la política IAM no deben aparecer.
5. `terraform apply` del plan exacto con su Gate por SHA-256 y `apply_immediately = true`.
6. Verificar: `num_cache_clusters = 2`, `automatic_failover_enabled = true`, `multi_az_enabled = true`, las dos AZ en
   el subnet group y `primary_endpoint_address` **idéntico** al anterior.
7. Comprobar que las dos instancias siguen respondiendo `/api/v1/health/ready` con `redis=UP` y que el rate limiting
   de login funciona (una cuota agotada devuelve 429).
8. Registrar el coste real observado (Cost Explorer sólo con aprobación específica) como `NOT_VERIFIED` hasta
   entonces.

**Abortar** si el plan propone `replace` del grupo, si cambia el endpoint, si el coste supera créditos − reserva o si
el precio de algún concepto no está verificado.

## 8. Rollback

- **Reversible in-place**: volver a `habilitar_ha = false` deja `num_cache_clusters = 1`, `failover = false` y
  `multi_az = false`. El endpoint no cambia. El rollback se planifica y se autoriza igual que la ida.
- La eliminación de la réplica con `apply_immediately = true` es inmediata; con `false` espera a la ventana.
- No hay pérdida de datos que recuperar: Redis es caché y DynamoDB es la fuente de verdad (INF-050-05).
- Si el apply falla a medias, el estado queda con la réplica creada y failover pendiente: se repite el mismo apply; no
  se edita el estado a mano.

## 9. Riesgos

| ID | Riesgo | Estado |
|---|---|---|
| R-HA-01 | El proveedor exige dos applies para nodos + failover | **No verificado** sin plan; cubierto por el runbook |
| R-HA-02 | Coste real del tráfico inter-AZ superior al modelado (10 GB) | **No medido**; el output lo declara modelado |
| R-HA-03 | Créditos cambian entre el Gate y el apply | La precondition usa la cifra declarada, no una lectura en vivo |
| R-HA-04 | `cache.t4g.micro` sin capacidad en una AZ (incidente ya visto con `t4g.micro`) | El subnet group tiene las 2 AZ; si AWS no coloca la réplica, el apply falla sin degradar el primario |
| R-HA-05 | La HA no protege de una caída lógica (clave corrupta, ACL mal rotada) | Fuera de alcance: la caché es reconstruible desde DynamoDB |
| R-HA-06 | El failover automático no se ha probado en esta cuenta | Requiere prueba de failover con Gate propio |

## 10. Estado de verificación

| Comprobación | Resultado |
|---|---|
| `terraform fmt -check -recursive` (módulo y entorno) | Ejecutado, sin diferencias |
| `terraform init -backend=false` + `terraform validate` (módulo) | Ejecutado, `Success` |
| `terraform init -backend=false` + `terraform validate` (entorno) | Ejecutado, `Success` |
| Pruebas estáticas `tests/infra/terraform/test_redis*.py` | Ejecutadas (ver reporte de la unidad) |
| Ejecución de preconditions (plan) | `PLAN_NOT_RUN` — `terraform plan` prohibido en esta unidad |
| Estado en AWS | `AWS_NOT_RUN` — no se ejecutó `aws`, ni plan, ni apply |
| Coste real facturado | `NOT_VERIFIED` |
