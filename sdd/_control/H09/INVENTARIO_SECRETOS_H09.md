# Inventario y calendario de rotación de secretos (H09) — 2026-12-01

Solo **nombres**, propósito, dueño, impacto y fechas. Ningún valor. **No se rota nada con este documento**: cada rotación exige Gate propio, ventana y verificación posterior.
Fuente de los nombres: variables del bundle de secretos `v5` (`s3://nexum-h08i-secretos-…/nexum/secrets/v5/secrets.json`, cifrado SSE, legible solo por el rol runtime y el publicador). Dueño de todos: administrador (única persona con Gate de rotación).

| Secreto (variable) | Propósito | Dónde vive | Última rotación | Impacto de rotarlo | Estrategia de rotación | Frecuencia propuesta | Primera fecha propuesta |
|---|---|---|---|---|---|---|---|
| `REDIS_USER` / `REDIS_PASSWORD` | Autenticación RBAC de Redis (sesiones, cuotas, workers) | bundle v5 + usuario RBAC en ElastiCache | **2026-11-30** (rotación tras exposición; `PasswordCount=1`, plan sin drift) | Reinicio coordinado de los dos nodos para releer el bundle (sin caída con refresh gradual) | Crear contraseña nueva en el usuario RBAC (dos contraseñas durante la transición) → publicar bundle nuevo → refresh gradual → retirar la antigua | 90 días | 2027-02-28 |
| `JWT_PRIVATE_KEY_PEM_B64` + `JWT_KEY_ID` | Firma RS256 de access tokens | bundle v5 | no consta | Sin corte si el keyring conserva la clave pública anterior hasta expirar los access tokens (15 min) y los refresh dependen de sesión | Alta de `kid` nuevo en el keyring, publicar, refresh gradual; retirar `kid` anterior tras 24 h (**diseño**: el cargador de `kid` previos no existe en `cmd/`; ver «Política de rotación», hecho 1) | 180 días | 2027-03-01 (o antes si hay sospecha) |
| `NEXUM_PUSH_TOKEN_KEY_B64` | Clave AES de cifrado de tokens FCM guardados | bundle v5 | no consta | **Alto**: los tokens ya cifrados dejan de descifrar; Android debe volver a registrar dispositivos | Solo con soporte de doble clave o ventana de re-registro coordinada con Android | 12 meses o ante sospecha | 2027-12-01 (no antes de coordinar con Android) |
| `NEXUM_NOTIFICATION_CURSOR_KEY_B64` | Firma de cursores de paginación de notificaciones | bundle v5 | no consta | Bajo: cursores en vuelo inválidos; el cliente vuelve a la primera página | Publicar clave nueva y refresh gradual | 180 días | 2027-03-01 |
| `LOGIN_RATE_LIMIT_HMAC_KEY_B64` | HMAC de claves del limitador de login | bundle v5 | no consta | Bajo: se reinician contadores | Publicar clave nueva y refresh gradual | 180 días | 2027-03-01 |
| `PASSWORD_RESET_SEAL_KEY_B64` | Sellado de tokens de recuperación | bundle v5 | no consta | Bajo: invalida tokens de recuperación pendientes (TTL de 15–30 min) | Publicar clave nueva y refresh gradual | 180 días | 2027-03-01 |
| `NEXUM_FCM_CREDENTIALS_JSON` (+ `NEXUM_FCM_PROJECT_ID`) | Cuenta de servicio de Firebase para enviar push | bundle v5 | no consta | Medio: requiere nueva clave en la consola de Firebase | Crear clave nueva en Firebase, publicar bundle, refresh gradual, revocar la anterior (Firebase queda fuera de este alcance) | 12 meses | 2027-12-01 |
| SES | Envío de correo | **No hay credencial estática**: el runtime usa el rol IAM de la instancia; `NEXUM_SES_FROM_EMAIL` es una dirección, no un secreto | n/a | n/a | n/a | n/a | n/a |
| Cuentas sintéticas de certificación (A purgada, B) | Pruebas | DPAPI en `C:\Nexum-Custodia\H09-CERT-V0240` (usuario Windows) | 2026-12-01 | Solo pruebas | Eliminar B y la custodia al cerrar la auditoría (con Gate) | — | Al cierre de la auditoría |

**Reglas:** los secretos nunca se imprimen ni se versionan; se publican solo por el rol publicador con SHA-256 autorizado; cada bundle se identifica por versión y SHA-256 (v5: `33F4EBC2…4333`). Las fechas «no consta» se completarán con la fecha de creación al rotar por primera vez; hasta entonces el control Q6 no puede declararse PASS por rotación, sino por inventario + revocación + saneamiento.

---

## Política de rotación de secretos — RATIFICADA DOCUMENTALMENTE (2026-12-02)

| Campo | Valor |
|---|---|
| Estado | **RATIFICADA solo a nivel documental por `nexumpr` el 2026-12-02**, con plazos, responsables, tolerancias y condiciones de abajo, **excepto** la condición 5 (aceptación anticipada de cortes por rotación JWT), que NO se ratificó: la rotación JWT sin coexistencia exige RFC y Gate específico antes de ejecutarse, priorizando continuidad de sesiones y disponibilidad. No se implementa ahora el cargador de claves anteriores ni se ejecuta ninguna rotación |
| Qué es | Documento de gobierno. **No rota nada, no promete fechas de ejecución y no acredita rotación real** (`NOT_RUN` toda rotación salvo Redis 2026-11-30) |
| Qué no es | No afirma cumplimiento normativo. Q6 sigue sin PASS por rotación (ver nota anterior) |
| Fuentes | Este inventario; `sdd/_control/H08/PROCEDIMIENTO_ROTACION_CLAVES_FCM.md`; `sdd/_control/H08/ROTACION_SECRETOS_I060.md`; `sdd/_control/H08/INCIDENTE_REDIS_CIERRE_H09.md`; `REDIS_RBAC_2026-11-28.md`; `herramientas/ensayar_rotacion_secretos_h09.py` (ensayo sintético local); código en `internal/infrastructure/security/` y `cmd/server/oleada4_secrets.go` |

### Hechos técnicos que condicionan la política (verificados en código, no en producción)

1. **JWT**: el verificador admite varios `kid` (`AddVerificationKey`), pero **ningún cargador de `cmd/` lo alimenta**: el runtime solo lee `JWT_PRIVATE_KEY_PEM_B64` y `JWT_KEY_ID`. La coexistencia de claves públicas anteriores que describe la fila JWT de la tabla **no es hoy configurable**. Rotar equivale a un corte: los access tokens vigentes (15 min) fallan y el cliente renueva con el refresh opaco (que no depende de la clave JWT, según A-050). Ese comportamiento es **inferido del diseño, no probado en producción**.
2. **Clave de push** (`NEXUM_PUSH_TOKEN_KEY_B64`): una sola clave AES-GCM, sin `key_id`; sin doble clave, rotarla vuelve ilegibles los tokens guardados (re-registro Android). Las decisiones D-ROT-01..05 siguen `PENDIENTE` y el cargador de doble clave `NOT_IMPLEMENTED`. **Corrección:** el procedimiento H08 recomienda HMAC con `key_id` como diseño futuro; el código actual cifra (AES-GCM).
3. **Cursor, HMAC de login, sello de recuperación**: una sola clave cada una, sin coexistencia; el efecto de rotar es acotado (cursores en vuelo, contadores, tokens de recuperación pendientes).
4. **Redis**: la IaC admite lista de contraseñas (`redis_passwords_aplicacion`), por lo que la transición con dos contraseñas es viable; el rechazo efectivo de la contraseña antigua **no se pudo acreditar** (sin ruta de red; `INCIDENTE_REDIS_CIERRE_H09.md` §7).
5. **Bundle v5**: SSE-S3 (sin CMK, riesgo Q19 aceptado); publicación por el rol publicador con SHA-256 autorizado y escritura condicional `If-Match`; cada rotación genera un bundle nuevo (v6, …) y un refresh gradual de los dos nodos (nunca ambos a la vez). Rollback = republicar la versión anterior, solo mientras la credencial anterior siga vigente en su sistema de origen.
6. **No existe automatización ni recordatorio** de vencimientos en el repositorio. El cumplimiento depende del administrador (aprobación unipersonal, sin cuatro ojos).

### Política por familia

Común a todas: responsable = administrador (`nexumpr`); cada rotación requiere Gate propio por `AskUserQuestion`, ventana, dos nodos sanos antes y después, bundle identificado por versión y SHA-256, y evidencia sanitizada (nunca valores). Ninguna rotación se ejecuta por este documento.

| Familia | Finalidad | Ubicación lógica | Última rotación acreditada | Periodicidad propuesta y justificación |
|---|---|---|---|---|
| JWT RS256 (`JWT_PRIVATE_KEY_PEM_B64`, `JWT_KEY_ID`) | Firma de access tokens | Bundle v5 | **Sin evidencia** | **180 días**. Rotación sencilla pero con corte de access tokens (hecho 1); no se propone plazo menor para no forzar renovaciones masivas sin ganancia clara. Pasar a coexistencia exige código nuevo (cargador de `kid` previos), no propuesto aquí |
| HMAC de cursores (`NEXUM_NOTIFICATION_CURSOR_KEY_B64`) | Firma de cursores de paginación | Bundle v5 | **Sin evidencia** | **180 días**. Impacto bajo y reversible (el cliente reinicia la paginación) |
| HMAC de login y sello de recuperación (`LOGIN_RATE_LIMIT_HMAC_KEY_B64`, `PASSWORD_RESET_SEAL_KEY_B64`) | Limitador de login y sellado de tokens de recuperación | Bundle v5 | **Sin evidencia** | **180 días**, en la misma ventana que JWT y cursor (un único bundle y un único refresh). Impacto bajo |
| Secretos de push (`NEXUM_PUSH_TOKEN_KEY_B64`) | Cifrado en reposo de tokens FCM guardados | Bundle v5 | **Sin evidencia** | **Periódica condicionada**: no antes de implementar y probar el cargador de doble clave (D-ROT-01..05) o de acordar con Android una ventana de re-registro. Mientras tanto solo extraordinaria. Con doble clave: 12 meses. No se promete una fecha que el código actual no puede cumplir sin pérdida de datos |
| Credenciales FCM (`NEXUM_FCM_CREDENTIALS_JSON`, `NEXUM_FCM_PROJECT_ID`) | Cuenta de servicio de Firebase para enviar push | Bundle v5; clave emitida en la consola de Firebase | **Sin evidencia** | **12 meses**. Clave nueva, publicación, verificación y revocación de la anterior en Firebase. La entrega FCM E2E sigue `NOT_VERIFIED`, así que la verificación posterior se limita a carga/arranque hasta que exista prueba de envío |
| Credenciales Redis (`REDIS_USER`, `REDIS_PASSWORD`) | Autenticación RBAC (sesiones, cuotas, workers) | Bundle v5 y usuario RBAC `nexum-app` en ElastiCache | **2026-11-30** (rotación por incidente; configuración con `PasswordCount=1` y plan sin cambios; rechazo efectivo de la antigua `NOT_RUN`) | **90 días**. Única credencial de red con exposición previa y con transición de dos contraseñas disponible en la IaC. Primera: 2027-02-28 |
| Bundle de secretos v5 (contenedor) | Entrega de variables al runtime | S3 con SSE-S3, legible por el rol runtime y el publicador | v5 publicado tras la rotación Redis (**2026-11-30**); el contenedor no se rota como tal | Sin periodo propio: **se republica en cada rotación de un miembro** y ante cambio de plantilla de variables. Cada versión se identifica por SHA-256; las anteriores se conservan solo mientras sirvan de rollback y se retiran con Gate de saneamiento |
| Identidades operativas (perfil AWS `nexum` y MFA del administrador, accesos de GitHub, custodia local DPAPI, cuentas sintéticas de certificación) | Operación, CI/CD y pruebas | Fuera del repositorio (IAM, GitHub, directorio local de custodia) | **Sin evidencia** (el repositorio no inventaría credenciales estáticas; la prueba OIDC usa credenciales temporales) | **90 días** para toda credencial estática que exista (si no hay ninguna, «n/a» tras inventariarlas); revisión al cambiar de titular. Las cuentas sintéticas se eliminan al cerrar la auditoría. Lo que requiera lectura sensible lo ejecuta el administrador (clase B) |

### Procedimiento, validaciones y verificación

| Familia | Procedimiento autorizado existente | Validaciones previas | Compatibilidad durante la transición | Verificación posterior | Rollback | Evidencia requerida |
|---|---|---|---|---|---|---|
| JWT | Bundle nuevo + refresh gradual (`ROTACION_SECRETOS_I060.md`; ensayo local `ensayar_rotacion_secretos_h09.py`). No hay procedimiento de coexistencia | Dos nodos sanos; `kid` nuevo distinto; bundle v6 validado con la herramienta de ensayo contra v5 (variables obligatorias presentes) | **Ninguna** (hecho 1): corte de access tokens ≤15 min; el refresh opaco sigue válido | Login y refresh reales y una ruta Bearer en ambos nodos tras el refresh | Republicar v5 (conservar la clave anterior hasta cerrar la ventana) | Fecha, versión y SHA-256 del bundle, `kid` (no la clave), resultado HTTP sanitizado |
| Cursor, HMAC de login, sello de recuperación | Igual; coexistencia de cursor de 72 h solo en el diseño D-ROT-04 (no implementado) | Igual | Ninguna: cursores en vuelo inválidos, contadores reiniciados, recuperaciones pendientes invalidadas (TTL 15–30 min) | Primera página de notificaciones; solicitud de recuperación nueva; login | Republicar la versión anterior | Igual |
| Push | `PROCEDIMIENTO_ROTACION_CLAVES_FCM.md` (Fases 0–6, **no ejecutado**, depende de un cargador inexistente) | Cumplir D-ROT-01..05, cargador implementado y probado, coordinación con Android | Solo con doble clave; sin ella, re-registro de dispositivos | Registro y lectura de un dispositivo de prueba; sin 500 | §5 del procedimiento H08 (clave anterior conservada) | Igual, más prueba de re-registro |
| FCM | Fila FCM de la tabla superior (Firebase queda fuera del repositorio) | Clave nueva creada por el administrador; JSON validado localmente sin imprimirlo | Ambas claves de Firebase activas hasta verificar | Arranque del worker sin error; envío de prueba solo si se autoriza (hoy `NOT_VERIFIED`) | Mantener la clave anterior activa hasta verificar; después no es reversible | Igual; sin identificadores reales |
| Redis | Dos contraseñas en el usuario RBAC → bundle nuevo → refresh gradual → retirar la antigua (`REDIS_RBAC_2026-11-28.md`, `INCIDENTE_REDIS_CIERRE_H09.md`); apply con `herramientas/procedimiento_apply_h09.ps1` (plan y SHA-256) | Plan revisado, guardia `PLAN_ACEPTADO`, release vigente de Terraform (`release-oidc-ro-20261202111458.tfvars`; preservar `iam_enable_oidc_prueba_ro_role=true` e `iam_oidc_prueba_provider_arn`; no usar `release-faseD-v0240.tfvars`) | Dos contraseñas simultáneas hasta confirmar ambos nodos | `PasswordCount` esperado, readiness de flota, plan sin cambios. Rechazo efectivo de la antigua: `NOT_RUN` salvo ruta autorizada | Conservar la contraseña antigua en la lista hasta cerrar la verificación | Igual, más `PasswordCount` y SHA-256 del plan |
| Bundle v5 | Publicación condicional (`If-Match`) por el rol publicador con SHA-256 autorizado | Esquema compatible con el bootstrap; ninguna variable obligatoria eliminada | Nunca reiniciar los dos nodos a la vez | Cada nodo carga la versión nueva (readiness) | Republicar la versión previa | SHA-256 de cada versión |
| Identidades operativas | Ninguno específico en el repositorio (I-060 define MFA y rotación sin procedimiento ejecutable) | Inventario previo hecho por el administrador | Emitir la nueva antes de revocar la anterior | Una operación de solo lectura con la identidad nueva | No aplica (se emite otra) | Fecha y tipo de credencial, sin identificadores |

### Rotación extraordinaria ante incidente

Disparadores: exposición o sospecha de exposición de un valor (impresión, log, copia local o en Git), salida de una persona con acceso, compromiso de una identidad operativa, alerta de gitleaks/SAST sobre un valor real.

1. Se rota la familia afectada y las que comparten el medio de exposición, sin esperar al calendario; la coexistencia se acorta u omite aceptando el efecto declarado (JWT y cursor: corte breve; push: re-registro de dispositivos con Gate específico).
2. Gate propio e inmediato por `AskUserQuestion`, con el efecto declarado.
3. Se revoca primero lo comprometido en su sistema de origen cuando es posible (Redis: lista de contraseñas; Firebase: clave; GitHub/IAM: credencial) y después se publica el bundle.
4. Se registra el incidente (`MATRIZ_INCIDENTES.md`) y, tras rotar, se sanean las copias locales con Gate. Lección del incidente Redis de 2026-11-30: acreditar por separado lo configurado y lo efectivamente rechazado.
5. El calendario se reinicia desde la fecha de la rotación extraordinaria.

### Condiciones ratificadas (2026-12-02; la 5 NO fue ratificada)

Gate documental único, resuelto por `nexumpr` en el chat: ratificadas las condiciones 1-4 y 6-8; la 5 queda sin aceptar. Ratificar supone aceptar que:

1. **Periodicidades**: Redis 90 días; JWT, cursor, HMAC de login y sello de recuperación 180 días (una sola ventana); FCM 12 meses; identidades operativas estáticas 90 días.
2. **Primeras fechas límite**: Redis 2027-02-28; ventana de 180 días 2027-03-01; FCM 2027-12-01. Para las familias «sin evidencia», la fecha de última rotación se fija al rotar por primera vez.
3. **Tolerancia**: hasta 15 días de retraso con excepción escrita; pasado ese plazo se registra como incumplimiento de la propia política.
4. **Clave de push**: sin rotación periódica hasta decidir D-ROT-01..05 e implementar el cargador de doble clave. Plazo propuesto para esa decisión: **2027-03-31**, o aceptar expresamente que solo habrá rotación extraordinaria.
5. **JWT sin coexistencia — NO ratificada la aceptación del corte**: el propietario no acepta de antemano interrupciones por rotación JWT. Antes de rotar JWT se evalúa mediante RFC y Gate específico (continuidad de sesiones y disponibilidad primero). No se implementa ahora el cargador de `kid` previos.
6. **Identidades operativas**: el administrador entrega un inventario de credenciales estáticas (sin valores) antes de **2027-01-15**; hasta entonces su estado es «sin evidencia».
7. **Cada rotación sigue exigiendo su propio Gate**, ventana y evidencia sanitizada; esta ratificación no autoriza ninguna ejecución.
8. **Límite reconocido**: no hay recordatorios automáticos ni cuatro ojos; el cumplimiento depende del administrador. La ratificación no declara cumplimiento normativo ni cambia Q6 ni Q19.

### Limitaciones

- Estado: **ratificado solo documentalmente** (salvo la condición 5), no ejecutado y no probado en producción. Lo implementado se limita al ensayo sintético local y a la rotación Redis ya registrada.
- Última rotación acreditada: solo Redis. Las demás familias figuran «sin evidencia».
- Los cortes descritos se infieren del código y de las specs; no se midieron en AWS.
