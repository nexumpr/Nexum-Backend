package main

// Frente A (H09): validación de entradas por endpoint (cuerpo, identificadores de ruta, parámetros
// de consulta y cabeceras de precondición), sobre el Router real. Cada caso altera UNA entrada y
// exige el rechazo contractual exacto, sin escrituras y sin alcanzar al almacén de negocio.

import (
	"net/http"
	"strings"
	"testing"
)

// validacionPosteriorALaCarga: PATCH cuyo servicio carga primero el recurso del titular y valida
// el valor después. Con un recurso inexistente o ajeno la respuesta es 404, de modo que ese
// rechazo NO se puede acreditar en este arnés (no hay estado): son N/A explícitos (no se generan
// subpruebas, no cuentan como ejecutados). Los cubren las pruebas de aplicación con almacén
// poblado (tests/unit/application/movements_item_test.go y homólogas).
var validacionPosteriorALaCarga = map[string]string{
	"E030/excede_max_description": "valida tras LoadMovement", "E030/fecha_imposible_occurredAt": "valida tras LoadMovement",
	"E030/fecha_texto_occurredAt": "valida tras LoadMovement", "E035/enum_invalido_type": "valida tras la carga",
	"E066/excede_max_title": "valida tras la carga", "E066/fecha_imposible_dueAt": "valida tras la carga",
	"E066/fecha_texto_dueAt": "valida tras la carga",
}

// hallazgosAbiertos: vulnerabilidades o defectos reales que estas pruebas revelaron. Se excluyen de
// la suite verde SIN cambiar la expectativa correcta; su reproducción exacta, propuesta mínima de
// corrección y severidad figuran en sdd/_control/H09/MATRIZ_SEGURIDAD_ENDPOINTS.md y se ejecutan
// con NEXUM_SEGURIDAD_HALLAZGOS=1 (TestHallazgosAbiertosReproduccion).
var hallazgosAbiertos = map[string]string{
	"E049/falta_budgets": "H-02: `budgets` requerido se acepta ausente y se trata como lista vacía (reemplazo destructivo)",
}

func esRechazoDeValidacion(codigo int, err string) bool {
	return (codigo == http.StatusBadRequest && err == "INVALID_REQUEST") ||
		(codigo == http.StatusUnprocessableEntity && err == "BUSINESS_RULE_VIOLATION")
}

func TestSeguridadEntradasCuerpoPorEndpoint(t *testing.T) {
	e := nuevoEntornoSeguridad(t)
	tokenA := e.tokenDe(t, titularA)
	for _, o := range cargarOperacionesSeg(t) {
		sp := especDe(o.ID)
		if sp.cuerpo == "" {
			continue
		}
		o := o
		enviar := func(cuerpo, ctype string) (int, string, *entornoSeguridad) {
			p := peticionBase(o, tokenA, uuidAjeno)
			p.cuerpo, p.ctype = cuerpo, ctype
			rec := e.enviarSeguro(t, p)
			return rec.Code, codigoErrorSeg(rec), e
		}
		t.Run(o.ID+"/base_estructuralmente_valida", func(t *testing.T) {
			p := peticionBase(o, tokenA, uuidAjeno)
			rec := e.enviarSeguro(t, p)
			// Un 400 sin `details` es el rechazo homogéneo del servicio (token desconocido en
			// E006/E011); uno con `details` es una violación de esquema en el borde.
			if rec.Code == http.StatusRequestEntityTooLarge || rec.Code == http.StatusUnsupportedMediaType ||
				(rec.Code == http.StatusBadRequest && !strings.Contains(rec.Body.String(), `"details":[]`)) {
				t.Fatalf("el cuerpo válido del catálogo se rechaza como entrada inválida: %d %s", rec.Code, rec.Body.String())
			}
		})
		estrictos := []struct{ nombre, cuerpo, ctype string }{
			{"json_malformado", `{"a":`, "application/json"},
			{"json_concatenado", sp.cuerpo + sp.cuerpo, "application/json"},
			{"cuerpo_vacio", ``, "application/json"},
			{"cuerpo_arreglo", `[]`, "application/json"},
			{"campo_desconocido_userId", strings.TrimSuffix(sp.cuerpo, "}") + `,"userId":"usuario-B"}`, "application/json"},
			{"campo_desconocido_id", strings.TrimSuffix(sp.cuerpo, "}") + `,"id":"x"}`, "application/json"},
			{"campo_desconocido_version", strings.TrimSuffix(sp.cuerpo, "}") + `,"version":99}`, "application/json"},
			{"content_type_text_plain", sp.cuerpo, "text/plain"},
		}
		for _, c := range estrictos {
			if c.nombre == "content_type_text_plain" && o.ID == "E005" {
				continue // HALLAZGO H-01: E005 no exige Content-Type JSON; ver MATRIZ_SEGURIDAD_ENDPOINTS.md
			}
			t.Run(o.ID+"/"+c.nombre, func(t *testing.T) {
				codigo, err, _ := enviar(c.cuerpo, c.ctype)
				if codigo != http.StatusBadRequest || err != "INVALID_REQUEST" {
					t.Fatalf("esperado 400 INVALID_REQUEST, obtenido %d %s", codigo, err)
				}
				e.exigirSinEscrituras(t)
				if len(e.negocio()) != 0 {
					t.Fatalf("una entrada estructuralmente inválida alcanzó el almacén de negocio")
				}
			})
		}
		t.Run(o.ID+"/cuerpo_excesivo_2MiB", func(t *testing.T) {
			p := peticionBase(o, tokenA, uuidAjeno)
			p.cuerpo, p.ctype = `{"x":"`+strings.Repeat("a", 2<<20)+`"}`, "application/json"
			rec := e.enviarSeguro(t, p)
			ok := (rec.Code == http.StatusBadRequest && codigoErrorSeg(rec) == "INVALID_REQUEST") ||
				(rec.Code == http.StatusRequestEntityTooLarge && codigoErrorSeg(rec) == "PAYLOAD_TOO_LARGE")
			if !ok {
				t.Fatalf("esperado 400 INVALID_REQUEST o 413 PAYLOAD_TOO_LARGE, obtenido %d %s", rec.Code, codigoErrorSeg(rec))
			}
			e.exigirSinEscrituras(t)
			if len(e.negocio()) != 0 {
				t.Fatalf("un cuerpo excesivo alcanzó el almacén de negocio")
			}
		})
		for _, m := range generarMutaciones(sp) {
			if _, na := validacionPosteriorALaCarga[o.ID+"/"+m.nombre]; na {
				continue
			}
			if _, abierto := hallazgosAbiertos[o.ID+"/"+m.nombre]; abierto {
				continue // la expectativa correcta NO se relaja: se reproduce en TestHallazgosAbiertosReproduccion
			}
			t.Run(o.ID+"/"+m.nombre, func(t *testing.T) {
				codigo, err, _ := enviar(m.cuerpo, "application/json")
				if !esRechazoDeValidacion(codigo, err) {
					t.Fatalf("esperado 400 INVALID_REQUEST o 422 BUSINESS_RULE_VIOLATION, obtenido %d %s", codigo, err)
				}
				e.exigirSinEscrituras(t)
			})
		}
	}
}

// TestSeguridadEntradasPrecondiciones: If-Match (E013, E025, E030, E035, E041, E049, E066, E069)
// e Idempotency-Key (E001, E028, E033, E037, E039, E044, E047, E059, E065).
func TestSeguridadEntradasPrecondiciones(t *testing.T) {
	e := nuevoEntornoSeguridad(t)
	tokenA := e.tokenDe(t, titularA)
	for _, o := range cargarOperacionesSeg(t) {
		sp := especDe(o.ID)
		if sp.ifMatch {
			casos := []struct {
				nombre, valor string
				cod           int
				err           string
			}{
				{"if_match_ausente", "", http.StatusPreconditionRequired, "PRECONDITION_REQUIRED"},
				{"if_match_formato_invalido", "abc", http.StatusBadRequest, "INVALID_REQUEST"},
				{"if_match_version_cero", `"v0"`, http.StatusBadRequest, "INVALID_REQUEST"},
				{"if_match_version_no_numerica", `"vX"`, http.StatusBadRequest, "INVALID_REQUEST"},
				{"if_match_desbordado", `"v99999999999999999999"`, http.StatusBadRequest, "INVALID_REQUEST"},
			}
			for _, c := range casos {
				o, c := o, c
				t.Run(o.ID+"/"+c.nombre, func(t *testing.T) {
					p := peticionBase(o, tokenA, uuidAjeno)
					delete(p.cabeceras, "If-Match")
					if c.valor != "" {
						p.cabeceras["If-Match"] = c.valor
					}
					rec := e.enviarSeguro(t, p)
					if rec.Code != c.cod || codigoErrorSeg(rec) != c.err {
						t.Fatalf("esperado %d %s, obtenido %d %s", c.cod, c.err, rec.Code, codigoErrorSeg(rec))
					}
					e.exigirSinEscrituras(t)
					if len(e.negocio()) != 0 {
						t.Fatalf("una precondición inválida alcanzó el almacén de negocio")
					}
				})
			}
		}
		if sp.idem {
			casos := []struct{ nombre, valor string }{
				{"idempotency_key_ausente", ""},
				{"idempotency_key_corta", "corta"},
				{"idempotency_key_larga", strings.Repeat("k", 129)},
			}
			for _, c := range casos {
				o, c := o, c
				t.Run(o.ID+"/"+c.nombre, func(t *testing.T) {
					p := peticionBase(o, tokenA, uuidAjeno)
					delete(p.cabeceras, "Idempotency-Key")
					if c.valor != "" {
						p.cabeceras["Idempotency-Key"] = c.valor
					}
					rec := e.enviarSeguro(t, p)
					if !esRechazoDeValidacion(rec.Code, codigoErrorSeg(rec)) {
						t.Fatalf("esperado 400 INVALID_REQUEST o 422, obtenido %d %s", rec.Code, codigoErrorSeg(rec))
					}
					e.exigirSinEscrituras(t)
					if len(e.negocio()) != 0 {
						t.Fatalf("una clave de idempotencia inválida alcanzó el almacén de negocio")
					}
				})
			}
		}
	}
}

// TestSeguridadEntradasIdentificadorDeRuta: los 17 identificadores de recurso en ruta rechazan
// valores que no son UUID sin consultar el almacén ni escribir.
func TestSeguridadEntradasIdentificadorDeRuta(t *testing.T) {
	e := nuevoEntornoSeguridad(t)
	tokenA := e.tokenDe(t, titularA)
	casos := []struct {
		nombre, id string
		cod        int
	}{
		{"no_uuid", "no-es-uuid", http.StatusBadRequest},
		{"inyeccion_sql", "1%27%20OR%20%271%27%3D%271", http.StatusBadRequest},
		{"caracter_nulo", "00000000-0000-4000-8000-00000000000%00", http.StatusBadRequest},
		{"largo_300", strings.Repeat("a", 300), http.StatusBadRequest},
		{"unicode", "%C3%A9%C3%A9%C3%A9", http.StatusBadRequest},
		{"espacios", "%20%20%20", http.StatusBadRequest},
		{"separador_codificado", "..%2F..%2Fetc%2Fpasswd", http.StatusNotFound}, // el router no deja cruzar `/`
	}
	for _, o := range cargarOperacionesSeg(t) {
		if o.Publica || !o.tieneRutaConID() {
			continue
		}
		for _, c := range casos {
			o, c := o, c
			t.Run(o.ID+"/id_"+c.nombre, func(t *testing.T) {
				p := peticionBase(o, tokenA, "x")
				p.ruta = strings.Replace(rutaConcretaMatriz(o.Ruta, "ID_PLACEHOLDER"), "ID_PLACEHOLDER", c.id, 1)
				rec := e.enviarSeguro(t, p)
				if rec.Code != c.cod {
					t.Fatalf("esperado %d, obtenido %d %s", c.cod, rec.Code, rec.Body.String())
				}
				if c.cod == http.StatusBadRequest && codigoErrorSeg(rec) != "INVALID_REQUEST" {
					t.Fatalf("esperado INVALID_REQUEST, obtenido %s", codigoErrorSeg(rec))
				}
				e.exigirSinEscrituras(t)
				if len(e.negocio()) != 0 {
					t.Fatalf("un identificador inválido alcanzó el almacén de negocio")
				}
			})
		}
	}
}

// operaciones cuyo GET válido no responde 200 en este arnés por dependencias que no se pueden
// sustituir (Redis, SES/FCM, contenido de release): su control positivo se omite de forma
// explícita y la causa figura en la matriz.
var consultaSinControlPositivo = map[string]string{
	"E020": "export exige dependencias adicionales (503 fail-closed en este arnés)",
	"E063": "marcar todo como leído exige Redis (503 fail-closed en este arnés)",
}

// lecturaPreviaConsulta: operaciones cuyo servicio lee datos del propio titular (perfil/zona
// horaria, presupuestos) antes de validar `period` o la firma del cursor; el rechazo sigue siendo
// 400 exacto y sin escrituras.
var lecturaPreviaConsulta = map[string]string{
	"E026": "period se valida tras leer la zona horaria", "E050": "idem", "E051": "idem",
	"E048": "el cursor se valida tras leer el conjunto de presupuestos del titular",
}

// TestSeguridadEntradasConsulta: parámetros de consulta (limit, cursor, period, enums, booleanos,
// fechas, ids) derivados del OpenAPI. Control positivo (sin parámetros) y un rechazo exacto
// 400 INVALID_REQUEST por cada valor inválido, sin alcanzar el almacén de negocio.
func TestSeguridadEntradasConsulta(t *testing.T) {
	e := nuevoEntornoSeguridad(t)
	tokenA := e.tokenDe(t, titularA)
	for _, o := range cargarOperacionesSeg(t) {
		muts := generarMutacionesConsulta(o)
		if len(muts) == 0 {
			continue
		}
		o := o
		if _, sinControl := consultaSinControlPositivo[o.ID]; !sinControl {
			t.Run(o.ID+"/consulta_valida_acepta", func(t *testing.T) {
				rec := e.enviarSeguro(t, peticionBase(o, tokenA, uuidAjeno))
				if rec.Code != http.StatusOK {
					t.Fatalf("la consulta válida debe responder 200, obtuvo %d %s", rec.Code, rec.Body.String())
				}
			})
		}
		for _, m := range muts {
			m := m
			t.Run(o.ID+"/"+m.nombre, func(t *testing.T) {
				p := peticionBase(o, tokenA, uuidAjeno).conConsulta(m.param, m.valor)
				rec := e.enviarSeguro(t, p)
				if rec.Code != http.StatusBadRequest || codigoErrorSeg(rec) != "INVALID_REQUEST" {
					t.Fatalf("esperado 400 INVALID_REQUEST, obtenido %d %s", rec.Code, rec.Body.String())
				}
				e.exigirSinEscrituras(t)
				if _, lee := lecturaPreviaConsulta[o.ID]; lee {
					// Valida tras leer datos del PROPIO titular (zona horaria/presupuestos): solo
					// lecturas, siempre bajo USER#A.
					e.exigirAislamiento(t, titularA, titularB, "")
				} else if len(e.negocio()) != 0 {
					t.Fatalf("un parámetro inválido alcanzó el almacén de negocio")
				}
			})
		}
	}
}
