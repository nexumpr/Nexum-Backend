# Q31 — E3 frente C: S3 de mínimo privilegio, secuencia de promoción y permisos de Auto Scaling del CD

| Campo | Valor |
|---|---|
| Estado | **PROPUESTA documental**. Nada aplicado: ni rol productivo de despliegue, ni bucket policy, ni permisos del runtime, ni cambio en el ASG. `CD_HABILITADO=false` |
| Q31 | **PARTIAL** (el CD nunca se ha ejecutado) |
| Política propuesta | `sdd/_control/H09/POLITICA_IAM_CD_PRODUCTIVO_PROPUESTA.json` (variante **R**, 10 statements; sin `UpdateAutoScalingGroup`) |
| Referencias oficiales leídas (2026-12-02) | `API_GetObjectAttributes`, «Enforce conditional writes on Amazon S3 buckets», Service Authorization Reference de Auto Scaling, `API_StartInstanceRefresh`, `API_DesiredConfiguration`, `API_LaunchTemplateSpecification`, `API_RollbackInstanceRefresh`, `API_CancelInstanceRefresh` |

Tres niveles de evidencia, que no se mezclan: **(a) simulación IAM** (`simulate-custom-policy`, solo lectura), **(b) validación local** (pruebas del repositorio, JSON válido) y **(c) autorización efectiva en AWS** (`NOT_RUN`: nada se ha aplicado).

## 1. Hecho que condiciona el diseño

La bucket policy actual (`modules/artefactos/main.tf`) deniega todo lo que no sea el rol runtime o el publicador: solo el publicador escribe en `releases/*` con SSE AES256; solo el runtime lee; `ListBucket` solo para el gestor IaC; sin versiones ni multipart. El rol del CD hoy **no puede publicar ni verificar**. `herramientas/publicar_s3_reanudable.py` (PR #218) usa `put-object --if-none-match "*"` con `--checksum-sha256` y SSE, `get-object-attributes --object-attributes Checksum` y `list-objects-v2`; sin permisos falla cerrado (`VERIFICACION_DENEGADA`, `LISTADO_NO_AUTORIZADO`), nunca equivale a «no existe» ni a «coincide».

## 2. S3 de mínimo privilegio (C1)

### 2.1 Lectura/verificación: `s3:GetObject` **y** `s3:GetObjectAttributes`

Según la documentación de `GetObjectAttributes`, sin `versionId` la operación exige **ambos** permisos (`s3:GetObject` y `s3:GetObjectAttributes`); con `versionId` exigiría `s3:GetObjectVersion` y `s3:GetObjectVersionAttributes`, que **no** se conceden. `s3:ListBucket` no es requisito de la operación: solo cambia el error de un objeto ausente (404 con `ListBucket`; 403 sin él). Con SSE-S3 no hacen falta permisos KMS.

### 2.2 Inmutabilidad exigida por AWS: `s3:if-none-match`

La documentación «Enforce conditional writes» confirma las claves de condición `s3:if-none-match` y `s3:if-match` en bucket policies (corrige el estado `NOT_VERIFIED` de la versión anterior). Se exige en **dos capas**:

| Capa | Statement |
|---|---|
| Identity policy del rol CD | `Allow s3:PutObject` en `…/releases/*` con `StringEquals s3:x-amz-server-side-encryption=AES256` **y** `Null s3:if-none-match=false` |
| Bucket policy (futuro Gate) | `Deny s3:PutObject` al principal CD en `…/*` con `Null s3:if-none-match=true`; `Allow` equivalente al de la identity policy solo en `releases/*`; el ARN del rol CD se **añade** a las excepciones de `DenegarAPrincipalsNoAutorizados` y `DenegarEscrituraFueraDelPrefijo` solo para esas acciones y el prefijo, sin tocar `agents/` |

Así la sobrescritura queda impedida por AWS aunque el cliente falle. Notas de la documentación: `CompleteMultipartUpload` exige la cabecera pero el JSON de ejemplo solo lista `s3:PutObject`, y `CreateMultipartUpload`/`UploadPart` no aceptan cabeceras condicionales; el CD usa `put-object` simple y **no** se le concede multipart, por lo que esa discrepancia no le aplica. `CopyObject` sin cabeceras condicionales fallaría con 403 (no se usa). La clave `s3:x-amz-checksum-algorithm` **no** se usa como condición (con ella el simulador denegó una petición válida); la exigencia de SHA-256 queda en el cliente (`--checksum-sha256`, que S3 verifica al recibir) y en la verificación posterior con `get-object-attributes`. SSE-S3, SHA-256 y reanudación segura se conservan: ante `412` el objeto existe y se verifica por checksum; ante `403` de lectura se falla cerrado.

### 2.3 Listado y resto

`s3:ListBucket` solo sobre el bucket con `StringLike s3:prefix = releases/*` (necesario para distinguir «ausente» de «sin permiso» al reanudar). Sin `DeleteObject*`, `GetObjectVersion*`, `ListBucketVersions`, multipart, ACL, tagging ni políticas del bucket; los `Deny` existentes de borrado se extienden al rol CD.

### 2.4 Confidencialidad de `releases/*` (evidencia existente)

Evidencia de código (no del contenido real del bucket): (i) el **bundle de secretos vive en otro bucket** (`aws_s3_bucket.secretos`, `modules/secretos`), con su propio prefijo y solo el runtime como lector; (ii) en el bucket de artefactos cada release contiene exactamente dos objetos, binario ARM64 y unidad systemd (`ARTEFACTOS_RELEASE.md`); (iii) `publicar_s3_reanudable.py` solo acepta claves `releases/…` con patrón restringido y el CD publica el binario atestado y la unidad; (iv) el módulo describe el publicador como CI que sube «binarios y SBOM»; el repositorio es público y el binario se compila a partir de él; los tfvars, el state y la custodia nunca se suben a ese bucket (state remoto en otro bucket). **Listado real (lectura B del administrador, 2026-12-02):** las claves de `releases/` corresponden exclusivamente a `nexum-backend-linux-arm64` y `nexum-backend.service`, incluida una unidad histórica bajo `releases/units/`; no aparecen nombres de tfvars, state, bundles de secretos ni credenciales. Esto acredita los **nombres** de las claves actuales, **no su contenido** (`NOT_VERIFIED`); por ello los permisos del CD se restringen a los patrones de objeto necesarios (binario y unidad de cada release), no a `releases/*` genérico, cuando se implemente la bucket policy.
**Consecuencia: la lectura de `releases/*` por el CD queda PENDIENTE DE AUTORIZACIÓN.** Condición previa del Gate de bucket policy: lectura B ejecutada por el administrador, `aws s3api list-objects-v2 --bucket <artefactos> --prefix releases/ --query 'Contents[].Key'` (solo nombres de clave, sin descargar), y confirmación de que contiene únicamente `nexum-backend-linux-arm64`, `nexum-backend.service` (y SBOM si existiera). Sin esa verificación y su aprobación, el CD no recibe `GetObject`/`GetObjectAttributes` y la reanudación sigue siendo asistida.
**Lectura B realizada (listado por el propietario, 2026-12-02):** bajo `releases/` constan las claves `nexum-backend-linux-arm64`, `nexum-backend.service` y una unidad histórica bajo `releases/units/`. Acredita **nombres, no contenido**; la unidad histórica queda fuera del patrón de dos objetos por release y debe tratarse en el Gate de bucket policy (no se concede lectura de `releases/units/*` al CD). La aprobación sigue pendiente.

## 3. Secuencia de promoción y bloqueo SSM (C2) — híbrida, no integral

Hechos del PR #218 que condicionan el diseño (probados en `test_cd_e3_hardening.py`): mientras el bloqueo está `ACTIVA` con titular CD, el apply asistido **no** puede ejecutarse (solo el titular asistido con su `-IdBloqueo`, nunca un run de CD) y `RECONCILIACION_PENDIENTE` bloquea incluso al titular; `plan`, lecturas y recuperación no se bloquean. `-RecuperacionAutorizada` es para recuperación, **no** para promociones normales. Por eso **no se necesita ni se propone ningún apply durante el bloqueo del CD**:

| # | Fase | Quién | Bloqueo | Qué ocurre |
|---|---|---|---|---|
| P0 | Build/atestación del release (CI) | automática (ya existe) | — | artefacto y atestación SLSA |
| P1 | **Preparación Terraform previa** | **asistida** (propietario, Gate, wrapper) | sin bloqueo | un único apply: ARN exactos del release en el runtime (se conservan `release_previo` y anteriores), **nueva versión N+1 del Launch Template con `asg_launch_template_version=N`** (el ASG no cambia, sin refresh implícito) y, una sola vez, `max_size` del ASG (ver 4). Terraform sigue siendo la fuente de verdad |
| P2 | Aprobación del environment | **asistida** (nexumpr, UI) | — | aprobación humana unipersonal |
| P3 | Adquirir bloqueo, preflight, atestación, verificar que la LT N+1 corresponde al release | automática | adquiere (CD) | falla cerrado ante discrepancia |
| P4 | Publicar y verificar en S3 | automática (**pendiente de Gate de bucket policy**; hasta entonces asistida) | CD | `put-object` condicional + `get-object-attributes` |
| P5 | `StartInstanceRefresh` con `DesiredConfiguration` (LT N+1), checkpoints 50/100, sondeo sostenido | automática | CD | el ASG pasa a N+1 al terminar con éxito (ver 4) |
| P6 | Verificación y `RECONCILIACION_PENDIENTE` | automática | CD→pendiente | solo registra el pin N+1 pendiente |
| P7 | **Reconciliación** | **asistida** (propietario) | pendiente | actualizar `asg_launch_template_version=N+1` en la custodia, `plan` → `No changes`, `verificar_reconciliacion_iac.py`, `liberar` (no hay apply) |

**Alternativas evaluadas.** (i) Apply *dentro* de la misma promoción con transición `ACTIVA→ASISTIDA`: requiere cambiar el modelo de titularidad del PR #218 y abre una ventana de bloqueo compartido; descartada. (ii) Liberar el bloqueo entre fases: permitiría una promoción concurrente incompatible; descartada. (iii) `RecuperacionAutorizada` como atajo: prohibido para promociones normales. Elegida: **preparación previa asistida (P1) + CD sin apply**.

**Cancelar / recuperar / reconciliar sin terceros.** Antes de P3 basta no lanzar el CD (la LT N+1 y los ARN adicionales son inertes y compatibles con el estado actual; se conservan para el siguiente intento o se limpian en un apply posterior). Tras P3 el propietario usa lo ya implementado: `estado`, `decidir_recuperacion.py`, `cancel-instance-refresh` solo de un refresh registrado, `forzar`/`liberar` con su perfil (único con `ssm:DeleteParameter`), y la reconciliación de P7; v0.23.0 sigue rechazado como destino. Todo con aprobación unipersonal de nexumpr y sin LizPerz ni otros colaboradores. Si GitHub Actions falla, el procedimiento asistido completo sigue disponible. Sin drift permanente: tras P7 el pin coincide con el ASG real.

## 4. Permisos de Auto Scaling (C3)

**Hallazgo.** `UpdateAutoScalingGroup` permite modificar muchos atributos y la referencia de autorización solo ofrece las claves `autoscaling:MaxSize`, `MinSize`, `LaunchTemplateVersionSpecified`, `LaunchConfigurationName`, `ImageId`, `InstanceTypes`, `VPCZoneIdentifiers`, `TargetCapacityTypes`, `CapacityReservation*` y etiquetas. **No hay claves** para `DesiredCapacity` ni `HealthCheckType` (ni grace period, termination policies, protección de scale-in, etc.). Además `…IfExists` deja pasar una petición que omite la clave, y `LaunchTemplateVersionSpecified` no restringe *qué* plantilla. Facultades residuales reales de la variante «con permiso»: cambiar capacidad deseada (hasta `max_size`), tipo/periodo de health check, políticas de terminación, protección de scale-in, subredes/zonas (con clave `VPCZoneIdentifiers` podría acotarse pero con el riesgo de operador), y apuntar el ASG a otra versión de la plantilla del backend.

**Decisión recomendada — variante R: retirar `UpdateAutoScalingGroup` del rol CD.**
- *Versión del LT*: `StartInstanceRefresh` admite `DesiredConfiguration.LaunchTemplate` (`LaunchTemplateId` o `Name` + `Version` numérica) y, según la documentación, al terminar con éxito el ASG adopta esa configuración. Su único permiso adicional útil está ya acotado por el ARN del ASG (claves de condición solo `ImageId`, `TargetCapacityTypes`, etiquetas).
- *Capacidad transitoria*: `max_size` pasa a gestionarse en Terraform (3 de forma permanente; `min=desired=2`, sin políticas de escalado, coste 0 mientras no se escale). **Cambia el invariante «ASG 2/2/2» a 2/2/3**: requiere Gate propio y aceptación expresa del propietario; no se aplica ahora.
- Qué cambia en el workflow (**fuera de alcance de este PR**): se eliminan las fases `ASG_MAX3`/`ASG_LT_APLICADA` y el `update-auto-scaling-group`; `start-instance-refresh --desired-configuration`; el rollback usa `cancel-instance-refresh` y `RollbackInstanceRefresh`. **Pendientes de verificar antes de implementar:** (a) la acción IAM exacta de `RollbackInstanceRefresh` no consta en la referencia leída (hoy no se concede), (b) el rollback no es posible con versión `$Latest`/`$Default` (el ASG usa versión numérica fija: ya es así), (c) comportamiento real del ASG si el refresh falla o se cancela (la documentación no lo detalla sin AutoRollback), (d) ejercitarlo en un Gate de prueba. Hasta entonces el CD sigue deshabilitado.

**Variante A (solo si el propietario rechaza R).** Conservar `UpdateAutoScalingGroup` en el ARN del ASG con `MaxSize ≤ 3`, `MinSize ≥ 2` y `LaunchTemplateVersionSpecified` (todas `IfExists`) y documentar las facultades residuales anteriores. Controles compensatorios: alarmas de capacidad/health, comprobación de `DescribeAutoScalingGroups` antes y después, `RunInstances`/`PassRole` acotados a la LT del backend, rol CD solo asumible desde el environment con aprobación de nexumpr, y reconciliación obligatoria. No se concede nada más amplio.

## 5. Simulaciones y validaciones

- **Reutilizadas** (versión anterior de la propuesta): cómputo/SSM 49/49 y S3 24 casos. Las 49 correspondían a la variante con `UpdateAutoScalingGroup`; los casos afectados se re-ejecutaron abajo.
- **Nuevas (simulación IAM, 30 casos, 0 fallos)** sobre la propuesta R: `GetObject` y `GetObjectAttributes` permitidos en `releases/*` y denegados en `agents/` y otras raíces; `GetObjectVersionAttributes`/`GetObjectVersion` denegados; `PutObject` solo con SSE y `s3:if-none-match` presente (denegado sin precondición, sin SSE, sin condiciones y fuera de `releases/`); `DeleteObject`/`DeleteObjectVersion` denegados; `ListBucket` solo con prefijo `releases/*` (denegado fuera del prefijo y con condición ausente); `UpdateAutoScalingGroup` y `SetDesiredCapacity` denegados (con y sin condición, ASG propio y ajeno); `StartInstanceRefresh`/`CancelInstanceRefresh` permitidos solo en el ASG del backend; `RollbackInstanceRefresh` no concedido; lecturas con región; SSM `Get/Put` permitidos y `Delete` denegado.
- **Bucket policy (simulación con `ResourcePolicy`, 3 casos, 0 fallos)**: el `Deny` por `Null s3:if-none-match=true` deniega explícitamente la escritura sin precondición y el `Allow` condicional pasa. Prueba solo los statements nuevos **aislados**; **no** acredita la interacción con los `Deny` existentes de la bucket policy.
- **Validación local**: 217 pruebas de bloqueo/apply/reconciliación (`test_cd_e3_hardening`, `test_procedimiento_apply_h09`, `test_nexum_apply`) en OK; confirman que no se necesita apply durante el bloqueo del CD.
- **No acreditado**: autorización efectiva en AWS, comportamiento de `RollbackInstanceRefresh`, escritura condicional real con `put-object` (`NOT_RUN`).

## 6. Escáner IaC (`Resource "*"`)

Las lecturas (`DescribeAutoScalingGroups`, `DescribeInstanceRefreshes`, `DescribeLaunchTemplateVersions`, `DescribeInstanceAttribute`, `DescribeTargetHealth`) no admiten autorización por recurso y requieren `Resource "*"` con `aws:RequestedRegion=us-east-2`. Antes del PR productivo cada una necesita una excepción **propia** de `verificar_iac_devsecops.py` (archivo y recurso exactos, acción exacta, condición, sin claves duplicadas, pruebas positivas y negativas) o un statement único auditado. No se amplía la excepción del rol OIDC de lectura ni se desactiva `IAM_WILDCARD`.

## 7. Pendiente (nada ejecutado)

1. Verificación de contenido de `releases/` (lectura B del administrador) y autorización de la lectura por el CD.
2. Decisión del propietario sobre la variante R (ASG 2/2/3 permanente) o A.
3. Gates independientes y en este orden: bucket policy; rol productivo (plan binario + SHA-256 + JSON + allowlist + wrapper; antes, excepciones del escáner); cambio del ASG; PR del workflow adaptado a R.
4. Hasta entonces `CD_HABILITADO=false` y el procedimiento asistido sigue siendo la vía operativa; aprobación humana unipersonal de `nexumpr`, sin dependencia de terceros.
