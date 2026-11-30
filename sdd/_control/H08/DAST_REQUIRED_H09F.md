# Q27 — DAST obligatorio: evidencia de run verde y payload del ruleset

| Campo | Valor |
|---|---|
| Documento | `sdd/_control/H08/DAST_REQUIRED_H09F.md` |
| Alcance | H09 FINAL SPRINT, rama `fix/h09f-devsecops` |
| Control | Q27 de `AUDITORIA_DEVSECOPS_34_FINAL.md` |
| Fecha de lectura | 2026-11-30 |
| Estado | `RUN_VERDE_VERIFICADO` · `REQUIRED_CHECK_PRESENTE` · **sin cambio de ruleset aplicado** |

## 1. Evidencia del run verde (PR #185)

| Dato | Valor |
|---|---|
| Check exacto | `DAST ZAP (harness loopback)` |
| Workflow | `.github/workflows/dast.yml` (`name: DAST Backend`) |
| PR | #185 (`feat/h09-python-supply`) |
| SHA verificado | `7dafa8a900ea50a769ff97f12a734474692b8a66` |
| Conclusión | `success` |
| Inicio / fin (UTC) | `2026-11-30T15:52:12Z` / `2026-11-30T15:56:43Z` |
| Run / job | `46455259944` / `141976381914` |
| App del check | `github-actions` (app.id `15368`) |
| Comando de lectura | `gh pr checks 185` y `gh api repos/nexumpr/Nexum-Backend/commits/<sha>/check-runs` |

El run ejecuta ZAP 2.17.0 fijado por SHA-256, harness HTTP en loopback, JWT
sintético generado en la ejecución y fallo cerrado ante riesgo alto. No toca
producción ni AWS.

## 2. Estado observado del ruleset `28272257`

Lectura de solo lectura (`GET /repos/nexumpr/Nexum-Backend/rulesets/28272257`):

- `name`: `main-protegida-h09` · `target`: `branch` · `enforcement`: `active`
- `conditions.ref_name.include`: `["refs/heads/main"]`
- `bypass_actors`: `[]` (sin bypass)
- `required_status_checks`: **14 contextos**, e incluye
  `DAST ZAP (harness loopback)` en la última posición
- `strict_required_status_checks_policy`: `true`
- Revisores obligatorios: `0` (gobierno unipersonal, ya declarado)

**Conclusión:** el contexto DAST **ya está** en `required_status_checks`. No hace
falta aplicar ningún cambio; el payload de la sección 3 queda como referencia
para una recreación o para una futura edición, no como una mutación pendiente.

## 3. Payload exacto para `PUT /repos/nexumpr/Nexum-Backend/rulesets/28272257`

Cuerpo completo (los `PUT` de ruleset reemplazan la regla entera). Sin `app_id`
inventado: las entradas vigentes no lo declaran. Si se quisiera fijar la
integración, el valor observado es `15368` (`github-actions`), pero **no** se
incluye para no alterar el comportamiento actual.

```json
{
  "name": "main-protegida-h09",
  "target": "branch",
  "enforcement": "active",
  "conditions": { "ref_name": { "include": ["refs/heads/main"], "exclude": [] } },
  "rules": [
    { "type": "deletion" },
    { "type": "non_fast_forward" },
    {
      "type": "pull_request",
      "parameters": {
        "allowed_merge_methods": ["merge", "squash", "rebase"],
        "dismiss_stale_reviews_on_push": true,
        "require_code_owner_review": false,
        "require_extra_approval_for_unattributed_changes": false,
        "require_last_push_approval": false,
        "required_approving_review_count": 0,
        "required_review_thread_resolution": true,
        "required_reviewers": []
      }
    },
    {
      "type": "required_status_checks",
      "parameters": {
        "do_not_enforce_on_create": false,
        "strict_required_status_checks_policy": true,
        "required_status_checks": [
          { "context": "Deteccion de cambios" },
          { "context": "Formato, vet, build y pruebas" },
          { "context": "Analisis estatico y vulnerabilidades" },
          { "context": "Escaneo de secretos" },
          { "context": "Validacion Terraform e IaC" },
          { "context": "Contratos OpenAPI y herramientas" },
          { "context": "SBOM de dependencias" },
          { "context": "SAST Semgrep" },
          { "context": "Integracion HTTP y concurrencia" },
          { "context": "PR Quality Gate" },
          { "context": "Hardening Report" },
          { "context": "CI Success" },
          { "context": "validar" },
          { "context": "DAST ZAP (harness loopback)" }
        ]
      }
    }
  ]
}
```

Si en el futuro el contexto faltara, el cambio mínimo sería añadir
`{ "context": "DAST ZAP (harness loopback)" }` al array y enviar el cuerpo
completo. **No se aplicó ningún cambio de ruleset en esta unidad**; lo hará el
orquestador con su Gate si lo considera necesario.

## 4. Límites

- Verde en `7dafa8a` no se extrapola a otros SHA: el HEAD posterior
  (`ce20754`) se estaba ejecutando al escribir este documento.
- DAST no sustituye un pentest ni una certificación; el alcance es el harness
  loopback del repositorio.
- No se modificó `.github/workflows/dast.yml` ni el ruleset.
