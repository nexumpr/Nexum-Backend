# Gate de publicación — GitHub Release `v0.23.0+db129eaa9b99`

**Estado:** `PUBLICADA Y VERIFICADA` (2026-11-30T15:54:52Z). El apartado §1 se redactó como
propuesta; la release se creó después y este documento se actualiza con la verificación real. Crear
el tag y la release **no** despliega nada ni toca AWS.

## 1. Objeto de la release

| Dato | Valor |
|---|---|
| Tag propuesto | `v0.23.0+db129eaa9b99` |
| Commit de runtime | `db129eaa9b99caeea2b47b0d99f023d0932a4852` |
| Por qué ese commit | Es el binario **desplegado** (LT 29, bundle v4). `main` contiene commits posteriores (pruebas y documentación) que **no** forman parte del artefacto; atribuir la release a `main` sería inexacto. |
| Run de CI de origen | `46352304809` (Go Backend CI, `success`) |
| Binario | `nexum-backend-linux-arm64`, **23 553 164 bytes** |
| SHA-256 | **`e7c2d2672d3df8d09238c8569ff662f82d7bd7154d133afb8301b6efdd7f071c`** |
| Comprobación | descargado del run con `gh run download` y recalculado: coincide con `dist/binario.sha256` del propio run, con la copia de custodia `H09-RELEASE-v0230-20261130` y con el tamaño del objeto S3 `releases/v0.23.0+db129eaa9b99/` |
| Unidad systemd | `infra/systemd/nexum-backend.service`, **1 697 bytes** (objeto S3 homónimo de la release) |
| SBOM | `sbom.spdx.json`, **106 768 bytes**, del mismo run (SPDX JSON) |

## 2. Assets previstos

1. `nexum-backend-linux-arm64` (binario, inmutable)
2. `binario.sha256`
3. `nexum-backend.service`
4. `sbom.spdx.json`

## 3. Condiciones

- El tag es **anotado** y apunta al commit de runtime, no al HEAD de `main`.
- No se reconstruye el binario: se usan los artefactos existentes del run `46352304809`.
- No se publican secretos, tfvars, planes ni credenciales.
- No se modifica el despliegue: la release es trazabilidad, no un despliegue.

## 4. Frase requerida

```
APRUEBO_RELEASE_GITHUB_V0230_SHA_db129eaa9b99caeea2b47b0d99f023d0932a4852
```

## 5. Después de crear la release

- Verificar por API: tag → commit, 4 assets con tamaño y SHA-256.
- Registrar en `memoria.md` y `ESTADO_Y_GATES.md` la correspondencia release ↔ runtime ↔ artefacto.
- Mantener declarado que `main` va por delante del commit de runtime: no es un defecto, es la diferencia entre integración y despliegue.
