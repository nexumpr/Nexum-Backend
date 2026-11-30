# Cobertura de limitadores de cuota (Q17)

| Campo | Documento |
|---|---|
| Control | Q17 — cuotas por usuario/IP distribuidas, fail-closed en auth, XFF no falsificable |
| Base | `main` `e81882c` · release `v0.23.0+db129eaa9b99` |
| Resultado | **75/75 operaciones con control declarado** (62 Bearer + 13 públicas, verificado contra el OpenAPI) |

## 1. Defecto corregido

El `middleware.RateLimiter` heredado era un contador **en memoria por instancia**, confiaba en el
`X-Forwarded-For` crudo y emitía `RATE_LIMIT_EXCEEDED`, fuera del enum contractual. **No estaba
cableado en ninguna ruta** y se ha **eliminado** junto con sus pruebas. No se ha sustituido por un
segundo limitador en paralelo: la única autoridad es el limitador distribuido sobre Redis.

Además, **18 rutas autenticadas no aplicaban ninguna cuota** porque el helper se invocaba **fuera**
de la cadena de autenticación y no veía el `sub`. Se movió al lugar correcto y se les asignó clase.

| Rutas corregidas | Clase |
|---|---|
| E004 `POST /auth/logout` | `auth_logout` |
| E012/E013 `GET/PATCH /users/me` | `profile` |
| E014 `DELETE /users/me` | `account_deletion` |
| E016/E017 `/users/me/consents` | `consents` |
| E018/E019 `/users/me/onboarding` | `onboarding` |
| E020 `/users/me/export` | `export` |
| E038–E041 `/goals…` | `goals` |
| E068/E069 `/users/me/preferences` | `user_preferences` |

## 2. Matriz (resumen)

| Grupo | Rutas | Control | Límite |
|---|---:|---|---|
| Bearer autenticadas | **62** | `LimitarPorUsuario` con clase por dominio (44 previas + 18 corregidas) | por clase, 120/min salvo dominio propio |
| Públicas con cuota propia | 6 | E001 `auth_register`, E002 `auth_login`, E003 `auth_refresh`, E005 `auth_password_forgot`, E006 `auth_password_reset`, E011 `email_verification_confirm` | 5/15 min · 5–10/min · 10/15 min … |
| Públicas por IP | 4 | E022, E023, E070, E071 (`e022`, `e023`, `public_content`) | por IP |
| Pública exenta motivada | 1 | E015 aviso de privacidad (contenido estático, sin Redis) | — |
| Probes | 2 | E072/E073 `/health/live`, `/health/ready` + `/health`, `/ready` | exentos por diseño: el balanceador no puede depender de Redis |

**Total: 75 operaciones + 4 probes.**

## 3. Fail-closed y XFF

- En **autenticación** (E001/E002/E005/E006) un fallo de Redis produce **503**: no se degrada a
  “sin límite”.
- En lecturas, el limitador es tolerante a fallo de Redis y **nunca** cae a un contador local.
- La IP del visor se obtiene de la **cadena confiable** (`clientip.go`): peer privado/loopback,
  último salto público **o** privado (ENI de CloudFront bajo VPC Origin) y visor en el penúltimo.
  Una cadena no acreditable **no invoca el limitador**.

## 4. Evidencia ejecutada

- `cmd/server/rutas_limitadores_test.go`: cruza las rutas registradas (registros reales
  `registroOleada1Global..registroOleada5Global` + tabla de E001–E011) contra las **75
  operaciones** del OpenAPI y exige clase o exención motivada. **PASS**.
- `tests/security/rate_limit_test.go`: el visor de la cadena confiable ignora un `X-Forwarded-For`
  falsificado, emite `429 + Retry-After + RATE_LIMITED`, y una cadena no acreditable no invoca el
  limitador. **PASS**.
- `tests/security/adversarial_test.go`: cuota distribuida 429 con `Retry-After`; sin `sub` no
  aplica; fallo de Redis fail-open en lectura. **PASS**.

## 5. Límite declarado

La verificación **de extremo a extremo contra AWS** (XFF real atravesando CloudFront → VPC Origin →
ALB) no se ejecutó en esta unidad: requiere una prueba de carga controlada contra producción. Lo
acreditado es la política, su prueba unitaria y el despliegue de `clientip.go` en `v0.22.1+`.
