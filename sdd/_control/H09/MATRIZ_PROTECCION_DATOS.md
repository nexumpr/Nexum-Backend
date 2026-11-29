# H09 — Matriz de protección de datos y acreditación DevSecOps

| Campo | Valor |
|---|---|
| Fecha de la matriz | 2026-11-28 |
| Cuenta AWS | `713797602090` |
| Región | `us-east-2` |
| Release productiva observada | `v0.21.4+5bef784b2d1c` |
| Alcance | Solo controles de datos, secretos, recuperación y release; no modifica runtime |
| Regla | Ningún control se declara `VERIFIED_AWS` sin una lectura de AWS o una verificación humana registrada |

## 1. Estados usados (sin inflar)

| Estado | Significado |
|---|---|
| `VERIFIED_AWS_HOY` | Lectura de AWS ejecutada en esta sesión, con comando y salida registrados. |
| `VERIFIED_AWS_SM` | Lectura de AWS ejecutada y registrada por el Scrum Master el 2026-11-28; no se repite si la política local de herramientas la bloquea. |
| `VERIFIED_AWS_PARCIAL` | Una parte del control está observada y otra no; se indica el límite en la misma fila. |
| `VERIFIED_CI` / `VERIFIED_GITHUB` | Verificación de CI o de la API de GitHub, no de AWS. |
| `DESIGN_ONLY` | Solo existe en IaC, código, pruebas o documentación; no se ha observado el comportamiento en AWS. |
| `NOT_VERIFIED` | No hay evidencia suficiente; no se acredita. |

`VERIFIED_AWS_SM` no es una firma del agente: es una lectura previa del responsable. Se conserva la procedencia
para no atribuirla a esta sesión.

## 2. Controles verificados

| ID | Control | Evidencia y fecha | Estado | Dimensión que puede sustentar |
|---|---|---|---|---|
| DYN-PITR-35D | DynamoDB `NEXUM_CORE_H08I` con recuperación a un punto en el tiempo (PITR) habilitada y ventana de 35 días | Lectura del Scrum Master 2026-11-28: `ContinuousBackupsStatus=ENABLED`, `PointInTimeRecoveryStatus=ENABLED`, ventana de 35 días. IaC: `infra/terraform/modules/dynamodb/main.tf` declara `point_in_time_recovery { enabled = var.pitr_habilitado }`. La lectura directa `aws dynamodb describe-continuous-backups` está bloqueada por la política local de herramientas (`permission.rejected`), por lo que no se repite. | `VERIFIED_AWS_SM` | Protección de datos — recuperabilidad |
| DYN-DELETION | Protección contra borrado de la tabla | Lectura propia 2026-11-28: `aws dynamodb describe-table --table-name NEXUM_CORE_H08I` → `DeletionProtectionEnabled=true`, `TableStatus=ACTIVE`, `ItemCount=1529`, `TableSizeBytes=668786`, `BillingMode=PAY_PER_REQUEST`. | `VERIFIED_AWS_HOY` | Protección de datos — integridad/disponibilidad |
| DYN-SSE | Cifrado en reposo de DynamoDB | Lectura propia 2026-11-28: `SSEDescription.Status=ENABLED`, `SSEType=KMS`, clave administrada por AWS en la cuenta (`key/65c97fe4-…`). No hay CMK de cliente; no se acredita revocación criptográfica inmediata. | `VERIFIED_AWS_HOY` | Protección de datos — confidencialidad en reposo |
| S3-VERSIONING | Versionado en los tres buckets | Lectura del Scrum Master 2026-11-28: `nexum-h08i-artefactos-713797602090`, `nexum-h08i-secretos-713797602090` y `nexum-h08i-tfstate-713797602090` con versionado `Enabled`. Lectura propia: `aws s3api list-buckets` devuelve exactamente esos tres buckets. No hay object lock ni WORM. | `VERIFIED_AWS_SM` | Protección de datos — recuperabilidad |
| S3-SSE | Cifrado en reposo de los tres buckets | Lectura del Scrum Master 2026-11-28: SSE-S3 `AES256` en los tres buckets. Límite: SSE-S3 no tiene CMK propia ni revocación criptográfica inmediata. | `VERIFIED_AWS_SM` | Protección de datos — confidencialidad en reposo |
| S3-PAB | Bloqueo de acceso público | Lectura del Scrum Master 2026-11-28: las cuatro opciones de Public Access Block en `true` y `IsPublic=false` en los tres buckets. | `VERIFIED_AWS_SM` | Protección de datos — aislamiento/acceso |
| S3-STATE-TLS | Política que deniega transporte sin TLS en el bucket de state | Evidencia del apply del bootstrap (2026-11-10) en `GATE_H08I_BOOTSTRAP_APPLY_REV2.md` e `I-070`: política `DenyInsecureTransport` con `aws:SecureTransport=false`. No se releyó la política en esta sesión. | `VERIFIED_AWS` (apply histórico) | Red/TLS — datos en tránsito |
| REDIS-TLS | TLS en tránsito de ElastiCache | Lectura propia 2026-11-28: `aws elasticache describe-replication-groups` → `TransitEncryptionEnabled=true`; `describe-cache-clusters` → `TLS=true`. Clúster `nexum-h08i-redis-001`, engine `redis` 7.1.0, `cache.t4g.micro`, AZ `us-east-2a`. | `VERIFIED_AWS_HOY` | Protección de datos — datos en tránsito |
| REDIS-AT-REST | Cifrado en reposo de ElastiCache | Lectura propia 2026-11-28: `AtRestEncryptionEnabled=true` en el grupo de replicación y en el clúster. | `VERIFIED_AWS_HOY` | Protección de datos — confidencialidad en reposo |
| REDIS-RBAC | Grupo de usuarios RBAC acoplado al clúster | Lectura propia 2026-11-28: `UserGroups=["nexum-app"]` en el grupo de replicación. El Scrum Master verificó manualmente que el grupo contiene `nexum-app` y el `default` deshabilitado. Detalle y límites en `REDIS_RBAC_2026-11-28.md`. | `VERIFIED_AWS_HOY` (acople) + `VERIFIED_AWS_SM` (usuarios) | Protección de datos — control de acceso |
| REDIS-ACL-EFECTIVA | ACL de comandos aplicada dentro de la VPC | IaC y pruebas: `access_string = "on ~nexum:* -@all +@read +@write +@keyspace +@scripting +@transaction +@connection -keys -scan -randomkey -restore -migrate -sort"` en `infra/terraform/modules/redis/main.tf`; el `default` es `off ~* -@all`. No se ejecutó `ACL LIST`/`ACL WHOAMI` desde una instancia; leer la contraseña está prohibido. | `DESIGN_ONLY` para la aplicación efectiva | Protección de datos — control de acceso (límite declarado) |
| SECRETS-SSES3 | Bundle RFC-004 en bucket privado con SSE-S3, versionado y PAB | Lectura del Scrum Master 2026-11-28 (bucket de secretos). El objeto y sus valores no se leen: la política del bucket lo impide al operador y el proyecto prohíbe exponer secretos. | `VERIFIED_AWS_SM` | Gestión de secretos — confidencialidad |
| SECRETS-ROTACION | Rotación de un bundle v3 con `If-Match`, rollback y compatibilidad de bootstrap | Herramienta local y pruebas: `herramientas/ensayar_rotacion_secretos_h09.py` y `herramientas/tests/test_rotacion_secretos_h09.py`. No se publicó ningún bundle real ni se ejecutó rotación en AWS. | `DESIGN_ONLY` | Gestión de secretos — ciclo de vida |
| BACKUP-RESTORE | Restauración PITR aislada y medición RTO/RPO | Plan y comandos preparados en `DRILL_RESTORE_PITR.md` y `drill_restore_pitr_plan.json`; no ejecutados. `verificar_recuperacion.py` conserva `RTO_RPO_PENDING_HUMAN_APPROVAL`. | `DESIGN_ONLY` | Pruebas/verificación — recuperación |
| EDGE-TLS | HTTPS del borde CloudFront | Lectura del Scrum Master 2026-11-28 y H09-1: CloudFront sirve HTTPS con certificado por defecto; `MinimumProtocolVersion=TLSv1` (H-01). El tramo CloudFront→ALB es HTTP dentro de la red privada y ALB→backend es HTTP:8080. No es TLS extremo a extremo. | `VERIFIED_AWS_PARCIAL` | Red/TLS — parcial, no acredita TLS moderno |
| CI-SUPPLY | CI con 13 checks, acciones fijadas por SHA, SBOM, gitleaks y cobertura | H09-1 y runs de CI de `main`; el workflow `go-backend.yml` fija acciones por SHA y publica SBOM. No es un control AWS. | `VERIFIED_CI` | CI/CD — cadena de suministro |
| GITHUB-GOV | Protección de `main` | Verificación por API en H09-1: `strict=true`, 13 checks, 1 revisor, force-push y borrado deshabilitados, `enforce_admins=false`. | `VERIFIED_GITHUB` | CI/CD — gobierno |
| CD-ASISTIDO | Release asistido con identidad temporal y manifiesto de custodia | Herramienta `herramientas/preparar_release_h09.py` y documento `CD_ASISTIDO_RELEASE_H09.md`; no se publicó S3, no se creó la release `v0.22.0`, no se ejecutó el workflow CD. OIDC sigue bloqueado por SCP. | `DESIGN_ONLY` | CI/CD — release (límite declarado) |

## 3. Familias de acreditación (sin duplicar puntos)

La rúbrica no se convierte en una suma de filas. Cada familia cuenta **una vez** aunque incluya varios servicios.

| Familia | Controles que la componen | Evidencia AWS verificada | Límite que impide declararla completa |
|---|---|---|---|
| Confidencialidad en reposo | DYN-SSE, S3-SSE, REDIS-AT-REST | Sí (DynamoDB/S3/Redis) | Sin CMK de cliente; SSE-S3 y clave administrada no permiten revocación criptográfica inmediata. |
| Recuperabilidad | DYN-PITR-35D, S3-VERSIONING | Sí (PITR y versionado) | El restore real no se ha ejecutado; RTO/RPO siguen `PENDING`. |
| Integridad y control de acceso | DYN-DELETION, S3-PAB, REDIS-RBAC, REDIS-ACL-EFECTIVA | Parcial: deletion protection, PAB, acople RBAC y usuarios | La ACL efectiva dentro de la VPC no se observó; `default` normalizado por AWS no se prueba en runtime. |
| Datos en tránsito | EDGE-TLS, REDIS-TLS, S3-STATE-TLS | Parcial | CloudFront→ALB y ALB→backend son HTTP; CloudFront fija TLSv1 con certificado por defecto. |
| Secretos | SECRETS-SSES3, SECRETS-ROTACION, CI-SUPPLY (gitleaks) | Bucket verificado; rotación solo simulada | No se ejecutó rotación real; el contenido del bundle no se lee. |
| CI/CD y gobierno | CI-SUPPLY, GITHUB-GOV, CD-ASISTIDO | CI y GitHub verificados; CD solo local | Sin OIDC, sin ejecución del workflow CD, sin release `v0.22.0`, sin tag/Release. |

**Conteo conservador:** cuatro familias tienen evidencia AWS directa o del Scrum Master (confidencialidad,
recuperabilidad, integridad/acceso y secretos en reposo); una es parcial (transporte); dos son solo diseño
(rotación real y restore real) y una es parcial (CD). **No se declara 8/9 ni 7/9 por esta matriz.** La nota
la decide el evaluador; este documento solo evita afirmar más de lo observado.

## 4. Lo que no se acredita y por qué

| Control | Estado | Motivo |
|---|---|---|
| TLS 1.2+ en el borde | `NOT_VERIFIED` / limitado | Certificado por defecto de CloudFront impone `TLSv1` (H-01). Requiere dominio propio y certificado ACM. |
| TLS extremo a extremo | `NOT_VERIFIED` | El ALB es interno HTTP:80 y el backend HTTP:8080; el tramo privado no lleva TLS de aplicación. |
| WAF | `NOT_VERIFIED` | CloudFront no tiene WebACL; RFC-006 es una excepción temporal, no un control implementado. |
| Rotación real de secretos | `DESIGN_ONLY` | Solo se ejecutó el ensayo sintético local; no se publicó un bundle v3 ni se hizo refresh. |
| Restore real / RTO / RPO | `DESIGN_ONLY` | El drill está preparado y requiere Gate; no se restauró ninguna tabla. |
| CMK de cliente | `NOT_VERIFIED` | DynamoDB usa clave administrada por AWS; S3 usa SSE-S3; no hay KMS propio en el alcance actual. |
| OIDC / CD automático | `NOT_VERIFIED` | SCP bloquea `iam:CreateOpenIDConnectProvider`; el CD sigue siendo asistido. |
| Aceptación Android | `NOT_VERIFIED` | Fuera del alcance del Backend; no se declara aceptación móvil. |

## 5. Evidencia reproducible

```powershell
# DynamoDB (lectura propia)
aws dynamodb describe-table --table-name NEXUM_CORE_H08I --region us-east-2 --profile nexum `
  --query "Table.{Status:TableStatus,DeletionProtection:DeletionProtectionEnabled,SSE:SSEDescription.Status,SSEType:SSEDescription.SSEType,Size:TableSizeBytes,Items:ItemCount}"

# Redis (lectura propia)
aws elasticache describe-replication-groups --region us-east-2 --profile nexum `
  --query "ReplicationGroups[].{Id:ReplicationGroupId,UserGroups:UserGroupIds,TLS:TransitEncryptionEnabled,AtRest:AtRestEncryptionEnabled,Node:CacheNodeType}"
aws elasticache describe-cache-clusters --region us-east-2 --profile nexum `
  --query "CacheClusters[].{Id:CacheClusterId,Status:CacheClusterStatus,TLS:TransitEncryptionEnabled,AtRest:AtRestEncryptionEnabled,AZ:PreferredAvailabilityZone}"

# CloudWatch (lectura propia)
aws logs describe-log-groups --log-group-name-prefix "/nexum/h08i/backend" `
  --region us-east-2 --profile nexum --query "logGroups[].{Name:logGroupName,Retention:retentionInDays,StoredBytes:storedBytes}"
```

Las lecturas bloqueadas por la política local (`dynamodb describe-continuous-backups`, `dynamodb describe-time-to-live`,
`s3api get-bucket-*`, `elasticache describe-users`, `elasticache describe-user-groups`) se registran como
`BLOCKED_PERMISSION_LOCAL`; no se eluden con otra identidad, región o CLI.

## 6. Conclusión

- Los controles de **cifrado en reposo, PITR, versionado, bloqueo público, protección de borrado y RBAC
  acoplado** tienen evidencia AWS directa o del Scrum Master.
- Los controles de **TLS moderno, WAF, rotación real, restore real y CD automático** no están acreditados y
  se mantienen como límites, no como puntos ganados.
- Esta matriz no modifica `memoria.md`, `ESTADO_Y_GATES.md`, OpenAPI, Terraform ni AWS.
