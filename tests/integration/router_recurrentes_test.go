package integration_test

// Integración HTTP nivel 1 de E032-E036 sobre el Router real, con el mismo libroMayor que usa E037:
// una regla creada por E033 se paga por E037 (movimiento + efecto en E026) y una regla eliminada
// por E036 deja de aceptar pagos. `reglasHTTP` NO es DynamoDB: reproduce el contrato del puerto
// recurring.Store (idempotencia por titular, CAS por versión, orden por SK, sin Scan).

import (
	"context"
	"fmt"
	"net/http"
	"net/url"
	"sort"
	"sync"
	"testing"
	"time"

	appRecurring "github.com/nexumpr/Nexum-Backend/internal/application/recurring"
	nexumhttp "github.com/nexumpr/Nexum-Backend/internal/transport/http"
)

type reglasHTTP struct {
	libro *libroMayor
	idem  map[string]struct {
		hash   string
		cuerpo []byte
		id     string
	}
}

func (s *reglasHTTP) Create(_ context.Context, w appRecurring.CreateWrite) (string, []byte, bool, error) {
	s.libro.mu.Lock()
	defer s.libro.mu.Unlock()
	k := w.UserID + "|" + w.Operation + "|" + w.IdempotencyKey
	if r, ok := s.idem[k]; ok {
		if r.hash != w.PayloadHash {
			return "", nil, false, appRecurring.ErrConflict
		}
		return r.id, r.cuerpo, true, nil
	}
	if s.libro.reglas[w.UserID] == nil {
		s.libro.reglas[w.UserID] = map[string]*appRecurring.Payment{}
	}
	p := w.Payment
	s.libro.reglas[w.UserID][p.ID] = &p
	s.idem[k] = struct {
		hash   string
		cuerpo []byte
		id     string
	}{w.PayloadHash, w.Body, p.ID}
	return p.ID, w.Body, false, nil
}

func (s *reglasHTTP) List(_ context.Context, userID, startSK string, limit int, f appRecurring.Filter) ([]appRecurring.Payment, string, error) {
	s.libro.mu.Lock()
	defer s.libro.mu.Unlock()
	var ids []string
	for id, p := range s.libro.reglas[userID] {
		if (f.Active != nil && p.Active != *f.Active) || (f.Type != "" && p.Type != f.Type) {
			continue
		}
		if startSK != "" && "RECURRING#"+id <= startSK {
			continue
		}
		ids = append(ids, id)
	}
	sort.Strings(ids)
	var salida []appRecurring.Payment
	for i, id := range ids {
		if i == limit {
			return salida, "RECURRING#" + salida[len(salida)-1].ID, nil
		}
		salida = append(salida, *s.libro.reglas[userID][id])
	}
	return salida, "", nil
}

func (s *reglasHTTP) Get(_ context.Context, userID, id string) (*appRecurring.Payment, error) {
	s.libro.mu.Lock()
	defer s.libro.mu.Unlock()
	p, ok := s.libro.reglas[userID][id]
	if !ok {
		return nil, nil
	}
	copia := *p
	return &copia, nil
}

func (s *reglasHTTP) Update(_ context.Context, w appRecurring.UpdateWrite) (*appRecurring.Payment, error) {
	s.libro.mu.Lock()
	defer s.libro.mu.Unlock()
	p, ok := s.libro.reglas[w.UserID][w.PaymentID]
	if !ok {
		return nil, appRecurring.ErrNotFound
	}
	if p.Version != w.ExpectedVersion {
		return nil, appRecurring.ErrVersionConflict
	}
	*p = w.Payment
	p.Version = w.ExpectedVersion + 1 // el adaptador incrementa con ADD version :one
	copia := *p
	return &copia, nil
}

func (s *reglasHTTP) Deactivate(_ context.Context, userID, id string, _ time.Time) (bool, error) {
	s.libro.mu.Lock()
	defer s.libro.mu.Unlock()
	p, ok := s.libro.reglas[userID][id]
	if !ok {
		return false, nil
	}
	if p.Active {
		p.Active = false
		p.Version++
	}
	return true, nil
}

func entornoRecurrentes(t *testing.T, libro *libroMayor) *entornoHTTP {
	t.Helper()
	e := entornoOleada3(t, libro)
	var mu sync.Mutex
	n := 0
	servicio := appRecurring.NewService(&reglasHTTP{libro: libro, idem: map[string]struct {
		hash   string
		cuerpo []byte
		id     string
	}{}}, []byte(liClaveCursor)).
		WithClock(func() time.Time { return liAhora }).
		WithIDGenerator(func() (string, error) {
			mu.Lock()
			defer mu.Unlock()
			n++
			return fmt.Sprintf("018f90ef-08e5-7a68-b09c-%012d", n), nil
		})
	r, tk, se, lg := e.router, e.tokens, e.sesiones, e.logger
	r.HandleFunc(http.MethodGet, "/recurring-payments", nexumhttp.NewRecurringListHandler(servicio, tk, se, nil, lg).ServeHTTP)
	r.HandleFunc(http.MethodPost, "/recurring-payments", nexumhttp.NewRecurringCreateHandler(servicio, tk, se, nil, lg).ServeHTTP)
	r.HandleFunc(http.MethodGet, "/recurring-payments/{recurringPaymentId}", nexumhttp.NewRecurringGetHandler(servicio, tk, se, nil, lg).ServeHTTP)
	r.HandleFunc(http.MethodPatch, "/recurring-payments/{recurringPaymentId}", nexumhttp.NewRecurringPatchHandler(servicio, tk, se, nil, lg).ServeHTTP)
	r.HandleFunc(http.MethodDelete, "/recurring-payments/{recurringPaymentId}", nexumhttp.NewRecurringDeleteHandler(servicio, tk, se, nil, lg).ServeHTTP)
	return e
}

func cuerpoRegla(nombre, importe string) string {
	return `{"name":"` + nombre + `","amount":"` + importe + `","currency":"MXN","frequency":"monthly","nextDueDate":"2026-11-05","type":"expense","startDate":"2026-10-05","dueDay":null}`
}

func TestRouterRecurrentesE032aE036ConPagoE037(t *testing.T) {
	libro := nuevoLibroMayor("America/Mexico_City")
	e := entornoRecurrentes(t, libro)
	a, b := e.tokenA(), e.tokenB()

	e.exigirSinCredencial(t, "GET", "/recurring-payments", "")
	e.exigirSinCredencial(t, "POST", "/recurring-payments", cuerpoRegla("Renta", "1000.00"))
	e.exigirSinCredencial(t, "GET", "/recurring-payments/x", "")
	e.exigirSinCredencial(t, "PATCH", "/recurring-payments/x", `{"name":"x"}`)
	e.exigirSinCredencial(t, "DELETE", "/recurring-payments/x", "")

	var id string
	t.Run("E033_alta_validacion_replay_sin_generar_pagos", func(t *testing.T) {
		clave := "idem-regla-0000000001"
		e.llamar("POST", "/recurring-payments", a, cuerpoRegla("Renta", "1000.00"), nil).exigirError(t, 400, "INVALID_REQUEST")
		e.llamar("POST", "/recurring-payments", a, cuerpoRegla("Renta", "0.00"), idem(clave)).exigirCodigo(t, 422)
		e.llamar("POST", "/recurring-payments", a, cuerpoRegla("", "10.00"), idem(clave)).exigirCodigo(t, 400)
		if len(libro.reglas[liUsuario]) != 0 {
			t.Fatal("solicitudes inválidas no escriben")
		}
		r := e.llamar("POST", "/recurring-payments", a, cuerpoRegla("Renta", "1000.00"), idem(clave))
		r.exigirCodigo(t, 201)
		o := r.objeto(t)
		id = cadena(t, "E033", o, "id")
		exigirClaves(t, "E033", o, "id", "name", "amount", "currency", "frequency", "nextDueDate", "active", "version", "type", "startDate", "dueDay")
		exigirWire(t, "E033.amount", cadena(t, "E033", o, "amount"), "1000.00")
		if o["active"] != true || o["version"].(float64) != 1 || r.Header().Get("Location") != "/api/v1/recurring-payments/"+id {
			t.Fatalf("estado inicial inesperado: %v loc=%q", o, r.Header().Get("Location"))
		}
		rp := e.llamar("POST", "/recurring-payments", a, cuerpoRegla("Renta", "1000.00"), idem(clave))
		rp.exigirCodigo(t, 201)
		if rp.Header().Get("X-Idempotent-Replay") != "true" || rp.Body.String() != r.Body.String() || len(libro.reglas[liUsuario]) != 1 {
			t.Fatal("el replay no crea otra regla")
		}
		e.llamar("POST", "/recurring-payments", a, cuerpoRegla("Renta", "999.00"), idem(clave)).exigirError(t, 409, "CONFLICT")
		if libro.numeroMovimientos(liUsuario) != 0 {
			t.Fatal("E033 no genera pagos ni movimientos")
		}
	})
	t.Run("E034_lectura_y_aislamiento", func(t *testing.T) {
		r := e.llamar("GET", "/recurring-payments/"+id, a, "", nil)
		r.exigirCodigo(t, 200)
		exigirWire(t, "E034.name", cadena(t, "E034", r.objeto(t), "name"), "Renta")
		if r.Header().Get("ETag") != `"v1"` {
			t.Fatalf("ETag: %q", r.Header().Get("ETag"))
		}
		e.llamar("GET", "/recurring-payments/"+id, b, "", nil).exigirError(t, 404, "NOT_FOUND")
	})
	t.Run("E035_modificacion_parcial_y_precondiciones", func(t *testing.T) {
		e.llamar("PATCH", "/recurring-payments/"+id, a, `{"name":"Renta 2"}`, nil).exigirError(t, 428, "PRECONDITION_REQUIRED")
		e.llamar("PATCH", "/recurring-payments/"+id, a, `{"name":"Renta 2"}`, map[string]string{"If-Match": `"v7"`}).exigirError(t, 412, "VERSION_CONFLICT")
		e.llamar("PATCH", "/recurring-payments/"+id, b, `{"name":"Hack"}`, map[string]string{"If-Match": `"v1"`}).exigirError(t, 404, "NOT_FOUND")
		e.llamar("PATCH", "/recurring-payments/"+id, a, `{"frequency":"weekly"}`, map[string]string{"If-Match": `"v1"`}).exigirCodigo(t, 400)
		r := e.llamar("PATCH", "/recurring-payments/"+id, a, `{"name":"Renta 2","amount":"1100.00"}`, map[string]string{"If-Match": `"v1"`})
		r.exigirCodigo(t, 200)
		o := r.objeto(t)
		exigirWire(t, "E035.amount", cadena(t, "E035", o, "amount"), "1100.00")
		exigirWire(t, "E035.nextDueDate.no_modificado", cadena(t, "E035", o, "nextDueDate"), "2026-11-05")
		exigirWire(t, "E035.frequency.no_modificada", cadena(t, "E035", o, "frequency"), "monthly")
		if o["version"].(float64) != 2 || r.Header().Get("ETag") != `"v2"` {
			t.Fatalf("la versión debe avanzar: %v", o["version"])
		}
		e.llamar("PATCH", "/recurring-payments/"+id, a, `{"name":"Otra"}`, map[string]string{"If-Match": `"v1"`}).exigirError(t, 412, "VERSION_CONFLICT")
	})
	t.Run("E037_paga_la_regla_modificada_y_E026_lo_refleja", func(t *testing.T) {
		r := e.llamar("POST", "/recurring-payments/"+id+"/payments", a, `{"paidAt":"2026-11-05T12:00:00-06:00","amount":"1100.00","currency":"MXN"}`, idem("idem-pago-regla-0000001"))
		r.exigirCodigo(t, 200)
		exigirWire(t, "E037.description", cadena(t, "E037", r.objeto(t), "description"), "Renta 2")
		s := e.llamar("GET", "/financial-summary?period=2026-11", a, "", nil).objeto(t)
		exigirWire(t, "E026.expenses", cadena(t, "E026", s, "expenses"), "1100.00")
	})
	t.Run("E032_listado_filtros_paginacion_y_aislamiento", func(t *testing.T) {
		e.llamar("POST", "/recurring-payments", a, cuerpoRegla("Gym", "300.00"), idem("idem-regla-0000000002")).exigirCodigo(t, 201)
		ingreso := `{"name":"Sueldo","amount":"9000.00","currency":"MXN","frequency":"monthly","nextDueDate":"2026-11-30","type":"income","startDate":"2026-10-30","dueDay":null}`
		e.llamar("POST", "/recurring-payments", a, ingreso, idem("idem-regla-0000000003")).exigirCodigo(t, 201)
		e.llamar("POST", "/recurring-payments", b, cuerpoRegla("De B", "5.00"), idem("idem-regla-b-000000001")).exigirCodigo(t, 201)
		p1 := e.llamar("GET", "/recurring-payments?limit=2", a, "", nil)
		p1.exigirCodigo(t, 200)
		o1 := p1.objeto(t)
		cursor, _ := o1["nextCursor"].(string)
		if len(o1["items"].([]any)) != 2 || cursor == "" {
			t.Fatalf("página 1: %v", o1)
		}
		p2 := e.llamar("GET", "/recurring-payments?limit=2&cursor="+url.QueryEscape(cursor), a, "", nil).objeto(t)
		vistos := map[string]bool{}
		for _, it := range append(o1["items"].([]any), p2["items"].([]any)...) {
			rid := it.(map[string]any)["id"].(string)
			if vistos[rid] {
				t.Fatalf("duplicado: %s", rid)
			}
			vistos[rid] = true
		}
		if len(vistos) != 3 {
			t.Fatalf("A tiene 3 reglas: %d", len(vistos))
		}
		if n := len(e.llamar("GET", "/recurring-payments?type=income", a, "", nil).objeto(t)["items"].([]any)); n != 1 {
			t.Fatalf("filtro type=income: %d", n)
		}
		e.llamar("GET", "/recurring-payments?type=otro", a, "", nil).exigirCodigo(t, 400)
		e.llamar("GET", "/recurring-payments?active=quizas", a, "", nil).exigirCodigo(t, 400)
		e.llamar("GET", "/recurring-payments?cursor=manipulado-xx", a, "", nil).exigirError(t, 400, "INVALID_REQUEST")
		e.llamar("GET", "/recurring-payments?limit=2&cursor="+url.QueryEscape(cursor), b, "", nil).exigirError(t, 400, "INVALID_REQUEST")
		if n := len(e.llamar("GET", "/recurring-payments", b, "", nil).objeto(t)["items"].([]any)); n != 1 {
			t.Fatalf("B ve sólo la suya: %d", n)
		}
	})
	t.Run("E036_eliminacion_desactiva_y_E037_deja_de_pagar", func(t *testing.T) {
		e.llamar("DELETE", "/recurring-payments/"+id, b, "", nil).exigirError(t, 404, "NOT_FOUND")
		r := e.llamar("DELETE", "/recurring-payments/"+id, a, "", nil)
		r.exigirCodigo(t, 204)
		if r.Body.Len() != 0 {
			t.Fatal("204 sin cuerpo")
		}
		if n := len(e.llamar("GET", "/recurring-payments?active=true", a, "", nil).objeto(t)["items"].([]any)); n != 2 {
			t.Fatalf("las activas deben ser 2 tras eliminar una: %d", n)
		}
		g := e.llamar("GET", "/recurring-payments/"+id, a, "", nil)
		if g.Code == 200 && g.objeto(t)["active"] != false {
			t.Fatal("la regla eliminada no puede seguir activa")
		}
		antes := libro.numeroMovimientos(liUsuario)
		p := e.llamar("POST", "/recurring-payments/"+id+"/payments", a, `{"paidAt":"2026-12-05T12:00:00-06:00","amount":"1100.00","currency":"MXN"}`, idem("idem-pago-regla-0000002"))
		if p.Code != 409 && p.Code != 422 && p.Code != 404 {
			t.Fatalf("pagar una regla eliminada debe rechazarse (404/409/422): %d %s", p.Code, p.Body.String())
		}
		if libro.numeroMovimientos(liUsuario) != antes {
			t.Fatal("una regla eliminada no puede generar movimientos")
		}
		e.llamar("DELETE", "/recurring-payments/"+id, a, "", nil).exigirCodigo(t, 204)
		e.llamar("DELETE", "/recurring-payments/018f90ef-08e5-7a68-b09c-ffffffffffff", a, "", nil).exigirError(t, 404, "NOT_FOUND")
	})
}
