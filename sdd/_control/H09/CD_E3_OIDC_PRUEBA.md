# Q31 — Etapa E3 (frente A): prueba OIDC de solo lectura con modos `claims` y `completo`

| Campo | Valor |
|---|---|
| Documento | `sdd/_control/H09/CD_E3_OIDC_PRUEBA.md` |
| Estado | **AUTENTICACION_ACREDITADA_NO_ES_CD_COMPLETO** (2026-12-02): rol creado por Terraform y corridas `claims` y `completo` en GitHub con éxito (§7). Antes de esa fecha: implementado y probado localmente |
| Qué acredita | Que el workflow `cd-oidc-prueba.yml` en `main` se autentica por OIDC en AWS con credenciales temporales y lee el ASG (solo lectura). **No acredita CD completo** (sin despliegue, publicación, Instance Refresh ni rollback); Q31 sigue PARTIAL |
| `CD_HABILITADO` | `false` (sin cambios). La prueba usa su propia variable `OIDC_PRUEBA_HABILITADA` |
| Aprobación humana | **Unipersonal** (`nexumpr`, ID 349666511). No es separación de cuatro ojos |

## 1. Diseño

- **Rol de prueba** `nexum-h08i-github-oidc-prueba-ro` (módulo `infra/terraform/modules/iam/oidc_prueba.tf`), variable `enable_oidc_prueba_ro_role` (env: `iam_enable_oidc_prueba_ro_role`), **`false` por defecto → `count = 0`**: con la variable en false no se crea ningún recurso.
  - Trust: `sts:AssumeRoleWithWebIdentity`, `Federated` = ARN del proveedor existente, `StringEquals` con `aud = sts.amazonaws.com` y **un único** `sub` exacto: `repo:nexumpr@349666511/Nexum-Backend@1447636433:environment:aws-oidc-prueba`. Sin comodines, sin `StringLike`, distinto del subject de `aws-deploy`: el rol de despliegue/apply no puede ser asumido por este workflow ni al revés.
  - Política inline `…-oidc-prueba-ro-asg-lectura`: **una** acción, `autoscaling:DescribeAutoScalingGroups`, `Resource ["*"]` (limitación real de la acción: no admite ARN de recurso) y `StringEquals aws:RequestedRegion = us-east-2`. Sin escritura, sin S3, secretos, DynamoDB, Redis, IAM ni acceso al rol de despliegue. `max_session_duration = 3600`.
  - Con `enable_oidc_prueba_ro_role = true` y `github_oidc_provider_arn = ""` el plan **falla** (precondition), en vez de crear nada a medias.
  - Los roles existentes (`ci_validation`, `terraform_plan`, `terraform_apply`), sus trusts y permisos no se tocan; el recurso vive en un archivo propio y no modifica `main.tf` del módulo.
- **Verificador de claims** (`herramientas/verificar_claims_oidc.py`): coincidencia **exacta** (tipo `str` e igualdad completa; sin prefijos ni coerción) de `iss`, `aud` (cadena o lista de un elemento), `sub`, `repository`, `repository_id`, `repository_owner_id`, `environment`, `ref`, `ref_type`, `event_name`, y **`workflow_ref` y `job_workflow_ref`** ambos iguales a `nexumpr/Nexum-Backend/.github/workflows/cd-oidc-prueba.yml@refs/heads/main`. Rechaza claims ausentes (`CLAIM_AUSENTE_*`), `exp` inválido/vencido, `nbf` futuro (margen 60 s) y cabecera con `alg` distinto de RS256 (incluye `none`). El token entra solo por stdin y nunca se imprime.
- **Workflow** (`.github/workflows/cd-oidc-prueba.yml`): input `modo` (`claims` por defecto | `completo`).
  - `claims`: obtiene el token (enmascarado), verifica claims, y sondea con **solo GET** los permisos efectivos de `GITHUB_TOKEN` (`herramientas/sondear_permisos_token.py`): environment de despliegue, sus deployment-branch-policies, runs de `go-backend.yml`, artifacts de un run y atestaciones del digest `5f058b28…35e3` (binario v0.24.0). Registra el HTTP status por sonda; **un 401/403/404 se informa, no se elude ni se desactiva ninguna verificación**. No asume ningún rol AWS y no necesita `AWS_OIDC_PRUEBA_ROLE_ARN`.
  - `completo`: además del paso anterior de claims, asume el rol RO, comprueba la identidad STS (cuenta y rol exactos) y lee el estado del ASG.
  - Se mantienen: solo `workflow_dispatch` en `main`, `confirmar=SI`, `OIDC_PRUEBA_HABILITADA=true`, `id-token: write` solo en el job (más `actions: read` para el sondeo), acciones fijadas por SHA40, sin secretos ni claves, evidencia sanitizada.

## 2. Claims esperados

| Claim | Valor exacto |
|---|---|
| `iss` | `https://token.actions.githubusercontent.com` |
| `aud` | `sts.amazonaws.com` |
| `sub` | `repo:nexumpr@349666511/Nexum-Backend@1447636433:environment:aws-oidc-prueba` |
| `repository` / `repository_id` / `repository_owner_id` | `nexumpr/Nexum-Backend` / `1447636433` / `349666511` |
| `environment` | `aws-oidc-prueba` |
| `ref` / `ref_type` / `event_name` | `refs/heads/main` / `branch` / `workflow_dispatch` |
| `workflow_ref` y `job_workflow_ref` | `nexumpr/Nexum-Backend/.github/workflows/cd-oidc-prueba.yml@refs/heads/main` |

En un workflow no reutilizable ambos `*_workflow_ref` coinciden; se exigen por separado y, si GitHub emitiera valores distintos en la primera corrida, el verificador falla cerrado (no se asume).

## 3. Reconciliar el proveedor OIDC existente con IaC

El proveedor `token.actions.githubusercontent.com` ya existe en la cuenta y está **fuera del state**. Opciones:

1. **Recomendada: mantenerlo fuera del state** y referenciarlo por ARN en `iam_github_oidc_provider_arn` (ya validado por regex contra el proveedor exacto). No hay riesgo de destruirlo ni de colisión.
2. `terraform import` de un recurso `aws_iam_openid_connect_provider` bajo Gate AWS/Terraform: añade un recurso gestionado cuya destrucción rompería todos los roles OIDC. **No se hace en este lote.**

## 4. Autorizaciones para el futuro plan (wrapper)

Direcciones reales (módulo `iam` sin `count`):

- `module.iam.aws_iam_role.oidc_prueba_ro[0]`
- `module.iam.aws_iam_role_policy.oidc_prueba_ro[0]`

El wrapper `herramientas/procedimiento_apply_h09.ps1` expresa la allowlist con `-Permitir` (varias entradas separadas por `;`; equivalente a `--permitir` de la guardia) y `-MaxCreates`:

```
-Permitir 'module.iam.aws_iam_role.oidc_prueba_ro[0]|create|assume_role_policy,description,force_detach_policies,max_session_duration,name,path,tags,tags_all;module.iam.aws_iam_role_policy.oidc_prueba_ro[0]|create|name,policy,role' -MaxCreates 2
```

Entradas por separado (mismo contenido, para `--permitir`):

- `module.iam.aws_iam_role.oidc_prueba_ro[0]|create|assume_role_policy,description,force_detach_policies,max_session_duration,name,path,tags,tags_all`
- `module.iam.aws_iam_role_policy.oidc_prueba_ro[0]|create|name,policy,role`

`MaxCreates` = 2 (un rol y una política). Con la variable `iam_enable_oidc_prueba_ro_role=true` y el ARN del proveedor en el contexto de custodia. Comprobación local: las pruebas `tests/infra/terraform/test_iam_oidc_prueba_ro.py` demuestran con un **plan sintético** que la guardia (`verificar_plan_h09.py`) acepta exactamente esas dos creaciones y rechaza: sin autorización, `MaxCreates` < 2, un atributo fuera de la lista, `delete`/reemplazo, cualquier otro recurso, o `policy` desconocida. La lista exacta de atributos del plan **real** es `NOT_VERIFIED` (el proveedor puede añadir atributos computados); si la guardia emitiera `ATRIBUTOS_NO_AUTORIZADOS` con nombres adicionales, se revisan y se amplía la allowlist solo con atributos inocuos, nunca con `policy`/`assume_role_policy` distintos de los revisados.

## 5. Orden de Gates (cada uno por `AskUserQuestion`; ninguno está concedido)

1. **Environment** `aws-oidc-prueba` en GitHub (revisor único `nexumpr`, solo `main`) y variable `AWS_OIDC_PRUEBA_ROLE_ARN` solo para el modo `completo`.
2. **PR de IaC + workflow + herramientas** (merge por SHA40 exacto con checks en SUCCESS).
3. **Plan/apply del rol RO** con el wrapper (plan, revisar resumen sanitizado, SHA-256, apply con `-ShaAutorizado`). Coste: 0 (IAM). Rollback: `iam_enable_oidc_prueba_ro_role=false` y nuevo plan/apply, o eliminación del rol vacío.
4. **Corrida en modo `claims`** (`OIDC_PRUEBA_HABILITADA=true`, `confirmar=SI`): verifica claims y permisos de `GITHUB_TOKEN`. No usa AWS.
5. **Corrida en modo `completo`**: rol RO, STS y `describe-auto-scaling-groups`.
6. **Desactivar** `OIDC_PRUEBA_HABILITADA` (y, si se decide, el rol RO por IaC).

## 6. Límites

- En modo `claims` el token se obtiene directamente del servicio de GitHub por TLS; la **firma no se valida localmente** (la valida AWS STS en modo `completo`). El verificador es una comprobación previa de contexto, no sustituye a STS.
- El token `GITHUB_TOKEN` de un workflow no puede leer environments ni sus políticas (requiere permisos de administración): se espera 403/404 en esas sondas; es información, no un fallo.
- La política usa `Resource "*"` por limitación de la acción; se acota por región, y el trust solo admite el subject del environment de prueba.
- **No acredita CD completo**: no hay despliegue, publicación, Instance Refresh ni rollback. El CD sigue deshabilitado y el procedimiento asistido sigue vigente.
- `NOT_RUN`: terraform plan/apply, creación del rol, corridas del workflow en GitHub, `gh attestation` real, comportamiento de `workflow_ref`/`job_workflow_ref` en un token real.

## 7. Ejecución real y cierre (2026-12-02)

Esta sección supera las líneas `NOT_RUN` de §6 en lo que indica. Hechos acreditados por ejecución real (sanitizados; sin JWT ni credenciales):

| Elemento | Resultado |
|---|---|
| Terraform | Plan `h09-oidc-ro-20261202111458.tfplan`, SHA-256 `A255BBC0A9AE7A4A82E404D7F92C7963FD8D30D5B9293DF87062238AD7AD6BAF`: exactamente 2 creaciones (`module.iam.aws_iam_role.oidc_prueba_ro[0]`, `module.iam.aws_iam_role_policy.oidc_prueba_ro[0]`), 138 recursos sin cambios; guardia `PLAN_ACEPTADO`; apply completo con código 0; post-apply `No changes` |
| Corrida `claims` | https://github.com/nexumpr/Nexum-Backend/actions/runs/46917553813 |
| Corrida `completo` | https://github.com/nexumpr/Nexum-Backend/actions/runs/46933194858 (workflow `cd-oidc-prueba.yml`, rama `main`, SHA `a9d75c1dbfbdd8d6bb55de1338521501ad2f865c`, conclusión `success`, código de salida 0) |
| Claims reales | `iss` `https://token.actions.githubusercontent.com`; `aud` `sts.amazonaws.com`; `sub` `repo:nexumpr@349666511/Nexum-Backend@1447636433:environment:aws-oidc-prueba`; `environment` `aws-oidc-prueba`; `ref` `refs/heads/main`; `event_name` `workflow_dispatch`; `workflow_ref` y `job_workflow_ref` = `nexumpr/Nexum-Backend/.github/workflows/cd-oidc-prueba.yml@refs/heads/main` (coinciden: se resuelve la duda de §2) |
| Rol asumido | `nexum-h08i-github-oidc-prueba-ro` (cuenta `713797602090`) con credenciales temporales; sin credenciales permanentes |
| Lectura real | ASG `nexum-h08i-asg-backend`: mínimo 2, máximo 2, deseada 2, 2 instancias |
| Restauración | `OIDC_PRUEBA_HABILITADA=false` verificado por GET; `CD_HABILITADO=false` |

Estado: **implementado, probado, fusionado (`main` a9d75c1) y aplicado en AWS el rol de solo lectura; acreditada la autenticación OIDC de prueba**. No es CD productivo: no hay despliegue vía CD y Q31 sigue **PARTIAL**. La firma del token la validó AWS STS en la corrida `completo` (límite de §6 resuelto para ese modo).

**Configuración Terraform vigente.** La release vigente es `release-oidc-ro-20261202111458.tfvars` (custodia `H09-REDIS-ROT-20261130`, base `fase-base-faseD.tfvars`). **No usar `release-faseD-v0240.tfvars` como configuración completa:** no contiene las variables que preservan el rol OIDC y un plan propondría destruirlo. Todo cambio futuro debe preservar `iam_enable_oidc_prueba_ro_role=true` e `iam_oidc_prueba_provider_arn`, y se revisa con la guardia de plan antes de cualquier apply (con su Gate).

Pendiente para un CD completo (no concedido, fuera de este documento): política IAM productiva del CD (`POLITICA_IAM_CD_PRODUCTIVO_PROPUESTA.json`), S3 de mínimo privilegio (`CD_E3_S3_MINIMO_PRIVILEGIO.md`), Gates de despliegue y rollback.

## Excepcion del escaner IaC (PR #216)

`herramientas/verificar_iac_devsecops.py` admite UN unico `Resource "*"`: el statement exacto de este archivo (Effect Allow, accion `autoscaling:DescribeAutoScalingGroups`, condicion `aws:RequestedRegion=us-east-2`, sin claves adicionales, una vez por archivo). La accion no tiene tipo de recurso en la tabla de autorizacion de Amazon EC2 Auto Scaling, por lo que solo admite Resource `*`. Cualquier otra variacion, archivo o statement adicional sigue fallando.
