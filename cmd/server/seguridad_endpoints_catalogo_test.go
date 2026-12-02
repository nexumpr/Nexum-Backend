package main

// Catálogo de la evidencia de seguridad por endpoint: para cada operación del OpenAPI, el cuerpo
// válido mínimo, las precondiciones de cabecera y los campos que se mutan en las pruebas de
// entrada. Se contrasta con el OpenAPI en TestSeguridadCatalogoCubre75Operaciones: un cuerpo que
// el contrato exige y el catálogo no declara, o una operación sin fila, rompe la prueba.

import (
	"encoding/json"
	"strings"
)

// digitosPrueba devuelve los primeros n caracteres de una secuencia hexadecimal fija (valores sintéticos).
func digitosPrueba(n int) string { return "0123456789abcdef"[:n] }

// cuerpoSintetico arma un cuerpo JSON de prueba desde pares clave/valor (orden conservado). Se construye en vez de
// escribirlo literal para que ninguna cadena sintética se parezca a una credencial.
func cuerpoSintetico(pares ...string) string {
	var b strings.Builder
	b.WriteByte('{')
	for i := 0; i+1 < len(pares); i += 2 {
		if i > 0 {
			b.WriteByte(',')
		}
		k, _ := json.Marshal(pares[i])
		v, _ := json.Marshal(pares[i+1])
		b.Write(k)
		b.WriteByte(':')
		b.Write(v)
	}
	b.WriteByte('}')
	return b.String()
}

// campoSpec describe un campo del cuerpo y su clase para generar mutaciones.
type campoSpec struct {
	nombre    string
	tipo      string // str, money, enum, fecha, bool, email, arr, obj
	max       int    // longitud máxima del contrato (0 = sin máximo)
	requerido bool
}

// especEndpoint es la fila del catálogo.
type especEndpoint struct {
	cuerpo    string // cuerpo válido (vacío = sin cuerpo)
	ifMatch   bool   // exige If-Match
	ifMatchV  string // valor válido de If-Match (por defecto "v1"; E049 usa "b<periodo>-<n>")
	idem      bool   // exige Idempotency-Key
	campos    []campoSpec
	conIDRuta bool // el último segmento variable es un identificador de recurso del titular
}

const (
	uuidAjeno  = "0b6f1f0e-5c1d-4c52-9a53-7d2f6a1c9e11" // recurso que pertenece al titular B
	uuidAjeno2 = "5d3c9a1e-77aa-4b7c-8e0a-2f1d4c6b9a02"
)

var catalogoSeg = map[string]especEndpoint{
	"E001": {cuerpo: `{"name":"Ana","email":"ana@example.com","password":"ClaveSegura#12345","income":{"amount":"1000.00","frequency":"monthly"},"recurringExpenses":[],"privacy":{"accepted":true,"noticeVersion":"1.0"}}`, idem: true,
		campos: []campoSpec{{"name", "str", 100, true}, {"email", "email", 254, true}, {"password", "str", 128, true}, {"income", "obj", 0, true}, {"recurringExpenses", "arr", 0, true}, {"privacy", "obj", 0, true}}},
	"E002": {cuerpo: `{"email":"ana@example.com","password":"ClaveSegura#12345"}`,
		campos: []campoSpec{{"email", "email", 254, true}, {"password", "str", 128, true}, {"deviceId", "str", 128, false}, {"deviceName", "str", 80, false}, {"platform", "enum", 0, false}}},
	"E003": {cuerpo: cuerpoSintetico("refreshToken", "rt-prueba-"+digitosPrueba(10)),
		campos: []campoSpec{{"refreshToken", "str", 0, true}, {"deviceId", "str", 128, false}}},
	"E005": {cuerpo: `{"email":"ana@example.com"}`, campos: []campoSpec{{"email", "email", 254, true}}},
	"E006": {cuerpo: cuerpoSintetico("token", digitosPrueba(16), "newPassword", "Clave-Segura-"+digitosPrueba(5)),
		campos: []campoSpec{{"token", "str", 0, true}, {"newPassword", "str", 128, true}}},
	"E007": {cuerpo: `{"currentPassword":"ClaveActual#123","newPassword":"ClaveSegura#12345"}`,
		campos: []campoSpec{{"currentPassword", "str", 0, true}, {"newPassword", "str", 0, true}}},
	"E011": {cuerpo: cuerpoSintetico("token", digitosPrueba(16)), campos: []campoSpec{{"token", "str", 0, true}}},
	"E013": {cuerpo: `{"displayName":"Ana"}`, ifMatch: true, campos: []campoSpec{{"displayName", "str", 100, false}}},
	"E014": {cuerpo: `{"confirmation":"DELETE_MY_ACCOUNT","currentPassword":"ClaveActual#123"}`,
		campos: []campoSpec{{"confirmation", "enum", 0, true}, {"currentPassword", "str", 0, true}}},
	"E017": {cuerpo: `{"noticeVersion":"1.0","purpose":"analytics","granted":true}`,
		campos: []campoSpec{{"noticeVersion", "str", 0, true}, {"purpose", "enum", 0, true}, {"granted", "bool", 0, true}}},
	"E019": {cuerpo: `{"completedSteps":["welcome"]}`,
		campos: []campoSpec{{"completedSteps", "arr", 0, true}, {"microphone", "bool", 0, false}, {"notifications", "bool", 0, false}, {"configured", "bool", 0, false}}},
	"E025": {cuerpo: `{"amount":"100.00","currency":"MXN","frequency":"monthly"}`, ifMatch: true,
		campos: []campoSpec{{"amount", "money", 0, true}, {"currency", "enum", 0, true}, {"frequency", "enum", 0, true}}},
	"E028": {cuerpo: `{"type":"expense","amount":"10.00","currency":"MXN","categoryId":"comida","description":"Cafe","occurredAt":"2026-11-03T10:00:00Z"}`, idem: true,
		campos: []campoSpec{{"type", "enum", 0, true}, {"amount", "money", 0, true}, {"currency", "enum", 0, true}, {"categoryId", "str", 0, true}, {"description", "str", 120, true}, {"occurredAt", "fecha", 0, true}}},
	"E030": {cuerpo: `{"description":"Cafe"}`, ifMatch: true, conIDRuta: true,
		campos: []campoSpec{{"categoryId", "str", 0, false}, {"description", "str", 120, false}, {"occurredAt", "fecha", 0, false}}},
	"E033": {cuerpo: `{"name":"Renta","amount":"100.00","currency":"MXN","frequency":"monthly","nextDueDate":"2026-12-01","type":"expense","startDate":"2026-11-01"}`, idem: true,
		campos: []campoSpec{{"name", "str", 120, true}, {"amount", "money", 0, true}, {"currency", "enum", 0, true}, {"frequency", "enum", 0, true}, {"nextDueDate", "fecha", 0, true}, {"type", "enum", 0, true}, {"startDate", "fecha", 0, true}}},
	"E035": {cuerpo: `{"name":"Renta"}`, ifMatch: true, conIDRuta: true,
		campos: []campoSpec{{"name", "str", 120, false}, {"amount", "money", 0, false}, {"active", "bool", 0, false}, {"nextDueDate", "fecha", 0, false}, {"type", "enum", 0, false}, {"startDate", "fecha", 0, false}}},
	"E037": {cuerpo: `{"paidAt":"2026-11-03T10:00:00Z","amount":"100.00","currency":"MXN"}`, idem: true, conIDRuta: true,
		campos: []campoSpec{{"paidAt", "fecha", 0, true}, {"amount", "money", 0, true}, {"currency", "enum", 0, true}}},
	"E039": {cuerpo: `{"name":"Viaje","targetAmount":"1000.00","currency":"MXN","targetDate":"2027-12-31"}`, idem: true,
		campos: []campoSpec{{"name", "str", 120, true}, {"targetAmount", "money", 0, true}, {"currency", "enum", 0, true}, {"targetDate", "fecha", 0, true}, {"initialSavedAmount", "money", 0, false}}},
	"E041": {cuerpo: `{"name":"Viaje"}`, ifMatch: true, conIDRuta: true,
		campos: []campoSpec{{"name", "str", 120, false}, {"targetAmount", "money", 0, false}, {"targetDate", "fecha", 0, false}, {"status", "enum", 0, false}}},
	"E043": {cuerpo: `{"amount":"100.00","currency":"MXN","allocations":[{"goalId":"` + uuidAjeno + `","amount":"100.00"}]}`,
		campos: []campoSpec{{"amount", "money", 0, true}, {"currency", "enum", 0, true}, {"allocations", "arr", 0, true}}},
	"E044": {cuerpo: `{"amount":"100.00","currency":"MXN","allocations":[{"goalId":"` + uuidAjeno + `","amount":"100.00"}],"occurredAt":"2026-11-03T10:00:00Z"}`, idem: true,
		campos: []campoSpec{{"amount", "money", 0, true}, {"currency", "enum", 0, true}, {"allocations", "arr", 0, true}, {"occurredAt", "fecha", 0, true}}},
	"E047": {cuerpo: `{"reason":"error de captura"}`, idem: true, conIDRuta: true, campos: []campoSpec{{"reason", "str", 250, true}}},
	"E049": {cuerpo: `{"period":"2026-11","currency":"MXN","budgets":[{"categoryId":"comida","limitAmount":"500.00"}]}`, ifMatch: true, ifMatchV: `"b2026-11-0"`,
		campos: []campoSpec{{"period", "str", 0, true}, {"currency", "enum", 0, true}, {"budgets", "arr", 0, true}}},
	"E058": {cuerpo: `{"pushEnabled":true,"emailEnabled":true,"reminderEnabled":true}`,
		campos: []campoSpec{{"pushEnabled", "bool", 0, true}, {"emailEnabled", "bool", 0, true}, {"reminderEnabled", "bool", 0, true}, {"budgetAlerts", "bool", 0, false}, {"timeZone", "str", 64, false}}},
	"E059": {cuerpo: `{"provider":"fcm","token":"token-de-prueba-12345","deviceLabel":"Pixel"}`, idem: true,
		campos: []campoSpec{{"provider", "enum", 0, true}, {"token", "str", 0, true}, {"deviceLabel", "str", 80, true}}},
	"E065": {cuerpo: `{"title":"Pagar","dueAt":"2026-12-01T10:00:00Z","timezone":"America/Mexico_City"}`, idem: true,
		campos: []campoSpec{{"title", "str", 120, true}, {"dueAt", "fecha", 0, true}, {"timezone", "str", 64, true}, {"frequency", "enum", 0, false}}},
	"E066": {cuerpo: `{"title":"Pagar"}`, ifMatch: true, conIDRuta: true,
		campos: []campoSpec{{"title", "str", 120, false}, {"dueAt", "fecha", 0, false}, {"active", "bool", 0, false}, {"frequency", "enum", 0, false}}},
	"E069": {cuerpo: `{"locale":"es-MX"}`, ifMatch: true,
		campos: []campoSpec{{"locale", "enum", 0, false}, {"timezone", "str", 64, false}}},
	"E075": {cuerpo: `{"text":"gaste cien pesos en comida","locale":"es-MX"}`,
		campos: []campoSpec{{"text", "str", 500, true}, {"locale", "enum", 0, true}}},
}

// especDe devuelve la fila del catálogo (vacía para operaciones sin cuerpo ni precondiciones).
func especDe(id string) especEndpoint { return catalogoSeg[id] }

// mutacionCuerpo es un cuerpo alterado con el nombre de la clase de ataque.
type mutacionCuerpo struct{ nombre, cuerpo string }

// generarMutaciones produce, a partir del cuerpo válido y de las clases de cada campo, los cuerpos
// inválidos aplicables. Cada caso altera UN solo campo: así el 400 se atribuye a esa alteración.
func generarMutaciones(sp especEndpoint) []mutacionCuerpo {
	var base map[string]any
	if err := json.Unmarshal([]byte(sp.cuerpo), &base); err != nil {
		return nil
	}
	var res []mutacionCuerpo
	con := func(nombre, campo string, valor any, borrar bool) {
		copia := make(map[string]any, len(base)+1)
		for k, v := range base {
			copia[k] = v
		}
		if borrar {
			delete(copia, campo)
		} else {
			copia[campo] = valor
		}
		b, _ := json.Marshal(copia)
		res = append(res, mutacionCuerpo{nombre, string(b)})
	}
	for _, c := range sp.campos {
		if c.requerido {
			con("falta_"+c.nombre, c.nombre, nil, true)
		}
		switch c.tipo {
		case "str", "email":
			con("tipo_numero_"+c.nombre, c.nombre, 123, false)
			con("tipo_objeto_"+c.nombre, c.nombre, map[string]any{"a": 1}, false)
			if c.max > 0 {
				con("excede_max_"+c.nombre, c.nombre, strings.Repeat("a", c.max+1), false)
			}
			if c.tipo == "email" {
				con("email_sin_arroba_"+c.nombre, c.nombre, "no-es-un-correo", false)
			}
		case "money":
			con("dinero_float_"+c.nombre, c.nombre, 100.5, false)
			con("dinero_tres_decimales_"+c.nombre, c.nombre, "12.345", false)
			con("dinero_negativo_"+c.nombre, c.nombre, "-1.00", false)
			con("dinero_exponente_"+c.nombre, c.nombre, "1e3", false)
			con("dinero_desbordado_"+c.nombre, c.nombre, "1000000000000.00", false)
		case "enum":
			con("enum_invalido_"+c.nombre, c.nombre, "no-existe", false)
			con("tipo_numero_"+c.nombre, c.nombre, 7, false)
		case "fecha":
			con("fecha_imposible_"+c.nombre, c.nombre, "2026-13-45", false)
			con("fecha_texto_"+c.nombre, c.nombre, "ayer", false)
		case "bool":
			con("tipo_texto_"+c.nombre, c.nombre, "si", false)
		case "arr":
			con("tipo_texto_"+c.nombre, c.nombre, "no-es-arreglo", false)
		case "obj":
			con("tipo_texto_"+c.nombre, c.nombre, "no-es-objeto", false)
		}
	}
	return res
}
