package main

// Frente A (H09): evidencia de seguridad por endpoint, sobre el Router real con RS256 real.
// Este archivo cubre el inventario de las 75 operaciones, la autenticación de las 62 protegidas y
// la autorización/aislamiento entre titulares. Véase seguridad_endpoints_harness_test.go para lo
// que es real y lo que es falso (DynamoDB, Redis, SES).

import (
	"fmt"
	"net/http"
	"regexp"
	"strings"
	"testing"
	"time"
)

func protegidasSeg(ops []opSeg) []opSeg {
	var r []opSeg
	for _, o := range ops {
		if !o.Publica {
			r = append(r, o)
		}
	}
	return r
}

// TestSeguridadInventario75 verifica que el universo probado es exactamente el contrato:
// 75 identificadores únicos E001-E075, 62 Bearer + 13 públicas, todas montadas en el router y
// con el catálogo de pruebas alineado con el OpenAPI (cuerpo, If-Match, Idempotency-Key).
func TestSeguridadInventario75(t *testing.T) {
	ops := cargarOperacionesSeg(t)
	if len(ops) != 75 {
		t.Fatalf("operaciones=%d, esperadas 75", len(ops))
	}
	e := nuevoEntornoSeguridad(t)
	vistos := map[string]bool{}
	publicas := 0
	patron := regexp.MustCompile(`^E0(0[1-9]|[1-6][0-9]|7[0-5])$`)
	for i, o := range ops {
		if vistos[o.ID] {
			t.Fatalf("ID duplicado %s", o.ID)
		}
		vistos[o.ID] = true
		if want := fmt.Sprintf("E%03d", i+1); o.ID != want || !patron.MatchString(o.ID) {
			t.Fatalf("posición %d: %s, esperado %s", i+1, o.ID, want)
		}
		if o.Publica {
			publicas++
		}
		t.Run(o.ID, func(t *testing.T) {
			if !e.registrado[o.Metodo+" "+o.Ruta] {
				t.Fatalf("%s %s no montada en el router", o.Metodo, o.Ruta)
			}
			sp, enCatalogo := catalogoSeg[o.ID]
			if o.ConCuerpo != enCatalogo {
				t.Fatalf("cuerpo en OpenAPI=%v y en catálogo=%v", o.ConCuerpo, enCatalogo)
			}
			var ifMatch, idem bool
			for _, p := range o.Params {
				ifMatch = ifMatch || (p.En == "header" && p.Nombre == "If-Match")
				idem = idem || (p.En == "header" && p.Nombre == "Idempotency-Key")
			}
			if sp.ifMatch != ifMatch || sp.idem != idem {
				t.Fatalf("precondiciones del catálogo (ifMatch=%v idem=%v) no coinciden con el OpenAPI (%v %v)", sp.ifMatch, sp.idem, ifMatch, idem)
			}
		})
	}
	if publicas != 13 || len(ops)-publicas != 62 {
		t.Fatalf("públicas=%d protegidas=%d, esperadas 13 y 62", publicas, len(ops)-publicas)
	}
}

func modificar(base map[string]any, cambios map[string]any, quitar ...string) map[string]any {
	r := map[string]any{}
	for k, v := range base {
		r[k] = v
	}
	for k, v := range cambios {
		r[k] = v
	}
	for _, k := range quitar {
		delete(r, k)
	}
	return r
}

// TestSeguridadAutenticacionPorEndpoint ejecuta, por cada una de las 62 operaciones Bearer, los
// ataques de credencial que la matriz transversal (TestMatrizAutenticacionPorOperacionProtegida)
// no cubre, más un control positivo que demuestra que el 401 proviene de la credencial y no de
// la ruta; y repite el núcleo de ataques en E007/E010, que la matriz solo puede probar en
// fail-closed 503 por requerir Redis. Todo caso rechazado debe además NO alcanzar el almacén de
// negocio ni escribir.
func TestSeguridadAutenticacionPorEndpoint(t *testing.T) {
	e := nuevoEntornoSeguridad(t)
	ops := protegidasSeg(cargarOperacionesSeg(t))
	ahora := time.Now().UTC()
	cab := map[string]any{"alg": "RS256", "typ": "JWT", "kid": "kid-matriz"}
	vigente := claimsMatriz(titularA, "sesion-"+titularA, ahora, ahora.Add(5*time.Minute))
	firmado := func(c map[string]any) string { return "Bearer " + e.firmar(t, cab, c, "RS256") }
	nucleo := map[string]string{
		"sin_cabecera":    "",
		"esquema_basic":   "Basic dXNlcjpwYXNz",
		"bearer_basura":   "Bearer no-es-un-jwt",
		"expirado":        firmado(claimsMatriz(titularA, "sesion-"+titularA, ahora.Add(-2*time.Hour), ahora.Add(-time.Hour))),
		"alg_none":        "Bearer " + e.firmar(t, map[string]any{"alg": "none", "typ": "JWT", "kid": "kid-matriz"}, vigente, "none"),
		"sesion_revocada": "Bearer " + e.valido(t, titularA, "sesion-revocada"),
	}
	adicionales := map[string]string{
		"audiencia_incorrecta":   firmado(modificar(vigente, map[string]any{"aud": "otra-api"})),
		"emisor_incorrecto":      firmado(modificar(vigente, map[string]any{"iss": "https://otro-emisor.example"})),
		"nbf_futuro":             firmado(modificar(vigente, map[string]any{"nbf": ahora.Add(time.Hour).Unix()})),
		"sin_sub":                firmado(modificar(vigente, map[string]any{"sub": ""})),
		"sin_exp":                firmado(modificar(vigente, nil, "exp")),
		"sesion_de_otro_titular": firmado(modificar(vigente, map[string]any{"sid": "sesion-ajena-1"})),
		"epoca_desalineada":      firmado(modificar(vigente, map[string]any{"epo": 99})),
	}
	soloSinMatriz := map[string]bool{"E007": true, "E010": true}

	for _, o := range ops {
		o := o
		ejecutarCaso := func(nombre, auth string) {
			t.Run(o.ID+"/"+nombre, func(t *testing.T) {
				p := peticionBase(o, auth, uuidAjeno)
				p.bearer = auth
				rec := e.enviarSeguro(t, p)
				if rec.Code != http.StatusUnauthorized {
					t.Fatalf("%s %s: esperado 401, obtenido %d %s", o.Metodo, o.Ruta, rec.Code, rec.Body.String())
				}
				if c := codigoErrorSeg(rec); c == "" {
					t.Fatalf("401 sin sobre de error contractual")
				}
				e.exigirSinEscrituras(t)
				e.exigirSoloLecturaDeSesion(t)
			})
		}
		for nombre, auth := range adicionales {
			ejecutarCaso(nombre, auth)
		}
		if soloSinMatriz[o.ID] {
			for nombre, auth := range nucleo {
				ejecutarCaso(nombre, auth)
			}
		}
		t.Run(o.ID+"/control_positivo_token_valido_supera_el_middleware", func(t *testing.T) {
			p := peticionBase(o, e.tokenDe(t, titularA), uuidAjeno)
			rec := e.enviarSeguro(t, p)
			if o.ID == "E004" {
				// Cierre de sesión: con credencial válida el servicio intenta revocar (escritura
				// condicional que el stub rechaza), por lo que se acredita el paso del middleware
				// por la existencia de la escritura y no por el código.
				if len(e.escrituras()) == 0 {
					t.Fatalf("E004 con token válido no alcanzó la revocación: %d %s", rec.Code, rec.Body.String())
				}
				return
			}
			if rec.Code == http.StatusUnauthorized && !o.Publica {
				// Solo se admite 401 de negocio (E007/E014: contraseña actual incorrecta) si el
				// servicio llegó a leer el almacén tras las dos lecturas del autorizador
				// (sesión y perfil).
				if len(e.grabador.copia()) <= 2 {
					t.Fatalf("token válido rechazado por el middleware: %s", rec.Body.String())
				}
			}
		})
	}
}

// negocio devuelve las peticiones a DynamoDB que no son la lectura de sesión/perfil del autorizador.
func (e *entornoSeguridad) negocio() []peticionDynamo {
	var r []peticionDynamo
	for _, p := range e.grabador.copia() {
		if p.Operacion == "GetItem" && (strings.Contains(p.Cuerpo, `"SESSION#sesion-`) || strings.Contains(p.Cuerpo, `"PROFILE"`)) {
			continue
		}
		r = append(r, p)
	}
	return r
}

// violacionAislamiento evalúa, sobre las claves que emitieron los adaptadores reales, si el
// titular `otro` o su recurso aparecen fuera de la partición del titular autenticado, o si hubo
// una escritura sin condición (que podría crear o sobrescribir un recurso ajeno). Devuelve ""
// si no hay violación.
func violacionAislamiento(peticiones []peticionDynamo, sujeto, otro, idAjeno string) string {
	for _, p := range peticiones {
		if strings.Contains(p.Cuerpo, otro) {
			return fmt.Sprintf("%s emitida por el titular %s menciona al titular %s: %.200s", p.Operacion, sujeto, otro, p.Cuerpo)
		}
		if idAjeno != "" && strings.Contains(p.Cuerpo, idAjeno) && !strings.Contains(p.Cuerpo, "USER#"+sujeto) {
			return fmt.Sprintf("%s consulta el recurso ajeno fuera de la partición USER#%s: %.200s", p.Operacion, sujeto, p.Cuerpo)
		}
		if esEscrituraDynamo(p.Operacion) && !strings.Contains(p.Cuerpo, "ConditionExpression") {
			return fmt.Sprintf("%s sin ConditionExpression: podría sobrescribir un recurso ajeno: %.200s", p.Operacion, p.Cuerpo)
		}
	}
	return ""
}

func (e *entornoSeguridad) exigirAislamiento(t *testing.T, sujeto, otro, idAjeno string) {
	t.Helper()
	if v := violacionAislamiento(e.grabador.copia(), sujeto, otro, idAjeno); v != "" {
		t.Fatal(v)
	}
}

// TestSeguridadOraculoDeAislamientoDetecta demuestra que el oráculo del aislamiento no es
// tautológico: marca como violación las tres formas de fuga que debe detectar y acepta una
// petición legítima.
func TestSeguridadOraculoDeAislamientoDetecta(t *testing.T) {
	casos := []struct {
		nombre   string
		entradas []peticionDynamo
		viola    bool
	}{
		{"legitima", []peticionDynamo{{"GetItem", `{"Key":{"PK":{"S":"USER#usuario-A"},"SK":{"S":"MOV#` + uuidAjeno + `"}}}`}}, false},
		{"escritura_condicional", []peticionDynamo{{"UpdateItem", `{"Key":{"PK":{"S":"USER#usuario-A"}},"ConditionExpression":"attribute_exists(PK)"}`}}, false},
		{"menciona_al_otro_titular", []peticionDynamo{{"GetItem", `{"Key":{"PK":{"S":"USER#usuario-B"}}}`}}, true},
		{"recurso_ajeno_fuera_de_particion", []peticionDynamo{{"GetItem", `{"Key":{"PK":{"S":"MOV#` + uuidAjeno + `"}}}`}}, true},
		{"escritura_incondicional", []peticionDynamo{{"PutItem", `{"Item":{"PK":{"S":"USER#usuario-A"}}}`}}, true},
	}
	for _, c := range casos {
		t.Run(c.nombre, func(t *testing.T) {
			if got := violacionAislamiento(c.entradas, titularA, titularB, uuidAjeno) != ""; got != c.viola {
				t.Fatalf("violación detectada=%v, esperada=%v", got, c.viola)
			}
		})
	}
}

// TestSeguridadAutorizacionIDORIdsEnCuerpo: E043 y E044 reciben `goalId` de otro titular dentro del
// cuerpo. Contrato: 404 sin escrituras y todas las claves bajo USER#A.
func TestSeguridadAutorizacionIDORIdsEnCuerpo(t *testing.T) {
	e := nuevoEntornoSeguridad(t)
	tokenA := e.tokenDe(t, titularA)
	for _, o := range cargarOperacionesSeg(t) {
		if o.ID != "E043" && o.ID != "E044" {
			continue
		}
		o := o
		t.Run(o.ID+"/idor_goalId_ajeno_en_cuerpo_404", func(t *testing.T) {
			rec := e.enviarSeguro(t, peticionBase(o, tokenA, ""))
			if rec.Code != http.StatusNotFound || codigoErrorSeg(rec) != "NOT_FOUND" {
				t.Fatalf("esperado 404 NOT_FOUND, obtenido %d %s", rec.Code, rec.Body.String())
			}
			if len(e.negocio()) == 0 {
				t.Fatalf("la solicitud no llegó al almacén: el 404 no prueba aislamiento")
			}
			e.exigirSinEscrituras(t)
			e.exigirAislamiento(t, titularA, titularB, uuidAjeno)
		})
	}
}

// TestSeguridadAutorizacionIDORPorRecurso: el titular A solicita, con entradas válidas, un
// recurso identificado por un UUID que pertenece al titular B (E009, E029-E031, E034-E037,
// E040-E042, E046-E047, E060, E062, E066-E067). Contrato: 404 NOT_FOUND homogéneo (no se
// impone 403), sin escrituras que prosperen, y todas las claves emitidas bajo USER#A.
func TestSeguridadAutorizacionIDORPorRecurso(t *testing.T) {
	e := nuevoEntornoSeguridad(t)
	tokenA := e.tokenDe(t, titularA)
	n := 0
	for _, o := range protegidasSeg(cargarOperacionesSeg(t)) {
		if !o.tieneRutaConID() {
			continue
		}
		n++
		t.Run(o.ID+"/idor_recurso_ajeno_404", func(t *testing.T) {
			rec := e.enviarSeguro(t, peticionBase(o, tokenA, uuidAjeno))
			codigo := "NOT_FOUND"
			if o.ID == "E009" { // el contrato de E009 usa RESOURCE_NOT_FOUND
				codigo = "RESOURCE_NOT_FOUND"
			}
			if rec.Code != http.StatusNotFound || codigoErrorSeg(rec) != codigo {
				t.Fatalf("recurso ajeno: esperado 404 %s, obtenido %d %s", codigo, rec.Code, rec.Body.String())
			}
			if len(e.negocio()) == 0 {
				t.Fatalf("la solicitud no llegó al almacén: el 404 no prueba aislamiento")
			}
			e.exigirAislamiento(t, titularA, titularB, uuidAjeno)
		})
		t.Run(o.ID+"/idor_respuesta_homogenea_ajeno_vs_inexistente", func(t *testing.T) {
			a := e.enviarSeguro(t, peticionBase(o, tokenA, uuidAjeno))
			b := e.enviarSeguro(t, peticionBase(o, tokenA, uuidAjeno2))
			if a.Code != b.Code || normalizarError(a.Body.String()) != normalizarError(b.Body.String()) {
				t.Fatalf("recurso ajeno e inexistente se distinguen: %d %s vs %d %s", a.Code, a.Body.String(), b.Code, b.Body.String())
			}
		})
	}
	if n != 17 {
		t.Fatalf("operaciones protegidas con identificador de recurso en ruta=%d, esperadas 17", n)
	}
}

var reTrace = regexp.MustCompile(`"traceId":"[^"]*"`)

func normalizarError(cuerpo string) string { return reTrace.ReplaceAllString(cuerpo, `"traceId":"-"`) }

// TestSeguridadIdentidadSoloDelJWT: ninguna operación protegida acepta identidad del cliente
// (query, cabeceras) distinta del `sub` del JWT. El titular autenticado inyecta al otro titular
// en consulta y cabeceras; ninguna petición a DynamoDB puede mencionar al titular inyectado.
func TestSeguridadIdentidadSoloDelJWT(t *testing.T) {
	e := nuevoEntornoSeguridad(t)
	pares := [][2]string{{titularA, titularB}, {titularB, titularA}}
	for _, o := range protegidasSeg(cargarOperacionesSeg(t)) {
		for _, par := range pares {
			sujeto, otro := par[0], par[1]
			t.Run(fmt.Sprintf("%s/jwt_%s_inyecta_%s", o.ID, sujeto, otro), func(t *testing.T) {
				token := e.tokenDe(t, sujeto)
				base := e.enviarSeguro(t, peticionBase(o, token, uuidAjeno))
				p := peticionBase(o, token, uuidAjeno)
				p = p.conConsulta("userId", otro).conConsulta("sub", otro).conConsulta("ownerId", otro)
				p.cabeceras["X-User-Id"] = otro
				p.cabeceras["X-Forwarded-User"] = otro
				p.cabeceras["X-Amzn-Oidc-Subject"] = otro
				rec := e.enviarSeguro(t, p)
				// La identidad inyectada no cambia el resultado; un 400 por parámetro no declarado
				// también es aceptable (rechazo estricto). Nunca otro estado.
				if rec.Code != base.Code && rec.Code != http.StatusBadRequest {
					t.Fatalf("la identidad inyectada cambió el resultado: base=%d inyectada=%d", base.Code, rec.Code)
				}
				e.exigirAislamiento(t, sujeto, otro, "")
				if o.ID != "E004" && strings.Contains(rec.Body.String(), otro) {
					t.Fatalf("la respuesta menciona al titular inyectado")
				}
			})
		}
	}
}
