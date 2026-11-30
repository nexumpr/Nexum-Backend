package main

// Cobertura de rutas y de cuotas distribuidas (H09-F / Q17).
//
// El router de producción se compone en `run()` con cinco registros cerrados
// (`registroOleada1Global..registroOleada5Global`), cuatro rutas de identidad montadas
// directamente en `main.go` (E001–E004), siete montajes E005–E011 y los probes de salud de
// `RegisterHealth`. Esta prueba NO ejecuta el grafo completo (evita `config.LoadDefaultConfig`
// y los workers): lee la MISMA fuente de verdad que usa el compositor —los registros y las
// tablas de montaje— y contrasta la unión contra las 75 operaciones del OpenAPI vigente.
//
// Falla si:
//   - una operación del OpenAPI no está registrada,
//   - una ruta registrada no está declarada en la matriz,
//   - una ruta autenticada no declara clase de cuota y límite,
//   - el archivo de composición no contiene la ruta literal o no cablea un limitador.
//
// La verificación de la clase es estructural: comprueba que la composición construye o
// propaga un `LimitadorRuta` (propio o compartido) y que el handler lo aplica. No sustituye
// las pruebas de comportamiento por endpoint (429 real con Redis) que ya existen.

import (
	"encoding/json"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"testing"
	"time"

	nexumhttp "github.com/nexumpr/Nexum-Backend/internal/transport/http"
)

// controlRuta declara el control de una operación. `Metodo`/`Ruta` llevan el prefijo
// `/api/v1`; el registro interno usa rutas relativas.
type controlRuta struct {
	ID      string
	Metodo  string
	Ruta    string
	Publica bool
	Clase   string // clase de cuota distribuida; vacío solo en rutas exentas
	Limite  string // descripción legible del límite
	Fuente  string // archivo de `cmd/server` que compone la ruta
	Exenta  string // motivo de exención (solo rutas públicas sin cuota)
}

const noAplica = ""

// matrizLimitadores es la declaración única de controles. Cualquier ruta nueva debe añadirse
// aquí antes de registrarse; las pruebas fallan en ambos sentidos.
var matrizLimitadores = []controlRuta{
	// Identidad (montadas en main.go y e005..e011.go).
	{"E001", "POST", "/api/v1/auth/register", true, "auth_register", "5/15min por IP", "main.go", noAplica},
	{"E002", "POST", "/api/v1/auth/login", true, "auth_login", "5/min IP + 10/min email", "main.go", noAplica},
	{"E003", "POST", "/api/v1/auth/refresh", true, "auth_refresh", "30/min IP + 12/min digest", "main.go", noAplica},
	{"E004", "POST", "/api/v1/auth/logout", false, "auth_logout", "120/min por usuario", "main.go", noAplica},
	{"E005", "POST", "/api/v1/auth/password/forgot", true, "auth_password_forgot", "3/15min email + 10/15min IP", "e005.go", noAplica},
	{"E006", "POST", "/api/v1/auth/password/reset", true, "auth_password_reset", "10/15min por IP", "e006.go", noAplica},
	{"E007", "POST", "/api/v1/auth/password/change", false, "auth_password_change", "5/15min por usuario", "e007.go", noAplica},
	{"E008", "GET", "/api/v1/auth/sessions", false, "sessions", "120/min por usuario", "e008.go", noAplica},
	{"E009", "DELETE", "/api/v1/auth/sessions/{sessionId}", false, "sessions_revoke", "120/min por usuario", "e009.go", noAplica},
	{"E010", "POST", "/api/v1/auth/email-verification/request", false, "email_verification_request", "3/15min por usuario", "e010.go", noAplica},
	{"E011", "POST", "/api/v1/auth/email-verification/confirm", true, "email_verification_confirm", "10/15min por IP", "e011.go", noAplica},

	// Oleada 1.
	{"E012", "GET", "/api/v1/users/me", false, "profile", "120/min por usuario", "e012.go", noAplica},
	{"E013", "PATCH", "/api/v1/users/me", false, "profile", "120/min por usuario", "e013.go", noAplica},
	{"E014", "DELETE", "/api/v1/users/me", false, "account_deletion", "120/min por usuario", "e014.go", noAplica},
	{"E015", "GET", "/api/v1/privacy/notices/current", true, "", "", "e015.go", "aviso estático servido desde el binario/bundle: sin DynamoDB, Redis ni coste por petición"},
	{"E016", "GET", "/api/v1/users/me/consents", false, "consents", "120/min por usuario", "e016.go", noAplica},
	{"E017", "POST", "/api/v1/users/me/consents", false, "consents", "120/min por usuario", "e017.go", noAplica},
	{"E018", "GET", "/api/v1/users/me/onboarding", false, "onboarding", "120/min por usuario", "e018.go", noAplica},
	{"E019", "PATCH", "/api/v1/users/me/onboarding", false, "onboarding", "120/min por usuario", "e018.go", noAplica},
	{"E020", "GET", "/api/v1/users/me/export", false, "export", "120/min por usuario", "e020.go", noAplica},
	{"E021", "GET", "/api/v1/bootstrap", false, "analytics", "120/min por usuario", "e021.go", noAplica},
	{"E022", "GET", "/api/v1/catalogs/categories", true, "e022", "120/min por IP", "e022.go", noAplica},
	{"E023", "GET", "/api/v1/catalogs/frequencies", true, "e023", "120/min por IP", "e023.go", noAplica},
	{"E024", "GET", "/api/v1/income", false, "e024", "120/min por usuario", "e024.go", noAplica},
	{"E025", "PUT", "/api/v1/income", false, "e025", "120/min por usuario", "e025.go", noAplica},
	{"E026", "GET", "/api/v1/financial-summary", false, "financial-summary", "120/min por usuario", "e026.go", noAplica},
	{"E027", "GET", "/api/v1/movements", false, "movements", "120/min por usuario", "e027.go", noAplica},
	{"E028", "POST", "/api/v1/movements", false, "movements", "120/min por usuario", "e028.go", noAplica},
	{"E029", "GET", "/api/v1/movements/{movementId}", false, "movements", "120/min por usuario", "e029.go", noAplica},
	{"E030", "PATCH", "/api/v1/movements/{movementId}", false, "movements", "120/min por usuario", "e030.go", noAplica},
	{"E031", "DELETE", "/api/v1/movements/{movementId}", false, "movements", "120/min por usuario", "e031.go", noAplica},
	{"E032", "GET", "/api/v1/recurring-payments", false, "e032", "120/min por usuario", "e032.go", noAplica},
	{"E033", "POST", "/api/v1/recurring-payments", false, "e033", "120/min por usuario", "e033.go", noAplica},
	{"E034", "GET", "/api/v1/recurring-payments/{recurringPaymentId}", false, "e034", "120/min por usuario", "e034.go", noAplica},
	{"E035", "PATCH", "/api/v1/recurring-payments/{recurringPaymentId}", false, "e035", "120/min por usuario", "e035.go", noAplica},
	{"E036", "DELETE", "/api/v1/recurring-payments/{recurringPaymentId}", false, "e036", "120/min por usuario", "e036.go", noAplica},
	{"E037", "POST", "/api/v1/recurring-payments/{recurringPaymentId}/payments", false, "e037", "60/min por usuario", "e037.go", noAplica},
	{"E038", "GET", "/api/v1/goals", false, "goals", "120/min por usuario", "e038.go", noAplica},
	{"E039", "POST", "/api/v1/goals", false, "goals", "120/min por usuario", "e039.go", noAplica},
	{"E040", "GET", "/api/v1/goals/{goalId}", false, "goals", "120/min por usuario", "e040.go", noAplica},
	{"E041", "PATCH", "/api/v1/goals/{goalId}", false, "goals", "120/min por usuario", "e041.go", noAplica},
	{"E042", "DELETE", "/api/v1/goals/{goalId}", false, "goals", "60/min por usuario", "e042.go", noAplica},
	{"E043", "POST", "/api/v1/goal-contributions/preview", false, "contributions", "60/min por usuario", "e043.go", noAplica},
	{"E044", "POST", "/api/v1/goal-contributions", false, "contributions", "60/min por usuario", "e044.go", noAplica},
	{"E045", "GET", "/api/v1/goal-contributions", false, "contributions", "60/min por usuario", "e045.go", noAplica},
	{"E046", "GET", "/api/v1/goal-contributions/{contributionId}", false, "contributions", "60/min por usuario", "e046.go", noAplica},
	{"E047", "POST", "/api/v1/goal-contributions/{contributionId}/reverse", false, "contributions", "60/min por usuario", "e047.go", noAplica},
	{"E048", "GET", "/api/v1/budgets", false, "budgets", "120/min por usuario", "e048.go", noAplica},
	{"E049", "PUT", "/api/v1/budgets", false, "budgets", "60/min por usuario", "e049.go", noAplica},
	{"E050", "GET", "/api/v1/budgets/usage", false, "budgets", "120/min por usuario", "e050.go", noAplica},
	{"E051", "GET", "/api/v1/dashboard", false, "dashboard", "120/min por usuario", "e051.go", noAplica},

	// Oleada 4.
	{"E052", "GET", "/api/v1/analytics/insights", false, "analytics", "60/min por usuario", "e052.go", noAplica},
	{"E053", "GET", "/api/v1/analytics/categories", false, "analytics", "60/min por usuario", "e053.go", noAplica},
	{"E054", "GET", "/api/v1/analytics/spending-patterns", false, "analytics", "60/min por usuario", "e054.go", noAplica},
	{"E055", "GET", "/api/v1/analytics/recommendations", false, "analytics", "60/min por usuario", "e055.go", noAplica},
	{"E056", "GET", "/api/v1/analytics/savings-streak", false, "analytics", "60/min por usuario", "e056.go", noAplica},
	{"E057", "GET", "/api/v1/notification-preferences", false, "preferences", "60/min por usuario", "e057.go", noAplica},
	{"E058", "PUT", "/api/v1/notification-preferences", false, "preferences", "60/min por usuario", "e058.go", noAplica},
	{"E059", "POST", "/api/v1/devices/push-tokens", false, "push", "60/min por usuario", "e059.go", noAplica},
	{"E060", "DELETE", "/api/v1/devices/push-tokens/{deviceRegistrationId}", false, "push", "60/min por usuario", "e060.go", noAplica},
	{"E061", "GET", "/api/v1/notifications", false, "notifications", "60/min por usuario", "e061.go", noAplica},
	{"E062", "PATCH", "/api/v1/notifications/{notificationId}/read", false, "notifications", "60/min por usuario", "e062.go", noAplica},
	{"E063", "POST", "/api/v1/notifications/read-all", false, "notifications", "60/min por usuario", "e063.go", noAplica},

	// Oleada 5.
	{"E064", "GET", "/api/v1/reminders", false, "analytics", "60/min por usuario", "e064.go", noAplica},
	{"E065", "POST", "/api/v1/reminders", false, "analytics", "60/min por usuario", "e064.go", noAplica},
	{"E066", "PATCH", "/api/v1/reminders/{reminderId}", false, "analytics", "60/min por usuario", "e064.go", noAplica},
	{"E067", "DELETE", "/api/v1/reminders/{reminderId}", false, "analytics", "60/min por usuario", "e064.go", noAplica},
	{"E068", "GET", "/api/v1/users/me/preferences", false, "user_preferences", "120/min por usuario", "e068.go", noAplica},
	{"E069", "PATCH", "/api/v1/users/me/preferences", false, "user_preferences", "120/min por usuario", "e069.go", noAplica},
	{"E070", "GET", "/api/v1/help/faq", true, "public_content", "120/min por IP", "e070.go", noAplica},
	{"E071", "GET", "/api/v1/education/tips", true, "public_content", "120/min por IP", "e071.go", noAplica},
	{"E072", "GET", "/api/v1/health/live", true, "", "", "registro_salud", "probe de liveness: lo consume el balanceador y no puede depender de Redis"},
	{"E073", "GET", "/api/v1/health/ready", true, "", "", "registro_salud", "probe de readiness: refleja DynamoDB/Redis y un 429 ocultaría una caída real"},
	{"E074", "GET", "/api/v1/demo/bootstrap", false, "analytics", "60/min por usuario", "e074.go", noAplica},
	{"E075", "POST", "/api/v1/voice/parse", false, "analytics", "60/min por usuario", "e074.go", noAplica},

	// Probes heredados del balanceador (fuera de /api/v1; los sirve el router sin cuota).
	{"PROBE-HEALTH", "GET", "/health", true, "", "", "router.go", "probe heredado del balanceador: mismo criterio que E072"},
	{"PROBE-READY", "GET", "/ready", true, "", "", "router.go", "probe heredado del balanceador: mismo criterio que E073"},
}

// rutaRelativa devuelve la ruta tal y como la registra el compositor (sin prefijo).
func (c controlRuta) rutaRelativa() string {
	return strings.TrimPrefix(c.Ruta, "/api/v1")
}

func claveRuta(metodo, ruta string) string { return metodo + " " + ruta }

// esProbe indica los identificadores de los probes heredados del balanceador.
func esProbe(id string) bool { return strings.HasPrefix(id, "PROBE-") }

// montajeDirecto indica los E-ID montados fuera de los cinco registros (main.go/e00N.go).
func montajeDirecto(id string) bool {
	switch id {
	case "E001", "E002", "E003", "E004", "E005", "E006", "E007", "E008", "E009", "E010", "E011":
		return true
	default:
		return false
	}
}

// clasesPorIP son las clases del limitador genérico por IP (`LimitarPorIP`): la cuota se
// aplica sobre la IP del visor de la cadena de confianza, nunca sobre una identidad
// inexistente. Sólo las usan catálogos y contenido público, que no tienen otra cuota.
var clasesPorIP = map[string]struct{}{
	"e022": {}, "e023": {}, "public_content": {},
}

// clasesCuotaPropia son las clases de las rutas públicas de identidad: no pasan por el
// limitador genérico por IP, sino por un limitador propio (por IP, correo o digest) que se
// construye en su archivo de composición. Se enumeran aquí para que una clase nueva en una
// ruta pública no pase desapercibida: sólo puede ser una de IP o una de cuota propia.
var clasesCuotaPropia = map[string]struct{}{
	"auth_register":              {},
	"auth_login":                 {},
	"auth_refresh":               {},
	"auth_password_forgot":       {},
	"auth_password_reset":        {},
	"email_verification_confirm": {},
}

// rutasRegistradas devuelve las rutas de las cinco oleadas tal y como están declaradas en los
// registros que usa `run()`. No monta handlers ni arranca workers.
func rutasRegistradas(t *testing.T) map[string]string {
	t.Helper()
	rutas := make(map[string]string, 80)

	add := func(id, metodo, rutaRel string) {
		if !strings.HasPrefix(rutaRel, "/") {
			t.Fatalf("%s: ruta relativa inválida: %q", id, rutaRel)
		}
		clave := claveRuta(strings.ToUpper(metodo), "/api/v1"+rutaRel)
		if previo, existe := rutas[clave]; existe {
			t.Fatalf("ruta duplicada entre registros: %s (%s y %s)", clave, previo, id)
		}
		rutas[clave] = id
	}

	registroOleada1Global.mu.Lock()
	for _, m := range registroOleada1Global.porID {
		add(m.ID, m.Metodo, m.Ruta)
	}
	registroOleada1Global.mu.Unlock()

	registroOleada2Global.mu.Lock()
	for _, m := range registroOleada2Global.porID {
		add(m.ID, m.Metodo, m.Ruta)
	}
	registroOleada2Global.mu.Unlock()

	registroOleada3Global.mu.Lock()
	for _, m := range registroOleada3Global.porID {
		add(m.ID, m.Metodo, m.Ruta)
	}
	registroOleada3Global.mu.Unlock()

	registroOleada4Global.mu.Lock()
	for _, m := range registroOleada4Global.porID {
		add(m.ID, m.Metodo, m.Ruta)
	}
	registroOleada4Global.mu.Unlock()

	registroOleada5Global.mu.Lock()
	for _, m := range registroOleada5Global.porID {
		add(m.ID, m.Metodo, m.Ruta)
	}
	registroOleada5Global.mu.Unlock()

	// E001–E011 se montan directamente en main.go/e00N.go; su ruta se declara en la matriz.
	for _, control := range matrizLimitadores {
		if montajeDirecto(control.ID) {
			add(control.ID, control.Metodo, control.rutaRelativa())
		}
	}

	// Probes de salud: se acredita el registro REAL ejecutando RegisterHealth sobre un router
	// vacío (no compone el resto del grafo ni arranca workers).
	router := nexumhttp.NewRouter()
	router.RegisterHealth(nexumhttp.NewHealthRegistry(time.Second))
	for _, ruta := range router.Routes() {
		if strings.HasPrefix(ruta.Pattern, "/api/v1/health/") {
			add("probe", ruta.Method, strings.TrimPrefix(ruta.Pattern, "/api/v1"))
		}
	}

	return rutas
}

// operacionesContrato carga las 75 operaciones del OpenAPI vigente.
func operacionesContrato(t *testing.T) map[string]string {
	t.Helper()
	candidatos := []string{
		filepath.Join("..", "..", "sdd", "03-endpoints", "openapi", "nexum-api-v1.json"),
		filepath.Join("sdd", "03-endpoints", "openapi", "nexum-api-v1.json"),
	}
	var datos []byte
	var err error
	for _, candidato := range candidatos {
		datos, err = os.ReadFile(candidato)
		if err == nil {
			break
		}
	}
	if err != nil {
		t.Fatalf("no se pudo leer el OpenAPI: %v", err)
	}
	var documento struct {
		Paths map[string]map[string]struct {
			OperationID string `json:"operationId"`
		} `json:"paths"`
	}
	if err := json.Unmarshal(datos, &documento); err != nil {
		t.Fatalf("OpenAPI JSON inválido: %v", err)
	}
	operaciones := make(map[string]string, 75)
	for ruta, metodos := range documento.Paths {
		for metodo, operacion := range metodos {
			if operacion.OperationID == "" {
				continue
			}
			operaciones[claveRuta(strings.ToUpper(metodo), ruta)] = operacion.OperationID
		}
	}
	if len(operaciones) != 75 {
		t.Fatalf("el contrato debe declarar 75 operaciones, hay %d", len(operaciones))
	}
	return operaciones
}

func clavesOrdenadas(mapa map[string]string) []string {
	claves := make([]string, 0, len(mapa))
	for clave := range mapa {
		claves = append(claves, clave)
	}
	sort.Strings(claves)
	return claves
}

// TestRutasRegistradasCoincidenConContrato exige que el compositor registre exactamente el
// contrato publicado: ni una operación ausente ni una ruta extra fuera de la matriz.
func TestRutasRegistradasCoincidenConContrato(t *testing.T) {
	registradas := rutasRegistradas(t)
	contrato := operacionesContrato(t)

	for _, clave := range clavesOrdenadas(contrato) {
		if _, existe := registradas[clave]; !existe {
			t.Errorf("operación del OpenAPI no registrada: %s (%s)", clave, contrato[clave])
		}
	}
	for _, clave := range clavesOrdenadas(registradas) {
		if _, existe := contrato[clave]; !existe {
			t.Errorf("ruta registrada fuera del contrato: %s (%s)", clave, registradas[clave])
		}
	}
	if t.Failed() {
		t.Fatalf("registradas=%d contrato=%d", len(registradas), len(contrato))
	}
}

// TestMatrizLimitadoresCubreTodasLasRutas exige que cada ruta registrada esté declarada con
// su control: clase de cuota y límite si es autenticada, motivo de exención si es pública.
func TestMatrizLimitadoresCubreTodasLasRutas(t *testing.T) {
	registradas := rutasRegistradas(t)

	declaradas := make(map[string]controlRuta, len(matrizLimitadores))
	for _, control := range matrizLimitadores {
		clave := claveRuta(control.Metodo, control.Ruta)
		if _, duplicada := declaradas[clave]; duplicada {
			t.Fatalf("ruta declarada dos veces en la matriz: %s", clave)
		}
		declaradas[clave] = control
	}

	for _, clave := range clavesOrdenadas(registradas) {
		if _, existe := declaradas[clave]; !existe {
			t.Errorf("ruta registrada sin declaración de control: %s (%s)", clave, registradas[clave])
		}
	}

	ids := idsDeMatriz(declaradas)
	for _, clave := range clavesOrdenadas(ids) {
		if esProbe(ids[clave]) {
			// Los probes heredados (/health, /ready) los sirve `probeMux`, fuera de la
			// tabla que expone `Routes()`; su registro real se comprueba por archivo.
			continue
		}
		if _, existe := registradas[clave]; !existe {
			t.Errorf("la matriz declara una ruta que el compositor no registra: %s (%s)", clave, ids[clave])
		}
	}

	for _, clave := range clavesOrdenadas(ids) {
		control := declaradas[clave]
		t.Run(control.ID, func(t *testing.T) {
			validarControl(t, clave, control)
			verificarComposicion(t, control)
		})
	}
}

// idsDeMatriz devuelve clave de ruta -> E-ID para recorrer la matriz en orden estable. La
// matriz se declara como slice; este índice evita repetir la conversión en cada bucle.
func idsDeMatriz(declaradas map[string]controlRuta) map[string]string {
	salida := make(map[string]string, len(declaradas))
	for clave, control := range declaradas {
		salida[clave] = control.ID
	}
	return salida
}

// validarControl aplica la regla de cuota de una ruta:
//   - pública sin clase: exenta con motivo no vacío (no hay a quién cobrar la cuota);
//   - pública con clase: límite no vacío y clase de IP genérica o de cuota propia de
//     identidad (las dos únicas formas de limitar una ruta sin Bearer);
//   - autenticada: clase no vacía, que NO sea de IP y límite no vacío. Una clase por IP en
//     una ruta con Bearer permitiría agotar la cuota de un tercero desde una IP compartida.
func validarControl(t *testing.T, clave string, control controlRuta) {
	t.Helper()
	clase := strings.TrimSpace(control.Clase)
	limite := strings.TrimSpace(control.Limite)
	_, esIP := clasesPorIP[clase]
	_, esPropia := clasesCuotaPropia[clase]

	switch {
	case control.Publica && clase == "":
		if strings.TrimSpace(control.Exenta) == "" {
			t.Fatalf("ruta pública sin cuota ni motivo de exención: %s", clave)
		}
	case control.Publica:
		if limite == "" {
			t.Fatalf("ruta pública con clase %q sin límite declarado: %s", control.Clase, clave)
		}
		if !esIP && !esPropia {
			t.Fatalf("ruta pública con clase %q desconocida: debe ser de IP %v o de cuota propia", control.Clase, clavesDe(clasesPorIP))
		}
	default:
		if clase == "" {
			t.Fatalf("ruta autenticada sin clase de cuota: %s", clave)
		}
		if esIP {
			t.Fatalf("ruta autenticada con clase por IP %q: la cuota debe ser por usuario", control.Clase)
		}
		if limite == "" {
			t.Fatalf("ruta autenticada sin límite declarado: %s", clave)
		}
	}
}

// clavesDe devuelve las claves de un conjunto ordenadas, para mensajes deterministas.
func clavesDe(conjunto map[string]struct{}) []string {
	claves := make([]string, 0, len(conjunto))
	for clave := range conjunto {
		claves = append(claves, clave)
	}
	sort.Strings(claves)
	return claves
}

// verificarComposicion comprueba que el archivo de composición contiene la ruta literal y,
// cuando la ruta tiene cuota, cablea un limitador. Es una verificación estructural: acredita
// que el control está conectado, no que Redis responda (eso lo cubren las pruebas por ruta).
func verificarComposicion(t *testing.T, control controlRuta) {
	t.Helper()
	if control.Fuente == "registro_salud" {
		// RegisterHealth se ejercita en rutasRegistradas; no hay archivo por endpoint.
		return
	}
	ruta := control.Fuente
	if ruta == "router.go" {
		ruta = filepath.Join("..", "..", "internal", "transport", "http", "router.go")
	}
	contenido, err := os.ReadFile(ruta)
	if err != nil {
		t.Fatalf("no se pudo leer el archivo de composición %q: %v", control.Fuente, err)
	}
	texto := string(contenido)
	if !strings.Contains(texto, "\""+control.rutaRelativa()+"\"") {
		t.Fatalf("%s no registra la ruta literal %q", control.Fuente, control.rutaRelativa())
	}
	if control.Clase == "" {
		return
	}
	evidencias := []string{
		"limitadorOleada1(", "limitadorOleada2(", "limitadorOleada3(", "limitadorOleada4(",
		"limitadorRecordatoriosOleada5(", "limitadorContenido(",
		"dependenciasIngreso(", "dependenciasMovimientos(", "dependenciasRecurrentes(",
		"dependenciasAportaciones(",
		"NewAuthRateLimiter", "NewLoginRateLimiter", "NewRefreshRateLimiter",
		"NewPasswordResetLimiter", "NewResetConfirmLimiter", "NewPasswordChangeLimiter",
		"NewEmailVerificationLimiter", "NewEmailVerificationConfirmLimiter",
		"LimitarPorIP(", "LimitarPorUsuario(", "LimitarPorUsuarioContrato(",
	}
	for _, evidencia := range evidencias {
		if strings.Contains(texto, evidencia) {
			return
		}
	}
	t.Fatalf("%s declara la clase %q pero no cablea ningún limitador", control.Fuente, control.Clase)
}
