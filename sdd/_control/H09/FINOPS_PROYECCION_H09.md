# Proyección FinOps H09 — créditos, reserva e horizonte 2026-12-18

| Campo | Valor |
|---|---|
| Baseline | **117.008736 USD** verificados a **2026-11-29T05:03Z** |
| Burn medido | **3.03 USD/día** |
| Reserva objetivo | **25.00 USD** |
| Presupuesto incremental máximo | **10.00 USD** |
| Horizonte | **2026-12-18** |
| Herramienta | `herramientas/proyeccion_finops_h09.py` |
| Consulta AWS | Ninguna; la herramienta es local y determinista |

> El baseline es una lectura previa del Scrum Master. La herramienta **no** vuelve a consultar AWS ni Cost
> Explorer y no declara el saldo como si fuera un dato en vivo. El burn es una tasa declarada; si cambia, se
> actualiza el baseline y se vuelve a ejecutar.

## 1. Cálculo con los valores actuales

| Concepto | Fórmula | Resultado |
|---|---|---|
| Días calendario hasta el horizonte | 2026-11-29 → 2026-12-18 | **19 días** |
| Consumo proyectado | 3.03 × 19 | **57.57 USD** |
| Crédito restante al horizonte | 117.008736 − 57.57 | **59.438736 USD** |
| Colchón sobre la reserva | 59.438736 − 25 | **34.438736 USD** |
| Restante si se gasta el incremental máximo | 59.438736 − 10 | **49.438736 USD** |
| Colchón con incremental | 49.438736 − 25 | **24.438736 USD** |
| Días hasta tocar la reserva | (117.008736 − 25) / 3.03 | **30.365919 días** |
| Fecha de agotamiento de la reserva | baseline + 30.365919 días | **2026-12-29T13:49:55Z** |
| Días hasta cero | 117.008736 / 3.03 | **38.616745 días** |
| Fecha de agotamiento del crédito | baseline + 38.616745 días | **2027-01-06T19:51:07Z** |

**Resultado:** `OK`. La reserva de 25 USD se mantiene en el horizonte, incluso si se consume el presupuesto
incremental máximo de 10 USD. La reserva no se toca antes del 2026-12-29 con el burn actual.

## 2. Alertas

La herramienta devuelve código 1 y `nivel` distinto de `OK` cuando:

- el restante proyectado al horizonte es menor que la reserva (`INCUMPLE_RESERVA`);
- el restante proyectado menos el incremental máximo es menor que la reserva
  (`INCUMPLE_RESERVA_CON_INCREMENTAL`);
- el baseline es menor o igual a la reserva (`SIN_COLCHON`);
- el baseline es menor o igual a cero (`SIN_CREDITOS`).

Entradas inválidas (negativas, cero, NaN/infinito, horizonte anterior al baseline o reserva mayor que el
baseline) producen código 2 y no una proyección ficticia.

## 3. Partidas pendientes de consultar con otros frentes

No se inventan precios. Estas partidas **no** se suman a la proyección hasta que el frente correspondiente
entregue un importe verificado y su fuente.

| Partida | Frente | Estado | Monto |
|---|---|---|---|
| SNS + CMK de alertas (RFC-007) | Observabilidad | `PENDIENTE_CONSULTA` | `null` |
| CloudWatch Logs/métricas adicionales | Observabilidad | `PENDIENTE_CONSULTA` | `null` |
| WAF (CloudFront WebACL y reglas) | Red/TLS | `PENDIENTE_CONSULTA` | `null` |
| Restauración PITR del drill | Datos/recuperación | `PENDIENTE_CONSULTA` (estimación conservadora 0.15 USD, no incluida) | `null` |
| Capacidad transitoria del `instance refresh` | CD/release | `PENDIENTE_CONSULTA` | `null` |

Si un frente entrega una partida con `monto_usd`, `fuente` y `verificado=true`, la herramienta puede incluirla
con `--partidas partidas.json`; las partidas sin verificación se rechazan. Mientras no existan, la proyección
se declara **incompleta por partidas** y no se presenta como coste total.

## 4. Límites

- El baseline de 117.008736 USD y el burn de 3.03 USD/día son datos declarados por el Scrum Master; no se
  releyeron en esta sesión.
- La proyección es lineal; no modela picos, impuestos, cargos de conversión ni cambios de precio.
- No se contabilizan los 40 USD de créditos Explore hasta que estén acreditados.
- No se cambia el plan Free, no se apagan recursos y no se autoriza gasto.
- El coste real observado sigue `NOT_VERIFIED`; esta herramienta no sustituye a Cost Explorer.
