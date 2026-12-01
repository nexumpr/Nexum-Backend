# Aceptación formal de riesgo residual — cifrado administrado por AWS (Q19)

**Estado: RATIFICADA por el administrador el 2026-12-01** (frase `ACEPTO_RIESGO_RESIDUAL_Q19_CIFRADO_AWS_ADMINISTRADO_H09`, respuesta `ACEPTO_RIESGO_RESIDUAL_Q19` al Gate del chat). No se introduce CMK, rotación, reinicio, coste ni cambio de infraestructura para mejorar la puntuación. La clasificación conservadora sigue siendo **PARTIAL** (no hay CMK); por el criterio original (que admite aceptación formal) se evalúa **PASS** en el escenario B, a juicio del auditor.

## Hechos verificados (2026-12-01)

| Recurso | Cifrado en reposo | Tránsito | Clave |
|---|---|---|---|
| DynamoDB `NEXUM_CORE_H08I` | SSE-KMS | TLS | clave administrada por AWS (`KeyManager=AWS`, `Enabled`, rotación anual automática); PITR activo; deletion protection |
| Redis `nexum-h08i-redis` | `AtRestEncryptionEnabled=true` | `TransitEncryptionEnabled=true`, modo `required` | clave de servicio (sin `KmsKeyId`); sin Multi-AZ ni failover (decisión vigente) |
| S3 (artefactos y secretos) | SSE-S3 `AES256` | TLS; Block Public Access | administrada por S3 |
| CloudWatch Logs | sin KMS; retención 7 d | TLS | — |

## Riesgo que se acepta

Los datos en reposo quedan cifrados con claves administradas por AWS y no con una CMK propia: el control de rotación, la política de claves y la capacidad de revocar el acceso de AWS a la clave **no** están bajo control exclusivo de Nexum. Quien tenga permisos IAM sobre DynamoDB/S3/ElastiCache accede en claro a los datos mediante el servicio.

## Mitigaciones existentes

IAM de mínimo privilegio (DynamoDB sin `Scan`, `LeadingKeys`, ARN exactos de objetos S3), bucket de secretos legible solo por el rol runtime, sin IPv4 pública ni NAT, redes privadas, redacción de PII en logs, PITR y deletion protection, Gates humanos para toda mutación productiva.

## Por qué no se cambia ahora

Una CMK propia para DynamoDB exige migración de cifrado de la tabla; para Redis exige recrear el grupo de replicación (reinicio/pérdida de sesiones); ambas implican coste y riesgo de disponibilidad en el cierre de H09 y no corrigen una vulnerabilidad demostrada.

## Condiciones de revisión

Reevaluar antes de manejar datos financieros reales de producción a gran escala, ante requisitos regulatorios que exijan CMK o tras 180 días.

## Ratificación

Frase registrada: **`ACEPTO_RIESGO_RESIDUAL_Q19_CIFRADO_AWS_ADMINISTRADO_H09`** (2026-12-01, administrador, en el chat de la sesión).
Esta aceptación **no** declara cumplimiento bancario ni regulatorio.
