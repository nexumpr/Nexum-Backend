package main

// Frente A (H09): endpoints públicos (E001-E003, E005, E006, E011, E015, E022, E023, E070-E073) y
// controles transversales por endpoint (cabeceras, método no admitido, CORS), sobre el Router real
// con la misma cadena global que NewHTTPServer.

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

// cacheable: contenido público estático (aviso de privacidad y catálogos) que la API sirve con
// `Cache-Control: public, max-age=N`. Ninguna ruta protegida ni con datos de titular lo hace.
var cacheable = map[string]bool{"E015": true, "E022": true, "E023": true, "E070": true, "E071": true}

func publicasSeg(ops []opSeg, metodo string) []opSeg {
	var r []opSeg
	for _, o := range ops {
		if o.Publica && o.Metodo == metodo {
			r = append(r, o)
		}
	}
	return r
}

// TestSeguridadPublicosEscritura: E001, E002, E003, E005, E006 y E011 (POST sin Bearer).
func TestSeguridadPublicosEscritura(t *testing.T) {
	ops := publicasSeg(cargarOperacionesSeg(t), http.MethodPost)
	if len(ops) != 6 {
		t.Fatalf("públicas POST=%d, esperadas 6", len(ops))
	}
	for _, o := range ops {
		o := o
		nuevo := func(t *testing.T) *entornoSeguridad { return nuevoEntornoSeguridad(t) }

		t.Run(o.ID+"/authorization_basura_no_altera_el_resultado", func(t *testing.T) {
			e := nuevo(t)
			base := e.enviarSeguro(t, peticionBase(o, "", uuidAjeno))
			p := peticionBase(o, "", uuidAjeno)
			p.bearer = "Bearer no-es-un-jwt"
			con := e.enviarSeguro(t, p)
			if base.Code != con.Code || normalizarError(base.Body.String()) != normalizarError(con.Body.String()) {
				t.Fatalf("una credencial inválida altera una ruta pública: %d vs %d", base.Code, con.Code)
			}
		})

		// E005 degrada la cuota por IP (la omite y conserva la de correo) en vez de rechazar: N/A.
		if o.ID != "E005" {
			t.Run(o.ID+"/xff_con_varias_cabeceras_rechazado", func(t *testing.T) {
				e := nuevo(t)
				p := peticionBase(o, "", uuidAjeno)
				p.xff = []string{"198.51.100.1", "198.51.100.2"}
				rec := e.enviarSeguro(t, p)
				if rec.Code != http.StatusBadRequest || codigoErrorSeg(rec) != "INVALID_REQUEST" {
					t.Fatalf("esperado 400 INVALID_REQUEST, obtenido %d %s", rec.Code, rec.Body.String())
				}
				e.exigirSinEscrituras(t)
			})
		}

		t.Run(o.ID+"/cuota_excedida_429_con_retry_after", func(t *testing.T) {
			e := nuevo(t)
			e.limitador.max = 2
			var rec *httptest.ResponseRecorder
			for i := 0; i < 3; i++ {
				rec = e.enviarSeguro(t, peticionBase(o, "", uuidAjeno))
				if i < 2 && rec.Code == http.StatusTooManyRequests {
					t.Fatalf("la solicitud %d no debía superar la cuota", i+1)
				}
			}
			if rec.Code != http.StatusTooManyRequests || codigoErrorSeg(rec) != "RATE_LIMITED" {
				t.Fatalf("esperado 429 RATE_LIMITED, obtenido %d %s", rec.Code, rec.Body.String())
			}
			if rec.Header().Get("Retry-After") == "" {
				t.Fatalf("429 sin Retry-After")
			}
			e.exigirSinEscrituras(t)
		})

		t.Run(o.ID+"/cuota_caida_falla_cerrada_503", func(t *testing.T) {
			e := nuevo(t)
			e.limitador.falla = true
			rec := e.enviarSeguro(t, peticionBase(o, "", uuidAjeno))
			if rec.Code != http.StatusServiceUnavailable || codigoErrorSeg(rec) != "DEPENDENCY_UNAVAILABLE" {
				t.Fatalf("esperado 503 DEPENDENCY_UNAVAILABLE, obtenido %d %s", rec.Code, rec.Body.String())
			}
			e.exigirSinEscrituras(t)
			if len(e.negocio()) != 0 {
				t.Fatalf("con la cuota caída se accedió al almacén de negocio")
			}
		})

		if o.ID == "E002" || o.ID == "E003" || o.ID == "E006" || o.ID == "E011" {
			t.Run(o.ID+"/respuesta_homogenea_entradas_inexistentes", func(t *testing.T) {
				e := nuevo(t)
				cuerpos := map[string][2]string{
					"E002": {`{"email":"nadie1@example.com","password":"ClaveSegura#12345"}`, `{"email":"otra.persona@example.org","password":"OtraClave#98765"}`},
					"E003": {`{"refreshToken":"rt-desconocido-000000001"}`, `{"refreshToken":"rt-desconocido-999999999"}`},
					"E006": {`{"token":"token-desconocido-0001","newPassword":"ClaveSegura#12345"}`, `{"token":"token-desconocido-9999","newPassword":"ClaveSegura#12345"}`},
					"E011": {`{"token":"token-desconocido-0001"}`, `{"token":"token-desconocido-9999"}`},
				}[o.ID]
				var resp [2]*httptest.ResponseRecorder
				for i, c := range cuerpos {
					p := peticionBase(o, "", uuidAjeno)
					p.cuerpo = c
					resp[i] = e.enviarSeguro(t, p)
				}
				if resp[0].Code != resp[1].Code || normalizarError(resp[0].Body.String()) != normalizarError(resp[1].Body.String()) {
					t.Fatalf("las respuestas distinguen entradas inexistentes: %d %s vs %d %s",
						resp[0].Code, resp[0].Body.String(), resp[1].Code, resp[1].Body.String())
				}
				if resp[0].Code >= 500 {
					t.Fatalf("una entrada inexistente no puede producir %d", resp[0].Code)
				}
			})
		}
	}
}

// TestSeguridadPublicosLectura: E015, E022, E023, E070, E071, E072 y E073 (GET sin Bearer).
func TestSeguridadPublicosLectura(t *testing.T) {
	e := nuevoEntornoSeguridad(t)
	ops := publicasSeg(cargarOperacionesSeg(t), http.MethodGet)
	if len(ops) != 7 {
		t.Fatalf("públicas GET=%d, esperadas 7", len(ops))
	}
	for _, o := range ops {
		o := o
		esperado, codigo := http.StatusOK, ""
		if o.ID == "E073" { // readiness: la dependencia simulada falla
			esperado, codigo = http.StatusServiceUnavailable, "DEPENDENCY_UNAVAILABLE"
		}
		t.Run(o.ID+"/sin_credenciales", func(t *testing.T) {
			rec := e.enviarSeguro(t, peticionBase(o, "", ""))
			if rec.Code != esperado || codigoErrorSeg(rec) != codigo {
				t.Fatalf("esperado %d %s, obtenido %d %s", esperado, codigo, rec.Code, rec.Body.String())
			}
			e.exigirSinEscrituras(t)
			if len(e.grabador.copia()) != 0 {
				t.Fatalf("un contenido público no debe leer datos de titulares: %d peticiones a DynamoDB", len(e.grabador.copia()))
			}
		})
		t.Run(o.ID+"/authorization_basura_y_parametros_ignorados", func(t *testing.T) {
			base := e.enviarSeguro(t, peticionBase(o, "", ""))
			p := peticionBase(o, "", "").conConsulta("userId", titularB).conConsulta("x", "1")
			p.bearer = "Bearer no-es-un-jwt"
			p.cabeceras["X-User-Id"] = titularB
			rec := e.enviarSeguro(t, p)
			if rec.Code != base.Code || normalizarError(rec.Body.String()) != normalizarError(base.Body.String()) {
				t.Fatalf("credencial o identidad inyectada altera la respuesta pública: %d vs %d", rec.Code, base.Code)
			}
		})
		t.Run(o.ID+"/cuerpo_en_get_ignorado", func(t *testing.T) {
			base := e.enviarSeguro(t, peticionBase(o, "", ""))
			p := peticionBase(o, "", "")
			p.cuerpo, p.ctype = `{"userId":"usuario-B"}`, "application/json"
			rec := e.enviarSeguro(t, p)
			if rec.Code != base.Code {
				t.Fatalf("un cuerpo en GET cambia el estado: %d vs %d", rec.Code, base.Code)
			}
		})
	}
	t.Run("E073/readiness_no_filtra_detalle_de_la_dependencia", func(t *testing.T) {
		o := ops[len(ops)-1]
		if o.ID != "E073" {
			t.Fatalf("orden inesperado")
		}
		rec := e.enviarSeguro(t, peticionBase(o, "", ""))
		for _, prohibido := range []string{"10.0.3.7", "6379", "arn:aws", "123456789012", "secreta", "token=abc", "conexion rechazada", "dynamodb"} {
			if strings.Contains(strings.ToLower(rec.Body.String()), strings.ToLower(prohibido)) {
				t.Fatalf("readiness expone %q: %s", prohibido, rec.Body.String())
			}
		}
	})
	t.Run("E072/liveness_cuerpo_minimo", func(t *testing.T) {
		for _, o := range ops {
			if o.ID == "E072" {
				rec := e.enviarSeguro(t, peticionBase(o, "", ""))
				if rec.Code != http.StatusOK || len(rec.Body.String()) > 200 || strings.Contains(strings.ToLower(rec.Body.String()), "version") {
					t.Fatalf("liveness expone más que el estado: %s", rec.Body.String())
				}
			}
		}
	})
}

// TestSeguridadTransversalPorEndpoint: controles de la cadena global aplicados a cada una de las
// 75 operaciones: cabeceras de seguridad, método no admitido, CORS estricto.
func TestSeguridadTransversalPorEndpoint(t *testing.T) {
	e := nuevoEntornoSeguridad(t)
	ops := cargarOperacionesSeg(t)
	metodosPorRuta := map[string][]string{}
	for _, o := range ops {
		metodosPorRuta[o.Ruta] = append(metodosPorRuta[o.Ruta], o.Metodo)
	}
	for _, o := range ops {
		o := o
		token := e.tokenDe(t, titularA)
		t.Run(o.ID+"/cabeceras_de_seguridad", func(t *testing.T) {
			rec := e.enviarSeguro(t, peticionBase(o, token, uuidAjeno))
			esperadas := map[string]string{
				"X-Content-Type-Options":  "nosniff",
				"X-Frame-Options":         "DENY",
				"Referrer-Policy":         "no-referrer",
				"Cache-Control":           "no-store",
				"Content-Security-Policy": "default-src 'none'",
			}
			if cacheable[o.ID] { // contenido público estático: caché pública acotada, nunca privada
				esperadas["Cache-Control"] = "public, max-age="
			}
			for k, v := range esperadas {
				if !strings.Contains(rec.Header().Get(k), v) {
					t.Fatalf("falta %s con %q: %q", k, v, rec.Header().Get(k))
				}
			}
			if rec.Header().Get("X-Request-Id") == "" {
				t.Fatalf("sin X-Request-Id de trazabilidad")
			}
			for _, k := range []string{"Server", "X-Powered-By"} {
				if rec.Header().Get(k) != "" {
					t.Fatalf("la respuesta revela %s=%q", k, rec.Header().Get(k))
				}
			}
		})
		t.Run(o.ID+"/metodo_no_admitido_405", func(t *testing.T) {
			distinto := ""
			for _, m := range []string{http.MethodPut, http.MethodPatch, http.MethodDelete, http.MethodPost, http.MethodGet} {
				declarado := false
				for _, d := range metodosPorRuta[o.Ruta] {
					declarado = declarado || d == m
				}
				if !declarado {
					distinto = m
					break
				}
			}
			p := peticionBase(o, token, uuidAjeno)
			p.metodo = distinto
			rec := e.enviarSeguro(t, p)
			if rec.Code != http.StatusMethodNotAllowed || codigoCualquierSobre(rec) != "METHOD_NOT_ALLOWED" {
				t.Fatalf("%s: esperado 405 METHOD_NOT_ALLOWED, obtenido %d %s", distinto, rec.Code, rec.Body.String())
			}
			allow := rec.Header().Get("Allow")
			for _, d := range metodosPorRuta[o.Ruta] {
				if !strings.Contains(allow, d) {
					t.Fatalf("Allow=%q no lista %s", allow, d)
				}
			}
			if len(e.grabador.copia()) != 0 {
				t.Fatalf("un método no admitido alcanzó el almacén")
			}
		})
		t.Run(o.ID+"/cors_origen_no_permitido_sin_cabeceras_acao", func(t *testing.T) {
			p := peticionBase(o, token, uuidAjeno)
			p.cabeceras["Origin"] = "https://evil.example"
			rec := e.enviarSeguro(t, p)
			for _, k := range []string{"Access-Control-Allow-Origin", "Access-Control-Allow-Credentials", "Access-Control-Allow-Methods"} {
				if rec.Header().Get(k) != "" {
					t.Fatalf("origen no permitido recibe %s=%q", k, rec.Header().Get(k))
				}
			}
		})
		t.Run(o.ID+"/cors_preflight_origen_permitido_sin_comodin", func(t *testing.T) {
			p := peticionBase(o, "", uuidAjeno)
			p.metodo = http.MethodOptions
			p.cuerpo, p.ctype = "", ""
			p.cabeceras["Origin"] = "https://app.nexum.finance"
			p.cabeceras["Access-Control-Request-Method"] = o.Metodo
			rec := e.enviarSeguro(t, p)
			if rec.Code != http.StatusNoContent {
				t.Fatalf("preflight esperado 204, obtenido %d", rec.Code)
			}
			if got := rec.Header().Get("Access-Control-Allow-Origin"); got != "https://app.nexum.finance" {
				t.Fatalf("origen permitido debe reflejarse exacto, obtenido %q", got)
			}
			if rec.Header().Get("Access-Control-Allow-Credentials") != "" {
				t.Fatalf("no debe permitir credenciales de navegador")
			}
			e.exigirSinEscrituras(t)
			if len(e.grabador.copia()) != 0 {
				t.Fatalf("un preflight alcanzó el almacén")
			}
		})
	}
}
