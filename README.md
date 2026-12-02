# Nexum-Backend — estado vigente H09 (cierre 2026-12-01)

Backend Go de Nexum (finanzas personales). Repositorio público `nexumpr/Nexum-Backend`; SDD completo con 103 especificaciones (12 arquitectura, 16 infraestructura, 75 endpoints) y contrato OpenAPI 3.1 de 75 operaciones.

## Estado operativo (2026-12-01)

| Elemento | Valor |
|---|---|
| `main` | último estado verificado `cae920c0e6f0e96cce72ea430393a53867adced3` (consultar `git log` para el actual) |
| Release productiva | `v0.24.0+2736ad7c91ad` |
| Cómputo | ASG `2/2/2`, Launch Template v30, `us-east-2a` + `us-east-2b` |
| Entrada | CloudFront HTTPS → VPC Origin → ALB interno HTTP:80 → 2 EC2 Go:8080 |
| Datos | DynamoDB `NEXUM_CORE_H08I` (SSE-KMS con clave administrada por AWS, PITR) + Redis OSS `cache.t4g.micro` de un nodo con TLS, cifrado en reposo y RBAC |
| Certificación funcional | **74 PASS automáticos + E014 con verificación externa atestada** sobre v0.24.0 (0 FAIL); el harness devuelve RC≠0 en `PURGED` por diseño. Detalle: `sdd/_control/H09/EVIDENCIA_CERT_75_V0240.md` |
| Autoevaluación DevSecOps (no oficial) | 84,57/100 conservadora; 92,08 solo si el auditor acepta cinco criterios literales. Ver `sdd/_control/H09/MATRIZ_AUDITORIA_FINAL_H09.md` |
| Plan AWS | FREE/ACTIVE; sin cargos personales; créditos y vigencia se verifican en cada Gate |
| Gobierno | H09 cerrado y listo para auditoría independiente; H10 no iniciado |

La certificación funcional es independiente de la madurez DevSecOps. Los estados `LOCAL`, `MERGED` y `PRODUCTIVO` se registran por separado y nunca se extrapolan entre sí.

## Bloques SDD

- `sdd/01-arquitectura-general/` A-000..A-110
- `sdd/02-infraestructura/` I-000..I-150
- `sdd/03-endpoints/` E001..E075
- `sdd/_control/H07`, `sdd/_control/H08` y `sdd/_control/H09`: auditoría, Gates, RFC, evidencias y matrices; **no** son una cuarta carpeta de especificaciones.

## Validación local

```powershell
py -3 herramientas/validar_sdd_integral.py --check-git
py -3 sdd/03-endpoints/herramientas/validar_h06.py
py -3 -m unittest discover -s herramientas/tests
py -3 -m unittest discover -s tests/infra/terraform
go build ./...; go vet ./...; go test ./... -count=1
```

El CI de `go-backend.yml` ejecuta doce jobs más `validar`: formato/vet/build/pruebas, análisis estático, secretos (gitleaks sobre todas las ramas remotas), IaC, contratos, SBOM, Semgrep, integración, quality gate, hardening report y éxito final; `dast.yml` ejecuta ZAP. `codeql.yml` añade CodeQL (Go y Python) como análisis informativo y `.github/dependabot.yml` abre PR semanales de dependencias (gomod, actions, pip). `main` exige PR, `strict=true` y 14 checks, sin bypass, sin force-push ni borrado; **0 revisiones obligatorias** (gobierno unipersonal compensado con CI y Gates humanos por SHA).

## Límites y bloqueos vigentes

- `E015` sirve el aviso `2026-11-v3` (SHA-256 `5799dc9d…ab73`, vigente desde `2026-12-01T15:00:00Z`), aprobado por el administrador **sin revisión legal profesional**.
- CloudFront con certificado por defecto impone TLSv1 y no hay TLS 1.2+ ni TLS extremo a extremo (CloudFront→ALB→EC2 es HTTP); requiere dominio propio + ACM.
- WAF asociado con reglas en `Count` (sin Block) y logging activo; ventana de observación de 24–72 h en curso.
- Redis de un nodo sin Multi-AZ ni failover (HA pospuesto); es un punto único de fallo declarado.
- Cifrado con claves administradas por AWS (sin CMK propia): aceptación formal ratificada, `sdd/_control/H09/ACEPTACION_RIESGO_Q19_H09.md`.
- CD opcional (Q31): proveedor OIDC y environment `aws-deploy` (revisor único `nexumpr`, solo `main`) creados el 2026-12-02; `CD_HABILITADO=false`, sin rol de despliegue y sin ejecución. La aprobación es unipersonal (no cuatro ojos). El despliegue vigente es asistido y requiere Gate por SHA de plan.
- Releases con la convención `vX.Y.Z+<sha12>`; tags y GitHub Releases publicados hasta `v0.24.0+2736ad7c91ad` (binario, unidad systemd, SHA-256 y SBOM).
- Sin pentest externo; el DAST (ZAP) corre sobre un harness loopback, no sobre producción.

## Reglas de trabajo

`constitution.md` > `AGENTS.md` > `memoria.md`. Ningún `apply`, despliegue, merge, rotación de secretos o gasto se ejecuta sin autorización humana específica. No se usa Docker ni WSL. Mobile, Play Store y landing quedan fuera del alcance del Backend.

**No confundir:** CI documental verde ≠ Go compilado ≠ HTTP verificado ≠ AWS desplegado. Toda afirmación de producción exige evidencia HTTP/AWS de la release exacta.
