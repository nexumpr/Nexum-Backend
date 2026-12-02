package integration_test

// Integración HTTP nivel 1 de E027-E031 (movimientos) sobre el Router real. `movimientosHTTP`
// implementa appMovements.Store sobre el MISMO libroMayor que E026/E050/E051/E037/E044: un alta por
// E028 cambia el resumen (E026) y el uso de presupuesto (E050); E031 deja un tombstone que ya no
// suma. No es DynamoDB: reproduce las reglas documentadas del puerto (idempotencia por titular,
// CAS por versión, tombstone, orden ascendente por SK, sin Scan).

import (
	"context"
	"fmt"
	"net/http"
	"net/url"
	"sort"
	"strings"
	"sync"
	"testing"
	"time"

	appMovements "github.com/nexumpr/Nexum-Backend/internal/application/movements"
	nexumhttp "github.com/nexumpr/Nexum-Backend/internal/transport/http"
)

type registroAltaMov struct {
	hashV2   string
	cuerpo   []byte
	status   int
	location string
}

type movimientosHTTP struct {
	libro *libroMayor
	idem  map[string]registroAltaMov
}

func skMov(m appMovements.Movement) string {
	return m.OccurredAt.UTC().Format("2006-01-02T15:04:05.000Z") + "#" + m.ID
}

func (s *movimientosHTTP) CreateMovement(_ context.Context, w appMovements.CreateWrite) (*appMovements.CreateResult, error) {
	s.libro.mu.Lock()
	defer s.libro.mu.Unlock()
	k := w.UserID + "|" + w.Operation + "|" + w.IdempotencyKey
	if r, ok := s.idem[k]; ok {
		if r.hashV2 != w.PayloadHashV2 {
			return nil, appMovements.ErrConflict
		}
		return &appMovements.CreateResult{Status: r.status, Body: r.cuerpo, Location: r.location, Replayed: true}, nil
	}
	for _, m := range s.libro.movimientos[w.UserID] {
		if m.ID == w.Movement.ID {
			return nil, appMovements.ErrMovementIDCollision
		}
	}
	m := w.Movement
	m.CreatedAt = w.Now
	s.libro.movimientos[w.UserID] = append(s.libro.movimientos[w.UserID], m)
	s.idem[k] = registroAltaMov{hashV2: w.PayloadHashV2, cuerpo: w.ResponseBody, status: w.Status, location: w.Location}
	return &appMovements.CreateResult{Status: w.Status, Body: w.ResponseBody, Location: w.Location}, nil
}

func (s *movimientosHTTP) ListMovements(_ context.Context, q appMovements.ListQuery, startSK string, limit int) ([]appMovements.Movement, string, error) {
	s.libro.mu.Lock()
	defer s.libro.mu.Unlock()
	var candidatos []appMovements.Movement
	for _, m := range s.libro.movimientos[q.UserID] {
		if m.Deleted || (q.Type != "" && m.Type != q.Type) {
			continue
		}
		if (q.HasFrom && m.OccurredAt.Before(q.From)) || (q.HasTo && m.OccurredAt.After(q.To)) {
			continue
		}
		if startSK != "" && skMov(m) <= startSK {
			continue
		}
		candidatos = append(candidatos, m)
	}
	sort.Slice(candidatos, func(i, j int) bool { return skMov(candidatos[i]) < skMov(candidatos[j]) })
	if len(candidatos) > limit {
		return candidatos[:limit], skMov(candidatos[limit-1]), nil
	}
	return candidatos, "", nil
}

func (s *movimientosHTTP) buscar(userID, id string) (*appMovements.Movement, int) {
	for i := range s.libro.movimientos[userID] {
		if s.libro.movimientos[userID][i].ID == id {
			return &s.libro.movimientos[userID][i], i
		}
	}
	return nil, -1
}

func (s *movimientosHTTP) LoadMovement(_ context.Context, userID, id string) (*appMovements.Movement, error) {
	s.libro.mu.Lock()
	defer s.libro.mu.Unlock()
	m, _ := s.buscar(userID, id)
	if m == nil {
		return nil, nil
	}
	copia := *m
	return &copia, nil
}

func (s *movimientosHTTP) ReplaceMovement(_ context.Context, w appMovements.ReplaceWrite) (*appMovements.Movement, error) {
	s.libro.mu.Lock()
	defer s.libro.mu.Unlock()
	m, _ := s.buscar(w.UserID, w.MovementID)
	if m == nil || m.Deleted || m.Version != w.ExpectedVersion {
		return nil, appMovements.ErrConflict
	}
	*m = w.Next
	copia := *m
	return &copia, nil
}

func (s *movimientosHTTP) DeleteMovement(_ context.Context, w appMovements.DeleteWrite) error {
	s.libro.mu.Lock()
	defer s.libro.mu.Unlock()
	m, _ := s.buscar(w.UserID, w.MovementID)
	if m == nil || m.Deleted || m.Version != w.ExpectedVersion {
		return appMovements.ErrConflict
	}
	m.Deleted = true
	m.Version++
	return nil
}

// entornoMovimientos añade E027-E031 al entorno de la Oleada 3 con el mismo libro.
func entornoMovimientos(t *testing.T, libro *libroMayor) *entornoHTTP {
	t.Helper()
	e := entornoOleada3(t, libro)
	var mu sync.Mutex
	n := 0
	servicio := appMovements.NewService(&movimientosHTTP{libro: libro, idem: map[string]registroAltaMov{}}).
		WithClock(func() time.Time { return liAhora }).
		WithCursorKey([]byte(liClaveCursor)).
		WithIDGenerator(func() string {
			mu.Lock()
			defer mu.Unlock()
			n++
			return fmt.Sprintf("018f90ef-08e5-7a68-b09d-%012d", n)
		})
	r, tk, se, lg := e.router, e.tokens, e.sesiones, e.logger
	lista := nexumhttp.NewMovementsHandler(servicio, tk, se, nil, lg)
	item := nexumhttp.NewMovementHandler(servicio, tk, se, nil, lg)
	r.HandleFunc(http.MethodGet, "/movements", lista.ServeHTTP)
	r.HandleFunc(http.MethodPost, "/movements", lista.ServeHTTP)
	r.HandleFunc(http.MethodGet, "/movements/{movementId}", item.ServeHTTP)
	r.HandleFunc(http.MethodPatch, "/movements/{movementId}", item.ServeHTTP)
	r.HandleFunc(http.MethodDelete, "/movements/{movementId}", item.ServeHTTP)
	return e
}

func cuerpoMov(tipo, importe, categoria, descripcion, momento string) string {
	return `{"type":"` + tipo + `","amount":"` + importe + `","currency":"MXN","categoryId":"` + categoria +
		`","description":"` + descripcion + `","occurredAt":"` + momento + `"}`
}

func TestRouterMovimientosE027aE031(t *testing.T) {
	libro := nuevoLibroMayor("UTC")
	e := entornoMovimientos(t, libro)
	a, b := e.tokenA(), e.tokenB()
	ingreso := cuerpoMov("income", "5000.00", "ingreso", "Nomina", "2026-11-03T10:00:00Z")
	gasto := cuerpoMov("expense", "1234.56", "comida", "Super", "2026-11-04T10:00:00Z")

	t.Run("autenticacion", func(t *testing.T) {
		e.exigirSinCredencial(t, "GET", "/movements", "")
		e.exigirSinCredencial(t, "POST", "/movements", gasto)
		e.exigirSinCredencial(t, "GET", "/movements/x", "")
		e.exigirSinCredencial(t, "PATCH", "/movements/x", `{"description":"x"}`)
		e.exigirSinCredencial(t, "DELETE", "/movements/x", "")
	})

	var idIngreso, idGasto string
	t.Run("E028_alta_validacion_y_replay", func(t *testing.T) {
		e.llamar("POST", "/movements", a, gasto, nil).exigirError(t, 400, "INVALID_REQUEST")
		e.llamar("POST", "/movements", a, strings.Replace(gasto, `"1234.56"`, `1234.56`, 1), idem("idem-mov-0000000000001")).exigirCodigo(t, 400)
		e.llamar("POST", "/movements", a, strings.Replace(gasto, `"1234.56"`, `"1234.5"`, 1), idem("idem-mov-0000000000001")).exigirCodigo(t, 400)
		e.llamar("POST", "/movements", a, strings.Replace(gasto, `"1234.56"`, `"0.00"`, 1), idem("idem-mov-0000000000001")).exigirCodigo(t, 422)
		e.llamar("POST", "/movements", a, strings.Replace(gasto, `"MXN"`, `"USD"`, 1), idem("idem-mov-0000000000001")).exigirCodigo(t, 422)
		e.llamar("POST", "/movements", a, strings.Replace(gasto, `"expense"`, `"gift"`, 1), idem("idem-mov-0000000000001")).exigirCodigo(t, 422)
		if libro.numeroMovimientos(liUsuario) != 0 {
			t.Fatal("las solicitudes inválidas no pueden escribir")
		}
		r := e.llamar("POST", "/movements", a, ingreso, idem("idem-mov-0000000000002"))
		r.exigirCodigo(t, 201)
		idIngreso = cadena(t, "E028", r.objeto(t), "id")
		r = e.llamar("POST", "/movements", a, gasto, idem("idem-mov-0000000000003"))
		r.exigirCodigo(t, 201)
		o := r.objeto(t)
		idGasto = cadena(t, "E028", o, "id")
		exigirClaves(t, "E028", o, "id", "type", "amount", "currency", "categoryId", "description", "occurredAt", "version", "contributionId", "recurringPaymentId")
		exigirWire(t, "E028.amount", cadena(t, "E028", o, "amount"), "1234.56")
		if r.Header().Get("Location") != "/api/v1/movements/"+idGasto || o["version"].(float64) != 1 {
			t.Fatalf("Location/version inesperados: %q %v", r.Header().Get("Location"), o["version"])
		}
		rp := e.llamar("POST", "/movements", a, gasto, idem("idem-mov-0000000000003"))
		rp.exigirCodigo(t, 201)
		if rp.Header().Get("X-Idempotent-Replay") != "true" || rp.Body.String() != r.Body.String() || libro.numeroMovimientos(liUsuario) != 2 {
			t.Fatal("el replay no debe duplicar el movimiento")
		}
		e.llamar("POST", "/movements", a, cuerpoMov("expense", "9.99", "comida", "Otro", "2026-11-04T10:00:00Z"), idem("idem-mov-0000000000003")).exigirError(t, 409, "CONFLICT")
		if libro.numeroMovimientos(liUsuario) != 2 {
			t.Fatal("un conflicto de idempotencia no escribe")
		}
	})
	t.Run("E026_y_E050_reflejan_el_alta_exacta", func(t *testing.T) {
		s := e.llamar("GET", "/financial-summary?period=2026-11", a, "", nil).objeto(t)
		exigirWire(t, "E026.income", cadena(t, "E026", s, "income"), "5000.00")
		exigirWire(t, "E026.expenses", cadena(t, "E026", s, "expenses"), "1234.56")
		exigirWire(t, "E026.net", cadena(t, "E026", s, "net"), "3765.44")
		sb := e.llamar("GET", "/financial-summary?period=2026-11", b, "", nil).objeto(t)
		exigirWire(t, "E026.B.income", cadena(t, "E026", sb, "income"), "0.00")
	})
	t.Run("E029_lectura_y_aislamiento", func(t *testing.T) {
		r := e.llamar("GET", "/movements/"+idGasto, a, "", nil)
		r.exigirCodigo(t, 200)
		o := r.objeto(t)
		exigirWire(t, "E029.description", cadena(t, "E029", o, "description"), "Super")
		exigirWire(t, "E029.occurredAt", cadena(t, "E029", o, "occurredAt"), "2026-11-04T10:00:00.000Z")
		if r.Header().Get("ETag") != `"v1"` {
			t.Fatalf("ETag inesperado: %q", r.Header().Get("ETag"))
		}
		e.llamar("GET", "/movements/"+idGasto, b, "", nil).exigirError(t, 404, "NOT_FOUND")
		e.llamar("GET", "/movements/018f90ef-08e5-7a68-b09d-ffffffffffff", a, "", nil).exigirError(t, 404, "NOT_FOUND")
	})
	t.Run("E030_modificacion_parcial_y_precondiciones", func(t *testing.T) {
		e.llamar("PATCH", "/movements/"+idGasto, a, `{"description":"Super Pro"}`, nil).exigirError(t, 428, "PRECONDITION_REQUIRED")
		e.llamar("PATCH", "/movements/"+idGasto, a, `{"description":"Super Pro"}`, map[string]string{"If-Match": `"v9"`}).exigirError(t, 412, "VERSION_CONFLICT")
		e.llamar("PATCH", "/movements/"+idGasto, b, `{"description":"Hack"}`, map[string]string{"If-Match": `"v1"`}).exigirError(t, 404, "NOT_FOUND")
		e.llamar("PATCH", "/movements/"+idGasto, a, `{"amount":"1.00"}`, map[string]string{"If-Match": `"v1"`}).exigirCodigo(t, 400)
		r := e.llamar("PATCH", "/movements/"+idGasto, a, `{"description":"Super Pro","categoryId":"servicios"}`, map[string]string{"If-Match": `"v1"`})
		r.exigirCodigo(t, 200)
		o := r.objeto(t)
		exigirWire(t, "E030.description", cadena(t, "E030", o, "description"), "Super Pro")
		exigirWire(t, "E030.categoryId", cadena(t, "E030", o, "categoryId"), "servicios")
		exigirWire(t, "E030.amount.no_modificado", cadena(t, "E030", o, "amount"), "1234.56")
		exigirWire(t, "E030.occurredAt.no_modificado", cadena(t, "E030", o, "occurredAt"), "2026-11-04T10:00:00.000Z")
		if o["version"].(float64) != 2 || r.Header().Get("ETag") != `"v2"` {
			t.Fatalf("la versión debe avanzar a 2: %v %q", o["version"], r.Header().Get("ETag"))
		}
		// El mismo If-Match ya es obsoleto y el estado persistido es el nuevo.
		e.llamar("PATCH", "/movements/"+idGasto, a, `{"description":"Otra"}`, map[string]string{"If-Match": `"v1"`}).exigirError(t, 412, "VERSION_CONFLICT")
		g := e.llamar("GET", "/movements/"+idGasto, a, "", nil).objeto(t)
		exigirWire(t, "E029.tras_E030", cadena(t, "E029", g, "description"), "Super Pro")
	})
	t.Run("E027_paginacion_filtros_y_aislamiento", func(t *testing.T) {
		for i, d := range []string{"05", "06", "07"} {
			e.llamar("POST", "/movements", a, cuerpoMov("expense", "10.00", "otros", "Extra "+d, "2026-11-"+d+"T10:00:00Z"), idem(fmt.Sprintf("idem-mov-extra-%09d", i))).exigirCodigo(t, 201)
		}
		e.llamar("POST", "/movements", b, cuerpoMov("income", "1.00", "ingreso", "De B", "2026-11-05T10:00:00Z"), idem("idem-mov-b-000000000001")).exigirCodigo(t, 201)
		p1 := e.llamar("GET", "/movements?limit=2", a, "", nil)
		p1.exigirCodigo(t, 200)
		o1 := p1.objeto(t)
		cursor, _ := o1["nextCursor"].(string)
		if len(o1["items"].([]any)) != 2 || cursor == "" {
			t.Fatalf("primera página inválida: %v", o1)
		}
		vistos := map[string]bool{}
		recoger := func(o map[string]any) {
			for _, it := range o["items"].([]any) {
				id := it.(map[string]any)["id"].(string)
				if vistos[id] {
					t.Fatalf("duplicado entre páginas: %s", id)
				}
				vistos[id] = true
			}
		}
		recoger(o1)
		for cursor != "" {
			p := e.llamar("GET", "/movements?limit=2&cursor="+url.QueryEscape(cursor), a, "", nil)
			p.exigirCodigo(t, 200)
			o := p.objeto(t)
			recoger(o)
			cursor, _ = o["nextCursor"].(string)
		}
		if len(vistos) != 5 {
			t.Fatalf("A tiene 5 movimientos vigentes y se recorrieron %d", len(vistos))
		}
		e.llamar("GET", "/movements?limit=2&cursor=manipulado-xx", a, "", nil).exigirError(t, 400, "INVALID_REQUEST")
		e.llamar("GET", "/movements?limit=0", a, "", nil).exigirCodigo(t, 400)
		e.llamar("GET", "/movements?type=gift", a, "", nil).exigirCodigo(t, 400)
		ingresos := e.llamar("GET", "/movements?type=income", a, "", nil).objeto(t)["items"].([]any)
		if len(ingresos) != 1 || ingresos[0].(map[string]any)["id"] != idIngreso {
			t.Fatalf("filtro type=income: %v", ingresos)
		}
		// Un cursor emitido con un filtro no sirve con otro.
		pf := e.llamar("GET", "/movements?limit=1&type=expense", a, "", nil).objeto(t)
		cf, _ := pf["nextCursor"].(string)
		e.llamar("GET", "/movements?limit=1&type=income&cursor="+url.QueryEscape(cf), a, "", nil).exigirError(t, 400, "INVALID_REQUEST")
		// Un cursor de A no sirve a B.
		e.llamar("GET", "/movements?limit=1&type=expense&cursor="+url.QueryEscape(cf), b, "", nil).exigirError(t, 400, "INVALID_REQUEST")
		if n := len(e.llamar("GET", "/movements", b, "", nil).objeto(t)["items"].([]any)); n != 1 {
			t.Fatalf("B sólo ve su movimiento: %d", n)
		}
	})
	t.Run("E031_eliminacion_idempotente_y_efecto_en_E026", func(t *testing.T) {
		e.llamar("DELETE", "/movements/"+idGasto, b, "", nil).exigirError(t, 404, "NOT_FOUND")
		r := e.llamar("DELETE", "/movements/"+idGasto, a, "", nil)
		r.exigirCodigo(t, 204)
		if r.Body.Len() != 0 {
			t.Fatal("204 sin cuerpo")
		}
		e.llamar("GET", "/movements/"+idGasto, a, "", nil).exigirError(t, 404, "NOT_FOUND")
		e.llamar("DELETE", "/movements/"+idGasto, a, "", nil).exigirCodigo(t, 204)
		e.llamar("GET", "/movements/"+idIngreso, a, "", nil).exigirCodigo(t, 200)
		s := e.llamar("GET", "/financial-summary?period=2026-11", a, "", nil).objeto(t)
		exigirWire(t, "E026.expenses.sin_el_eliminado", cadena(t, "E026", s, "expenses"), "30.00")
		exigirWire(t, "E026.income.intacto", cadena(t, "E026", s, "income"), "5000.00")
		if n := len(e.llamar("GET", "/movements?limit=100", a, "", nil).objeto(t)["items"].([]any)); n != 4 {
			t.Fatalf("el eliminado no se lista: %d", n)
		}
	})
	t.Run("E031_movimiento_ligado_a_aportacion_409", func(t *testing.T) {
		libro.sembrarMeta(liUsuario, metaLibro{ID: liMetaA, Name: "Viaje", TargetCents: 100000, Currency: "MXN", TargetDate: "2026-12-31", Status: "active", Version: 1})
		e.llamar("POST", "/goal-contributions", a, cuerpoAportacion("40.00", [2]string{liMetaA, "40.00"}), idem("idem-aportacion-mov-001")).exigirCodigo(t, 201)
		var ligado string
		for _, m := range libro.movimientosDe(liUsuario) {
			if m.ContributionID != "" {
				ligado = m.ID
			}
		}
		if ligado == "" {
			t.Fatal("E044 debe crear el movimiento ligado")
		}
		e.llamar("DELETE", "/movements/"+ligado, a, "", nil).exigirError(t, 409, "CONFLICT")
		e.llamar("GET", "/movements/"+ligado, a, "", nil).exigirCodigo(t, 200)
	})
}
