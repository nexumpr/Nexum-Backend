# H09-90 — Cierre de controles (KMS/SNS, WAF gradual, Quality Gate 90 %)

| Campo | Valor |
|---|---|
| Fecha | 2026-11-29 |
| Rama | `fix/h09-cierre-controls` |
| Baseline de producción | `v0.22.1+eb77efa67bcf` (sin cambios en esta unidad) |
| AWS mutado en esta unidad | `NOT_RUN` (código y pruebas; el apply de KMS tiene Gate propio) |
| Alcance | Tres correcciones P0 + pruebas de regresión; sin activar WAF Block |

## 1. P0-1 — KMS para CloudWatch (SNS de alarmas)

**Síntoma demostrado.** Las alarmas evalúan correctamente (`OK`/`ALARM`) pero el historial
registra `Failed to execute action arn:aws:sns:...`; la alarma aislada
`nexum-h09-probe-sns` transicionó `INSUFFICIENT_DATA → ALARM` sin entregar la notificación.

**Causa.** La key policy concedía a `cloudwatch.amazonaws.com` únicamente
`kms:GenerateDataKey*`. Para publicar en un topic cifrado con CMK, CloudWatch necesita además
`kms:Decrypt` (documentación oficial: re:Post «Configure a CloudWatch alarm with an encrypted
SNS topic»).

**Corrección.** Enunciado `CloudWatchCifraMensajesDeAlarma` con
`actions = ["kms:GenerateDataKey*", "kms:Decrypt"]`, conservando `aws:SourceArn` acotado a
`arn:aws:cloudwatch:<region>:<cuenta>:alarm:*` y `aws:SourceAccount`. Sin `Principal: "*"`, sin
`kms:*` para CloudWatch, sin desactivar el cifrado y sin sustituir la CMK.

**Prueba de regresión.** `tests/infra/terraform/test_h09_3_observabilidad_completa.py`
(`PoliticasDeAlarmaPorEnunciado`) aísla cada `statement` por `sid` con conteo de llaves y exige:
ambas acciones **en el enunciado de CloudWatch**, condiciones intactas, principal exacto,
ausencia de comodines y conservación de la administración de la cuenta y de los permisos
legítimos de SNS sobre la clave y sobre el topic.

**Límite.** La corrección de código no acredita entrega: la prueba SNS debe repetirse en AWS con
su Gate (`APRUEBO_REPRUEBA_SNS_H09_POST_KMS`) y confirmación humana de recepción.

## 2. P0-2 — WAF con modo independiente por regla y defaults seguros

**Diseño.** `modo_rate_limit`, `modo_common` y `modo_bad_inputs` con `default = null`;
`null` hereda `var.modo` (`count` vigente). Así un apply rutinario (por ejemplo, el de KMS) no
puede activar Block por accidente; la activación productiva exige tfvars de custodia y Gate
propio.

**Validación null-safe.** Condicional `var.x == null ? true : contains(["count","block"], var.x)`
en módulo y entorno: con `null` no se evalúa `contains` (que rechazaría el argumento). Se
descartó `||`, dependiente del cortocircuito de HCL.

**Evidencia con Terraform real.** `tests/fixtures/terraform/waf_modos` instancia el módulo real
con `mock_provider` y ejecuta 9 casos: variables omitidas, `null` explícito, `count` explícito,
rate-limit Block con gestionadas Count, Block global, override sobre Block global, dos valores
inválidos rechazados y WAF deshabilitado. Resultado: **9/9 PASS**. El mismo banco corre en CI
(`Matriz de modos WAF (terraform test)`).

**Superficies coherentes.** `local.modo_efectivo` alimenta la guarda `terraform_data`, la
precondition `alltrue` y el output `modos_efectivos` (módulo y entorno). La descripción de la
WebACL refleja los tres modos efectivos con caracteres permitidos por AWS (la prueba de patrón de
descripción detectó y evitó un valor rechazable con paréntesis).

**Distinción declarada.** Un grupo administrado en `override_action = count` no equivale a
evaluar en Count todas sus reglas internas; la cobertura de falsos positivos por regla interna
no se declara. El override de grupo es el único mecanismo usado en esta fase.

## 3. P0-3 — Quality Gate de cobertura al 90 %

- Workflow: `python3 herramientas/cobertura_dominio.py coverage.out --umbral 90` dentro del job
  `calidad`, sin `continue-on-error` ni `|| true`.
- `herramientas/cobertura_dominio.py`: umbral por defecto **90** (antes 80), denominador sin
  cambios (todos los bloques de `internal/domain/`, deduplicados por localización).
- Propagación: `quality-gate` depende de `calidad` y `ci-success` de `quality-gate`, por lo que
  una cobertura insuficiente bloquea el merge.
- Pruebas dirigidas (`herramientas/tests/test_cobertura_dominio.py`): 80 % sin `--umbral` falla
  (prueba de que el default ya no es 80), 88.9 % con `--umbral 90` falla, 90.0 % pasa y el
  denominador no excluye bloques sin ejecutar.

## 4. Verificación ejecutada en esta unidad

| Comprobación | Resultado |
|---|---|
| `terraform fmt -check -recursive infra/terraform` | PASS |
| `terraform validate` (bootstrap y `envs/h08i`) | PASS |
| `terraform test` banco de modos WAF | 9/9 PASS |
| `python -m unittest discover -s tests/infra/terraform` | ver informe del PR |
| `python -m unittest discover -s tests/infra/ci` | ver informe del PR |
| `python -m unittest discover -s herramientas/tests` | ver informe del PR |
| `validar_sdd_integral.py --check-git` | ver informe del PR |

## 5. Pendiente con Gate propio

1. `APRUEBO_APPLY_H09_KMS_SNS_SHA256_<HASH>` sobre el plan integral (solo política KMS y metadatos
   derivados justificados).
2. `APRUEBO_REPRUEBA_SNS_H09_POST_KMS` + cleanup de `nexum-h09-probe-sns`.
3. `APRUEBO_APPLY_H09_WAF_RATE_LIMIT_BLOCK_SHA256_<HASH>` con evidencia de tráfico y riesgo CGNAT;
   rollback a Count documentado.
4. Retirada de excepciones temporales de `opencode.json` y validación final.
