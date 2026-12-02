# Q31 — E3 frente C: S3 de mínimo privilegio y compatibilidad runtime/Terraform del CD

| Campo | Valor |
|---|---|
| Estado | **PROPUESTA documental**. Nada aplicado: ni rol productivo de despliegue, ni bucket policy, ni permisos del runtime. `CD_HABILITADO=false` |
| Q31 | **PARTIAL** (sin ejecución real del CD) |
| Evidencia | Simulación IAM de solo lectura (`simulate-custom-policy`, 2026-12-02): compute/SSM 49 casos, 0 fallos; S3 24 casos (ver 4). La simulación **no acredita permisos efectivos**. |
| Política propuesta | `sdd/_control/H09/POLITICA_IAM_CD_PRODUCTIVO_PROPUESTA.json` (11 statements, 2 920 caracteres compactos) |

## 1. Hecho que condiciona el diseño

La bucket policy actual del bucket de artefactos (`modules/artefactos/main.tf`) deniega todo lo que no sea el rol runtime o el publicador: solo el publicador puede `PutObject` en `releases/*` con SSE AES256; nadie salvo el runtime puede `GetObject`; `ListBucket` solo para el gestor IaC; sin versiones ni multipart. Con ella el rol del CD **no puede publicar ni verificar** nada. `herramientas/publicar_s3_reanudable.py` (ya fusionado) usa `put-object --if-none-match "*"` con `--checksum-sha256`, `get-object-attributes --object-attributes Checksum` y `list-objects-v2`; sin permisos falla cerrado (`VERIFICACION_DENEGADA`, `LISTADO_NO_AUTORIZADO`), nunca equivale a «no existe» ni a «coincide».

## 2. Decisión C1 (propuesta) — qué permitir y dónde

No se modifica ningún rol existente ni se usa `sts:AssumeRole` sobre el publicador. Se **amplía la bucket policy** (Gate específico, Terraform por wrapper) para que el rol del CD sea un tercer principal acotado:

| Capacidad | Identity policy del rol CD | Bucket policy (cambio futuro) |
|---|---|---|
| Publicar inmutable | `s3:PutObject` en `…/releases/*`, condición `s3:x-amz-server-side-encryption=AES256` | Añadir el ARN del rol CD a la excepción de `PermitirPublicacionAlPublicador`/`DenegarEscrituraFueraDelPrefijo`, solo `releases/`, SSE AES256. **Denegar** `PutObject` al CD sin `s3:if-none-match` (**NOT_VERIFIED**: confirmar en la documentación oficial que la clave de condición está soportada en bucket policy antes de implementar; si no, la no-sobrescritura queda en el cliente y en el versionado del bucket) |
| Verificar SHA-256 | `s3:GetObject` en `…/releases/*` (único modo de `get-object-attributes`; no existe permiso solo-atributos) | Excepción de lectura del CD **solo** en `releases/*`; `agents/*` y todo lo demás sigue denegado |
| Reanudar | `s3:ListBucket` en el bucket con `StringLike s3:prefix = releases/*` | Excepción de listado condicionada al prefijo; **sin** `ListBucket` general ni versiones ni multipart |
| Denegado | Sin `DeleteObject*`, `PutObject{Acl,Tagging}`, `GetObjectVersion`, `ListBucketVersions`, `AbortMultipartUpload`, políticas del bucket | Los Deny actuales a borrado se mantienen y se extienden al rol CD |

Límites declarados:
- **El rol CD podrá leer `releases/*`** (separación publicador/lector parcialmente relajada solo para ese prefijo). Los artefactos provienen de un repositorio público (binario y unidad systemd); el propietario debe confirmar que el bundle de `releases/` no contiene secretos antes del Gate. Alternativa descartada: verificar con el rol runtime (imposible desde el CD sin asumirlo).
- `s3:x-amz-checksum-algorithm` **no** es una condición IAM utilizable en la simulación (la regla con esa clave denegó una petición válida); la exigencia de SHA-256 queda en el cliente (`--checksum-sha256`, que S3 verifica al recibir el objeto) y en la verificación posterior por `get-object-attributes`. No se sustituye por ETag, nombre ni tamaño.
- Sin `ListBucket` el `get-object-attributes` de una clave ausente responde 403; por eso se concede el listado acotado a `releases/*`. Si el propietario prefiere no concederlo, la reanudación queda fail-closed (requiere procedimiento asistido).
- Los Gates requeridos son independientes: (a) bucket policy, (b) rol productivo, (c) permisos del runtime.

## 3. Decisión C2 (propuesta) — runtime, Launch Template y Terraform

- El rol runtime sigue leyendo **ARN exactos** de objetos (`artefactos_runtime_object_arns` en `envs/h08i/main.tf`; `checks.tf` exige que la release objetivo esté en la lista). No se ensancha a `releases/*`.
- El CD **no crea versiones de Launch Template ni modifica Terraform**. Secuencia de una promoción: (1) CD publica y verifica en S3; (2) el propietario aplica Terraform por wrapper (nueva release en la lista de ARN del runtime y nueva versión del LT) — estado de reconciliación pendiente bloquea nuevos applies/promociones; (3) el CD aplica `UpdateAutoScalingGroup` a la versión de LT ya creada y lanza el Instance Refresh.
- Rollback/recuperación: la lista de ARN del runtime conserva `release_previo` (y la anterior de recuperación) para que instancias nuevas o reemplazadas sigan descargando sus artefactos; `v0.23.0` no es destino automático.
- Un único escritor de Terraform (wrapper del propietario); el CD no usa `terraform`; sin drift permanente porque las versiones de LT y las ARN las gestiona Terraform.
- `UpdateAutoScalingGroup` permite cambiar varios atributos: el permiso queda acotado por el ARN del ASG y por condiciones `MaxSize≤3`, `MinSize≥2` y versión de LT especificada (`IfExists`); no se confía en denegar `SetDesiredCapacity`. **Pendiente de verificación real** (simulador ≠ efectivo): si una clave de condición no viaja en una petición concreta, `…IfExists` la deja pasar; el ASG sigue limitado por el ARN.

## 4. Simulación S3 (24 casos)

Permitidos (3): `PutObject` con SSE AES256 y `releases/*`, `GetObject` en `releases/*`, `ListBucket` con prefijo `releases/*`.
Denegados (20 de 21 esperados; el restante es el caso por diseño descrito al final): sin SSE, SSE `aws:kms`, `agents/`, otra raíz, `GetObject` fuera de `releases/`, Delete/DeleteVersion/GetObjectVersion/Acl/Tagging, `ListBucket` sin prefijo o con `agents/`, `ListBucketVersions`, multipart, políticas/lifecycle/versionado del bucket. El caso «`PutObject` con SSE pero sin checksum» devuelve *allowed* por diseño (ver límite sobre `s3:x-amz-checksum-algorithm`).

## 5. Escáner IaC (excepciones `Resource "*"`)

Las lecturas de la política productiva (`DescribeAutoScalingGroups`, `DescribeInstanceRefreshes`, `DescribeLaunchTemplateVersions`, `DescribeInstanceAttribute`, `DescribeTargetHealth`) no admiten autorización a nivel de recurso y requieren `Resource "*"` con `aws:RequestedRegion=us-east-2`. Cada una necesitará, antes del PR productivo, una excepción **propia** de `verificar_iac_devsecops.py` (archivo y recurso exactos, acción exacta, condición, sin claves duplicadas, pruebas positivas y negativas) o su separación en un statement único auditado. No se amplía la excepción del rol OIDC de lectura ni se desactiva `IAM_WILDCARD`.

## 6. Pendiente / próximo Gate (no ejecutado)

1. Gate del rol productivo (`nexum-h08i-github-cd-deploy`): plan binario + SHA-256 + JSON del mismo plan + allowlist exacta + wrapper; requiere primero cerrar la excepción del escáner (5).
2. Gate de bucket policy (2) y, si procede, de permisos del runtime (3).
3. Hasta entonces `CD_HABILITADO=false` y el procedimiento asistido sigue siendo la vía operativa; aprobación humana unipersonal de `nexumpr`, sin dependencia de terceros.
