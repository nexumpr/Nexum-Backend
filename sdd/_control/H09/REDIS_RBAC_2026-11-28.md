# Redis RBAC — verificación de configuración y límites desde fuera de la VPC

| Campo | Valor |
|---|---|
| Fecha | 2026-11-28 |
| Cuenta / región | `713797602090` / `us-east-2` |
| Clúster | `nexum-h08i-redis` — `nexum-h08i-redis-001` |
| Motor | Redis OSS `7.1.0`, `cache.t4g.micro`, un nodo |
| Estado observado | `available` |

## 1. Lecturas ejecutadas en esta sesión

| Comando | Resultado relevante | Estado |
|---|---|---|
| `aws elasticache describe-replication-groups --region us-east-2 --profile nexum` | `ReplicationGroupId=nexum-h08i-redis`, `Status=available`, `UserGroupIds=["nexum-app"]`, `TransitEncryptionEnabled=true`, `AtRestEncryptionEnabled=true`, `CacheNodeType=cache.t4g.micro`, `AutomaticFailover=disabled`, `MultiAZ=disabled`. | `VERIFIED_AWS` |
| `aws elasticache describe-cache-clusters --region us-east-2 --profile nexum` | `CacheClusterId=nexum-h08i-redis-001`, `CacheClusterStatus=available`, `Engine=redis`, `EngineVersion=7.1.0`, `PreferredAvailabilityZone=us-east-2a`, `TransitEncryptionEnabled=true`, `AtRestEncryptionEnabled=true`, `ReplicationGroupId=nexum-h08i-redis`. | `VERIFIED_AWS` |

La salida demuestra que el **grupo de usuarios RBAC `nexum-app` está acoplado al grupo de replicación** y que
el clúster usa **TLS en tránsito** y **cifrado en reposo**. No demuestra, por sí sola, qué usuarios contiene el
grupo ni qué comandos permite la ACL.

## 2. Lecturas bloqueadas por la política local

| Comando | Resultado | Consecuencia |
|---|---|---|
| `aws elasticache describe-users --region us-east-2 --profile nexum` | `permission.rejected` de la capa de permisos de OpenCode (no de AWS). | No se pudo releer la lista de usuarios ni su `access_string` en esta sesión. |
| `aws elasticache describe-user-groups --region us-east-2 --profile nexum` | `permission.rejected` de la capa de permisos de OpenCode (no de AWS). | No se pudo releer la composición del grupo en esta sesión. |

Estos comandos **no** están en la allowlist local (`opencode.json`) y no se eludieron con `aws.exe`, otro perfil,
otra región ni una regla temporal. El detalle de usuarios y ACL se sostiene con:

- la verificación manual del Scrum Master del 2026-11-28: usuarios y grupos `nexum-app` configurados y
  `default` deshabilitado;
- la IaC versionada `infra/terraform/modules/redis/main.tf`;
- las pruebas de contrato `tests/infra/terraform/test_redis_contrato.py`.

## 3. Configuración declarada (fuente de verdad del diseño)

Del módulo `infra/terraform/modules/redis/main.tf`:

| Elemento | Valor declarado |
|---|---|
| Usuario de aplicación | `user_id="${proyecto}-app"`, `user_name="${proyecto}-app"`, autenticación por contraseña. |
| ACL de aplicación | `on ~nexum:* -@all +@read +@write +@keyspace +@scripting +@transaction +@connection -keys -scan -randomkey -restore -migrate -sort` |
| Usuario `default` | `user_name="default"`, `access_string="off ~* -@all"`, sin contraseña; `lifecycle.ignore_changes = [authentication_mode]`. |
| Grupo de usuarios | `user_group_id="${proyecto}-app"` con exactamente `aplicacion` y `default_deshabilitado`. |
| Clúster | `user_group_ids = [aws_elasticache_user_group.aplicacion.user_group_id]`, `at_rest_encryption_enabled=true`, `transit_encryption_enabled=true`. |
| Backups | `snapshot_retention_limit=0`; Redis es caché y DynamoDB es la fuente de verdad. |

La ACL concede lectura, escritura, espacio de claves, scripting, transacciones y conexión; niega explícitamente
`KEYS`, `SCAN`, `RANDOMKEY`, `RESTORE`, `MIGRATE` y `SORT`. La denegación de `SCAN` es la que E014 trata como
`ErrCacheScanDenegado` para no bloquear una purga ya verificada; no se habilita `SCAN` ni se cambia el ACL.

## 4. ACL efectiva: qué se puede y qué no se puede verificar desde fuera

### Verificable desde fuera de la VPC

- Que el grupo de replicación referencia el grupo de usuarios `nexum-app`.
- Que TLS en tránsito y cifrado en reposo están habilitados.
- Motor, versión, tipo de nodo, AZ, estado y modo Multi-AZ.
- Que no hay endpoint público ni exposición a Internet en la configuración visible (el clúster está en
  subredes privadas y el SG solo admite el backend).

### No verificable desde fuera de la VPC

| Comprobación | Por qué no se puede | Estado |
|---|---|---|
| `ACL LIST`, `ACL WHOAMI`, `ACL CAT`, `ACL LOG` reales | Requieren conectar al clúster con la contraseña de `nexum-app`; el secreto no se lee y no hay bastión ni agente SSM. | `NOT_VERIFIED` |
| Que el usuario `default` esté realmente deshabilitado en runtime | La API puede normalizar `no-password-required` a `no-password`; el control real es `off ~* -@all`. El efecto se probaría con `ACL WHOAMI`/`AUTH` dentro de la VPC. | `DESIGN_ONLY` |
| Que la aplicación solo emita comandos permitidos | Los tests y el análisis estático cubren el código, pero no observan `ACL LOG` ni el tráfico real. | `DESIGN_ONLY` |
| Versión y cifrado TLS negociados | Solo se observa el flag del servicio, no el handshake desde el cliente. | `NOT_VERIFIED` |
| Autenticación correcta de `nexum-app` | Exige la contraseña RBAC, que no se expone ni se lee. | `NOT_VERIFIED` |
| Persistencia de claves/valores y TTL reales | Requiere comandos de lectura dentro de la VPC; además los datos son de usuarios y no se consultan. | `NOT_VERIFIED` |

## 5. Conclusión

- **Acople RBAC, TLS y cifrado en reposo: `VERIFIED_AWS`** con las dos lecturas de esta sesión.
- **Composición del grupo y `default` deshabilitado: `VERIFIED_AWS_SM`** (lectura manual del Scrum Master) y
  respaldada por IaC/pruebas, no releída aquí por la política local.
- **ACL efectiva dentro de la VPC: `DESIGN_ONLY` / `NOT_VERIFIED`**. No se declara “RBAC verificado de extremo
  a extremo” ni se afirma que el `default` esté cerrado en runtime sin una prueba dentro de la VPC.
- **Disponibilidad:** un solo nodo `cache.t4g.micro`, Multi-AZ deshabilitado. Es una limitación de
  disponibilidad, no de protección de datos; no se presenta como alta disponibilidad.
