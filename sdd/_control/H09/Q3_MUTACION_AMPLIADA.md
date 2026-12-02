# Q3 — Mutation testing ampliado (perfil `seguridad`)

| Campo | Valor |
|---|---|
| Fecha | 2026-12-02 |
| Estado | Evidencia aportada; la interpretación y la acreditación de Q3 corresponden a la auditoría independiente |
| Base | `origin/main` 6efec27 (sin cambios en `internal/`, `cmd/`, `pkg/`) |
| Herramienta | `herramientas/mutacion_go.py --perfil seguridad` (overlay; el código original nunca se modifica) |

## 1. Alcance exacto

16 archivos Go de seguridad/finanzas/identidad/movimientos, 8 grupos. **No es cobertura global del backend** y no afirma ausencia de vulnerabilidades.

## 2. Contabilidad del catálogo

190 mutantes definidos (IDs únicos): 5 base (`MUTANTES`) + 10 extra de dinero (`MONEY_EXTRA`) + 175 en `mutantes_seguridad.py`.
190 = 185 válidos + 5 equivalentes justificados. No hay inválidos ni no alcanzables. La cifra «196» citada antes era errónea (no existen seis mutantes adicionales).

## 3. Resultado

Evidencia compuesta por dos ejecuciones:

1. Corrida completa (16 archivos, `--paralelo 3`, 646 s, 2026-12-02): 185 válidos, 184 eliminados, 1 superviviente (I16), 5 equivalentes. Puntuación 0.9946. `Q3_MUTACION_corrida_completa.json` (SHA-256 del blob versionado, LF, `36b18081384592851f4f39ad9b4adf402be7eff79b5eb309927c7efc83d34027`).
2. Tras añadir únicamente la variación `fecha` a `TestMutHashV1CadaCampoSemanticoCambiaElHash`, ejecución focalizada de `movements/movements.go` (95 s): 16 válidos, 16 eliminados, 0 supervivientes, exit 0. `Q3_MUTACION_i16_movements.json` (SHA-256 del blob versionado, LF, `ea3d8910f90ac22dca48d828f4c81b4cbf08ec30de061b7042f425cce1fb53bb`).

Consolidación: I16 pasa de superviviente a eliminado; 185/185 válidos eliminados (1.0) **por composición de dos ejecuciones**, no por una corrida única sobre el estado final. La prueba nueva solo añade una variación de entrada; no se modificó ninguna otra prueba ni código de producción, por lo que no puede revivir mutantes ya eliminados (no se re-ejecutó el resto: se declara como limitación).

| Grupo | Válidos | Eliminados | Superv. | Equivalentes | Puntuación |
|---|---|---|---|---|---|
| domain/money | 15 | 15 | 0 | 0 | 1.0 |
| domain/financial (calculation, split) | 11 | 11 | 0 | F7, S4, S5 | 1.0 |
| infrastructure/security (hasher, token) | 37 | 37 | 0 | 0 | 1.0 |
| transport/http/middleware (auth) | 11 | 11 | 0 | 0 | 1.0 |
| application/identity (5 archivos) | 67 | 67 | 0 | V10 | 1.0 |
| application/movements (movements, service) | 23 | 23 (22 + I16) | 0 | 0 | 1.0 |
| adapters/dynamo (logout_store, refresh_store) | 15 | 15 | 0 | 0 | 1.0 |
| infrastructure/cache (rate_limiter) | 6 | 6 | 0 | C5 | 1.0 |
| **Total** | **185** | **185** | **0** | **5** | **1.0** |

## 4. Historial

| Corrida | Válidos | Eliminados | Puntuación |
|---|---|---|---|
| 1 (antes de pruebas nuevas) | 167 | 99 | 0.5928 |
| 2 | 183 | 178 | 0.9727 |
| 3 (completa final) | 185 | 184 | 0.9946 |
| Focalizada I16 | 16 (movements.go) | 16 | 1.0 |

Los supervivientes eran lagunas de prueba, no vulnerabilidades. Pruebas nuevas: `tests/unit/{domain,financial,security,application,dynamo}/mutacion_*_test.go`. Equivalentes justificados individualmente en `mutantes_seguridad.py`: S4, S5, F7, V10, C5. Los equivalentes, fallos de compilación o código no alcanzable nunca cuentan como eliminados.

## 5. Reproducción

```
python herramientas/mutacion_go.py --perfil seguridad --paralelo 3 --json salida.json
python herramientas/mutacion_go.py --perfil seguridad --solo movements/movements.go
```
Duración observada en Windows: 646–966 s. Produce JSON y log por ejecución; el hash SHA-256 del objetivo se verifica antes y después de cada mutante. Aceptación: 0 supervivientes, 0 inválidos y 0 no alcanzables sin justificar, equivalentes justificados, exit coherente.

## 6. CI

El perfil `seguridad` es **opcional y manual**; el perfil rápido sigue siendo el de CI (`go-backend.yml` no se modifica). No hay medición en runner Linux.

## 7. No evaluado

Resto de `internal/application`, handlers HTTP, `internal/domain/{goal,recurring,deletion,identity}`, E014 completo, rate limiters de login/Redis/refresh no incluidos, `security/issuer.go`, `security/audit.go` y el resto de `adapters/dynamo`.
