# Redis RBAC — verificación de configuración, ACL y riesgo residual

| Campo | Valor |
|---|---|
| Fecha | 2026-11-28 |
| Cuenta / región | `713797602090` / `us-east-2` |
| Clúster | `nexum-h08i-redis` — `nexum-h08i-redis-001` |
| Motor | Redis OSS `7.1.0`, `cache.t4g.micro`, un nodo |
| Estado observado | `available` |
| Lecturas | Propias para cluster/TLS; del Scrum Master para usuarios y grupos |

## 1. Lecturas ejecutadas

| Comando | Resultado relevante | Procedencia |
|---|---|---|
| `aws elasticache describe-replication-groups` | `ReplicationGroupId=nexum-h08i-redis`, `Status=available`, `UserGroupIds=["nexum-app"]`, `TransitEncryptionEnabled=true`, `AtRestEncryptionEnabled=true`, `CacheNodeType=cache.t4g.micro`, `AutomaticFailover=disabled`, `MultiAZ=disabled`. | `VERIFIED_AWS` propia |
| `aws elasticache describe-cache-clusters` | `CacheClusterId=nexum-h08i-redis-001`, `CacheClusterStatus=available`, `Engine=redis`, `EngineVersion=7.1.0`, `PreferredAvailabilityZone=us-east-2a`, `TransitEncryptionEnabled=true`, `AtRestEncryptionEnabled=true`, `ReplicationGroupId=nexum-h08i-redis`. | `VERIFIED_AWS` propia |
| `aws elasticache describe-users` | Cuatro usuarios: `default`, `default.iam-user`, `nexum-app`, `nexum-default-off`. Detalle en §2. | `VERIFIED_AWS_SM` 2026-11-28 |
| `aws elasticache describe-user-groups` | Dos grupos: `default.iam-user-group` → `default.iam-user`; `nexum-app` → `nexum-app` + `nexum-default-off`. Detalle en §3. | `VERIFIED_AWS_SM` 2026-11-28 |

## 2. Usuarios observados

| Usuario | UserName | Access string | Grupo | Observación |
|---|---|---|---|---|
| `default` | `default` | `on ~* +@all` | No está en `nexum-app` | **Identidad global de acceso total**, latente. No se puede borrar. |
| `default.iam-user` | `default.iam-user` | `on ~* +@all` | `default.iam-user-group` | **Identidad global de acceso total**, no asociada al clúster. Se debe evaluar. |
| `nexum-app` | `nexum-app` | `on ~nexum:* -@all +@read +@write +@keyspace +@scripting +@transaction +@connection -keys -scan -randomkey -restore -migrate -sort` | `nexum-app` | Usuario de aplicación; ACL acotada al prefijo `nexum:*`. |
| `nexum-default-off` | `default` | `off ~* -@all` | `nexum-app` | Usuario deshabilitado que neutraliza el `default` **dentro del grupo efectivo**. |

La lectura demuestra un hecho que no se debe suavizar: **existen dos identidades con `+@all` en la cuenta**
(`default` y `default.iam-user`). Ninguna de las dos está en el grupo `nexum-app` que usa el clúster, pero siguen
existiendo y son un riesgo residual.

## 3. Grupos observados

| Grupo | Usuarios | Uso |
|---|---|---|
| `default.iam-user-group` | `default.iam-user` | **No** es el grupo del clúster. |
| `nexum-app` | `nexum-app`, `nexum-default-off` | **Grupo efectivo del clúster** `nexum-h08i-redis`. |

El grupo `nexum-app` contiene exactamente las dos identidades previstas por la IaC: la aplicación y el `default`
deshabilitado. El clúster usa ese grupo. El grupo `default.iam-user-group` no está asociado al clúster, pero su
existencia con un usuario `+@all` debe evaluarse antes de considerarlo inocuo.

## 4. ACL efectiva: configuración y ejecución

La ACL configurada para `nexum-app` concede lectura, escritura, espacio de claves, scripting, transacciones y
conexión; niega explícitamente `KEYS`, `SCAN`, `RANDOMKEY`, `RESTORE`, `MIGRATE` y `SORT`. La denegación de
`SCAN` es la que E014 trata como `ErrCacheScanDenegado` para no bloquear una purga ya verificada.

**Lo que está verificado:** la cadena de acceso configurada en AWS para `nexum-app` y el `off ~* -@all` de
`nexum-default-off` dentro del grupo efectivo.

**Lo que no está verificado:** que la aplicación, conectada con su contraseña, solo pueda ejecutar los comandos
permitidos. Para eso hacen falta `ACL LIST`, `ACL WHOAMI`, `ACL LOG` o una prueba de comandos desde dentro de la
VPC; no se ejecutó y no se lee la contraseña.

## 5. Riesgo residual y mitigaciones

| Elemento | Hecho | Riesgo | Mitigación actual | Qué falta para cerrarlo |
|---|---|---|---|---|
| `default` global | `on ~* +@all`, no borrable | Acceso total si se usara o se añadiera a un grupo | No está en `nexum-app`; el clúster usa solo ese grupo; SG solo backend; TLS; sin endpoint público | No se puede borrar `default`; mantenerlo fuera de todo grupo del clúster y verificar que no se pueda autenticar. |
| `default.iam-user` | `on ~* +@all`, en `default.iam-user-group` | Grupo con acceso total no asociado hoy; si se acopla al clúster, acceso total | El clúster no usa `default.iam-user-group`; SG/TLS/red privada | Evaluar su necesidad y borrarlo o restringirlo; si se conserva, impedir que se acople al clúster y monitorizarlo. |
| `nexum-default-off` | UserName `default`, `off ~* -@all`, en `nexum-app` | Ninguno efectivo si el grupo es el único del clúster | Está deshabilitado y neutraliza el `default` dentro del grupo | Verificar en runtime que el `default` global no autentica en el clúster. |
| `nexum-app` | ACL acotada a `nexum:*` | Ejecución indebida de comandos permitidos o fuga de credencial | ACL, TLS, SG solo backend, red privada | Prueba de comandos permitidos/denegados desde dentro de la VPC y `ACL LOG`. |

**Conclusión del riesgo:** el `default` está **neutralizado en el grupo efectivo**, pero **no eliminado**. Existen
dos identidades globales de acceso total no asociadas al clúster (`default`, `default.iam-user`). El riesgo se
mitiga por aislamiento de red, TLS y asociación al grupo `nexum-app`, pero **no está cerrado**.

## 6. Lo que se puede y no se puede verificar desde fuera de la VPC

### Verificable

- Que el grupo de replicación referencia `nexum-app`.
- Que TLS en tránsito y cifrado en reposo están habilitados.
- Motor, versión, tipo de nodo, AZ, estado y modo Multi-AZ.
- La lista de usuarios y sus `access_string` (lectura del Scrum Master).
- La composición de los grupos y el grupo usado por el clúster (lectura del Scrum Master).

### No verificable sin acceso dentro de la VPC

| Comprobación | Por qué | Estado |
|---|---|---|
| `ACL LIST`, `ACL WHOAMI`, `ACL CAT`, `ACL LOG` reales | Requieren conectar con la contraseña de `nexum-app`; no se lee el secreto y no hay bastión/SSM. | `NOT_VERIFIED` |
| Que `default` global no pueda autenticar en el clúster | Requiere una prueba de conexión real con y sin credencial. | `NOT_VERIFIED` |
| Que `default.iam-user` no esté acoplado indirectamente | Requiere revisar asociaciones y probar autenticación. | `NOT_VERIFIED` |
| Versión y cifrado TLS negociados | Solo se observa el flag del servicio. | `NOT_VERIFIED` |
| Comandos reales de la aplicación | Requiere `ACL LOG` o instrumentación dentro de la VPC. | `NOT_VERIFIED` |

## 7. Conclusión

- **Acople RBAC, TLS, cifrado en reposo y ACL configurada: `VERIFIED_AWS`/`VERIFIED_AWS_SM`.**
- **Composición del grupo efectivo: `VERIFIED_AWS_SM`**; el clúster usa `nexum-app`.
- **`default` neutralizado en el grupo efectivo, no eliminado.**
- **Riesgo residual abierto:** dos identidades globales `on ~* +@all` (`default`, `default.iam-user`) fuera del
  grupo del clúster; `default` no se puede borrar. Se debe evaluar `default.iam-user` y verificar la
  autenticación desde dentro de la VPC.
- **Ejecución real de la ACL: `NOT_VERIFIED`.** No se declara RBAC verificado de extremo a extremo.
- **Disponibilidad:** un solo nodo `cache.t4g.micro`, Multi-AZ deshabilitado; es una limitación de disponibilidad,
  no de protección de datos.
