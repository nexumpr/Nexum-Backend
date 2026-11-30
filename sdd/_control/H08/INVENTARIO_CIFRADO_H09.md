# Inventario de cifrado efectivo (H09)

| Campo | Valor |
|---|---|
| Documento | `sdd/_control/H08/INVENTARIO_CIFRADO_H09.md` |
| Fecha | 2026-11-30 |
| Base | `origin/main` `b576029d508af5ab54d3d65f9dc05632e0bbe81a` |
| Alcance | Inventario **declarativo** del cifrado en reposo y en tránsito, y propuesta de mejoras in-place |
| Límite | No se ejecutó `aws`, ni `terraform plan/apply`, ni `kms describe-key`, ni `s3api get-bucket-encryption`. Ninguna fila se apoya en una lectura cloud de esta unidad |

## 1. Método y vocabulario

Fuentes usadas, por orden de autoridad:

1. **Código Terraform** del repositorio (declara la configuración que Terraform aplica y reconcilia).
2. **Estado y documentos de control ya versionados** (`MATRIZ_RECURSOS_STATE.md`, RFC-004, Gate I-070), que registran
   evidencias de applies anteriores.
3. **Nada más.** No hay lectura AWS en esta unidad: la sesión está expirada y el alcance prohíbe mutaciones y
   consultas.

| Término | Significado exacto en este documento |
|---|---|
| **AWS-owned** | Clave que el servicio gestiona por completo y no aparece en KMS de la cuenta (p. ej. cifrado por defecto de CloudWatch Logs, claves internas de S3 para SSE-S3) |
| **AWS-managed** | Clave de KMS con alias `aws/<servicio>`, visible en la cuenta, rotada y administrada por AWS; no se controla su política |
| **SSE-S3** | Cifrado de S3 con claves gestionadas por S3 (AES256), sin KMS |
| **SSE-KMS / CMK** | Cifrado con una clave de KMS de la cuenta (cliente o `aws/*`) |
| **CMK propia** | Clave de KMS creada por el proyecto, con política y rotación propias |

La columna **Evidencia** distingue siempre `Terraform` (declarado en código), `Estado documentado` (registro previo
de un apply) y `Lectura AWS` (no ejecutada aquí).

## 2. Inventario

| # | Recurso | Cifrado en reposo | Clave | Cifrado en tránsito | Fuente exacta | Evidencia |
|---|---|---|---|---|---|---|
| 1 | DynamoDB `NEXUM_CORE_<ENV>` | SSE habilitado con **AWS-managed** `aws/dynamodb` (sin `kms_key_arn`) | AWS-managed | HTTPS del SDK + gateway endpoint privado; sin acceso público | `infra/terraform/modules/dynamodb/main.tf`, bloque `server_side_encryption { enabled = true }` | Terraform + Estado documentado (I-040) |
| 2 | ElastiCache Redis OSS | `at_rest_encryption_enabled = true` con **AWS-managed** `aws/elasticache` (sin `kms_key_id`) | AWS-managed | **TLS** obligatorio (`transit_encryption_enabled = true`), RBAC con `default` deshabilitado, SG privado | `infra/terraform/modules/redis/main.tf` (`at_rest_encryption_enabled`, `transit_encryption_enabled`, `user_group_ids`) | Terraform |
| 3 | EBS raíz de las 2 EC2 | `encrypted = true`, gp3, sin `kms_key_id` → **AWS-managed** `aws/ebs` | AWS-managed | No aplica (volumen adjunto); acceso a la instancia sin SSH ni IPv4 pública | `infra/terraform/modules/computo/main.tf`, bloque `ebs { volume_type = "gp3"; encrypted = true }` | Terraform |
| 4 | S3 de **secretos** (bundle RFC-004) | **SSE-S3** `AES256`, `bucket_key_enabled = false` | S3 | Política que deniega `s3:*` sin TLS; PAB 4/4; `BucketOwnerEnforced`; versionado | `infra/terraform/modules/secretos/main.tf` (`aws_s3_bucket_server_side_encryption_configuration`) | Terraform + Estado documentado (versiones `jy7ZFS…`, `8AbmzG…` citadas en `memoria.md`) |
| 5 | S3 del **state** de Terraform | **SSE-S3** `AES256`, `bucket_key_enabled = false` | S3 | Política `DenyInsecureTransport`; PAB 4/4; versionado; `use_lockfile` | `infra/terraform/bootstrap/main.tf` (`aws_s3_bucket_server_side_encryption_configuration "state"`) | Terraform + Estado documentado (Gate I-070) |
| 6 | S3 de **artefactos** (binarios y SBOM) | **SSE-S3** `AES256`, `bucket_key_enabled = false` | S3 | Política que deniega sin TLS; PAB 4/4; versionado | `infra/terraform/modules/artefactos/main.tf` (`aws_s3_bucket_server_side_encryption_configuration "artefactos"`) | Terraform + Estado documentado (publicaciones E003–E006) |
| 7 | CloudWatch Logs `/nexum/<entorno>/backend` | Sin `kms_key_id` → cifrado **gestionado por el servicio** (AWS-owned) | AWS-owned | HTTPS del agente y del endpoint de logs | `infra/terraform/modules/observabilidad/main.tf`, `aws_cloudwatch_log_group "backend"` (solo `name`, `retention_in_days`, `tags`) | Terraform |

### 2.1 Lo que sí tiene CMK propia (y lo que no)

Existe **una** CMK creada por el proyecto: `aws_kms_key.alertas` en `modules/observabilidad`, con alias
`alias/<proyecto>-<entorno>-alertas`, usada **solo** para cifrar el topic SNS de alarmas (RFC-007). Su política se
limitó a `kms:GenerateDataKey*` + `kms:Decrypt` para CloudWatch (corregido el 2026-11-30). **No** cifra DynamoDB,
Redis, EBS, S3 ni el log group: no se debe deducir del nombre «alertas» que cubra datos.

### 2.2 Observaciones que el inventario deja explícitas

- Los tres buckets usan **SSE-S3**, no SSE-KMS: así lo decidieron RFC-004 (secretos), el Gate I-070 (state) y la
  excepción de Trivy de artefactos, todas por el coste fijo de una CMK. El límite declarado es la **ausencia de
  revocación criptográfica inmediata**.
- El cifrado de S3 **no cubre** lo que ya está escrito fuera de S3: el state en disco, las copias de custodia y los
  `tfplan` contienen valores sensibles y se protegen por ACL/DPAPI, no por KMS.
- El tránsito **extremo a extremo** no está cerrado: CloudFront termina HTTPS y el tramo CloudFront → VPC Origin →
  ALB es HTTP privado (D2/RFC-005, hallazgo H-01). Este documento no lo cuenta como cifrado en tránsito completo.
- DynamoDB PITR y los backups heredan la clave de la tabla; no se crea ninguna copia con cifrado distinto.
- El cifrado en tránsito de Redis y el RBAC están **declarados y validados** por `terraform validate` y por pruebas
  estáticas, no verificados contra el servicio en esta unidad.

## 3. Mejoras propuestas (solo in-place, ninguna aplicada)

Ninguna se aplica por defecto en esta unidad. La columna **In-place** distingue la modificación que Terraform puede
hacer sin reemplazar el recurso de la que obliga a crear otro.

| # | Destino | Mecanismo | ¿In-place? | Coste hasta 18-dic | Permisos KMS necesarios | Riesgo de pérdida de acceso | Rollback | Recomendación |
|---|---|---|---|---|---|---|---|---|
| M1 | DynamoDB `NEXUM_CORE` | `kms_key_arn` de una CMK propia | **Sí** (`UpdateTable`, sin reemplazo) | CMK: **NOT_VERIFIED** (precio de KMS no está en `precios_us-east-2.json`) | `kms:Decrypt` y `kms:GenerateDataKey*` para el rol runtime; `dynamodb.amazonaws.com` en la política de la clave | Alto: clave deshabilitada o política incompleta deja la tabla **ilegible** para las EC2 | Volver a la clave AWS-managed (cambio documentado por AWS en ambos sentidos; no verificado aquí) | **Diferida**: exige precio de KMS verificado y Gate de datos |
| M2 | ElastiCache Redis | `kms_key_id` de una CMK | **No**: es ForceNew → **recrea** el grupo y cambia el endpoint | — | — | — | — | **Rechazada**: contradice «sin recrear el clúster». La prueba `test_atributos_forcenew_no_dependen_de_la_ha` protege esta decisión |
| M3 | EBS de las EC2 | `kms_key_id` en el bloque `ebs` del Launch Template | **No para los volúmenes existentes**: solo cifra volúmenes nuevos; exige `instance_refresh` | CMK: **NOT_VERIFIED** | `kms:CreateGrant`/`Decrypt` para EC2 y para el rol que describe el volumen | Medio: un refresh sin clave válida deja instancias que no arrancan | Relanzar con el Launch Template anterior (volúmenes antiguos intactos) | **Diferida** a una ventana con Gate de despliegue |
| M4 | S3 de secretos / state / artefactos | `sse_algorithm = "aws:kms"` + `kms_master_key_id`, `bucket_key_enabled = true` | **Sí** en la configuración del bucket | CMK + peticiones KMS: **NOT_VERIFIED** | S3 (`kms:GenerateDataKey`, `kms:Decrypt`) y **cada lector** (`kms:Decrypt`): runtime y operador | **Alto en secretos**: si el runtime no descifra, el bootstrap falla cerrado y el ASG reemplaza instancias en bucle | Revertir la configuración por defecto; los objetos ya escritos conservan su cifrado, no se pierden | **No aplicar en secreto/state** sin un Gate que pruebe el descifrado del runtime; artefactos es el candidato de menor riesgo |
| M5 | CloudWatch Logs | `kms_key_id` en el log group | **Sí** (asociación de clave; afecta a datos nuevos) | CMK + peticiones: **NOT_VERIFIED** | `logs.<region>.amazonaws.com` con `Encrypt`/`Decrypt`/`GenerateDataKey*`; lectores con `kms:Decrypt` | Medio: política incorrecta **detiene la ingesta** (se pierde observabilidad, no datos de negocio) | Quitar la asociación y volver al cifrado del servicio | **Candidata** cuando exista precio de KMS verificado |

### 3.1 Reglas que se mantienen

- Ninguna mejora se aplica en esta unidad: el módulo no cambia `kms_key_id`, ni el algoritmo SSE de los buckets, ni el
  log group. Las pruebas estáticas verifican esa ausencia como parte del contrato.
- Una CMK sin precio verificado **no entra** en ningún total FinOps: se marca `NOT_VERIFIED` y no se suma.
- Cambiar la clave de un recurso con datos no se considera «in-place sin riesgo»: siempre se documenta el modo de
  pérdida de acceso y el rollback antes de pedir Gate.

## 4. Lo que este inventario NO afirma

| Afirmación | Estado |
|---|---|
| Que AWS devuelva hoy exactamente estas configuraciones | `AWS_NOT_RUN`: no se ejecutó `aws`, ni `plan`, ni `describe-*` |
| Que el cifrado en tránsito sea extremo a extremo | **No**: H-01 sigue abierto (CloudFront → ALB en HTTP privado) |
| Que exista rotación automática de las claves de S3 | **No** para SSE-S3; la rotación de secretos es operativa (nueva versión + refresh) |
| Que una CMK esté disponible o sea viable económicamente | `NOT_VERIFIED`: el precio de KMS no está en el catálogo del repositorio |
| Que las copias de custodia y los `tfplan` estén cifrados con KMS | **No**: se protegen con ACL de Windows/DPAPI, fuera de AWS |
