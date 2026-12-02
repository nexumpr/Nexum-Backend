package main

// Integración HTTP nivel 1 de los endpoints sin persistencia por titular: E015, E022, E023, E070,
// E071, E074 y E075. Se usa la composición REAL de cmd/server (`montarOleada1..5`), el Router real,
// tokens RS256 reales y el autorizador de sesión REAL (LogoutStore) contra el servidor DynamoDB
// simulado de bucle local de la matriz (nivel 3 para la sesión). El contenido es estático y
// versionado en código, de modo que se comprueba el contenido conocido, no solo la ruta.

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func (e *entornoMatriz) get(ruta, auth string) *httptest.ResponseRecorder {
	req := httptest.NewRequest(http.MethodGet, "/api/v1"+ruta, nil)
	if auth != "" {
		req.Header.Set("Authorization", auth)
	}
	rec := httptest.NewRecorder()
	e.router.ServeHTTP(rec, req)
	return rec
}

func (e *entornoMatriz) post(ruta, auth, cuerpo string) *httptest.ResponseRecorder {
	req := httptest.NewRequest(http.MethodPost, "/api/v1"+ruta, strings.NewReader(cuerpo))
	req.Header.Set("Content-Type", "application/json")
	if auth != "" {
		req.Header.Set("Authorization", auth)
	}
	rec := httptest.NewRecorder()
	e.router.ServeHTTP(rec, req)
	return rec
}

func exigirCodigoSobre(t *testing.T, rec *httptest.ResponseRecorder, estado int, codigo string) {
	t.Helper()
	if rec.Code != estado {
		t.Fatalf("estado esperado %d, obtenido %d: %.200s", estado, rec.Code, rec.Body.String())
	}
	var sobre struct {
		Error struct {
			Code string `json:"code"`
		} `json:"error"`
	}
	if err := json.Unmarshal(rec.Body.Bytes(), &sobre); err != nil || sobre.Error.Code != codigo {
		t.Fatalf("código esperado %q: %.200s", codigo, rec.Body.String())
	}
}

func decodificarItems(t *testing.T, rec *httptest.ResponseRecorder) []map[string]any {
	t.Helper()
	if rec.Code != http.StatusOK {
		t.Fatalf("200 esperado, obtenido %d: %.200s", rec.Code, rec.Body.String())
	}
	var cuerpo struct {
		Items []map[string]any `json:"items"`
	}
	if err := json.Unmarshal(rec.Body.Bytes(), &cuerpo); err != nil {
		t.Fatal(err)
	}
	return cuerpo.Items
}

func TestIntegracionEstaticosPublicosE015E022E023E070E071(t *testing.T) {
	t.Setenv("E015_EFFECTIVE_AT", "2026-11-20T00:00:00Z")
	e := nuevoEntornoMatriz(t)

	t.Run("E022_categorias_catalogo_conocido", func(t *testing.T) {
		rec := e.get("/catalogs/categories", "")
		items := decodificarItems(t, rec)
		esperado := map[string]string{"vivienda": "expense", "servicios": "expense", "transporte": "expense",
			"comida": "expense", "otros": "expense", "ingreso": "income", "ahorro": "saving"}
		if len(items) != len(esperado) {
			t.Fatalf("categorías: %d, esperadas %d", len(items), len(esperado))
		}
		for _, it := range items {
			if len(it) != 3 {
				t.Fatalf("la categoría debe tener exactamente id, name y type: %v", it)
			}
			id, _ := it["id"].(string)
			if tipo, ok := esperado[id]; !ok || it["type"] != tipo || it["name"] == "" {
				t.Fatalf("categoría inesperada: %v", it)
			}
			delete(esperado, id)
		}
		if len(esperado) != 0 {
			t.Fatalf("categorías ausentes: %v", esperado)
		}
		if rec.Header().Get("Cache-Control") != "public, max-age=300" {
			t.Fatalf("Cache-Control: %q", rec.Header().Get("Cache-Control"))
		}
	})
	t.Run("E023_frecuencias_catalogo_conocido", func(t *testing.T) {
		items := decodificarItems(t, e.get("/catalogs/frequencies", ""))
		esperado := []string{"weekly", "fortnightly", "monthly", "bimonthly", "quarterly", "semiannual", "annual"}
		if len(items) != len(esperado) {
			t.Fatalf("frecuencias: %d", len(items))
		}
		for i, it := range items {
			if it["id"] != esperado[i] || it["label"] == "" || len(it) != 2 {
				t.Fatalf("frecuencia %d inesperada: %v", i, it)
			}
		}
	})
	t.Run("E070_faq_ids_unicos_y_contenido", func(t *testing.T) {
		items := decodificarItems(t, e.get("/help/faq", ""))
		if len(items) != 10 {
			t.Fatalf("FAQ: %d, esperadas 10", len(items))
		}
		vistos := map[string]bool{}
		for _, it := range items {
			id, _ := it["id"].(string)
			if !strings.HasPrefix(id, "faq-") || vistos[id] || len(it) != 3 {
				t.Fatalf("entrada FAQ inválida o duplicada: %v", it)
			}
			vistos[id] = true
			if strings.TrimSpace(it["question"].(string)) == "" || strings.TrimSpace(it["answer"].(string)) == "" {
				t.Fatalf("FAQ vacía: %v", it)
			}
		}
	})
	t.Run("E071_consejos_ids_unicos_y_contenido", func(t *testing.T) {
		items := decodificarItems(t, e.get("/education/tips", ""))
		if len(items) == 0 {
			t.Fatal("sin consejos")
		}
		vistos := map[string]bool{}
		for _, it := range items {
			id, _ := it["id"].(string)
			if !strings.HasPrefix(id, "tip-") || vistos[id] || len(it) != 3 {
				t.Fatalf("consejo inválido o duplicado: %v", it)
			}
			vistos[id] = true
			if strings.TrimSpace(it["title"].(string)) == "" || strings.TrimSpace(it["text"].(string)) == "" {
				t.Fatalf("consejo vacío: %v", it)
			}
		}
	})
	t.Run("E015_aviso_vigente_con_fecha_inmutable", func(t *testing.T) {
		rec := e.get("/privacy/notices/current", "")
		if rec.Code != http.StatusOK {
			t.Fatalf("200 esperado, obtenido %d: %.200s", rec.Code, rec.Body.String())
		}
		var o map[string]any
		if err := json.Unmarshal(rec.Body.Bytes(), &o); err != nil {
			t.Fatal(err)
		}
		if o["version"] != "2026-11-v3" || o["effectiveAt"] != "2026-11-20T00:00:00Z" {
			t.Fatalf("versión/fecha inesperadas: %v %v", o["version"], o["effectiveAt"])
		}
		for _, campo := range []string{"text", "url", "content"} {
			if s, _ := o[campo].(string); strings.TrimSpace(s) == "" {
				t.Fatalf("campo %q vacío", campo)
			}
		}
		if !strings.Contains(o["content"].(string), "2026-11-v3") {
			t.Fatal("el contenido íntegro debe declarar la versión vigente")
		}
	})
	t.Run("publicos_rechazan_metodos_de_escritura", func(t *testing.T) {
		for _, ruta := range []string{"/catalogs/categories", "/catalogs/frequencies", "/help/faq", "/education/tips", "/privacy/notices/current"} {
			rec := e.post(ruta, "", `{}`)
			if rec.Code != http.StatusMethodNotAllowed {
				t.Fatalf("POST %s debe ser 405, obtenido %d", ruta, rec.Code)
			}
		}
	})
}

func TestIntegracionE015FailClosedSinFechaEfectiva(t *testing.T) {
	t.Setenv("E015_EFFECTIVE_AT", "")
	e := nuevoEntornoMatriz(t)
	exigirCodigoSobre(t, e.get("/privacy/notices/current", ""), http.StatusServiceUnavailable, "CONTENT_NOT_AVAILABLE")
}

func TestIntegracionE074E075DemoYVoz(t *testing.T) {
	e := nuevoEntornoMatriz(t)
	token := "Bearer " + e.valido(t, "usuario-A", "sesion-A")
	revocada := "Bearer " + e.valido(t, "usuario-A", "sesion-revocada")

	t.Run("E074_sin_credencial_y_sesion_revocada_401", func(t *testing.T) {
		exigirCodigoSobre(t, e.get("/demo/bootstrap", ""), http.StatusUnauthorized, "UNAUTHORIZED")
		exigirCodigoSobre(t, e.get("/demo/bootstrap", revocada), http.StatusUnauthorized, "UNAUTHORIZED")
	})
	t.Run("E074_demo_deshabilitado_por_defecto_sandbox", func(t *testing.T) {
		rec := e.get("/demo/bootstrap", token)
		if rec.Code != http.StatusOK {
			t.Fatalf("200 esperado: %d %.200s", rec.Code, rec.Body.String())
		}
		var o map[string]any
		_ = json.Unmarshal(rec.Body.Bytes(), &o)
		if len(o) != 2 || o["enabled"] != false || o["scope"] != "sandbox" {
			t.Fatalf("respuesta inesperada: %v", o)
		}
	})
	t.Run("E075_sin_credencial_401", func(t *testing.T) {
		exigirCodigoSobre(t, e.post("/voice/parse", "", `{"text":"gasté 150 pesos","locale":"es-MX"}`), http.StatusUnauthorized, "UNAUTHORIZED")
	})
	t.Run("E075_interpreta_importe_decimal_como_cadena", func(t *testing.T) {
		rec := e.post("/voice/parse", token, `{"text":"gasté 150 pesos en comida","locale":"es-MX"}`)
		if rec.Code != http.StatusOK {
			t.Fatalf("200 esperado: %d %.200s", rec.Code, rec.Body.String())
		}
		var o map[string]any
		_ = json.Unmarshal(rec.Body.Bytes(), &o)
		if len(o) != 4 || o["intent"] != "createMovement" || o["parsedAmount"] != "150.00" ||
			o["currency"] != "MXN" || o["requiresConfirmation"] != true {
			t.Fatalf("interpretación inesperada: %v", o)
		}
		if _, esNumero := o["parsedAmount"].(float64); esNumero {
			t.Fatal("el importe nunca es un número JSON")
		}
	})
	t.Run("E075_texto_ambiguo_es_unknown_con_confirmacion", func(t *testing.T) {
		rec := e.post("/voice/parse", token, `{"text":"hola","locale":"es-MX"}`)
		var o map[string]any
		_ = json.Unmarshal(rec.Body.Bytes(), &o)
		if rec.Code != 200 || o["intent"] != "unknown" || o["requiresConfirmation"] != true || o["parsedAmount"] != "0.00" {
			t.Fatalf("interpretación inesperada: %d %v", rec.Code, o)
		}
	})
	t.Run("E075_entrada_invalida_400", func(t *testing.T) {
		exigirCodigoSobre(t, e.post("/voice/parse", token, `{"text":"","locale":"es-MX"}`), http.StatusBadRequest, "INVALID_REQUEST")
		exigirCodigoSobre(t, e.post("/voice/parse", token, `{"text":"x","locale":"es-MX","extra":1}`), http.StatusBadRequest, "INVALID_REQUEST")
		exigirCodigoSobre(t, e.post("/voice/parse", token, `{"text":`), http.StatusBadRequest, "INVALID_REQUEST")
	})
}
