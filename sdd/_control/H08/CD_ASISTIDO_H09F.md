# Q31 — CD asistido formalizado (sustituto del CD automático con OIDC)

| Campo | Valor |
|---|---|
| Documento | `sdd/_control/H08/CD_ASISTIDO_H09F.md` |
| Alcance | H09 FINAL SPRINT, rama `fix/h09f-devsecops` |
| Control | Q31 de `AUDITORIA_DEVSECOPS_34_FINAL.md` |
| Fecha | 2026-11-30 |
| Estado | `CD_ASISTIDO_FORMALIZADO` · `CD_AUTOMATICO = NO_DISPONIBLE` |
| Acreditación | **No** se declara Q31 PASS por este documento: la decisión es del auditor humano |

## 1. Por qué asistido y no automático

`iam:CreateOpenIDConnectProvider` devuelve **`explicitDeny`** por la SCP
`p-ys0pa0u8` (verificado con simulación IAM y lectura de la propia SCP). Sin
proveedor OIDC no existe credencial federada para GitHub Actions y
`.github/workflows/cd-backend.yml` permanece con `CD_HABILITADO` pendiente y
`aws-deploy` sin crear. **No se reintenta**: reintentar no cambia una denegación
de política de organizaciones y el proyecto no va a crear identidades estáticas.

El sustituto formal es un **despliegue asistido**: el operador ejecuta el apply
con su sesión temporal, pero cada eslabón queda registrado y verificable, con
autorización humana por SHA y plan verificado por guardia. El registro se valida
con `herramientas/verificar_cd_asistido.py` (esquema cerrado, fallo cerrado).

## 2. Cadena real (artefacto → producción)

| # | Eslabón | Evidencia exigida | Herramienta |
|---|---|---|---|
| 1 | Workflow productor | `.github/workflows/go-backend.yml`, run verde del commit | CI |
| 2 | Artefacto | `binario-<sha40>`, `nexum-backend-linux-arm64` + `binario.sha256` | `calidad` |
| 3 | SBOM vinculado | `sbom.spdx.json` con el digest del binario | `vincular_sbom_binario.py` |
| 4 | Tag anotado | tag = `release_id`, apunta al commit runtime | `git cat-file -t` = `tag` |
| 5 | GitHub Release | URL `releases/tag/<release_id>` con binario, unidad, sha256 y SBOM | `gh release view` |
| 6 | Autorización humana | frase `APRUEBO_...` + SHA40 del commit runtime | Gate por SHA |
| 7 | Plan | `.tfplan` con SHA-256, recursos y resumen | `terraform plan` |
| 8 | Guardia | `PLAN_ACEPTADO`, código 0 | `verificar_plan_h09.py` |
| 9 | Apply | `APLICADO`, número de cambios | `nexum_apply.ps1` |
| 10 | Verificación posterior | HTTP 200, 2 instancias, 2 targets | HTTPS + ASG/ELBv2 |
| 11 | Rollback | release previo distinto + SHA-256 de su binario | GitHub Release previo |

Los pasos 7–9 solo pueden ejecutarse con Gate humano por SHA-256 del plan; el
paso 9 usa **exclusivamente** el envoltorio `herramientas/nexum_apply.ps1`
(Q8). `terraform apply` directo está prohibido por política.

## 3. Datos reales de la release v0.23.0 (leídos de `git`/`gh`)

| Dato | Valor |
|---|---|
| `release_id` / tag anotado | `v0.23.0+db129eaa9b99` |
| `commit_runtime` | `db129eaa9b99caeea2b47b0d99f023d0932a4852` |
| `ci_run_id` (Go Backend CI, success) | `46352304809` |
| `workflow_productor` | `.github/workflows/go-backend.yml` |
| `binario` | `nexum-backend-linux-arm64`, 23 553 164 B, SHA-256 `e7c2d2672d3df8d09238c8569ff662f82d7bd7154d133afb8301b6efdd7f071c` |
| `sbom.sha256` | `16dac6952a61c42ad1df881d37ad7920be65d8e1d539e4c4e3796290e800eb37` |
| `github_release` | `https://github.com/nexumpr/Nexum-Backend/releases/tag/v0.23.0%2Bdb129eaa9b99` |
| `rollback` | `v0.22.1+eb77efa67bcf`, binario SHA-256 `8d700515f3b05a9f520ef8b29b19131b66132dd8122e28371917d790eb678f3d` |

Estos valores se guardan en `herramientas/tests/fixtures/cd_asistido/v0230_release_real.json`
y el validador los acepta en su bloque de release (`verificar_campos_de_release`).

**Lo que este documento NO acredita:** el plan, la guardia, el apply y la
verificación posterior de `v0.23.0`. Su SHA-256 de plan y su resultado de apply
pertenecen al Gate de despliegue de esa release; aquí no se inventan. El mismo
fixture real, presentado como registro completo, es **rechazado** por el
validador con `FALTA_PLAN`/`FALTA_APPLY` (prueba `test_datos_reales_v0230_sin_plan_se_rechaza`).

## 4. Esquema del registro (`verificar_cd_asistido.py`)

Campos obligatorios y cerrados (cualquier campo extra se rechaza):
`release_id`, `commit_runtime`, `ci_run_id`, `workflow_productor`,
`binario{nombre,bytes,sha256}`, `sbom{sha256}`, `tag_anotado`, `github_release`,
`autorizacion_humana{frase,sha40}`, `plan{archivo,sha256,recursos,resumen}`,
`guardia{resultado,codigo}`, `apply{resultado,cambios}`,
`verificacion_post{http,instancias,targets}`, `rollback{release_previo,sha256}`,
`cd_automatico`, `oidc{disponible,motivo}`.

Rechazos comprobados por prueba: SHA40 inválido, hash de binario distinto de 64
hex, `cd_automatico=true` sin `oidc.disponible=true`, release sin rollback,
rollback igual al release, `apply` sin plan verificado, autorización con otro
commit, verificación con menos de 2 instancias, campo desconocido, JSON
ilegible, workflow inexistente.

```powershell
py -3 herramientas/verificar_cd_asistido.py <evidencia.json>
# 0 CD_ASISTIDO_OK ...   | 1 CD_ASISTIDO_RECHAZADO ... | 2 CD_ASISTIDO_ILEGIBLE
```

## 5. CD asistido frente a CD automático

| Dimensión | Asistido (vigente) | Automático (no disponible) |
|---|---|---|
| Disparador | humano, por release | push/tag en `main` |
| Credencial AWS | sesión temporal del operador | rol OIDC federado |
| Autorización | frase + SHA40 del commit + SHA-256 del plan | aprobación de entorno en GitHub |
| Plan | guardia local obligatoria | guardia en el runner |
| Registro | JSON validado + `dist/apply/*.json` | logs del workflow |
| Rollback | release previo + plan/Gate propios | job de rollback |
| Bloqueo actual | ninguno técnico | SCP `p-ys0pa0u8` (`iam:CreateOpenIDConnectProvider`) |

## 6. Límites declarados

- No se declara CD automático ni `oidc.disponible=true`.
- No se ha ejecutado ningún `terraform apply` en esta unidad ni mutación AWS.
- El registro asistido no sustituye al Gate humano: lo **documenta**. Un registro
  con datos falsos puede superar el validador; la coherencia con `gh`/`git` se
  comprueba en el Gate de release.
- Q31 no se redefine: se entrega el registro y el validador que el criterio de
  la auditoría pide como sustituto formal, y la decisión de estado queda en
  revisión humana.
