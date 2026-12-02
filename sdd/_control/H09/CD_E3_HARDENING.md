# Q31 — Etapa E3 (frente B): hardening del CD, bloqueo compartido y recuperación asistida

| Campo | Valor |
|---|---|
| Documento | `sdd/_control/H09/CD_E3_HARDENING.md` |
| Estado de Q31 | **PARTIAL** (no se declara PASS: el CD no se ha ejecutado nunca) |
| `CD_HABILITADO` | `false` (sin cambios) |
| Alcance | workflow `cd-backend.yml`, herramientas de `herramientas/`, wrappers de apply, pruebas, este documento. **Sin** cambios en AWS, IAM, Terraform, bucket policy, GitHub Environment, variables, runtime ni Android |
| Ejecución real | `NOT_RUN`: todo se probó con mocks y fixtures; nada se ejecutó contra AWS ni GitHub |

## 1. Principios (sin cambios)

- El propietario `nexumpr` conserva autonomía total junto con Claude Code (push, PR, merge por SHA, tags, plan/apply por wrapper, S3, Instance Refresh, rollback asistido, ejecutar/aprobar/deshabilitar el CD) **sin depender de terceros**. Aprobación **unipersonal**; no es separación de cuatro ojos.
- El CD **complementa** el procedimiento asistido y jamás lo sustituye ni lo impide. Si GitHub Actions falla, el propietario recupera con el procedimiento asistido de este documento. El CD no es requisito de merge.
- No se usa `v0.23.0` como destino de rollback automático. No se crean servicios nuevos ni se tocan tablas de negocio.

## 2. Bloqueo compartido (`herramientas/bloqueo_promocion.py`)

**Mecanismo.** Un parámetro SSM Parameter Store estándar (String, gratuito) `/nexum/h08i/promocion/bloqueo` actúa como cerrojo del CD **y** del procedimiento asistido. Sustituye a la variable booleana `PROMOCION_ASISTIDA_ACTIVA` (eliminada del workflow).

- **Adquisición atómica:** `put-parameter --no-overwrite`; si existe, falla (`ParameterAlreadyExists`). Dos promociones simultáneas no pueden ser ambas titulares (probado con 24 hilos).
- **Persistencia:** el parámetro sobrevive a la pérdida del runner o de la sesión. Contiene `run_id` (`<run_id>-<run_attempt>`), `propietario`, `origen` (`cd`|`asistido`), `fase`, `lt_previa`, `release_previo`, `lt_objetivo`, `release_id`, `max_size_previo`, `refresh_id`, `refresh_recuperacion_id`, `pendientes_s3`, `inicio_utc`, `estado` (`ACTIVA`|`RECONCILIACION_PENDIENTE`) y `reconciliacion`.
- **Titularidad:** solo el titular actualiza fases, pasa a reconciliación o libera. `lt_previa`, `release_previo`, `max_size_previo` y los ids de refresh son inmutables una vez fijados.
- **Limitación declarada:** SSM no ofrece escritura condicional; las actualizaciones posteriores a la adquisición son lectura-escritura-relectura (se detecta una pérdida de titularidad al releer). La atomicidad estricta existe solo en la adquisición.

**Fases** (la fase se registra **antes** de mutar: intención primero; si falla el registro, no se muta):

`ADQUIRIDA → PREFLIGHT_OK → S3_PUBLICANDO → {S3_COMPLETA | S3_PARCIAL | S3_NO_PUBLICADO} → ASG_MAX3 → ASG_LT_APLICADA → REFRESH_INICIADO → REFRESH_COMPLETADO → VERIFICADO`; recuperación: `RECUPERACION_EN_CURSO → {RECUPERADA | RECUPERACION_FALLIDA}`.

**Subcomandos:** `adquirir`, `verificar-titular`, `actualizar-fase`, `registrar-evento`, `pasar-a-reconciliacion`, `liberar`, `estado`, `forzar`, `verificar-apply`. Códigos de salida: 0 permitido, 1 denegado, 2 error de acceso (falla cerrado), 3 uso.

**Liberación:** solo el titular. Sin residuo (`ADQUIRIDA`, `PREFLIGHT_OK`, `S3_NO_PUBLICADO`, `S3_COMPLETA`) libera directamente. Tras mutar el ASG, o con `S3_PARCIAL`, **no** libera: hace falta la reconciliación verificada (sección 5) o resolver el S3 parcial (sección 4).

**`forzar` (recuperación autorizada por el propietario):** exige `--motivo` (15+ caracteres), `--confirmo-propietario nexumpr` y `--refreshes-json` (salida de `describe-instance-refreshes` de menos de 15 minutos). **Nunca** libera si hay un Instance Refresh activo (`Pending`, `InProgress`, `Cancelling`, `Baking`, `RollbackInProgress`), si el dato no es verificable o está obsoleto. Escribe un registro local en `dist/bloqueo/` con el bloqueo previo y advierte si queda deriva IaC o recuperación sin hacer. Un archivo escrito por un agente no prueba autorización: el Gate es la respuesta del propietario en el chat.

### 2.1 Permisos futuros (NO aplicados; Gate IAM posterior)

Sobre **solo** `arn:aws:ssm:us-east-2:713797602090:parameter/nexum/h08i/promocion/bloqueo`:

| Acción | Quién | Uso |
|---|---|---|
| `ssm:GetParameter` | rol CD y perfil del propietario | estado, titularidad, guardia de apply |
| `ssm:PutParameter` | rol CD y perfil del propietario | adquirir (sin sobrescritura) y actualizar fases |
| `ssm:DeleteParameter` | rol CD y perfil del propietario | `liberar` / `forzar` |

No hay una clave de condición IAM que distinga crear de sobrescribir: la protección es la herramienta, no IAM. Hasta ese Gate, el CD no puede adquirir el bloqueo y **falla cerrado antes de tocar el ASG** (también por no existir aún el rol `nexum-h08i-github-cd-deploy`). El perfil de administración ya tiene acceso.

### 2.2 Uso en el procedimiento asistido

El propietario puede adquirir el mismo cerrojo con `origen=asistido` al iniciar una promoción manual: `py -3 herramientas/bloqueo_promocion.py --run-id asistido-<AAAAMMDD>-<n> adquirir --propietario nexumpr --origen asistido --release-id <vX.Y.Z+sha12> --lt-objetivo <N>` y liberar al terminar. Los wrappers de apply consultan el bloqueo **solo en el modo mutante** (`aplicar` de `procedimiento_apply_h09.ps1` y el apply de `nexum_apply.ps1`):

- bloquea si hay una promoción `ACTIVA` de otro titular o `RECONCILIACION_PENDIENTE`; el titular asistido pasa `-IdBloqueo <run_id>`;
- **nunca** bloquea `plan`, lecturas ni recuperación; `-RecuperacionAutorizada -Motivo '<motivo>'` (decisión del propietario) omite la consulta y deja evidencia local;
- si el parámetro no existe, continúa; si SSM no es accesible, **falla cerrado solo en el apply** con el mensaje y la vía de recuperación (corregir el acceso o usar `-RecuperacionAutorizada`).

## 3. Rollback condicionado a que ESTA ejecución mutó

`herramientas/decidir_recuperacion.py` (pura, sin AWS) recibe el bloqueo, `describe-instance-refreshes` y `describe-auto-scaling-groups` y devuelve acciones permitidas.

- **Antes de mutar** (`ADQUIRIDA`…`S3_*`): decisión `SIN_MUTACION`, sin acciones sobre el ASG, sin refresh. Un fallo de preflight, autenticación, identidad, conflicto de bloqueo o S3 **no** toca el ASG. En el workflow la recuperación exige `steps.bloqueo.outcome == 'success'` (esta ejecución adquirió el bloqueo) y `verificar-titular`.
- **Refresh propio vs ajeno:** el `InstanceRefreshId` exacto se captura de la respuesta de `start-instance-refresh` y se registra en el bloqueo. Solo se cancela un refresh cuyo id coincide con el registrado, con revalidación inmediata previa. Un refresh activo con otro id, o sin id registrado, es **ajeno/no atribuible**: no se cancela y se exige al propietario. No se confía en la última entrada de la lista. Limitación: `cancel-instance-refresh` no admite un id; la revalidación reduce, no elimina, la ventana de carrera.
- **Versión de recuperación:** sale de `lt_previa` del bloqueo (la real, leída de AWS antes de mutar), nunca de un input. `lt_previa` ausente o igual al objetivo es una inconsistencia.
- **Destino prohibido:** el release previo se extrae del UserData de esa versión del Launch Template. `v0.23.0` (colisión de hash conocida) **no** es destino automático: si fuera el previo, el CD no empieza a mutar (falla en preflight) y la recuperación exige al propietario.
- **Capacidad:** `max-size` 3 durante la recuperación; la vuelta a 2 solo tras verificar LT previa, 2 targets sanos y 2 AZ distintas.
- **Promoción ya `VERIFICADO`:** un fallo posterior meramente administrativo (escritura del bloqueo) no revierte un despliegue sano (`PROMOCION_VERIFICADA`).
- Una decisión `RECUPERAR` es un permiso, no una garantía.

### 3.1 Evaluación del rollback nativo de Auto Scaling (no se adopta)

`rollback-instance-refresh` y `start-instance-refresh --desired-configuration` (con versión numérica del Launch Template) se evaluaron **sobre la documentación, sin ejercitarlos**. **No se adoptan** porque: (a) exigen la acción IAM adicional `autoscaling:RollbackInstanceRefresh` (Gate IAM nuevo); (b) la restauración la decide AWS a partir de la configuración previa que registra, no la versión previa verificada del bloqueo ni la lista de destinos prohibidos (`v0.23.0`); (c) su comportamiento con instancias protegidas (`ScaleInProtectedInstances=Refresh`), checkpoints 50/100 y `SkipMatching` no está verificado y la restricción vigente de instancias protegidas es un hecho de esta cuenta; (d) el modelo de fases del bloqueo asume que el LT del ASG se fija antes del refresh y que el id del refresh es registrable; y (e) no cubre una degradación posterior a un refresh `Successful`. Reevaluar solo con una prueba controlada autorizada. El LT sigue fijado con versión numérica en el ASG, lo que no es obstáculo para una adopción futura.

## 4. Publicación S3 (`herramientas/publicar_s3_reanudable.py`)

**Hechos de la bucket policy `nexum-h08i-artefactos-713797602090` (restricciones reales):** `GetObject`/`GetObjectVersion` denegados a todo principal salvo `backend-runtime`; `PutObject`/`DeleteObject` denegados salvo al publicador (`releases/*`, SSE AES256) y al runtime (que tiene Deny de escritura); **`ListBucket` denegado a todos salvo `role/managed/AccountFullAccessRole`**.

**Consecuencias:**

1. El rol de CD (`nexum-h08i-github-cd-deploy`, inexistente) **no** figura en la lista de principals autorizados: para que el CD publique en S3 hace falta un cambio futuro de la **bucket policy** (Gate aparte) o que el CD asuma el rol publicador (cambio de trust). Hasta entonces el CD **no puede publicar**; el flujo realista es el asistido: el propietario publica y verifica, y el CD se despacha con `s3_ya_publicado=true` (input opcional, `false` por defecto), que omite la publicación, deja constancia (`S3_PREVERIFICADO_POR_PROPIETARIO`) y exige igualmente el LT con el release y el digest. La integridad del contenido la comprueban entonces el digest del Launch Template y el arranque de las instancias, no el CD.
2. Un 412 no se puede verificar desde el CD ni desde el publicador. Solo la identidad de administración lista con prefijo exacto (`Size`, `ETag`).

**Clasificación de `PutObject`:** ausente→`PUBLICADO`; 412→`EXISTENTE`; 403/`AccessDenied`→`IDENTIDAD_NO_AUTORIZADA` (nunca se interpreta como inexistencia ni como "ya existe"); 409→`CONFLICTO_CONCURRENTE`; otros→`ERROR`. Siempre `If-None-Match: *`, `--checksum-sha256`, SSE AES256; nunca sobrescribe ni elimina.

**Tras un 412 o un fallo parcial** el CD falla cerrado, deja la fase `S3_PARCIAL` con las claves pendientes y **no** hace rollback de ASG (no se mutó). Un 403 sin nada escrito deja `S3_NO_PUBLICADO` (liberable).

**Reanudación (propietario):**

```
py -3 herramientas/publicar_s3_reanudable.py reanudar --bucket nexum-h08i-artefactos-713797602090 \
  --objeto "releases/<release>/nexum-backend-linux-arm64|<ruta-binario>|<sha256>" \
  --objeto "releases/<release>/nexum-backend.service|<ruta-unidad>|<sha256>" \
  --perfil-listado <admin> --perfil-publicador <publicador> --actualizar-bloqueo --run-id <run_id>
```

Lista con la identidad de administración (prefijo exacto, clave exacta), compara `Size` y `ETag == MD5` local, continúa si coincide, publica los ausentes con `If-None-Match`, y **rechaza** contenido distinto, ETag multiparte (no vale como identidad) o listado denegado. Si completa, el bloqueo pasa a `S3_COMPLETA` y puede liberarse. Limitación: el ETag de un objeto de una sola parte con SSE-S3 es el MD5 del contenido; detecta discrepancias de integridad, no es prueba criptográfica frente a un adversario con colisiones. El publicador subió además `ChecksumSHA256`, que no es legible sin `GetObject`.

## 5. Reconciliación IaC exigible (`herramientas/verificar_reconciliacion_iac.py`)

Tras el éxito, el bloqueo queda `RECONCILIACION_PENDIENTE` con `{variable: asg_launch_template_version, valor: N}` (el valor sale del bloqueo). El CD y el apply mutante **rechazan** mientras no se libere; las lecturas, `plan` y la recuperación no se bloquean. Procedimiento del propietario:

1. Fijar el pin en el tfvars de custodia (sin que Claude lea tfvars, planes ni state).
2. `procedimiento_apply_h09.ps1 -Modo plan …`: comprobar `No changes` (el wrapper escribe `<Nombre>-resumen-plan.json` en la custodia con solo conteos; tras un `aplicar` escribe `<Nombre>-resumen-post-apply.json`).
3. `py -3 herramientas/verificar_reconciliacion_iac.py --resumen <resumen.json> --pin-fijado <N> --confirmo-propietario nexumpr --run-id <run_id>`. Acepta un resumen JSON o el texto de `terraform plan`; rechaza cambios, errores, resúmenes anteriores al inicio de la reconciliación y un pin distinto del pendiente.
4. `py -3 herramientas/bloqueo_promocion.py --run-id <run_id> liberar`.

Un `No changes` con el ASG realmente en la versión N solo es posible si el pin coincide con N. La herramienta no prueba que el resumen provenga de un plan real: eso lo garantiza el procedimiento y el propietario. Se preservan el state remoto, la fuente de verdad del LT, los ARN exactos, el wrapper y los Gates humanos.

## 6. Matriz de fallos

| Fallo | Qué ocurre | Estado en el bloqueo | ¿Automático? | Acción asistida |
|---|---|---|---|---|
| Fallo de preflight, autenticación o identidad | el job falla antes de adquirir | sin bloqueo | no hay nada que revertir | corregir y relanzar |
| Conflicto de bloqueo / reconciliación pendiente | `adquirir` falla | el del otro titular | no toca el ASG | esperar, o `estado`; reconciliar y `liberar` |
| SSM inaccesible | `adquirir` falla cerrado (exit 2) | desconocido | no toca el ASG | corregir acceso (Gate IAM) |
| S3 parcial / 412 | falla cerrado | `S3_PARCIAL` + pendientes | sin rollback de ASG | `reanudar` (sección 4) y `liberar` |
| S3 403 | falla cerrado | `S3_NO_PUBLICADO` | libera por la vía asistida | resolver permisos o publicar por el flujo asistido |
| Cancelación del run | `failure()` no se ejecuta; un paso `cancelled()` solo anota el evento | fase intacta | **no** hay recuperación automática | procedimiento de la sección 7 |
| Pérdida abrupta del runner | ningún paso posterior corre | fase intacta | **no** hay recuperación automática | procedimiento de la sección 7 |
| Expiración STS | se renuevan credenciales (OIDC nuevo) para el rollback; si falla, el paso falla | `RECUPERACION_FALLIDA` | parcial | procedimiento de la sección 7 |
| Refresh huérfano (id no registrado) | no atribuible | `ASG_LT_APLICADA` sin `refresh_id` | no se cancela | el propietario verifica y cancela con Gate |
| Refresh ajeno activo | `REQUIERE_PROPIETARIO` | sin cambios | no | el propietario decide |
| Pérdida de conectividad (sondeo) | 2 sondeos fallidos detienen la promoción | `REFRESH_INICIADO` | sí, si el runner vive | rollback; si no, sección 7 |
| Falta de capacidad (EC2) | el refresh o la espera fallan | `max-size` 3 conservado | rollback; si no hay capacidad, `ROLLBACK_FAILED` | sección 7 |
| Reconciliación pendiente | bloquea CD y apply mutante | `RECONCILIACION_PENDIENTE` | — | sección 5 |
| Bloqueo caducado (nunca se libera) | bloquea promociones | `ACTIVA` | no | `forzar` autorizado |

**No se afirma que `if: failure()` garantice la recuperación ante la desaparición abrupta del runner ni ante una cancelación.** Por eso el estado necesario vive en SSM y la recuperación en esos casos es asistida. No se declara recuperación garantizada: la mecánica nunca se ha ejercitado.

## 7. Procedimiento de recuperación asistida (propietario y Claude)

Las lecturas AWS no incluidas en la configuración local se solicitan de forma concreta (clase A/B); las mutaciones requieren su Gate (clase C). Claude propone y verifica; el propietario autoriza y, si procede, ejecuta.

1. **Estado del bloqueo:** `py -3 herramientas/bloqueo_promocion.py estado --salida bloqueo.json` (lectura de SSM).
2. **Estado de AWS (lecturas):** `aws autoscaling describe-auto-scaling-groups --auto-scaling-group-names nexum-h08i-asg-backend` y `aws autoscaling describe-instance-refreshes --auto-scaling-group-name nexum-h08i-asg-backend`, guardados en archivos (perfil `nexum`, región `us-east-2`); sanear antes de citar.
3. **Decisión offline:** `py -3 herramientas/decidir_recuperacion.py decidir --bloqueo bloqueo.json --refreshes refreshes.json --asg asg.json --salida decision.json`. Si es `REQUIERE_PROPIETARIO`, detenerse y decidir con los motivos.
4. **Cancelar SOLO el refresh propio** (id del bloqueo): `aws autoscaling cancel-instance-refresh --auto-scaling-group-name nexum-h08i-asg-backend`, tras revalidar que el único activo es el registrado; esperar `Cancelled`. Nunca si hay un refresh con otro id.
5. **Mantener `max-size` 3** durante la recuperación: `aws autoscaling update-auto-scaling-group … --max-size 3`.
6. **Restaurar el LT previo** (`restaurar_lt` de la decisión, es decir `lt_previa` del bloqueo) con `--launch-template LaunchTemplateName=…,Version=<lt_previa>`, y lanzar el refresh de recuperación (`MinHealthy=100`, `MaxHealthy=150`, `ScaleInProtectedInstances=Refresh`, `SkipMatching`). Registrar la fase: `actualizar-fase --fase RECUPERACION_EN_CURSO --refresh-recuperacion-id <id>`.
7. **Verificar:** 2 targets `healthy`, 2 AZ distintas, LT del ASG = `lt_previa`, `health/live` y `health/ready` = 200, sondeo sostenido.
8. **Restaurar `max-size` 2** solo con la evidencia anterior. Registrar `actualizar-fase --fase RECUPERADA` y `pasar-a-reconciliacion`; luego sección 5.
9. **Si no se puede recuperar el estado** y no hay refresh activo: `py -3 herramientas/bloqueo_promocion.py forzar --motivo "<…>" --confirmo-propietario nexumpr --refreshes-json refreshes.json` (con el JSON recién leído). Queda registro en `dist/bloqueo/` y una advertencia de deriva.

El destino de la recuperación nunca es `v0.23.0`; la referencia vigente es v0.24.0 y su configuración.

## 8. Permisos del `GITHUB_TOKEN` (revisión)

| Job | Permisos | Llamadas que cubren |
|---|---|---|
| nivel superior | `contents: read` | checkout |
| `preflight` | `contents: read`, `actions: read`, `attestations: read` | `gh api …/actions/runs/<id>` y `…/artifacts` (`actions: read`); `download-artifact` entre runs (`actions: read` + token); `gh attestation verify` (`attestations: read`, **nuevo**, solo lectura) |
| `despliegue` | `contents: read`, `id-token: write` | checkout, descarga del artefacto del mismo run, OIDC |

`verificar_cadena_suministro_ci.py` acepta el workflow (las lecturas están permitidas; las escrituras no). **A verificar empíricamente (frente A, `cd-oidc-prueba.yml`):** (1) `gh api …/environments/aws-deploy` y `…/deployment-branch-policies` con `GITHUB_TOKEN`: no existe un permiso de workflow `environments`/`administration`, así que podrían devolver 403/404; el paso falla cerrado, de modo que el CD no se ejecutaría. Si ocurre, las alternativas son una comprobación manual del propietario registrada en el despacho o un token de acceso de vida corta emitido por el propietario (nunca un PAT permanente) — decisión del propietario, no adoptada aquí; (2) si `gh attestation verify` necesita `attestations: read` en este repositorio (si es público no hace falta autenticación); (3) que `download-artifact` entre runs funcione con `actions: read`. No se desactiva ninguna verificación.

## 9. Compatibilidad con IaC y decisiones pendientes

- El CD sigue modificando el ASG (LT y `max-size` transitorio) que Terraform también administra; la reconciliación IaC exigible evita deriva permanente. Sin `terraform` en `cd-backend.yml` (se usa "IaC").
- **Para que el CD se ejecute de verdad** faltan, cada uno con su Gate: rol `nexum-h08i-github-cd-deploy` y su política (incluidos los permisos SSM de 2.1), environment y variables, y —solo si se quiere que el CD publique S3— el cambio de bucket policy o de trust del publicador.
- **Preflight bloqueante:** si el release previo del ASG fuera `v0.23.0`, el CD se niega a mutar (no habría rollback automático válido). Si el despliegue real vigente fuera `v0.23.0`, la primera promoción por CD queda bloqueada por diseño hasta que el ASG esté en otro release (se hace por el procedimiento asistido).
- Pruebas: `herramientas/tests/test_cd_e3_hardening.py` y `tests/infra/cd/test_cd_contract.py`. Indicadores: `OIDC_PRODUCTIVO_EJECUTADO=NO`, `AWS_MODIFICADO=NO`, `Q31_ESTADO=PARTIAL`.
