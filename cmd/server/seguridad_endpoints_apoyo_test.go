package main

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"testing"
)

// paramOp es un parámetro de ruta, consulta o cabecera declarado en el OpenAPI.
type paramOp struct {
	Nombre, En, Tipo string
	Min, Max         *float64
	Enum             []string
	Patron           string
	MinLen, MaxLen   int
}

// opSeg amplía opMatriz con los parámetros declarados por el contrato.
type opSeg struct {
	opMatriz
	Params []paramOp
}

func (o opSeg) consulta() []paramOp {
	var r []paramOp
	for _, p := range o.Params {
		if p.En == "query" {
			r = append(r, p)
		}
	}
	return r
}

func (o opSeg) tieneRutaConID() bool { return strings.Contains(o.Ruta, "{") }

// cargarOperacionesSeg lee el OpenAPI y devuelve las 75 operaciones con sus parámetros.
func cargarOperacionesSeg(t *testing.T) []opSeg {
	t.Helper()
	datos, err := os.ReadFile(filepath.Join("..", "..", "sdd", "03-endpoints", "openapi", "nexum-api-v1.json"))
	if err != nil {
		t.Fatalf("OpenAPI no legible: %v", err)
	}
	var doc struct {
		Paths      map[string]map[string]json.RawMessage `json:"paths"`
		Components struct {
			Parameters map[string]json.RawMessage `json:"parameters"`
		} `json:"components"`
	}
	if err := json.Unmarshal(datos, &doc); err != nil {
		t.Fatal(err)
	}
	type esquema struct {
		Type    any      `json:"type"`
		Min     *float64 `json:"minimum"`
		Max     *float64 `json:"maximum"`
		Enum    []any    `json:"enum"`
		Pattern string   `json:"pattern"`
		MinLen  int      `json:"minLength"`
		MaxLen  int      `json:"maxLength"`
	}
	type parametro struct {
		Ref    string  `json:"$ref"`
		Name   string  `json:"name"`
		In     string  `json:"in"`
		Schema esquema `json:"schema"`
	}
	var ops []opSeg
	for ruta, metodos := range doc.Paths {
		for metodo, crudo := range metodos {
			var op struct {
				OperationID string            `json:"operationId"`
				Security    []json.RawMessage `json:"security"`
				RequestBody json.RawMessage   `json:"requestBody"`
				Parameters  []parametro       `json:"parameters"`
			}
			if json.Unmarshal(crudo, &op) != nil || !strings.HasPrefix(op.OperationID, "nexum_e") {
				continue
			}
			o := opSeg{opMatriz: opMatriz{
				ID: strings.ToUpper(strings.TrimPrefix(op.OperationID, "nexum_")), Metodo: strings.ToUpper(metodo), Ruta: ruta,
				Publica: op.Security != nil && len(op.Security) == 0, ConCuerpo: len(op.RequestBody) > 0,
			}}
			for _, p := range op.Parameters {
				if p.Ref != "" {
					var resuelto parametro
					_ = json.Unmarshal(doc.Components.Parameters[p.Ref[strings.LastIndex(p.Ref, "/")+1:]], &resuelto)
					p = resuelto
				}
				tipo, _ := p.Schema.Type.(string)
				pa := paramOp{Nombre: p.Name, En: p.In, Tipo: tipo, Min: p.Schema.Min, Max: p.Schema.Max,
					Patron: p.Schema.Pattern, MinLen: p.Schema.MinLen, MaxLen: p.Schema.MaxLen}
				for _, v := range p.Schema.Enum {
					if s, ok := v.(string); ok {
						pa.Enum = append(pa.Enum, s)
					}
				}
				o.Params = append(o.Params, pa)
			}
			ops = append(ops, o)
		}
	}
	sort.Slice(ops, func(i, j int) bool { return ops[i].ID < ops[j].ID })
	return ops
}

// mutacionConsulta es un valor de parámetro de consulta inválido con el nombre de su clase.
type mutacionConsulta struct{ nombre, param, valor string }

// generarMutacionesConsulta deriva, de cada parámetro de consulta del contrato, los valores
// inválidos aplicables a su tipo. Cada caso altera un solo parámetro.
func generarMutacionesConsulta(o opSeg) []mutacionConsulta {
	var r []mutacionConsulta
	add := func(n, p, v string) { r = append(r, mutacionConsulta{n + "_" + p, p, v}) }
	for _, p := range o.consulta() {
		switch {
		case p.Tipo == "integer":
			add("bajo_minimo", p.Nombre, strconv.Itoa(int(*p.Min)-1))
			add("sobre_maximo", p.Nombre, strconv.Itoa(int(*p.Max)+1))
			add("negativo", p.Nombre, "-1")
			add("no_numerico", p.Nombre, "abc")
			add("decimal", p.Nombre, "1.5")
			add("desbordado", p.Nombre, "99999999999999999999")
		case p.Tipo == "boolean":
			add("booleano_invalido", p.Nombre, "quizas")
		case len(p.Enum) > 0:
			add("enum_invalido", p.Nombre, "no-existe")
		case p.Patron != "":
			add("patron_mes_13", p.Nombre, "2026-13")
			add("patron_sin_cero", p.Nombre, "2026-1")
			add("patron_texto", p.Nombre, "abcd-ef")
			add("patron_inyeccion", p.Nombre, "' OR 1=1--")
		case p.Nombre == "cursor":
			add("cursor_corto", p.Nombre, "abc")
			add("cursor_basura", p.Nombre, "AAAAAAAAAAAAAAAAAAAAAAAA")
			add("cursor_largo", p.Nombre, strings.Repeat("A", 2049))
			add("cursor_no_base64", p.Nombre, "!!!!????....****%%%%")
		case p.Nombre == "from" || p.Nombre == "to":
			add("fecha_imposible", p.Nombre, "2026-13-45")
			add("fecha_texto", p.Nombre, "ayer")
		case p.Nombre == "goalId":
			add("id_no_uuid", p.Nombre, "no-es-uuid")
		case p.Nombre == "type" || p.Nombre == "status":
			add("valor_fuera_de_catalogo", p.Nombre, "no-existe")
		}
	}
	return r
}

// peticionBase arma la petición válida (sin mutar) de una operación para el titular indicado.
func peticionBase(o opSeg, bearer, idRuta string) peticionSeg {
	sp := especDe(o.ID)
	p := peticionSeg{metodo: o.Metodo, ruta: rutaConcretaMatriz(o.Ruta, idRuta), bearer: bearer, cabeceras: map[string]string{}}
	if o.Publica {
		p.bearer = ""
	}
	if sp.cuerpo != "" {
		p.ctype, p.cuerpo = "application/json", sp.cuerpo
	}
	if sp.ifMatch {
		p.cabeceras["If-Match"] = `"v1"`
		if sp.ifMatchV != "" {
			p.cabeceras["If-Match"] = sp.ifMatchV
		}
	}
	if sp.idem {
		p.cabeceras["Idempotency-Key"] = "clave-idem-0123456789"
	}
	return p
}

// conConsulta agrega un parámetro de consulta (escapado) a la ruta de la petición.
func (p peticionSeg) conConsulta(param, valor string) peticionSeg {
	sep := "?"
	if strings.Contains(p.ruta, "?") {
		sep = "&"
	}
	p.ruta += sep + url.QueryEscape(param) + "=" + url.QueryEscape(valor)
	return p
}

var secretosDePrueba = []string{"ClaveSegura#12345", "ClaveActual#123", "rt-prueba-0123456789", "0123456789abcdef"}

// enviarSeguro envía la petición y aplica las verificaciones comunes a TODA respuesta: sin panic
// sin recuperar, sin 5xx distinto de los contractuales, sobre de error contractual en 4xx/5xx,
// sin internos (SDK, ARN, pila), sin eco de secretos ni del Bearer enviado.
func (e *entornoSeguridad) enviarSeguro(t *testing.T, p peticionSeg) *httptest.ResponseRecorder {
	t.Helper()
	e.grabador.reiniciar()
	rec, panico := e.enviar(p)
	if panico {
		t.Fatalf("panic sin recuperar en %s %s", p.metodo, p.ruta)
	}
	verificarRespuesta(t, rec, p)
	return rec
}

// verificarRespuesta aplica las comprobaciones comunes de una respuesta.
func verificarRespuesta(t *testing.T, rec *httptest.ResponseRecorder, p peticionSeg) {
	t.Helper()
	if rec.Code >= 400 { // un 200 público puede describir legítimamente su contenido (p. ej. aviso E015)
		exigirSinInternosMatriz(t, rec)
	}
	cuerpo := rec.Body.String()
	if p.bearer != "" {
		if tok := strings.TrimPrefix(p.bearer, "Bearer "); len(tok) > 20 && strings.Contains(cuerpo, tok) {
			t.Errorf("la respuesta refleja el Bearer enviado")
		}
	}
	for _, s := range secretosDePrueba {
		if strings.Contains(cuerpo, s) {
			t.Errorf("la respuesta refleja un secreto enviado: %q", s)
		}
	}
	if rec.Code >= 400 && rec.Body.Len() > 0 && !strings.HasPrefix(rec.Header().Get("Content-Type"), "application/json") && rec.Code != http.StatusMethodNotAllowed {
		t.Errorf("error sin Content-Type JSON: %q", rec.Header().Get("Content-Type"))
	}
}

// escrituras devuelve las peticiones de escritura a DynamoDB registradas.
func (e *entornoSeguridad) escrituras() []peticionDynamo {
	var r []peticionDynamo
	for _, p := range e.grabador.copia() {
		if esEscrituraDynamo(p.Operacion) {
			r = append(r, p)
		}
	}
	return r
}

// exigirSinEscrituras falla si algún adaptador intentó escribir.
func (e *entornoSeguridad) exigirSinEscrituras(t *testing.T) {
	t.Helper()
	if w := e.escrituras(); len(w) != 0 {
		t.Fatalf("la solicitud rechazada intentó %d escritura(s): %s", len(w), w[0].Operacion)
	}
}

// exigirSinAccesoAlmacen falla si hubo alguna petición a DynamoDB distinta de la lectura de
// sesión/perfil del autorizador (GetItem).
func (e *entornoSeguridad) exigirSoloLecturaDeSesion(t *testing.T) {
	t.Helper()
	for _, p := range e.grabador.copia() {
		if p.Operacion != "GetItem" {
			t.Fatalf("una solicitud sin autenticar alcanzó %s en DynamoDB", p.Operacion)
		}
		if !strings.Contains(p.Cuerpo, "SESSION#") && !strings.Contains(p.Cuerpo, "PROFILE") {
			t.Fatalf("una solicitud sin autenticar leyó datos distintos de sesión/perfil: %.120s", p.Cuerpo)
		}
	}
}

// codigoCualquierSobre extrae `code` tanto del sobre contractual {error:{code}} como del cuerpo
// plano {code} que emite el router para 404/405 (observación O-03 de la matriz).
func codigoCualquierSobre(rec *httptest.ResponseRecorder) string {
	if c := codigoErrorSeg(rec); c != "" {
		return c
	}
	var plano struct {
		Code string `json:"code"`
	}
	_ = json.Unmarshal(rec.Body.Bytes(), &plano)
	return plano.Code
}
