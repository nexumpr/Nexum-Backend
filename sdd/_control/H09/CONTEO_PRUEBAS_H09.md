# Conteo reproducible de pruebas — H09, cierre definitivo (2026-12-02)

| Campo | Valor |
|---|---|
| Árbol medido | rama `feat/h09-final-consolidado` (base `main` `a9d75c1` + commits de los frentes A, B y C) |
| Alcance | Go (todo el módulo), Terraform y Python según se indica; **no** son cifras de producción |
| Estado | Medición local del 2026-12-02. El CI de Go Backend CI la reproduce (con `-race`, que localmente es `NOT_RUN`: el equipo no tiene cgo) |

## Método (reproducible)

1. **Funciones descubiertas:** `go test -list '.*' ./...` y contar líneas `Test*` / `Fuzz*`.
2. **Ejecutadas con resultado:** `go test -count=1 -json ./...`; contar eventos `pass` / `fail` / `skip` con campo `Test`. Un evento sin `/` es una función de nivel superior; con `/` es un subtest.
3. **Categorías** (se solapan: una función pertenece a una sola fila de la tabla 2 pero la tabla 3 las agrupa por finalidad):
   - unitarias = `tests/unit/**` y las pruebas `*_test.go` junto al código (`internal/`, `pkg/`, `cmd/` no listadas abajo);
   - seguridad = `tests/security/**` y `cmd/server` `TestSeguridad*` y `TestMatriz*` (matriz transversal de controles);
   - integración = `tests/integration/**` (incl. `TestRouter*`) y `cmd/server` `TestIntegracion*`.
4. Una función parametrizada de 75 endpoints cuenta **una** función y 75 subtests, no 75 funciones.

## 1. Resultado global (Go)

| Magnitud | Antes (main `a9d75c1`, `go test -list`) | Después (rama consolidada) |
|---|---:|---:|
| Funciones `Test*` descubiertas | 1833 | 1875 |
| `Fuzz*` | 1 | 1 |
| Funciones de nivel superior ejecutadas con PASS | — | 1876 (1875 Test + 1 Fuzz) |
| Subtests ejecutados con PASS | — | 4598 |
| FAIL / SKIP (funciones y subtests) | — | 0 / 0 |
| Paquetes con pruebas OK | — | 38 (otros 39 paquetes sin archivos de prueba) |
| `go vet ./...` / `gofmt -l` | — | sin salida |

Las 42 funciones nuevas son: 13 `TestSeguridad*`, 26 `TestRouter*` y 3 `TestIntegracion*` (más cambios en dobles ya existentes).

## 2. Por familia de código (funciones de nivel superior, PASS)

| Familia | Funciones | Subtests PASS |
|---|---:|---:|
| `tests/unit/**` (incl. 1 fuzz) | 1370 | — |
| `tests/security/**` (previo) | 22 | 4 |
| `tests/integration/**` previo | 17 | 4 |
| `tests/integration/**` `TestRouter*` (nuevo, Frente B) | 26 | 99 |
| `cmd/server` `TestSeguridad*` (nuevo, Frente A) | 13 | 2033 |
| `cmd/server` `TestMatriz*` (previo, matriz transversal) | 4 | 952 |
| `cmd/server` `TestIntegracion*` (nuevo, Frente B) | 3 | 12 |
| resto de `cmd/`, `internal/`, `pkg/` | 441 − 20 = 421 | — |

(El total de `cmd/internal/pkg` en el conteo JSON es 441; las 20 funciones de `cmd/server` listadas arriba se restan para no duplicar.)

## 3. Por finalidad (agrupación de la tabla 2; las categorías se solapan con «unitarias» en las pruebas por handler)

| Finalidad | Funciones | Subtests | Endpoints únicos acreditados |
|---|---:|---:|---:|
| Seguridad dedicada (`tests/security` + `TestSeguridad*` + `TestMatriz*`) | 39 | 2989 | 75/75 (`MATRIZ_SEGURIDAD_ENDPOINTS.md`) |
| Integración (`tests/integration` + `TestIntegracion*`) | 46 | 115 | 75/75 (`MATRIZ_INTEGRACION_ENDPOINTS.md`), niveles N1-N3 |
| Unitarias (`tests/unit/**`) | 1370 | — | 75/75 con prueba unitaria o por handler citada en la matriz canónica |
| Fuzz | 1 | — | — |

Las **51 pruebas unitarias de seguridad** de la auditoría anterior viven en `tests/unit/**` y por tanto se cuentan en «unitarias» y no deben sumarse otra vez a «seguridad». Cifra de seguridad de la auditoría anterior (73) = 22 en `tests/security` + 51 unitarias de seguridad: no es comparable con la tabla anterior sin ese ajuste.

## 4. Otras familias (no re-ejecutadas en este lote)

| Familia | Cifra | Origen |
|---|---|---|
| Pruebas Terraform (`tests/infra/terraform`) | 762, 1 omitida | última ejecución completa en el PR #220; **no repetida** aquí |
| Cobertura de dominio | 92.3 % (umbral 90) | último valor de CI; no medida localmente en este lote |
| Mutación (Q3) | 190 IDs únicos; 185 válidos + 5 equivalentes (S4, S5, F7, V10, C5); 184/185 en la corrida principal + 16/16 en la focalizada de `movements.go`; 16 archivos | PR #217; **consolidado de dos corridas, no un score global del repositorio**; no repetido |
| Python (`herramientas/tests`) | no re-ejecutadas en este lote | CI |

## 5. Límites

- «Acreditado» por endpoint significa probado sobre el router real con dependencias sustituidas (DynamoDB, Redis, SES, FCM); no implica persistencia real, despliegue ni certificación N4.
- Los defectos E049 y E005 se corrigieron en código con Gate; **no están desplegados** (producción en v0.24.0).
- No se contabilizan 75 funciones por una función parametrizada; sí 75 endpoints acreditados mediante subtests identificados.
