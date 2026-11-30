# Q8 — Envoltorio único de apply (`nexum_apply.ps1`)

| Campo | Valor |
|---|---|
| Documento | `sdd/_control/H08/APPLY_WRAPPER_H09F.md` |
| Alcance | H09 FINAL SPRINT, rama `fix/h09f-devsecops` |
| Control | Q8 de `AUDITORIA_DEVSECOPS_34_FINAL.md` (PARTIAL → cerrado en diseño y prueba) |
| Fecha | 2026-11-30 |
| Estado | `IMPLEMENTADO_LOCAL` · pruebas `PASS` · **sin apply ejecutado** |

## 1. Política

El **único camino soportado** para aplicar un plan Terraform es:

```powershell
pwsh -File herramientas/nexum_apply.ps1 `
  -PlanFile C:\custodia\<release>.tfplan -Sha256 <SHA256_64_HEX> `
  -VarFileFaseBase C:\custodia\fase-base.tfvars `
  -VarFileRelease  C:\custodia\release-<version>.tfvars `
  [-PermitirRecurso 'ADDR|acciones|atributos' ...] [-PermitirWafCambio <categoria> ...]
```

`terraform apply` **directo queda prohibido por política**. El envoltorio no
sustituye al Gate humano: la autorización se concede fuera del proceso y llega
como `-Sha256`; el script solo demuestra que el plan aplicado es exactamente el
autorizado. `herramientas/procedimiento_apply_h09.ps1` sigue existiendo como
procedimiento histórico de dos modos y **no** es el camino soportado para H09F.

## 2. Cadena de control (fallo cerrado)

| # | Control | Efecto si falla |
|---|---|---|
| 1 | Rechaza `-auto-approve`, `-target`, `-destroy`, `-refresh-only` (parámetro declarado, argumentos residuales y línea de invocación) | `ABORTADO`, rc 1, sin evidencia de apply |
| 2 | Exige plan, los dos var-files, env-dir, `py -3` y `terraform` | `ABORTADO`, rc 1 |
| 3 | Exige `-Sha256` de 64 hex y recalcula el digest del archivo | `ABORTADO`, rc 1 |
| 4 | Compara el digest **exacto**; un byte distinto aborta y deja evidencia `SHA_DISTINTO` | rc 1 |
| 5 | Ejecuta `verificar_plan_h09.py --productivo` con plan, SHA, `--contexto` (base + release), `--env-dir`, `--region` y las autorizaciones exactas | rc 1, `GUARDIA_RECHAZO` |
| 6 | Solo con guardia 0 ejecuta `terraform apply "<plan absoluto>"` | rc 1, `FALLIDO` |
| 7 | Escribe `dist/apply/apply-<UTC>-<pid>.json` con hash, bytes, var-files, permisos, hora UTC, usuario, equipo, resultado/código de guardia y apply | aborta si no puede escribir |

La guardia productiva genera el JSON con `terraform show -json` sobre el plan
autorizado: no acepta un JSON externo, por lo que un archivo sustituido no puede
certificar otro plan. `dist/` está excluido de Git y del manifiesto SDD.

## 3. Evidencia ejecutada (local, 2026-11-30)

- `py -3 -m unittest herramientas.tests.test_nexum_apply -v` → **14/14 OK**.
- Análisis estático: prohibiciones, SHA obligatorio, guardia antes del apply,
  invocación única `terraform apply $planAbs`, evidencia con campos exigidos,
  sin `Read-Host`/`Copy-Item`/lectura de tfvars.
- Ejecución real de los rechazos con `pwsh`: SHA incorrecto (rc 1 + evidencia
  `RECHAZADO/SHA_DISTINTO`), plan ausente (rc 1), `-AutoApprove` (rc 1),
  SHA malformado (rc 1). Ninguno invoca Terraform.
- **No se ejecutó ningún `terraform apply`** ni mutación AWS en esta unidad.

## 4. Límites

- El envoltorio **no** valida por sí solo el contenido del plan: delega en la
  guardia (58 pruebas propias en `test_verificar_plan_h09.py`).
- La autorización humana no se verifica criptográficamente; se verifica que el
  SHA aplicado coincide con el declarado. Un SHA inventado por el operador no es
  detectable desde el script: el Gate humano sigue siendo la autoridad.
- En Windows conviven `pwsh` 7 y Windows PowerShell 5.1; el script se probó con
  `pwsh -NoProfile -File`.
