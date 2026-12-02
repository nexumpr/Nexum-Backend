# CD asistido y custodia de release — H09 Data

| Campo | Valor |
|---|---|
| Estado | **HERRAMIENTA_LOCAL — RELEASE v0.22.0 NO CREADA** |
| OIDC | **BLOQUEADO POR SCP** (`iam:CreateOpenIDConnectProvider` denegado; 0 proveedores) |
| Identidad | Rol de publicación asumido temporalmente desde el operador; credenciales efímeras en memoria |
| Publicación S3 | **NO EJECUTADA** |
| `terraform apply` / `instance refresh` | **NO EJECUTADOS** |
| Gate de release | Pendiente del `main` definitivo y de la frase humana correspondiente |

## 1. Por qué el CD es asistido

El workflow `cd-backend.yml` existe y falla cerrado, pero no puede ejecutarse mientras la SCP de la cuenta
bloquee la creación del proveedor OIDC y no exista el entorno `aws-deploy` con revisores. No se usan claves
estáticas ni se simula un CD que no existe.

El procedimiento asistido conserva los controles del CD:

1. CI verde sobre el SHA de `main` exacto.
2. Artefacto ARM64, SBOM y unidad systemd verificados contra el run y el SHA.
3. Manifiesto de custodia fuera del repositorio.
4. Gate humano para publicar en S3 con `If-None-Match: *`, SSE y checksum SHA-256.
5. Plan de Terraform con el Launch Template y los ARN exactos, con Gate por SHA-256.
6. `instance refresh` con `MinHealthyPercentage=100`, máximo transitorio 3 y restauración a 2.
7. Verificación HTTPS y registro de evidencia.

## 2. Herramienta de preparación

`herramientas/preparar_release_h09.py` verifica, sin publicar:

- que el JSON del run corresponde a `nexumpr/Nexum-Backend`, workflow `go-backend.yml`, evento `push`, rama
  `main`, conclusión `success` y `head_sha` igual al SHA40 solicitado;
- que existen los artefactos `binario-<sha40>` y `sbom-spdx-<sha40>` y que su `digest` de GitHub coincide con
  el ZIP descargado;
- que el ZIP del binario contiene `nexum-backend-linux-arm64` y `binario.sha256`, que el digest interno coincide
  con los bytes y que el ELF es AArch64 de 64 bits;
- que el SBOM es SPDX 2.x y que la unidad systemd es la esperada;
- que el destino de custodia está **fuera** del repositorio.

Uso previsto para `v0.22.0` (no ejecutado contra un release real):

```powershell
# 1. Descargar el run y los artefactos (gh autenticado; no hay secretos en el repo)
gh api repos/nexumpr/Nexum-Backend/actions/runs/<RUN_ID> > run.json
gh api repos/nexumpr/Nexum-Backend/actions/runs/<RUN_ID>/artifacts > artifacts.json

# 2. Preparar y verificar la custodia; el destino debe estar fuera del repositorio
py -3 herramientas/preparar_release_h09.py `
  --run run.json --artefactos artifacts.json `
  --sha <SHA40> --version v0.22.0 --run-id <RUN_ID> `
  --binario-zip <binario-<SHA40>.zip> --sbom-zip <sbom-spdx-<SHA40>.zip> `
  --unidad infra/systemd/nexum-backend.service `
  --destino C:\Nexum-Custodia\H09-RELEASES\v0.22.0+<sha12>
```

El manifiesto resultante incluye `release_id`, `sha40`, run, nombres y digests de los artefactos, SHA-256 del
binario, SBOM y unidad, y las verificaciones aplicadas. **No contiene secretos.**

## 3. Qué demuestra y qué no

| Demuestra | No demuestra |
|---|---|
| Que el run es auténtico, verde y del SHA/rama/repositorio esperados. | Que el binario sea reproducible bit a bit desde el código (no se reconstruye). |
| Que el artefacto descargado coincide con el `digest` de GitHub y con el digest interno publicado por CI. | Que el binario no haya sido manipulado después de CI; la cadena de custodia empieza en el run. |
| Que el binario es ELF AArch64 y que la unidad systemd es la del repositorio. | Que la unidad instalada en las instancias sea exactamente esa sin leer la instancia. |
| Que un artefacto de otro SHA, un ZIP con otro digest, un binario con digest interno distinto o una arquitectura distinta se rechazan. | Que la publicación S3 o el despliegue se hayan ejecutado. |

## 4. Secuencia de release (con Gates)

1. `main` definitivo y CI verde; anotar run y SHA40.
2. Ejecutar `preparar_release_h09.py` y custodiar el manifiesto.
3. Solicitar `APRUEBO_PUBLICACION_S3_<VERSION>` y asumir el rol de publicación con sesión temporal.
4. Publicar binario y unidad con `If-None-Match: *`, SSE `AES256` y checksum SHA-256; verificar el
   `ChecksumSHA256` devuelto por S3.
5. Generar el plan de Terraform con el release y los ARN exactos; verificar el `user_data` y el SHA-256 del plan.
6. Solicitar el Gate de apply por SHA-256; aplicar el plan exacto.
7. Solicitar el Gate de ASG; ejecutar `instance refresh` con `MinHealthyPercentage=100`, Max 3 transitorio y
   restauración a 2.
8. Verificar `/api/v1/health/live` y `/ready` por HTTPS, dos targets sanos y la versión en el Launch Template.
9. Registrar evidencia y coste; no declarar `DEPLOYED_VERIFIED` sin los pasos anteriores.

## 5. Estado actual

- `preparar_release_h09.py` y sus pruebas se ejecutan en local; no se ha descargado ni publicado un release real.
- `v0.22.0` **no existe**: falta el `main` definitivo de la release consolidada y el Gate.
- OIDC sigue bloqueado; el CD asistido no se presenta como CD automático.
- No se ha tocado `opencode.json`, IAM, S3, Terraform ni el ASG.

## Complemento: CD opcional de Q31-E2 (2026-12-02)

El CD (`cd-backend.yml`) es una capacidad **adicional y opcional**; este procedimiento asistido **permanece vigente** y es el mecanismo de recuperación si GitHub Actions falla o el CD está deshabilitado. La aprobación del CD es humana **unipersonal** (`nexumpr`); no es separación independiente de cuatro ojos. Detalle en `CD_E2_PREPARACION.md`.

Reglas de coordinación para evitar escritores simultáneos sobre el ASG:

1. **Antes** de una promoción asistida: comprobar que no hay un run de `cd-backend.yml` en curso (`gh run list --workflow cd-backend.yml --status in_progress`) y, si se desea, declarar `PROMOCION_ASISTIDA_ACTIVA=true` (el CD la rechaza); volver a `false` al terminar.
2. **Después** de cualquier promoción directa sobre el ASG (CD o asistida): fijar `asg_launch_template_version` en el tfvars de custodia y comprobar `No changes` con el wrapper antes de otro apply.
3. El CD nunca crea Launch Templates, ARN de IAM ni bundles: eso sigue siendo el procedimiento asistido con Gates.
