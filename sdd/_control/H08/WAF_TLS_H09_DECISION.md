# H09-2 — Decisión WAF, TLS y red (2026-11-28)

| Campo | Valor |
|---|---|
| Documento | `sdd/_control/H08/WAF_TLS_H09_DECISION.md` |
| Rama | `feat/h09-waf-tls` (worktree `h09-waf`) |
| Base | `origin/main` `1aec0932743da3e9f9975b0d61130613970b4544` |
| Autorizaciones | `APRUEBO_CONTINUACION_INTEGRAL_H09_90`, `APRUEBO_IMPLEMENTACION_WAF_H09_CONDICIONAL`, `APRUEBO_PREPARACION_TERRAFORM_PLAN_H09`, `APRUEBO_LECTURAS_AWS_H09` |
| Estado | **CÓDIGO_DECLARADO — NO_APLICADO** · `AWS_NOT_RUN` · `WAF_ACTIVO_EN_AWS=NO` · `TLS_MINIMO_EFECTIVO=TLSv1` · `TLS_1_2_VIABLE=NO` |
| No autoriza | `terraform apply/destroy/import/state`, instance refresh, merge, compra de dominio, cambio de la URL de Android |

## 1. Evidencia AWS (solo lectura, 2026-11-28)

| Consulta | Resultado | Fuente |
|---|---|---|
| `aws sts get-caller-identity` | cuenta `713797602090`, `assumed-role/AccountFullAccessRole/…` | ejecutada |
| `aws cloudfront list-distributions` | distribución `E3J7HPH5LEDS3L`, `d2lpmqy5w6x9es.cloudfront.net`; **`WebACLId=""`**; `Aliases.Quantity=0`; `ViewerCertificate` ausente (certificado por defecto); `redirect-to-https`; `HTTP2`; `GeoRestriction=none` | ejecutada |
| `aws iam simulate-principal-policy` (`us-east-1`, `aws:RequestedRegion=us-east-1`) | `wafv2:CreateWebACL`, `AssociateWebACL`, `GetWebACL`, `UpdateWebACL`, `DeleteWebACL`, `TagResource`, `PutLoggingConfiguration`, `ListWebACLs`, `cloudfront:UpdateDistribution`, `GetDistributionConfig` → **allowed**, `OrganizationsDecisionDetail=true` | ejecutada |
| `aws iam simulate-principal-policy` (`us-east-2`) | `wafv2:CreateWebACL`, `AssociateWebACL` → **allowed**, `OrganizationsDecisionDetail=true` | ejecutada |
| `aws wafv2 list-web-acls --scope CLOUDFRONT --region us-east-1` | **`[]`** — no existe ninguna WebACL global | ejecutada (excepción de lectura aprobada) |
| `aws wafv2 list-web-acls --scope REGIONAL --region us-east-2` | **`[]`** — no existe ninguna WebACL regional | ejecutada (excepción de lectura aprobada) |
| `aws acm list-certificates --region us-east-1` | **`[]`** — no hay certificados ACM | ejecutada (excepción de lectura aprobada) |
| `aws route53 list-hosted-zones` | **`[]`** — no hay ninguna zona hospedada | ejecutada (excepción de lectura aprobada) |
| `aws cloudfront get-distribution-config` | `MinTLS=TLSv1`, `CloudFrontDefaultCertificate=true`, `Aliases.Quantity=0`, `WebACLId=""`, origen `nexum-h08i-alb-privado` | ejecutada (excepción de lectura aprobada) |

Consecuencia verificada:

1. **WAF:** no hay WebACL en ningún scope; el código la declara y **no** está aplicada.
2. **TLS:** no hay certificado ACM ni zona DNS. **La ruta ACM/TLS 1.2 no es viable en esta cuenta**
   sin comprar un dominio, lo que está prohibido por la autorización vigente.

## 2. Decisión WAF: scope CLOUDFRONT (regional soportado)

| Criterio | CLOUDFRONT (elegido) | REGIONAL sobre ALB |
|---|---|---|
| Dónde inspecciona | Borde de CloudFront, antes de la distribución | Después del ALB interno, que sólo ve IPs del borde |
| IP del cliente para rate limit | **IP real del visor** (`aggregate_key_type=IP`) | Sólo vía `X-Forwarded-For` (`aggregate_key_type=FORWARDED_IP`) |
| Resistencia a suplantación de XFF | No aplica | **Limitada**: AWS WAF usa la **primera** IP del encabezado y CloudFront añade la IP del visor al XFF que envíe el cliente; un XFF propio puede desplazar el valor |
| Región de creación | `us-east-1` (obligatorio) | `us-east-2` |
| Simulación IAM+SCP | allowed | allowed |
| Coste | Igual | Igual |

Se elige **CLOUDFRONT** porque:
1. es el punto correcto para filtrar tráfico de Internet (el origen es privado y no tiene IPv4 pública);
2. elimina la dependencia y la debilidad del XFF;
3. la simulación confirma que ni IAM ni SCP bloquean `us-east-1`.

El módulo **soporta REGIONAL** (`scope = "REGIONAL"`) y, en ese caso, el rate limit usa
`forwarded_ip_config` con `X-Forwarded-For` y `fallback_behavior = MATCH` (una cabecera malformada
cuenta en la cuota en lugar de servir para evadirla). La asociación se hace con
`aws_wafv2_web_acl_association` sobre el ARN del ALB. **No se recomienda** como modo principal por la
limitación del primer elemento del XFF.

## 3. Reglas declaradas

| Prioridad | Regla | Tipo | Acción inicial |
|---|---|---|---|
| 0 | `rate-limit-ip` | Rate-based, 2 000 req / 5 min por IP | `count` |
| 10 | `common` | `AWSManagedRulesCommonRuleSet` (vendor AWS) | `count` |
| 20 | `bad-inputs` | `AWSManagedRulesKnownBadInputsRuleSet` (vendor AWS) | `count` |

- `default_action = allow`; las reglas administradas sólo observan en modo `count`.
- Métricas de CloudWatch activadas en ACL y reglas; sampled requests activado (gratuito).
- **Logging deshabilitado** (`habilitar_logging = false`): la ingesta en CloudWatch Logs no está
  presupuestada. Si se habilita, el grupo se llama `aws-waf-logs-nexum-h08i` (requisito de WAF), con
  retención configurable y **redacción de la cabecera `authorization`**.
- Sin reglas premium (Bot Control, Fraud Control, API Security): tienen coste por request y no están
  aprobadas.

## 4. TLS: estado real y ruta condicionada

### 4.1 Hecho verificado

La distribución usa el **certificado por defecto** de CloudFront y no tiene alias. Con ese certificado
AWS fija la security policy en **TLSv1** y no permite `TLSv1.2_2021`. El origen (ALB) es HTTP privado
por D2. Por tanto, el mínimo TLS del servicio público es **TLSv1**.

### 4.2 Titularidad de `nexum.finance` — NO VIABLE EN ESTA CUENTA

Hechos verificados (lecturas del 2026-11-28):

- `aws acm list-certificates --region us-east-1` → **`[]`** (ningún certificado).
- `aws route53 list-hosted-zones` → **`[]`** (ninguna zona hospedada).
- CloudFront `E3J7HPH5LEDS3L`: `CloudFrontDefaultCertificate=true`, `Aliases.Quantity=0`, `MinTLS=TLSv1`.

No existe, por tanto, ningún dominio bajo control del responsable en esta cuenta. El issuer JWT
`https://api.nexum.finance` (`internal/infrastructure/security/token.go`) es una **cadena configurada por
la aplicación**, no una prueba de control del dominio. `sdd/02-infraestructura/I-030-balanceo-https/` y
`RFC-005-ENMIENDA_I030_TLS_D2.md` ratifican expresamente el diseño sin dominio, sin ACM y sin Route 53.

**Conclusión:** emitir un certificado ACM y fijar `TLSv1.2_2021` exigiría **comprar un dominio**, lo que
está prohibido por la autorización vigente. La ruta ACM/TLS 1.2 queda **NO VIABLE EN ESTA CUENTA**, no
«pendiente de verificar». No se solicita certificado, no se compra dominio y **no se declara TLS 1.2**.

### 4.3 Código ACM condicionado (dormido, no es una solución disponible)

`modules/balanceo` conserva la rama ACM para no cerrar el diseño si el responsable aportara en el futuro
un dominio ya controlado. **No se presenta como solución**: en esta cuenta nunca se activa.

| Variable | Defecto | Efecto |
|---|---|---|
| `certificado_acm_arn` | `""` | Con valor, la distribución usaría certificado ACM (us-east-1) y `minimum_protocol_version` |
| `dominios_alternativos` | `[]` | Alias cubiertos por el certificado |
| `minimum_protocol_version` | `TLSv1.2_2021` | Sólo se aplica con certificado propio |

Preconditions: sin certificado no se admiten alias; el certificado debe ser ACM de `us-east-1`; con
certificado debe haber al menos un alias; el mínimo TLS sólo puede ser de la familia `TLSv1.2_*`.

La rama permanece **deshabilitada por defecto** y no altera la URL de Android. Para activarla haría falta
un dominio adquirido o aportado por el responsable, certificado emitido y validado en us-east-1 que cubra
**todos** los alias, verificación empírica de que `https://d2lpmqy5w6x9es.cloudfront.net` sigue sirviendo
con certificado válido y un Gate humano. Nada de eso está autorizado hoy.

### 4.4 Controles compensatorios reales (presentes)

| Control | Evidencia | Límite |
|---|---|---|
| TLS terminado en el borde | `viewer_protocol_policy = redirect-to-https` | Mínimo TLSv1 (certificado por defecto) |
| HSTS y cabeceras de seguridad en el borde | **Nuevo**: `Managed-SecurityHeadersPolicy` (gratuita) | No sube el mínimo TLS |
| Origen privado sin IPv4 pública ni NAT | `modules/red`, `modules/balanceo` | — |
| ALB interno, ingreso sólo desde prefix list de CloudFront | `modules/red` | — |
| VPC Origin (el ALB no es alcanzable desde Internet) | `aws_cloudfront_vpc_origin` | — |
| `drop_invalid_header_fields = true` | `aws_lb.principal` | — |
| `desync_mitigation_mode = defensive` | **Declarado explícitamente** (antes implícito) | — |
| `xff_header_processing_mode = append` | **Declarado explícitamente** | No corrige el mínimo TLS |
| Rate limiting distribuido + JWT RS256 + Argon2id | A-050/A-080 | No sustituye TLS moderno |

## 5. Protección de borrado del ALB

- `alb_proteccion_borrado = true` por defecto en `envs/h08i` y en `modules/balanceo` (coste 0).
- Efecto: `terraform destroy` **falla** mientras esté activa. Procedimiento de teardown autorizado:
  1. Gate humano que autorice el apagado.
  2. `terraform apply -var 'alb_proteccion_borrado=false'` con plan custodiado por SHA-256.
  3. `terraform destroy` con su propio Gate.
  4. Si el destroy se cancela, restaurar `true` en el siguiente apply.
- No afecta a `instance refresh`, al ASG ni al tráfico.

## 6. Coste estimado (FinOps)

Tarifas **documentadas** en `aws.amazon.com/waf/pricing/` (consultado 2026-11-28), vigentes hasta
2027-01-31; el cambio de modelo de esa fecha queda fuera del alcance académico (2026-12-02):

| Concepto | Tarifa | Cantidad | Mensual | 4 días (28-nov → 2-dic) |
|---|---|---|---|---|
| Web ACL | 5.00 USD/mes | 1 | 5.00 | 0.6667 |
| Reglas | 1.00 USD/mes | 3 (rate + 2 managed) | 3.00 | 0.4000 |
| Requests | 0.60 USD/millón | < 1 M | ≈0.00 | ≈0.00 |
| **Total fijo** | — | — | **8.00** | **1.0667** |
| CloudWatch metrics | 0.30 USD/métrica/mes tras 10 gratis | 8–20 (no verificado) | 0.00–3.00 | 0.00–0.40 |
| Logging WAF | Ingesta 0.50 USD/GB | **deshabilitado** | 0.00 | 0.00 |

- Coste fijo comprometido al crear la WebACL: **8.00 USD/mes**, exista o no asociación.
- `WAF_METRICS_COST = NOT_VERIFIED`: el número exacto de métricas por regla no se midió.
- Comparación con el margen de H09-90: 0.30 USD/día de holgura; el WAF consume ≈**0.267 USD/día**.
  Cabe en 4 días (≈1.07 USD) pero deja la holgura en ≈0.03 USD/día. **El Gate de apply debe aprobar
  explícitamente este consumo** o reducir alcance (p. ej. no crear la WebACL hasta el día de la
  evaluación). Con logging habilitado el margen se agotaría.

## 7. Rollback

| Cambio | Rollback | Efecto |
|---|---|---|
| WebACL creada | `waf_habilitado = false` + apply autorizado | Destruye WebACL y reglas; deja de facturar |
| WAF asociado | `web_acl_arn = ""` (o `waf_habilitado=false`) | CloudFront deja de inspeccionar; AWS-0011 vuelve a aplicar |
| Modo `block` | `waf_modo = "count"` | Deja de bloquear sin desasociar |
| HSTS | `cloudfront_habilitar_hsts = false` | CloudFront deja de añadir la cabecera |
| Protección de borrado | `alb_proteccion_borrado = false` | Permite destroy |

Ningún rollback requiere `instance refresh` ni cambia la URL de Android. Todos exigen plan, Gate y
`terraform apply` autorizado.

## 8. Lo que queda bloqueado

- `terraform apply` (WAF, HSTS y deletion protection no están en AWS).
- `terraform plan` con el tfvars de custodia (requiere Gate de plan y sesión válida).
- Transición `count → block` (Gate propio con métricas reales).
- **TLS 1.2: NO VIABLE EN ESTA CUENTA** — exigiría comprar un dominio, prohibido. El código ACM queda
  dormido y no se presenta como solución.
