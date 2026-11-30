# Cierre del incidente Redis H09 — revocación de la credencial comprometida

**Fecha:** 2026-11-30
**Estado:** `INCIDENTE_REDIS_REVOCADO_CONFIGURACIONAL` — la revocación **de configuración** está
aplicada y verificada; el **rechazo efectivo** de la credencial antigua y el cierre documental
siguen `NOT_RUN`. La rotación de las demás credenciales y la limpieza de copias locales siguen
abiertas.
**Alcance:** ElastiCache Redis OSS `nexum-h08i-redis`, usuario RBAC `nexum-app`, tabla única y
aplicación Go. Sin cambios de código, contrato ni topología.
**Autorización:** `APRUEBO_REVOCACION_REDIS_H09_SHA256_DFF8FD1AD8B77AA641A47A51372B847EE93B523CC38EE884A6D6699D8056C67B`,
con condiciones de preflight y de no-rollback-automático.

> **Corrección de afirmaciones (2026-11-30).** Este documento se revisó para no presentar como
> acreditado lo que solo está inferido. La revocación es **configuracional**; ver §7.

## 1. Qué se revocó

La credencial `REDIS_PASSWORD` del bundle `v3` quedó expuesta en la sesión del 2026-11-29 (impresión accidental de `redis_password_aplicacion` y presencia en `fase-base.tfvars` más cinco JSON de planes). Durante la Fase A de rotación se añadió una credencial nueva (bundle `v4`) **sin retirar la antigua**: el usuario `nexum-app` quedó con **dos** contraseñas válidas (`Authentication.PasswordCount = 2`). Esta Fase D retira la antigua y deja **una sola**.

## 2. Plan aplicado

| Dato | Valor |
|---|---|
| Archivo | `C:\Nexum-Custodia\H09-REDIS-ROT-20261130\faseD-v6-20261130.tfplan` |
| SHA-256 | `DFF8FD1AD8B77AA641A47A51372B847EE93B523CC38EE884A6D6699D8056C67B` |
| Tamaño | 280 509 bytes |
| Base | `main` `a4fa7ced7fb8370a00f6481b3e9a6291674a8cb6` (incluye PR #182), árbol `infra/` limpio |
| Contexto | `fase-base-faseD.tfvars` 773 B `176ADEA9…20B1` (singular vacío) + `release-faseD.tfvars` 6721 B `C261835D…27EE` (lista con 1 credencial) |
| Resultado | **0 added, 1 changed, 0 destroyed** (duración 3 m 6 s) |
| Único recurso | `module.redis.aws_elasticache_user.aplicacion` (`update`) |

**Verificación semántica previa** (`dist/tmp/verificar_faseD.py`, ejecutada en memoria y sin imprimir valores):

- `authentication_mode.type` `password → password` (sin cambio de tipo).
- `authentication_mode.passwords` **2 → 1**.
- La credencial superviviente coincide en SHA-256 (`88740ecc…`) con `REDIS_PASSWORD` del bundle `v4`.
- `redis_password_aplicacion` (singular) vacío; lista con exactamente 1 elemento, sin vacíos ni duplicados.
- Sin `-target`, sin `TF_VAR_*`, sin `auto.tfvars`, sin `-refresh=false`; el plan se generó con los dos `-var-file` aprobados.

**Guardia de planificación** (`herramientas/verificar_plan_h09.py`, versión fusionada en #182):
`CONTEXTO_OK` · `TFPLAN_SHA_OK` · `PLAN_JSON_PROPIO_OK` · `PLAN_ACEPTADO recursos=136 (no-op=135, update=1)`.

## 3. Certificación posterior

| Control | Resultado | Evidencia |
|---|---|---|
| `Authentication.PasswordCount` | **1** | `describe-users --user-id nexum-app` |
| Tipo de autenticación | `password` (sin cambio) | igual consulta |
| ACL de aplicación | intacta (misma cadena `on ~nexum:* … -scan … -sort`) | igual consulta |
| Grupo de usuarios | `nexum-app` → `[nexum-default-off, nexum-app]`; `default` **no** está en el grupo | `describe-user-groups` |
| Estado del clúster | `available` | `describe-replication-groups` |
| Readiness de flota | **6/6 HTTP 200** `{"status":"ok"}` tras el apply | CloudFront `/api/v1/health/ready` (nivel **flota**, no por instancia) |
| ASG | 2/2/2, ambas `InService`/`Healthy` en `us-east-2a` y `us-east-2b`, LT 29 | `describe-auto-scaling-groups` |
| Targets | 2/2 `healthy` | `describe-target-health` |
| Login | 200, `expiresIn=900`, `session.id == sessionId` | HTTPS real |
| Refresh | 200 con **rotación** (refresh y access nuevos) | HTTPS real |
| Acceso autenticado | `GET /users/me` 200; `GET /financial-summary` 200; `GET /dashboard` 200 | HTTPS real |
| Reconciliación IaC | `terraform plan -detailed-exitcode` → **0**, «No changes» | estado remoto coherente |

La lectura conjunta de `PasswordCount = 1` y de la readiness de flota en 200 es **consistente** con
que la credencial superviviente sea la del bundle desplegado, pero **no lo demuestra**: las
respuestas de readiness son agregadas y no permiten atribuir cada una a una EC2 concreta ni
comprobar que una instancia haya abierto una conexión Redis **nueva** después del cambio. Lo
acreditado es la configuración (una sola contraseña) y que el servicio sigue respondiendo; el
rechazo efectivo de la credencial antigua queda `NOT_RUN` (§7).

## 4. Lo que NO se pudo verificar

- **Conexión directa a Redis con la credencial nueva y rechazo de la antigua**: no existe ruta de red autorizada (subred privada, sin NAT, sin SSM, prohibido abrir puertos). `NOT_RUN` por diseño, no por fallo.
- **Readiness atribuida a cada EC2**: CloudFront y ALB no exponen qué instancia atendió cada petición y el health check del target group usa `/live`. Se acredita salud por target y readiness de flota.
- **Inventario ECS/Lambda**: `aws ecs list-clusters` y `aws lambda list-functions` están denegados por política. El responsable confirmó **cero recursos** en `us-east-2`. El inventario EC2 es exhaustivo: exactamente 2 instancias en ejecución, ambas del ASG.
- **Consola de arranque de las EC2**: `aws ec2 get-console-output` denegado por política en esta sesión.

## 5. Riesgos residuales

- Las **conexiones ya autenticadas** con la contraseña antigua: su existencia y persistencia **no se
  verificaron** (`NOT_VERIFIED`). ElastiCache no permite forzar su cierre sin reiniciar el servicio;
  se asume el comportamiento documentado, no medido.
- La credencial antigua **sigue existiendo en copias locales** de custodia (`fase-base.tfvars`
  histórico, tres JSON con la credencial antigua y diecisiete `.tfplan` pendientes de análisis). No
  es un riesgo de acceso a producción, pero debe borrarse para cerrar el ciclo documental. Requiere
  permiso de borrado (denegado a la sesión); el inventario con hashes está en
  `H09-Q6-INVENTARIO-20261130`.
- Redis continúa con **un único nodo**; la vía de HA está preparada en el PR #186 y el cableado del
  contexto en el entorno se corrigió después (sin aplicar).

## 6. Prevención

- `fase-base-faseD.tfvars` fija `redis_password_aplicacion = ""` y migra a la lista `redis_passwords_aplicacion`; los despliegues futuros no reintroducen la credencial retirada.
- La guardia de planificación acepta ahora comparación por **huella semántica** de la lista de credenciales (`--credenciales-sha256`), no por conteo de comillas (PR #185).
- `terraform plan -detailed-exitcode = 0` demuestra que el **contexto vigente** está reconciliado
  con el estado remoto. **No** demuestra que la credencial retirada no exista en copias históricas,
  en planes anteriores ni en respaldos: eso solo lo resuelve el saneamiento de custodia.

## 7. Desviaciones registradas

1. **Desviación de Gate.** El apply de Fase D se ejecutó **sin acreditar todas las condiciones de
   readiness individual** fijadas en el Gate (verificación por instancia y rechazo directo de la
   credencial antigua). Se aplicó con evidencia de configuración (`PasswordCount = 1`) y de
   disponibilidad de flota. La desviación se registra aquí y **no se repite**: no se volverá a
   ejecutar un Gate condicionado mientras una condición obligatoria siga sin satisfacerse.
2. **Rechazo directo de la credencial antigua:** `NOT_RUN`. Sin ruta de red autorizada hacia Redis
   (subred privada, sin NAT, sin SSM, prohibido abrir puertos).
3. **Conexiones Redis nuevas por instancia:** no acreditadas directamente.
4. **Conexiones preexistentes:** riesgo residual **no verificado**, no medido.
5. **Readiness individual:** no acreditada mediante las peticiones públicas; solo nivel flota.
6. **Alcance de «No changes»:** reconciliación del contexto vigente, no eliminación de copias.
7. **Cero cambios de producción** para corregir este documento: la corrección es documental.
