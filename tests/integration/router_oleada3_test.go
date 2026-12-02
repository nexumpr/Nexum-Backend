package integration_test

// Integración HTTP nivel 1 de la Oleada 3: E026, E037, E042-E051 sobre el Router real, tokens
// RS256 reales, handlers y servicios de aplicación reales y el `libroMayor` con estado compartido
// (financial_integrity_test.go). El libro NO es DynamoDB: reproduce las reglas documentadas de los
// adaptadores (partición por usuario, CAS por versión, idempotencia) y no acredita persistencia real.

import (
	"encoding/json"
	"net/http"
	"net/url"
	"strings"
	"testing"
	"time"

	appContrib "github.com/nexumpr/Nexum-Backend/internal/application/contributions"
	appMovements "github.com/nexumpr/Nexum-Backend/internal/application/movements"
	appRecurring "github.com/nexumpr/Nexum-Backend/internal/application/recurring"
	domainIdentity "github.com/nexumpr/Nexum-Backend/internal/domain/identity"
	nexumhttp "github.com/nexumpr/Nexum-Backend/internal/transport/http"
)

// entornoOleada3 monta las 12 rutas de la Oleada 3 con los mismos constructores que cmd/server.
func entornoOleada3(t *testing.T, libro *libroMayor) *entornoHTTP {
	t.Helper()
	e := nuevoEntornoHTTP(t)
	s := montarServicios(libro)
	r, tk, se, lg := e.router, e.tokens, e.sesiones, e.logger
	r.HandleFunc(http.MethodGet, "/financial-summary", nexumhttp.NewFinancialSummaryHandler(s.summary, tk, se, nil, lg).ServeHTTP)
	r.HandleFunc(http.MethodPost, "/recurring-payments/{recurringPaymentId}/payments", nexumhttp.NewRecurringPaymentHandler(s.pagos, tk, se, nil, lg).ServeHTTP)
	r.HandleFunc(http.MethodDelete, "/goals/{goalId}", nexumhttp.NewGoalDeleteHandler(s.metas, tk, se, nil, lg).ServeHTTP)
	r.HandleFunc(http.MethodPost, "/goal-contributions/preview", nexumhttp.NewContributionPreviewHandler(s.aportaciones, tk, se, nil, lg).ServeHTTP)
	r.HandleFunc(http.MethodPost, "/goal-contributions", nexumhttp.NewContributionCreateHandler(s.aportaciones, tk, se, nil, lg).ServeHTTP)
	r.HandleFunc(http.MethodGet, "/goal-contributions", nexumhttp.NewContributionListHandler(s.aportaciones, tk, se, nil, lg).ServeHTTP)
	r.HandleFunc(http.MethodGet, "/goal-contributions/{contributionId}", nexumhttp.NewContributionGetHandler(s.aportaciones, tk, se, nil, lg).ServeHTTP)
	r.HandleFunc(http.MethodPost, "/goal-contributions/{contributionId}/reverse", nexumhttp.NewContributionReverseHandler(s.aportaciones, tk, se, nil, lg).ServeHTTP)
	r.HandleFunc(http.MethodGet, "/budgets", nexumhttp.NewBudgetsListHandler(s.presupuestos, tk, se, nil, lg).ServeHTTP)
	r.HandleFunc(http.MethodPut, "/budgets", nexumhttp.NewBudgetsReplaceHandler(s.presupuestos, tk, se, nil, lg).ServeHTTP)
	r.HandleFunc(http.MethodGet, "/budgets/usage", nexumhttp.NewBudgetUsageHandler(s.uso, tk, se, nil, lg).ServeHTTP)
	r.HandleFunc(http.MethodGet, "/dashboard", nexumhttp.NewDashboardHandler(s.dashboard, tk, se, nil, lg).ServeHTTP)
	return e
}

func libroConMetas(t *testing.T) *libroMayor {
	t.Helper()
	libro := nuevoLibroMayor("UTC")
	libro.sembrarMeta(liUsuario, metaLibro{ID: liMetaA, Name: "Viaje", TargetCents: 100000, Currency: "MXN", TargetDate: "2026-12-31", Status: "active", Version: 1})
	libro.sembrarMeta(liUsuario, metaLibro{ID: liMetaB, Name: "Emergencias", TargetCents: 50000, SavedCents: 10000, OpeningCents: 10000, Currency: "MXN", TargetDate: "2027-06-30", Status: "active", Version: 3})
	libro.sembrarMeta(liOtro, metaLibro{ID: "018f90ef-08e5-7a68-b09f-0000000000b1", Name: "Bici", TargetCents: 40000, Currency: "MXN", TargetDate: "2027-01-31", Status: "active", Version: 1})
	libro.sembrarMovimiento(liUsuario, appMovements.Movement{ID: liMovIngreso, Type: appMovements.TypeIncome, AmountCents: 500000, Currency: "MXN", CategoryID: "ingreso", Description: "Nomina", OccurredAt: liDia(3), Version: 1})
	libro.sembrarMovimiento(liUsuario, appMovements.Movement{ID: liMovGasto, Type: appMovements.TypeExpense, AmountCents: 100000, Currency: "MXN", CategoryID: "comida", Description: "Super", OccurredAt: liDia(4), Version: 1})
	libro.sembrarMovimiento(liOtro, appMovements.Movement{ID: "018f90ef-08e5-7a68-b09f-0000000000f9", Type: appMovements.TypeIncome, AmountCents: 999900, Currency: "MXN", CategoryID: "ingreso", OccurredAt: liDia(6), Version: 1})
	return libro
}

func cuerpoAportacion(importe string, asignaciones ...[2]string) string {
	partes := make([]string, 0, len(asignaciones))
	for _, a := range asignaciones {
		partes = append(partes, `{"goalId":"`+a[0]+`","amount":"`+a[1]+`"}`)
	}
	return `{"amount":"` + importe + `","currency":"MXN","occurredAt":"2026-11-10T10:00:00Z","allocations":[` + strings.Join(partes, ",") + `]}`
}

// cuerpoPreview es el cuerpo de E043: el contrato no admite occurredAt.
func cuerpoPreview(importe string, asignaciones ...[2]string) string {
	c := cuerpoAportacion(importe, asignaciones...)
	return strings.Replace(c, `"occurredAt":"2026-11-10T10:00:00Z",`, "", 1)
}

func idem(clave string) map[string]string { return map[string]string{"Idempotency-Key": clave} }

// E043 + E044 + E045 + E046 + E047 + E026 + E051: flujo completo de aportaciones sobre el Router.
func TestRouterAportacionesE043aE047ConResumenYDashboard(t *testing.T) {
	libro := libroConMetas(t)
	e := entornoOleada3(t, libro)
	a, b := e.tokenA(), e.tokenB()

	t.Run("E043_preview_valido_no_escribe", func(t *testing.T) {
		r := e.llamar("POST", "/goal-contributions/preview", a, cuerpoPreview("200.00", [2]string{liMetaA, "200.00"}), nil)
		r.exigirCodigo(t, 200)
		o := r.objeto(t)
		exigirClaves(t, "E043", o, "amount", "currency", "allocations", "remaining", "canCommit")
		exigirWire(t, "E043.remaining", cadena(t, "E043", o, "remaining"), "0.00")
		if o["canCommit"] != true {
			t.Fatalf("un reparto exacto debe poder confirmarse: %v", o)
		}
		if libro.numeroAportaciones(liUsuario) != 0 || libro.numeroMovimientos(liUsuario) != 2 {
			t.Fatal("E043 no puede escribir")
		}
	})
	t.Run("E043_suma_incompleta_422", func(t *testing.T) {
		r := e.llamar("POST", "/goal-contributions/preview", a, cuerpoPreview("200.00", [2]string{liMetaA, "150.00"}), nil)
		r.exigirError(t, 422, "BUSINESS_RULE_VIOLATION")
	})
	t.Run("E043_meta_ajena_404", func(t *testing.T) {
		r := e.llamar("POST", "/goal-contributions/preview", b, cuerpoPreview("10.00", [2]string{liMetaA, "10.00"}), nil)
		if r.Code != 404 && r.Code != 422 {
			t.Fatalf("la meta de A no debe ser utilizable por B (404/422), obtenido %d: %.200s", r.Code, r.Body.String())
		}
	})
	t.Run("E044_sin_idempotency_key_400", func(t *testing.T) {
		e.llamar("POST", "/goal-contributions", a, cuerpoAportacion("200.00", [2]string{liMetaA, "200.00"}), nil).exigirError(t, 400, "INVALID_REQUEST")
		if libro.numeroAportaciones(liUsuario) != 0 {
			t.Fatal("una solicitud inválida no puede escribir")
		}
	})
	t.Run("E044_capacidad_excedida_es_atomica", func(t *testing.T) {
		r := e.llamar("POST", "/goal-contributions", a, cuerpoAportacion("1450.00", [2]string{liMetaA, "1000.00"}, [2]string{liMetaB, "450.00"}), idem("idem-aportacion-000001"))
		if r.Code != 409 && r.Code != 422 {
			t.Fatalf("capacidad excedida debe ser 409/422, obtenido %d: %.200s", r.Code, r.Body.String())
		}
		if libro.numeroAportaciones(liUsuario) != 0 || libro.numeroMovimientos(liUsuario) != 2 {
			t.Fatal("una aportación rechazada no deja rastro")
		}
		if m, _ := libro.leerMeta(liUsuario, liMetaA); m.SavedCents != 0 {
			t.Fatalf("la meta A no debe cambiar: %d", m.SavedCents)
		}
	})

	var id1, id2, id3 string
	alta := func(clave, importe, momento string, asign ...[2]string) (string, respuestaHTTP) {
		cuerpo := strings.Replace(cuerpoAportacion(importe, asign...), "2026-11-10T10:00:00Z", momento, 1)
		r := e.llamar("POST", "/goal-contributions", a, cuerpo, idem(clave))
		r.exigirCodigo(t, 201)
		o := r.objeto(t)
		exigirClaves(t, "E044", o, "id", "amount", "currency", "allocations", "occurredAt", "status", "version")
		id := cadena(t, "E044", o, "id")
		if loc := r.Header().Get("Location"); loc != "/api/v1/goal-contributions/"+id {
			t.Fatalf("Location inesperado: %q", loc)
		}
		if r.Header().Get("Cache-Control") != "private, no-store" {
			t.Fatalf("Cache-Control inesperado: %q", r.Header().Get("Cache-Control"))
		}
		return id, r
	}
	t.Run("E044_alta_y_replay", func(t *testing.T) {
		var r respuestaHTTP
		id1, r = alta("idem-aportacion-000001", "200.00", "2026-11-10T10:00:00Z", [2]string{liMetaA, "200.00"})
		o := r.objeto(t)
		exigirWire(t, "E044.amount", cadena(t, "E044", o, "amount"), "200.00")
		exigirWire(t, "E044.status", cadena(t, "E044", o, "status"), appContrib.StatusActive)
		id2, _ = alta("idem-aportacion-000002", "50.00", "2026-11-11T10:00:00Z", [2]string{liMetaB, "50.00"})
		id3, _ = alta("idem-aportacion-000003", "25.00", "2026-11-12T10:00:00Z", [2]string{liMetaA, "10.00"}, [2]string{liMetaB, "15.00"})
		if libro.numeroAportaciones(liUsuario) != 3 || libro.numeroMovimientos(liUsuario) != 5 {
			t.Fatalf("estado: aportaciones=%d movimientos=%d", libro.numeroAportaciones(liUsuario), libro.numeroMovimientos(liUsuario))
		}
		// Replay: mismo cuerpo y marca; sin movimiento adicional.
		rp := e.llamar("POST", "/goal-contributions", a, cuerpoAportacion("200.00", [2]string{liMetaA, "200.00"}), idem("idem-aportacion-000001"))
		rp.exigirCodigo(t, 201)
		if rp.Header().Get("X-Idempotent-Replay") != "true" || rp.Body.String() != r.Body.String() {
			t.Fatalf("el replay debe repetir el cuerpo y marcar X-Idempotent-Replay: %q", rp.Header().Get("X-Idempotent-Replay"))
		}
		if libro.numeroMovimientos(liUsuario) != 5 {
			t.Fatal("el replay no puede duplicar el movimiento")
		}
		// Misma clave con otro cuerpo: 409.
		e.llamar("POST", "/goal-contributions", a, cuerpoAportacion("201.00", [2]string{liMetaA, "201.00"}), idem("idem-aportacion-000001")).exigirError(t, 409, "CONFLICT")
	})
	t.Run("E026_E051_suman_una_sola_vez", func(t *testing.T) {
		r := e.llamar("GET", "/financial-summary?period=2026-11", a, "", nil)
		r.exigirCodigo(t, 200)
		o := r.objeto(t)
		exigirClaves(t, "E026", o, "period", "currency", "income", "expenses", "savings", "net", "asOf")
		exigirWire(t, "E026.income", cadena(t, "E026", o, "income"), "5000.00")
		exigirWire(t, "E026.expenses", cadena(t, "E026", o, "expenses"), "1000.00")
		exigirWire(t, "E026.savings", cadena(t, "E026", o, "savings"), "275.00")
		exigirWire(t, "E026.net", cadena(t, "E026", o, "net"), "3725.00")

		d := e.llamar("GET", "/dashboard?period=2026-11", a, "", nil)
		d.exigirCodigo(t, 200)
		do := d.objeto(t)
		exigirClaves(t, "E051", do, "period", "summary", "goals", "latestMovements", "asOf")
		metas := do["goals"].([]any)
		if len(metas) != 2 {
			t.Fatalf("E051 debe listar las 2 metas de A y ninguna de B: %d", len(metas))
		}
		guardado := map[string]string{}
		for _, m := range metas {
			mo := m.(map[string]any)
			guardado[mo["id"].(string)] = mo["savedAmount"].(string)
		}
		exigirWire(t, "E051.metaA.saved", guardado[liMetaA], "210.00")
		exigirWire(t, "E051.metaB.saved", guardado[liMetaB], "165.00")
	})
	t.Run("E045_paginacion_sin_duplicados", func(t *testing.T) {
		p1 := e.llamar("GET", "/goal-contributions?limit=2", a, "", nil)
		p1.exigirCodigo(t, 200)
		o1 := p1.objeto(t)
		items1 := o1["items"].([]any)
		cursor, _ := o1["nextCursor"].(string)
		if len(items1) != 2 || cursor == "" {
			t.Fatalf("primera página: %d items, cursor=%q", len(items1), cursor)
		}
		p2 := e.llamar("GET", "/goal-contributions?limit=2&cursor="+url.QueryEscape(cursor), a, "", nil)
		p2.exigirCodigo(t, 200)
		o2 := p2.objeto(t)
		items2 := o2["items"].([]any)
		if len(items2) != 1 {
			t.Fatalf("segunda página: %d items", len(items2))
		}
		if c, ok := o2["nextCursor"].(string); ok && c != "" {
			t.Fatalf("la última página no debe traer cursor: %q", c)
		}
		vistos := map[string]bool{}
		for _, it := range append(items1, items2...) {
			id := it.(map[string]any)["id"].(string)
			if vistos[id] {
				t.Fatalf("duplicado entre páginas: %s", id)
			}
			vistos[id] = true
		}
		for _, id := range []string{id1, id2, id3} {
			if !vistos[id] {
				t.Fatalf("falta %s en el recorrido", id)
			}
		}
		e.llamar("GET", "/goal-contributions?limit=2&cursor=manipulado", a, "", nil).exigirError(t, 400, "INVALID_REQUEST")
		bl := e.llamar("GET", "/goal-contributions", b, "", nil)
		bl.exigirCodigo(t, 200)
		if n := len(bl.objeto(t)["items"].([]any)); n != 0 {
			t.Fatalf("B no debe ver aportaciones de A: %d", n)
		}
	})
	t.Run("E046_consulta_y_aislamiento", func(t *testing.T) {
		r := e.llamar("GET", "/goal-contributions/"+id3, a, "", nil)
		r.exigirCodigo(t, 200)
		o := r.objeto(t)
		exigirWire(t, "E046.id", cadena(t, "E046", o, "id"), id3)
		exigirWire(t, "E046.amount", cadena(t, "E046", o, "amount"), "25.00")
		if n := len(o["allocations"].([]any)); n != 2 {
			t.Fatalf("E046 debe conservar las 2 asignaciones: %d", n)
		}
		e.llamar("GET", "/goal-contributions/"+id3, b, "", nil).exigirError(t, 404, "NOT_FOUND")
		e.llamar("GET", "/goal-contributions/018f90ef-08e5-7a68-b09f-ffffffffffff", a, "", nil).exigirError(t, 404, "NOT_FOUND")
	})
	t.Run("E047_reversion_y_efecto_en_E026", func(t *testing.T) {
		e.llamar("POST", "/goal-contributions/"+id1+"/reverse", b, `{"reason":"error"}`, idem("idem-reversion-b-0001")).exigirError(t, 404, "NOT_FOUND")
		e.llamar("POST", "/goal-contributions/"+id1+"/reverse", a, `{"reason":"error"}`, nil).exigirError(t, 400, "INVALID_REQUEST")
		r := e.llamar("POST", "/goal-contributions/"+id1+"/reverse", a, `{"reason":"error de captura"}`, idem("idem-reversion-000001"))
		r.exigirCodigo(t, 200)
		o := r.objeto(t)
		exigirWire(t, "E047.status", cadena(t, "E047", o, "status"), appContrib.StatusReversed)
		if m, _ := libro.leerMeta(liUsuario, liMetaA); m.SavedCents != 1000 {
			t.Fatalf("la meta A debe quedar con 10.00 tras revertir 200.00: %d", m.SavedCents)
		}
		s := e.llamar("GET", "/financial-summary?period=2026-11", a, "", nil).objeto(t)
		exigirWire(t, "E026.savings.tras_reversion", cadena(t, "E026", s, "savings"), "75.00")
		// Reversión repetida con otra clave: conflicto, sin nuevo efecto.
		e.llamar("POST", "/goal-contributions/"+id1+"/reverse", a, `{"reason":"otra vez"}`, idem("idem-reversion-000002")).exigirError(t, 409, "CONFLICT")
		g := e.llamar("GET", "/goal-contributions/"+id1, a, "", nil).objeto(t)
		exigirWire(t, "E046.status.tras_reversion", cadena(t, "E046", g, "status"), appContrib.StatusReversed)
		if m, _ := libro.leerMeta(liUsuario, liMetaA); m.SavedCents != 1000 {
			t.Fatalf("una segunda reversión no puede volver a restar: %d", m.SavedCents)
		}
	})
	t.Run("autenticacion_E043_a_E047_E026_E051", func(t *testing.T) {
		e.exigirSinCredencial(t, "POST", "/goal-contributions/preview", cuerpoPreview("1.00", [2]string{liMetaA, "1.00"}))
		e.exigirSinCredencial(t, "POST", "/goal-contributions", cuerpoAportacion("1.00", [2]string{liMetaA, "1.00"}))
		e.exigirSinCredencial(t, "GET", "/goal-contributions", "")
		e.exigirSinCredencial(t, "GET", "/goal-contributions/"+id1, "")
		e.exigirSinCredencial(t, "POST", "/goal-contributions/"+id1+"/reverse", `{"reason":"x"}`)
		e.exigirSinCredencial(t, "GET", "/financial-summary", "")
		e.exigirSinCredencial(t, "GET", "/dashboard", "")
		// Sesión revocada: el token firmado ya no autoriza.
		e.sesiones.revocar(tokUsuarioA, sesionA1)
		e.llamar("GET", "/goal-contributions", a, "", nil).exigirError(t, 401, "UNAUTHORIZED")
		e.llamar("GET", "/goal-contributions", b, "", nil).exigirCodigo(t, 200)
	})
}

// E037: pago de regla recurrente sobre el Router; decimal real, idempotencia y duplicado.
func TestRouterE037PagoRecurrenteConEfectoEnResumen(t *testing.T) {
	libro := nuevoLibroMayor("America/Mexico_City")
	libro.sembrarRegla(liUsuario, appRecurring.Payment{
		ID: liRegla, Name: "Renta", AmountCents: 100000, Currency: "MXN", Frequency: domainIdentity.FrequencyMonthly,
		NextDueDate: time.Date(2026, 11, 5, 0, 0, 0, 0, time.UTC), Active: true, Version: 1,
		Type: appMovements.TypeExpense, StartDate: time.Date(2026, 10, 5, 0, 0, 0, 0, time.UTC),
	})
	e := entornoOleada3(t, libro)
	a, b := e.tokenA(), e.tokenB()
	ruta := "/recurring-payments/" + liRegla + "/payments"
	cuerpo := `{"paidAt":"2026-11-05T23:30:00-06:00","amount":"1000.00","currency":"MXN"}`

	e.exigirSinCredencial(t, "POST", ruta, cuerpo)
	e.llamar("POST", ruta, a, cuerpo, nil).exigirError(t, 400, "INVALID_REQUEST")
	e.llamar("POST", ruta, b, cuerpo, idem("idem-pago-b-00000001")).exigirError(t, 404, "NOT_FOUND")
	e.llamar("POST", ruta, a, `{"paidAt":"2026-11-05T23:30:00-06:00","amount":1000.00,"currency":"MXN"}`, idem("idem-pago-000000002")).exigirCodigo(t, 400)
	if libro.numeroMovimientos(liUsuario) != 0 {
		t.Fatal("las solicitudes rechazadas no pueden escribir")
	}

	r := e.llamar("POST", ruta, a, cuerpo, idem("idem-pago-000000001"))
	r.exigirCodigo(t, 200)
	o := r.objeto(t)
	exigirWire(t, "E037.type", cadena(t, "E037", o, "type"), appMovements.TypeExpense)
	exigirWire(t, "E037.amount", cadena(t, "E037", o, "amount"), "1000.00")
	exigirWire(t, "E037.description", cadena(t, "E037", o, "description"), "Renta")
	exigirWire(t, "E037.occurredAt", cadena(t, "E037", o, "occurredAt"), "2026-11-06T05:30:00.000Z")
	if o["recurringPaymentId"] != liRegla {
		t.Fatalf("el pago debe quedar vinculado a la regla: %v", o["recurringPaymentId"])
	}
	if libro.numeroMovimientos(liUsuario) != 1 || !libro.pagoRegistrado(liUsuario, liRegla, "2026-11-05") {
		t.Fatal("E037 debe persistir un movimiento y marcar el día civil local")
	}
	// Replay con marca; sin segundo movimiento.
	rp := e.llamar("POST", ruta, a, cuerpo, idem("idem-pago-000000001"))
	rp.exigirCodigo(t, 200)
	if rp.Header().Get("X-Idempotent-Replay") != "true" || rp.Body.String() != r.Body.String() || libro.numeroMovimientos(liUsuario) != 1 {
		t.Fatal("replay idempotente inválido")
	}
	// Mismo día civil con otra clave: duplicado, 409.
	e.llamar("POST", ruta, a, cuerpo, idem("idem-pago-000000003")).exigirError(t, 409, "CONFLICT")
	if libro.numeroMovimientos(liUsuario) != 1 {
		t.Fatal("un pago duplicado no puede escribir")
	}
	// Efecto en el resumen del titular (E026) y no en el de B.
	s := e.llamar("GET", "/financial-summary?period=2026-11", a, "", nil).objeto(t)
	exigirWire(t, "E026.expenses", cadena(t, "E026", s, "expenses"), "1000.00")
	sb := e.llamar("GET", "/financial-summary?period=2026-11", b, "", nil).objeto(t)
	exigirWire(t, "E026.B.expenses", cadena(t, "E026", sb, "expenses"), "0.00")
}

// E042: eliminación de meta; 409 con aportaciones vigentes, 204 sin ellas, resto intacto.
func TestRouterE042EliminacionDeMetaConAportaciones(t *testing.T) {
	libro := libroConMetas(t)
	e := entornoOleada3(t, libro)
	a, b := e.tokenA(), e.tokenB()
	e.exigirSinCredencial(t, "DELETE", "/goals/"+liMetaA, "")

	e.llamar("POST", "/goal-contributions", a, cuerpoAportacion("50.00", [2]string{liMetaA, "50.00"}), idem("idem-aportacion-000010")).exigirCodigo(t, 201)
	e.llamar("DELETE", "/goals/"+liMetaA, a, "", nil).exigirError(t, 409, "CONFLICT")
	if m, _ := libro.leerMeta(liUsuario, liMetaA); m.Deleted {
		t.Fatal("un 409 no puede escribir el tombstone")
	}
	e.llamar("DELETE", "/goals/"+liMetaA, b, "", nil).exigirError(t, 404, "NOT_FOUND")
	if m, _ := libro.leerMeta(liUsuario, liMetaA); m.Deleted {
		t.Fatal("B no puede borrar la meta de A")
	}
	// Meta sin aportaciones: 204 sin cuerpo; la otra queda intacta y desaparece del dashboard.
	r := e.llamar("DELETE", "/goals/"+liMetaB, a, "", nil)
	r.exigirCodigo(t, 204)
	if r.Body.Len() != 0 {
		t.Fatalf("204 sin cuerpo: %q", r.Body.String())
	}
	if m, ok := libro.leerMeta(liUsuario, liMetaB); !ok || !m.Deleted {
		t.Fatal("la meta B debe quedar con tombstone")
	}
	if m, _ := libro.leerMeta(liUsuario, liMetaA); m.Deleted || m.SavedCents != 5000 {
		t.Fatalf("la meta A debe quedar intacta: %+v", m)
	}
	d := e.llamar("GET", "/dashboard?period=2026-11", a, "", nil).objeto(t)
	metas := d["goals"].([]any)
	if len(metas) != 1 || metas[0].(map[string]any)["id"] != liMetaA {
		t.Fatalf("el dashboard sólo debe mostrar la meta vigente: %v", metas)
	}
	// Segundo borrado: idempotente (204 sin escritura nueva, documentado en application/goals).
	escrituras := libro.escriturasDeMetas()
	e.llamar("DELETE", "/goals/"+liMetaB, a, "", nil).exigirCodigo(t, 204)
	if libro.escriturasDeMetas() != escrituras {
		t.Fatal("el segundo DELETE no debe escribir")
	}
	// Una meta inexistente sí es 404.
	e.llamar("DELETE", "/goals/018f90ef-08e5-7a68-b09f-ffffffffffff", a, "", nil).exigirError(t, 404, "NOT_FOUND")
}

// E048 + E049 + E050: ETag/If-Match, CAS, paginación y uso con gastos reales.
func TestRouterPresupuestosE048E049E050(t *testing.T) {
	libro := nuevoLibroMayor("UTC")
	for i, m := range []struct {
		cat   string
		cents int64
		tipo  string
	}{{"comida", 25000, appMovements.TypeExpense}, {"transporte", 10000, appMovements.TypeExpense}, {"ahorro", 5000, appMovements.TypeSaving}} {
		libro.sembrarMovimiento(liUsuario, appMovements.Movement{
			ID: "018f90ef-08e5-7a68-b09f-00000000010" + string(rune('1'+i)), Type: m.tipo, AmountCents: m.cents,
			Currency: "MXN", CategoryID: m.cat, OccurredAt: liDia(10 + i), Version: 1,
		})
	}
	e := entornoOleada3(t, libro)
	a, b := e.tokenA(), e.tokenB()
	put := `{"period":"2026-11","currency":"MXN","budgets":[{"categoryId":"comida","limitAmount":"1000.00"},{"categoryId":"transporte","limitAmount":"500.00"}]}`

	e.exigirSinCredencial(t, "GET", "/budgets?period=2026-11", "")
	e.exigirSinCredencial(t, "PUT", "/budgets", put)
	e.exigirSinCredencial(t, "GET", "/budgets/usage?period=2026-11", "")

	vacia := e.llamar("GET", "/budgets?period=2026-11", a, "", nil)
	vacia.exigirCodigo(t, 200)
	exigirWire(t, "E048.etag.inicial", vacia.Header().Get("ETag"), `"b2026-11-0"`)
	if n := len(vacia.objeto(t)["items"].([]any)); n != 0 {
		t.Fatalf("sin conjunto la lista es vacía: %d", n)
	}
	if n := len(e.llamar("GET", "/budgets/usage?period=2026-11", a, "", nil).objeto(t)["items"].([]any)); n != 0 {
		t.Fatalf("E050 no inventa filas sin presupuesto: %d", n)
	}
	e.llamar("PUT", "/budgets", a, put, nil).exigirError(t, 428, "PRECONDITION_REQUIRED")
	e.llamar("PUT", "/budgets", a, put, map[string]string{"If-Match": `W/"b2026-11-0"`}).exigirError(t, 400, "INVALID_REQUEST")
	e.llamar("PUT", "/budgets", a, put, map[string]string{"If-Match": `"b2026-10-0"`}).exigirError(t, 412, "VERSION_CONFLICT")

	r := e.llamar("PUT", "/budgets", a, put, map[string]string{"If-Match": `"b2026-11-0"`})
	r.exigirCodigo(t, 200)
	exigirWire(t, "E049.etag", r.Header().Get("ETag"), `"b2026-11-1"`)
	items := r.objeto(t)["items"].([]any)
	if len(items) != 2 || items[0].(map[string]any)["limitAmount"] != "1000.00" {
		t.Fatalf("E049 debe devolver los 2 límites decimales: %v", items)
	}
	// ETag obsoleto: 412 y sin cambios.
	e.llamar("PUT", "/budgets", a, put, map[string]string{"If-Match": `"b2026-11-0"`}).exigirError(t, 412, "VERSION_CONFLICT")
	// E048 con paginación de uno en uno.
	p1 := e.llamar("GET", "/budgets?period=2026-11&limit=1", a, "", nil)
	p1.exigirCodigo(t, 200)
	o1 := p1.objeto(t)
	cursor, _ := o1["nextCursor"].(string)
	if len(o1["items"].([]any)) != 1 || cursor == "" || p1.Header().Get("ETag") != `"b2026-11-1"` {
		t.Fatalf("E048 página 1 inválida: %v etag=%q", o1, p1.Header().Get("ETag"))
	}
	p2 := e.llamar("GET", "/budgets?period=2026-11&limit=1&cursor="+url.QueryEscape(cursor), a, "", nil)
	p2.exigirCodigo(t, 200)
	o2 := p2.objeto(t)
	if len(o2["items"].([]any)) != 1 || o2["items"].([]any)[0].(map[string]any)["categoryId"] == o1["items"].([]any)[0].(map[string]any)["categoryId"] {
		t.Fatalf("E048 página 2 duplica o falta: %v", o2)
	}
	// E050: sólo cuentan gastos reales (el ahorro no consume presupuesto).
	u := e.llamar("GET", "/budgets/usage?period=2026-11", a, "", nil)
	u.exigirCodigo(t, 200)
	usado := map[string]string{}
	for _, it := range u.objeto(t)["items"].([]any) {
		m := it.(map[string]any)
		usado[m["categoryId"].(string)] = m["usedAmount"].(string)
	}
	exigirWire(t, "E050.comida", usado["comida"], "250.00")
	exigirWire(t, "E050.transporte", usado["transporte"], "100.00")
	if _, hay := usado["ahorro"]; hay {
		t.Fatal("el ahorro no tiene presupuesto ni consume uno")
	}
	// Aislamiento: B no ve el conjunto de A.
	rb := e.llamar("GET", "/budgets?period=2026-11", b, "", nil)
	rb.exigirCodigo(t, 200)
	exigirWire(t, "E048.B.etag", rb.Header().Get("ETag"), `"b2026-11-0"`)
	if n := len(rb.objeto(t)["items"].([]any)); n != 0 {
		t.Fatalf("B no debe ver presupuestos de A: %d", n)
	}
	// Periodo inválido.
	e.llamar("GET", "/budgets?period=2026-13", a, "", nil).exigirCodigo(t, 400)
	var _ = json.Marshal
}
