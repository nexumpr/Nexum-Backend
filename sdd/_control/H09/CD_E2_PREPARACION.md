# Q31 — Etapa E2: CD como capacidad adicional, con autonomía del propietario (preparación local)

| Campo | Valor |
|---|---|
| Documento | `sdd/_control/H09/CD_E2_PREPARACION.md` |
| Fecha | 2026-12-02 |
| Estado de Q31 | **PARTIAL** (no se declara PASS: el CD no se ha ejecutado) |
| `CD_HABILITADO` | `false` (sin cambios) |
| Alcance de E2 | workflows de CD y de prueba OIDC, herramientas de validación, pruebas, documentación, `memoria.md`, manifiesto. **Sin** cambios en AWS, IAM, Terraform, GitHub Environment, variables, runtime ni Android |

## 1. Principio rector

El CD es una capacidad **adicional y opcional**. **No sustituye ni impide** el procedimiento asistido vigente (push, PR, merge por SHA exacto, plan/apply de IaC con el wrapper autorizado, publicación S3, Instance Refresh y rollback con Gates humanos), que sigue disponible aunque GitHub Actions falle o el CD esté deshabilitado.

**Aprobación humana unipersonal.** El único revisor obligatorio del entorno `aws-deploy` es el propietario `nexumpr` (ID 349666511), con `prevent_self_review=false` y `can_admins_bypass=false`. Esto es una aprobación humana **unipersonal**: **no** constituye separación independiente de cuatro ojos y así debe declararse ante cualquier auditoría. Se compensa con CI obligatorio, Gates por SHA, evidencias sanitizadas y verificaciones automáticas, no con un segundo revisor.

## 2. Matriz de autonomía operativa del propietario

Configuración verificada el 2026-12-02 por lectura (ruleset 28272257, environment `aws-deploy`, ausencia de `CODEOWNERS`). La autonomía **en ejecución real** queda `NOT_VERIFIED` hasta ejercer cada operación.

| Operación | ¿Requiere un tercero? | Mecanismo | Cambia con E2 | Configuración |
|---|---|---|---|---|
| Ramas, commits y push | No | Git normal (`push` con Gate humano ante el guard) | No | verificada |
| Crear PR | No | `gh pr create` | No | verificada |
| Merge por SHA exacto | No | ruleset: **0** aprobaciones obligatorias, sin code owner, sin aprobación del último push; 14 checks, `strict=true`, 0 bypass | No | verificada |
| Tags y releases | No | `git tag` / `gh release create` con Gate | No | verificada |
| Terraform plan / apply | No | wrapper `procedimiento_apply_h09.ps1`/`nexum_apply.ps1`, plan binario + SHA-256 + allowlist; sin `-auto-approve` | No | verificada |
| Publicación S3 | No | rol publicador existente (confía en el operador), sin cambios | No | verificada |
| Launch Templates / Instance Refresh / rollback asistido | No | procedimiento asistido con Gates | No | verificada |
| Ejecutar y aprobar el CD | **No** (solo `nexumpr`) | environment `aws-deploy`: revisor único `nexumpr`, self-review permitido | verificador estricto nuevo | verificada |
| Deshabilitar el CD | No | `CD_HABILITADO=false` (variable del repositorio) | No | verificada (valor `false`) |
| Recuperación asistida si el CD falla | No | procedimiento asistido existente | No | documentada |

Comprobaciones: ningún check obligatorio del ruleset corresponde al CD (0 de 14); no existe `CODEOWNERS`; el CD no es condición de merge; el CD tiene 0 ejecuciones; `LizPerz` u otra cuenta no aparece como requisito en ningún mecanismo. `DEPENDENCIA_DE_TERCEROS_INTRODUCIDA=NO`.

## 3. Cambios del workflow `cd-backend.yml`

- **Código operativo vs. artefacto.** Los scripts y verificadores salen siempre de `github.sha` (commit de `main` desde el que se despacha). `inputs.sha` solo identifica el run de CI y el release, y su contenido (la unidad systemd) se extrae como **dato** (`path: fuente-artefacto`, *sparse checkout* de un solo archivo) y nunca se ejecuta. Se exige que `inputs.sha` sea ancestro del commit operativo.
- **Verificación de origen.** Run de CI exacto (`verificar_run_ci.py`), **atestaciones SLSA** del binario y del SBOM con `gh attestation verify --repo --signer-workflow --source-digest --source-ref refs/heads/main` (probado localmente contra los artefactos de v0.24.0: aceptados; con un digest distinto: rechazado), SHA-256 del binario, trazabilidad del SBOM (digest, tamaño, SPDX).
- **Unidad systemd.** Nuevo input `sha256_unidad`; se verifica contra `infra/systemd/nexum-backend.service` del SHA del artefacto y se **publica de forma inmutable** (`If-None-Match: *`, `--checksum-sha256`, ChecksumSHA256 devuelto comprobado) junto con el binario.
- **Entorno.** `verificar_entorno_protegido.py` ahora exige la configuración **exacta**: revisor único `nexumpr` (ID 349666511), `prevent_self_review=false` **de forma expresa** (ausente o `true` falla), `can_admins_bypass=false`, política de ramas personalizada con **solo** `main` de tipo `branch` (sin tags ni otras ramas). No exige ni acepta un segundo revisor.
- **Identidad AWS.** Tras OIDC, `aws sts get-caller-identity` debe corresponder a la cuenta `713797602090` y al rol asumido exacto `nexum-h08i-github-cd-deploy` (`verificar_identidad_aws.py`).
- **Refresh gradual.** `ScaleInProtectedInstances=Refresh` (sin él el refresh se queda en 0 % con instancias protegidas), `SkipMatching`, checkpoints **50 % y 100 %** con **120 s** de espera, `MinHealthy=100`, `MaxHealthy=150`, calentamiento 120 s. **Parada definida:** 2 sondeos consecutivos con fallo (3 rutas HTTPS) o un estado terminal no exitoso detienen la promoción y activan el rollback; tope de 60 iteraciones de 30 s; `timeout-minutes: 90`.
- **Disponibilidad.** Un único HTTP 200 no basta: sondeo sostenido de 10 rondas × 3 rutas con 0 fallos (`sondear_api.py`), 2 targets sanos, 2 AZ distintas, `desired=2`.
- **Serialización.** `concurrency` sin cancelar (CD contra CD) y **exclusión mutua con la promoción asistida**: el CD aborta si la variable `PROMOCION_ASISTIDA_ACTIVA=true` o si hay un Instance Refresh `InProgress`/`Pending`/`Cancelling`/`RollbackInProgress`. A la inversa, el procedimiento asistido debe comprobar antes de empezar que no hay un run de `cd-backend.yml` en curso (`gh run list --workflow cd-backend.yml --status in_progress`) y puede declarar `PROMOCION_ASISTIDA_ACTIVA=true` mientras trabaja.
- **Credenciales.** Duración de sesión 3600 s y **renovación de credenciales para el rollback** (nuevo token OIDC con `if: failure()`), por si la sesión original expiró.
- **Evidencia sanitizada.** Incluye SHA operativo, SHA del artefacto, SHA-256 de binario y unidad, atestaciones verificadas y la reconciliación pendiente.

## 4. Compatibilidad con IaC (sin escritores simultáneos no coordinados)

El CD modifica directamente el ASG (versión del Launch Template y `max-size` transitorio), recurso que Terraform también administra. Reglas:

1. El **Launch Template N**, los ARN exactos de los objetos S3 en IAM y el **bundle de secretos** siguen creándose con el procedimiento asistido (plan binario, SHA-256, allowlist, wrapper) **antes** del CD; el CD no los crea.
2. Tras un despliegue exitoso, el CD emite `RECONCILIACION_IAC_PENDIENTE: asg_launch_template_version=N` y la guarda en la evidencia. **No se permite otro apply** hasta fijar ese pin en el tfvars de custodia y comprobar `No changes` con el wrapper. Sin deriva permanente.
3. El CD restaura `max-size=2`. El estado remoto, su bloqueo, la custodia de secretos y los Gates humanos no cambian.
4. Si GitHub Actions falla o el CD se deshabilita, el propietario conserva el procedimiento asistido completo.

## 5. Recuperación: lo que está y lo que no está garantizado

Contempla: fallo de disponibilidad durante el refresh, refresh activo (cancelación y espera), expiración de credenciales (renovación), falta de capacidad (`max-size=3` conservado y error explícito) y restauración de la versión previa del Launch Template con 2 nodos sanos.
**No se declara recuperación garantizada.** No hay evidencia de ejecución: la mecánica nunca se ha ejercitado. Limitaciones: si el *runner* se interrumpe entre pasos, la recuperación es **asistida** (cancelar el refresh, restaurar `max-size=2` y la versión previa del LT con el procedimiento existente); el rollback no debe usar `v0.23.0` por el riesgo conocido de colisión de hash; la referencia de recuperación vigente es v0.24.0 y su configuración.

## 6. Prueba OIDC de solo lectura (aislada)

`.github/workflows/cd-oidc-prueba.yml` (no ejecutado): `workflow_dispatch` en `main` con confirmación y la variable propia `OIDC_PRUEBA_HABILITADA=true` (independiente de `CD_HABILITADO`); usa un **environment separado** `aws-oidc-prueba` y un **rol de solo lectura independiente** `nexum-h08i-github-oidc-prueba-ro`. El rol de despliegue confía solo en el subject `…:environment:aws-deploy`, de modo que este workflow no puede asumirlo. Verifica los **claims reales** del token (repositorio, IDs inmutables 349666511/1447636433, environment, `refs/heads/main`, `workflow_dispatch`, `job_workflow_ref`) antes de asumir el rol y la identidad STS después; consulta solo `autoscaling:DescribeAutoScalingGroups`. Una autenticación exitosa **no** acredita CD completo.

**Configuración propuesta (NO creada):**

| Elemento | Valor |
|---|---|
| Environment | `aws-oidc-prueba` |
| Revisor único | `nexumpr` (ID 349666511); `prevent_self_review=false`; `can_admins_bypass=false` |
| Política de ramas | solo `main` (tipo `branch`), sin tags |
| Variables | `AWS_OIDC_PRUEBA_ROLE_ARN=arn:aws:iam::713797602090:role/nexum-h08i-github-oidc-prueba-ro`, `ASG_NAME=nexum-h08i-asg-backend`; variable de repositorio `OIDC_PRUEBA_HABILITADA` (`true` solo durante la prueba) |
| Trust del rol de prueba | proveedor `arn:aws:iam::713797602090:oidc-provider/token.actions.githubusercontent.com`; `aud=sts.amazonaws.com`; `sub` **exacto** `repo:nexumpr@349666511/Nexum-Backend@1447636433:environment:aws-oidc-prueba` |

## 7. Permisos mínimos propuestos (NO aplicados; Gate IAM posterior)

**Rol de prueba `nexum-h08i-github-oidc-prueba-ro`** (sesión ≤ 900 s): solo `autoscaling:DescribeAutoScalingGroups` sobre `*` (sin permisos por recurso). Nada de escritura.

**Rol de despliegue `nexum-h08i-github-cd-deploy`** (sesión ≤ 3600 s; trust exacta `…:environment:aws-deploy`):

| Acción | Recurso | Condición | Tipo | Justificación |
|---|---|---|---|---|
| `autoscaling:DescribeAutoScalingGroups`, `DescribeInstanceRefreshes` | `*` (sin permisos por recurso) | — | lectura | estado y refresh |
| `ec2:DescribeLaunchTemplateVersions`, `DescribeInstanceAttribute` | `*` (sin permisos por recurso) | — | lectura | verificar release en LT y userdata |
| `elasticloadbalancing:DescribeTargetHealth` | `*` (sin permisos por recurso) | — | lectura | 2 targets sanos |
| `autoscaling:UpdateAutoScalingGroup`, `StartInstanceRefresh`, `CancelInstanceRefresh` | ARN del ASG `nexum-h08i-asg-backend` | región `us-east-2` | escritura | promoción y rollback |
| `s3:PutObject` | `arn:aws:s3:::nexum-h08i-artefactos-713797602090/releases/*` | `s3:x-amz-server-side-encryption=AES256` | escritura | publicación inmutable (sin Get/Delete) |
| `iam:PassRole` | `…:role/nexum-h08i-backend-runtime` | `iam:PassedToService=ec2.amazonaws.com` | escritura | **probable** al actualizar el ASG con un LT con perfil de instancia; **a confirmar** |
| `ec2:RunInstances` | recursos del LT | — | escritura | **probable** al actualizar el ASG con un LT; alcance **a confirmar** con simulación y prueba controlada antes de habilitar |

No se conceden: S3 global, lectura de secretos, borrado de objetos o de versiones de LT, terminación directa de instancias, acciones IAM, DynamoDB, Redis, WAF ni CloudFront. El bundle de secretos queda fuera del CD.

## 8. Gates posteriores (ninguno ejecutado en E2)

1. Push y PR de E2 · 2. Merge por SHA exacto · 3. Environment `aws-oidc-prueba` y variables · 4. Rol de prueba y rol de despliegue en IaC con plan binario, SHA-256 y allowlist (módulo `iam`) y apply con el wrapper · 5. Ejecución de la prueba OIDC de solo lectura · 6. Corrección del rol de despliegue según el resultado · 7. Promoción de una **release nueva** con mejoras reales para acreditar el CD completo (única forma de pasar Q31).

Indicadores de esta etapa: `OIDC_PRODUCTIVO_EJECUTADO=NO`, `AWS_MODIFICADO=NO`, `RUNTIME_MODIFICADO=NO`, `ANDROID_MODIFICADO=NO`, `Q31_ESTADO=PARTIAL`.
