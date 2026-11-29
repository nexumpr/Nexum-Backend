# H09-3 — Notificación operativa: SNS + KMS + alarmas con acción

| Campo | Valor |
|---|---|
| Estado | `IMPLEMENTADO_LOCAL` · `AWS_NOT_RUN` · `MERGE_NO_AUTORIZADO` |
| Base | `e36d427` (PR #167) |
| Autorización | `APRUEBO_RFC_007_NOTIFICACION_OPERATIVA` (RFC-007 **APROBADA**) y `APRUEBO_IMPLEMENTACION_OBSERVABILIDAD_H09` |
| Alcance | módulo `observabilidad`, cableado en `envs/h08i`, dashboard, pruebas y runbook. Sin endpoints ni contrato Android |
| Coste incremental | CMK 1.00 USD/mes + alarmas (10) dentro del cálculo conservador: **≤1.70 USD/mes**; free tier de 10 alarmas puede reducirlo a **≈1.00 USD/mes**. `AWS_COST_REAL = NOT_VERIFIED` |

> El destinatario real de las alarmas **no** está en este documento ni en el
> repositorio. `variable "email_alertas"` no tiene default, es `sensitive` y su
> valor se inyecta desde el tfvars de custodia. Una prueba falla si el valor
> aparece en un archivo nuevo o modificado.

## 1. Recursos declarados (sin aplicar)

| Recurso | Nombre lógico | Notas |
|---|---|---|
| `aws_kms_key.alertas` + alias | `alias/nexum-h08i-alertas` | Rotación activada; ventana de borrado 7 d; key policy **explícita** |
| `aws_sns_topic.alertas` | `nexum-h08i-alertas` | Cifrado con la CMK; sin SNS sin cifrar (precondition) |
| `aws_sns_topic_subscription.email` | — | Solo si hay destinatario; nace `PENDING_CONFIRMATION` |
| `aws_sns_topic_policy.alertas` | — | `sns:Publish` solo a `cloudwatch.amazonaws.com` |
| `alarm_actions` / `ok_actions` | 14 alarmas existentes + A9/A10 | Acción cuando hay notificaciones |

### 1.1 Key policy (no se asume la política por defecto)

1. **Administración de la cuenta**: `kms:*` al root de la cuenta (gestión).
2. **CloudWatch**: `kms:GenerateDataKey*` con `aws:SourceArn = arn:…:alarm:*` y
   `aws:SourceAccount = <cuenta>`. Solo cifra sus alarmas.
3. **SNS**: `kms:GenerateDataKey*` + `kms:Decrypt` con `aws:SourceArn = <topic>`
   y `aws:SourceAccount = <cuenta>`. Solo este topic.

### 1.2 Topic policy (mínimo privilegio)

- `sns:Publish` únicamente al servicio CloudWatch, con `aws:SourceArn` de alarmas
  de la cuenta y `aws:SourceAccount`.
- Administración del topic solo al root de la cuenta (necesario para que
  Terraform gestione suscripciones y atributos).
- Sin `Principal: "*"`, sin `NotPrincipal` y sin `Condition` ausente.

## 2. Reconciliación de alarmas: 16 declaradas · 10 previstas · 6 reales

Evidencia AWS verificada el **2026-11-28** (sesión `nexum`, `us-east-2`, cuenta
`713797602090`; lecturas de solo lectura autorizadas):

| Comprobación | Resultado real |
|---|---|
| `cloudwatch describe-alarms --alarm-name-prefix nexum-h08i` | **6 alarmas**: `auth-401` (OK), `errores-5xx` (OK), `logs-sin-eventos` (**ALARM**), `rate-limit-429` (OK), `readiness-no-200` (OK), `targets-sanos-bajos` (OK) |
| `logs describe-log-streams` | **`[]`** — **ninguna EC2 publica streams** |
| `sns list-topics` | **0 topics** |
| `kms list-aliases` | **0 alias `nexum`** |
| Log group `/nexum/h08i/backend` | retención **7 d**, `storedBytes = 0`, **4 metric filters** |

**Lectura clave:** `nexum-h08i-logs-sin-eventos` está en **ALARM** porque
`IncomingLogEvents = 0`. Es la prueba, en AWS, de que **el pipeline de logs está
roto** hasta desplegar el agente de H09-2 con el RPM versionado. No se declara
observabilidad operativa hasta que existan streams de las dos EC2 y el agente
publique journald.

| Familia | Declaradas | Previstas con el plan | Reales hoy | Motivo |
|---|---:|---:|---:|---|
| A1–A6 (base) | 6 | 6 | **6** | Métricas reales y cableadas |
| A7 Redis / A8 DynamoDB | 2 | 2 | 0 | Métricas nativas reales; se cablean en `envs/h08i` (pendiente de apply) |
| A9 latencia / A10 rebotes SES | 2 | 2 | 0 | `TargetResponseTime` y `AWS/SES Bounce` existen; pendiente de apply |
| FCM/scheduler | 6 | 0 | 0 | `count = 0`: no hay heartbeat ni pipeline verificado |
| **Total** | **16** | **10** | **6** | |

**Descartadas y por qué (no se crean alarmas sobre métricas inexistentes):**

- **Backlog del outbox FCM**: no existe métrica CloudWatch emisora; el backlog
  vive en DynamoDB (`OUTBOX#GLOBAL`) y no hay exportador.
- **Scheduler/FCM sin latido y errores FCM**: requieren heartbeats en logs y el
  pipeline verificado; hasta entonces permanecen en `count = 0`.
- **5xx/401/readiness/429**: sus metric filters existen, pero sus métricas solo
  reciben datos cuando llegan logs; se conservan porque las alarmas ya existen y
  usan `notBreaching`, sin generar falsos positivos.

## 3. Coste incremental

| Concepto | Cálculo | USD/mes |
|---|---|---:|
| CMK (`aws_kms_key`) | 1 clave × 1.00 | **1.00** |
| Solicitudes KMS | despreciables (<0.01) | ≈0.00 |
| SNS email | < 1 000 notificaciones (free tier) | **0.00** |
| Alarmas | 10 estándar; free tier cubre 10 → 0.00. Sin free tier: 10 × 0.10 = 1.00 | **0.00–1.00** |
| **Total conservador** | | **1.00–2.00** |

Frente al margen FinOps vigente (≈6.9387 USD del presupuesto de I-000), el
incremento cabe. `AWS_COST_REAL = NOT_VERIFIED`; el free tier de alarmas y el
IVA no se asumen como garantía.

## 4. Procedimiento de prueba métrica → alarma → SNS → recepción humana

**No ejecutado** (`NOT_RUN`). Requiere el apply autorizado y la confirmación de
la suscripción. No se fuerza una caída ni se altera el servicio.

1. **Apply** del plan autorizado (Gate por SHA-256). Verificar en el plan:
   `aws_kms_key`, `aws_sns_topic`, `aws_sns_topic_subscription`,
   `aws_sns_topic_policy` y `alarm_actions` en 10 alarmas.
2. **Confirmar la suscripción**: el destinatario recibe un correo de AWS SNS y
   pulsa *Confirm subscription*. Sin esto, el topic existe pero **no entrega**.
   Comprobar `PendingConfirmation = false` (lectura).
3. **Publicación controlada al topic** (sin simular una caída):
   `aws sns publish --topic-arn <arn> --subject "PRUEBA H09-3" --message "..."`.
   Evidencia: `MessageId` devuelto y **recepción humana** en el buzón.
4. **Prueba de alarma real con métrica existente y reversible**: poner A5
   (`logs-sin-eventos`) en estado ALARM no requiere acción (ya está en ALARM por
   `IncomingLogEvents=0`); para probar `alarm_actions` sin tocar producción, usar
   `set-alarm-state` sobre una alarma de prueba temporal o esperar el cambio de
   estado natural de A1 al desplegar. **Decisión pendiente**: `set-alarm-state`
   es una mutación AWS y exige Gate propio; no se ejecutó.
5. **Verificar `ok_actions`**: tras restaurar el estado OK, comprobar la
   notificación de recuperación.
6. **Registrar**: fecha UTC, `MessageId`, estado de la alarma, receptor que
   confirma (sin publicar la dirección) y conclusión `PASS`/`FAIL`.

**Criterio de aceptación:** un mensaje de prueba recibido y confirmado por una
persona, y una transición ALARM→SNS observada. Mientras no ocurra:
`ALERT_DELIVERY = IMPLEMENTADO_LOCAL_PENDIENTE_APPLY`
(ya **no** `BLOCKED_RFC007_SNS_KMS`).

## 5. Gates y límites

- **No aplicado**: sin `terraform apply`, sin recursos SNS/KMS, sin refresh.
- **No desplegado**: el agente de H09-2 sigue sin streams; el pipeline de logs
  permanece roto (`logs-sin-eventos = ALARM`).
- **Merge** exige `APRUEBO_MERGE_PR_167_SHA_<SHA40>`.
- **Apply** exige Gate por SHA-256 del plan custodiado.
- **Suscripción** exige confirmación humana por correo; no se declara entrega
  verificada por crearla.
- El email no se versiona: tfvars de custodia + variable `sensitive` sin default.
