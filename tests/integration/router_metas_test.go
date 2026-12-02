package integration_test

// Integración HTTP nivel 1 de E038-E041 (metas) sobre el Router real. El almacén `metasHTTP`
// implementa appGoals.Store sobre el MISMO libroMayor que usan las aportaciones (E044/E047) y el
// borrado (E042): una meta creada por E039 recibe aportaciones por E044 y sus efectos se ven en
// E040/E038/E041/E042/E051. No es DynamoDB: reproduce las reglas documentadas del puerto
// (idempotencia por titular, CAS por versión, tombstone, sin Scan).

import (
	"context"
	"net/http"
	"net/url"
	"sort"
	"strings"
	"testing"
	"time"

	appGoals "github.com/nexumpr/Nexum-Backend/internal/application/goals"
	domainGoal "github.com/nexumpr/Nexum-Backend/internal/domain/goal"
	"github.com/nexumpr/Nexum-Backend/internal/domain/money"
	nexumhttp "github.com/nexumpr/Nexum-Backend/internal/transport/http"
)

type metasHTTP struct {
	libro *libroMayor
	idem  map[string]appGoals.IdempotencyRecord
}

func nuevasMetasHTTP(libro *libroMayor) *metasHTTP {
	return &metasHTTP{libro: libro, idem: map[string]appGoals.IdempotencyRecord{}}
}

func metaADominio(userID string, m *metaLibro) *domainGoal.Goal {
	fecha, _ := time.Parse(domainGoal.DateLayout, m.TargetDate)
	return &domainGoal.Goal{
		ID: m.ID, UserID: userID, Name: m.Name,
		TargetAmount: money.MustNew(m.TargetCents, "MXN"),
		SavedAmount:  money.MustNew(m.SavedCents, "MXN"),
		OpeningSaved: money.MustNew(m.OpeningCents, "MXN"),
		TargetDate:   fecha, Status: domainGoal.Status(m.Status), Deleted: m.Deleted,
		ActiveContributions: m.ActiveContributions, Version: m.Version,
		CreatedAt: liAhora, UpdatedAt: liAhora,
	}
}

func (s *metasHTTP) LoadIdempotency(_ context.Context, userID, op, clave string) (*appGoals.IdempotencyRecord, error) {
	s.libro.mu.Lock()
	defer s.libro.mu.Unlock()
	r, ok := s.idem[userID+"|"+op+"|"+clave]
	if !ok {
		return nil, nil
	}
	return &r, nil
}

func (s *metasHTTP) CreateGoal(_ context.Context, w appGoals.CreateWrite) (*appGoals.StoredResponse, error) {
	s.libro.mu.Lock()
	defer s.libro.mu.Unlock()
	g := w.Goal
	k := g.UserID + "|" + w.Operation + "|" + w.IdempotencyKey
	if r, ok := s.idem[k]; ok {
		if r.PayloadHash != w.PayloadHash {
			return nil, appGoals.ErrConflict
		}
		return &appGoals.StoredResponse{Status: r.HTTPStatus, Body: r.ResponseBody, Location: r.Location, ResourceID: r.ResourceID, Replayed: true}, nil
	}
	if s.libro.metas[g.UserID] == nil {
		s.libro.metas[g.UserID] = map[string]*metaLibro{}
	}
	s.libro.metas[g.UserID][g.ID] = &metaLibro{
		ID: g.ID, Name: g.Name, TargetCents: g.TargetAmount.Amount(), SavedCents: g.SavedAmount.Amount(),
		OpeningCents: g.OpeningSaved.Amount(), Currency: "MXN", TargetDate: g.TargetDate.Format(domainGoal.DateLayout),
		Status: string(g.Status), Version: g.Version,
	}
	s.idem[k] = appGoals.IdempotencyRecord{
		PayloadHash: w.PayloadHash, Status: "completed", HTTPStatus: http.StatusCreated,
		ResponseBody: w.ResponseBody, ResourceID: g.ID, Location: w.Location, ExpiresAt: w.Now.Add(w.TTL),
	}
	return &appGoals.StoredResponse{Status: http.StatusCreated, Body: w.ResponseBody, Location: w.Location, ResourceID: g.ID}, nil
}

func (s *metasHTTP) LoadGoal(_ context.Context, userID, id string) (*domainGoal.Goal, error) {
	s.libro.mu.Lock()
	defer s.libro.mu.Unlock()
	m, ok := s.libro.metas[userID][id]
	if !ok {
		return nil, nil
	}
	return metaADominio(userID, m), nil
}

func (s *metasHTTP) ListUserGoals(_ context.Context, q appGoals.ListStoreQuery) ([]appGoals.GoalRow, string, error) {
	s.libro.mu.Lock()
	defer s.libro.mu.Unlock()
	var ids []string
	for id, m := range s.libro.metas[q.UserID] {
		if m.Deleted || (q.HasStatus && domainGoal.Status(m.Status) != q.Status) {
			continue
		}
		if q.StartSK != "" && "GOAL#"+id <= q.StartSK {
			continue
		}
		ids = append(ids, id)
	}
	sort.Strings(ids)
	var filas []appGoals.GoalRow
	next := ""
	for i, id := range ids {
		if i == q.Limit {
			next = filas[len(filas)-1].SortKey
			break
		}
		filas = append(filas, appGoals.GoalRow{Goal: *metaADominio(q.UserID, s.libro.metas[q.UserID][id]), SortKey: "GOAL#" + id})
	}
	return filas, next, nil
}

func (s *metasHTTP) AggregateUserGoals(_ context.Context, userID string) (appGoals.Totals, error) {
	s.libro.mu.Lock()
	defer s.libro.mu.Unlock()
	var n int
	var saved int64
	for _, m := range s.libro.metas[userID] {
		if !m.Deleted && m.Status == "active" {
			n++
			saved += m.SavedCents
		}
	}
	return appGoals.Totals{ActiveCount: n, Saved: money.MustNew(saved, "MXN")}, nil
}

func (s *metasHTTP) UpdateGoal(_ context.Context, w appGoals.UpdateWrite) (*domainGoal.Goal, error) {
	s.libro.mu.Lock()
	defer s.libro.mu.Unlock()
	m, ok := s.libro.metas[w.UserID][w.GoalID]
	if !ok || m.Deleted {
		return nil, appGoals.ErrNotFound
	}
	if m.Version != w.ExpectedVersion {
		return nil, appGoals.ErrVersionConflict
	}
	siguiente, err := w.Patch.Apply(*metaADominio(w.UserID, m), w.Now)
	if err != nil {
		return nil, appGoals.ErrTargetBelowSaved
	}
	m.Name, m.TargetCents, m.Version = siguiente.Name, siguiente.TargetAmount.Amount(), siguiente.Version
	m.TargetDate, m.Status = siguiente.TargetDate.Format(domainGoal.DateLayout), string(siguiente.Status)
	s.libro.escriturasMeta++
	return metaADominio(w.UserID, m), nil
}

func (s *metasHTTP) DeleteGoal(ctx context.Context, w appGoals.DeleteWrite) error {
	return metasDelLibro{libro: s.libro}.DeleteGoal(ctx, w)
}

// entornoMetas añade E038-E041 al entorno de la Oleada 3 (E042 ya montado), con el mismo libro.
func entornoMetas(t *testing.T, libro *libroMayor) *entornoHTTP {
	t.Helper()
	e := entornoOleada3(t, libro)
	servicio := appGoals.NewService(nuevasMetasHTTP(libro)).
		WithClock(func() time.Time { return liAhora }).
		WithCursorSecret([]byte(liClaveCursor)).
		WithIDGenerator(secuenciaIDs("018f90ef-08e5-7a68-b09e-"))
	r, tk, se, lg := e.router, e.tokens, e.sesiones, e.logger
	r.HandleFunc(http.MethodGet, "/goals", nexumhttp.NewGoalsListHandler(servicio, tk, se, nil, lg).ServeHTTP)
	r.HandleFunc(http.MethodPost, "/goals", nexumhttp.NewGoalsCreateHandler(servicio, tk, se, nil, lg).ServeHTTP)
	r.HandleFunc(http.MethodGet, "/goals/{goalId}", nexumhttp.NewGoalGetHandler(servicio, tk, se, nil, lg).ServeHTTP)
	r.HandleFunc(http.MethodPatch, "/goals/{goalId}", nexumhttp.NewGoalPatchHandler(servicio, tk, se, nil, lg).ServeHTTP)
	return e
}

const cuerpoMeta = `{"name":"Laptop","targetAmount":"1000.00","currency":"MXN","targetDate":"2027-03-31","initialSavedAmount":"100.00"}`

func TestRouterMetasE038aE041ConAportacionesYEliminacion(t *testing.T) {
	libro := nuevoLibroMayor("UTC")
	e := entornoMetas(t, libro)
	a, b := e.tokenA(), e.tokenB()

	t.Run("autenticacion", func(t *testing.T) {
		e.exigirSinCredencial(t, "GET", "/goals", "")
		e.exigirSinCredencial(t, "POST", "/goals", cuerpoMeta)
		e.exigirSinCredencial(t, "GET", "/goals/"+liMetaA, "")
		e.exigirSinCredencial(t, "PATCH", "/goals/"+liMetaA, `{"name":"x"}`)
	})

	var id string
	t.Run("E039_creacion_replay_y_conflicto", func(t *testing.T) {
		e.llamar("POST", "/goals", a, cuerpoMeta, nil).exigirError(t, 400, "INVALID_REQUEST")
		e.llamar("POST", "/goals", a, strings.Replace(cuerpoMeta, `"MXN"`, `"USD"`, 1), idem("idem-meta-00000000001")).exigirError(t, 400, "INVALID_REQUEST")
		e.llamar("POST", "/goals", a, strings.Replace(cuerpoMeta, `"1000.00"`, `1000.00`, 1), idem("idem-meta-00000000001")).exigirCodigo(t, 400)
		e.llamar("POST", "/goals", a, strings.Replace(cuerpoMeta, `"1000.00"`, `"0.00"`, 1), idem("idem-meta-00000000001")).exigirCodigo(t, 422)
		if len(libro.metas[liUsuario]) != 0 {
			t.Fatal("las solicitudes inválidas no pueden escribir")
		}
		r := e.llamar("POST", "/goals", a, cuerpoMeta, idem("idem-meta-00000000002"))
		r.exigirCodigo(t, 201)
		o := r.objeto(t)
		id = cadena(t, "E039", o, "id")
		exigirWire(t, "E039.targetAmount", cadena(t, "E039", o, "targetAmount"), "1000.00")
		exigirWire(t, "E039.savedAmount", cadena(t, "E039", o, "savedAmount"), "100.00")
		exigirWire(t, "E039.openingSaved", cadena(t, "E039", o, "openingSaved"), "100.00")
		exigirWire(t, "E039.status", cadena(t, "E039", o, "status"), "active")
		if r.Header().Get("Location") != "/api/v1/goals/"+id {
			t.Fatalf("Location inesperado: %q", r.Header().Get("Location"))
		}
		rp := e.llamar("POST", "/goals", a, cuerpoMeta, idem("idem-meta-00000000002"))
		rp.exigirCodigo(t, 201)
		if rp.Header().Get("X-Idempotent-Replay") != "true" || rp.Body.String() != r.Body.String() || len(libro.metas[liUsuario]) != 1 {
			t.Fatal("el replay debe repetir la respuesta sin crear otra meta")
		}
		e.llamar("POST", "/goals", a, strings.Replace(cuerpoMeta, "Laptop", "Otra", 1), idem("idem-meta-00000000002")).exigirError(t, 409, "CONFLICT")
	})
	t.Run("E040_lectura_y_aislamiento", func(t *testing.T) {
		r := e.llamar("GET", "/goals/"+id, a, "", nil)
		r.exigirCodigo(t, 200)
		o := r.objeto(t)
		exigirClaves(t, "E040", o, "id", "name", "targetAmount", "savedAmount", "currency", "targetDate", "status", "version", "openingSaved")
		exigirWire(t, "E040.name", cadena(t, "E040", o, "name"), "Laptop")
		exigirWire(t, "E040.targetDate", cadena(t, "E040", o, "targetDate"), "2027-03-31")
		if r.Header().Get("ETag") != `"v1"` {
			t.Fatalf("ETag inesperado: %q", r.Header().Get("ETag"))
		}
		e.llamar("GET", "/goals/"+id, b, "", nil).exigirError(t, 404, "NOT_FOUND")
		e.llamar("GET", "/goals/018f90ef-08e5-7a68-b09e-ffffffffffff", a, "", nil).exigirError(t, 404, "NOT_FOUND")
	})
	t.Run("E044_aporta_y_E040_refleja_el_ahorro", func(t *testing.T) {
		e.llamar("POST", "/goal-contributions", a, cuerpoAportacion("250.50", [2]string{id, "250.50"}), idem("idem-aportacion-meta-01")).exigirCodigo(t, 201)
		o := e.llamar("GET", "/goals/"+id, a, "", nil).objeto(t)
		exigirWire(t, "E040.savedAmount.tras_aportar", cadena(t, "E040", o, "savedAmount"), "350.50")
		exigirWire(t, "E040.openingSaved.intacto", cadena(t, "E040", o, "openingSaved"), "100.00")
	})
	t.Run("E041_actualizacion_precondiciones_y_campos", func(t *testing.T) {
		e.llamar("PATCH", "/goals/"+id, a, `{"name":"Laptop Pro"}`, nil).exigirError(t, 428, "PRECONDITION_REQUIRED")
		e.llamar("PATCH", "/goals/"+id, a, `{"name":"Laptop Pro"}`, map[string]string{"If-Match": `W/"v2"`}).exigirError(t, 412, "VERSION_CONFLICT")
		// Versión actual: v2 tras el cambio de ahorro? Las aportaciones no cambian la versión de E040 en el libro (v1).
		antes := e.llamar("GET", "/goals/"+id, a, "", nil)
		etag := antes.Header().Get("ETag")
		e.llamar("PATCH", "/goals/"+id, a, `{"name":"Laptop Pro"}`, map[string]string{"If-Match": `"v99"`}).exigirError(t, 412, "VERSION_CONFLICT")
		e.llamar("PATCH", "/goals/"+id, b, `{"name":"Hack"}`, map[string]string{"If-Match": etag}).exigirError(t, 404, "NOT_FOUND")
		// El objetivo no puede quedar bajo el ahorro acumulado (350.50).
		e.llamar("PATCH", "/goals/"+id, a, `{"targetAmount":"350.49"}`, map[string]string{"If-Match": etag}).exigirCodigo(t, 422)
		r := e.llamar("PATCH", "/goals/"+id, a, `{"name":"Laptop Pro","targetAmount":"1200.00"}`, map[string]string{"If-Match": etag})
		r.exigirCodigo(t, 200)
		o := r.objeto(t)
		exigirWire(t, "E041.name", cadena(t, "E041", o, "name"), "Laptop Pro")
		exigirWire(t, "E041.targetAmount", cadena(t, "E041", o, "targetAmount"), "1200.00")
		exigirWire(t, "E041.targetDate.no_modificada", cadena(t, "E041", o, "targetDate"), "2027-03-31")
		exigirWire(t, "E041.savedAmount.no_modificado", cadena(t, "E041", o, "savedAmount"), "350.50")
		if r.Header().Get("ETag") == etag {
			t.Fatal("el ETag debe cambiar tras modificar")
		}
		// El mismo If-Match ya está obsoleto.
		e.llamar("PATCH", "/goals/"+id, a, `{"name":"Otra"}`, map[string]string{"If-Match": etag}).exigirError(t, 412, "VERSION_CONFLICT")
	})
	t.Run("E038_listado_paginado_con_totales", func(t *testing.T) {
		e.llamar("POST", "/goals", a, strings.Replace(cuerpoMeta, "Laptop", "Bici", 1), idem("idem-meta-00000000003")).exigirCodigo(t, 201)
		e.llamar("POST", "/goals", a, strings.Replace(cuerpoMeta, "Laptop", "Viaje", 1), idem("idem-meta-00000000004")).exigirCodigo(t, 201)
		e.llamar("POST", "/goals", b, strings.Replace(cuerpoMeta, "Laptop", "DeB", 1), idem("idem-meta-b-0000000001")).exigirCodigo(t, 201)
		p1 := e.llamar("GET", "/goals?limit=2", a, "", nil)
		p1.exigirCodigo(t, 200)
		o1 := p1.objeto(t)
		cursor, _ := o1["nextCursor"].(string)
		if len(o1["items"].([]any)) != 2 || cursor == "" {
			t.Fatalf("primera página inválida: %v", o1)
		}
		totales := o1["totals"].(map[string]any)
		if totales["activeCount"].(float64) != 3 {
			t.Fatalf("totales deben abarcar toda la colección de A (3): %v", totales)
		}
		exigirWire(t, "E038.totals.saved", totales["saved"].(string), "550.50")
		p2 := e.llamar("GET", "/goals?limit=2&cursor="+url.QueryEscape(cursor), a, "", nil)
		p2.exigirCodigo(t, 200)
		o2 := p2.objeto(t)
		vistos := map[string]bool{}
		for _, it := range append(o1["items"].([]any), o2["items"].([]any)...) {
			gid := it.(map[string]any)["id"].(string)
			if vistos[gid] {
				t.Fatalf("duplicado entre páginas: %s", gid)
			}
			vistos[gid] = true
		}
		if len(vistos) != 3 || len(o2["items"].([]any)) != 1 {
			t.Fatalf("A debe ver exactamente sus 3 metas: %v", vistos)
		}
		e.llamar("GET", "/goals?limit=2&cursor="+url.QueryEscape(cursor), b, "", nil).exigirError(t, 400, "INVALID_REQUEST")
		e.llamar("GET", "/goals?status=desconocido", a, "", nil).exigirError(t, 400, "INVALID_REQUEST")
		if n := len(e.llamar("GET", "/goals?status=archived", a, "", nil).objeto(t)["items"].([]any)); n != 0 {
			t.Fatalf("filtro por estado: %d", n)
		}
		if n := len(e.llamar("GET", "/goals", b, "", nil).objeto(t)["items"].([]any)); n != 1 {
			t.Fatalf("B sólo ve su meta: %d", n)
		}
	})
	t.Run("E042_con_aportacion_vigente_409_y_sin_ella_204_y_E038_la_excluye", func(t *testing.T) {
		e.llamar("DELETE", "/goals/"+id, a, "", nil).exigirError(t, 409, "CONFLICT")
		lista := e.llamar("GET", "/goals", a, "", nil).objeto(t)
		var otra string
		for _, it := range lista["items"].([]any) {
			if g := it.(map[string]any); g["id"] != id {
				otra = g["id"].(string)
			}
		}
		e.llamar("DELETE", "/goals/"+otra, a, "", nil).exigirCodigo(t, 204)
		e.llamar("GET", "/goals/"+otra, a, "", nil).exigirError(t, 404, "NOT_FOUND")
		if n := len(e.llamar("GET", "/goals", a, "", nil).objeto(t)["items"].([]any)); n != 2 {
			t.Fatalf("la meta eliminada no debe listarse: %d", n)
		}
		e.llamar("GET", "/goals/"+id, a, "", nil).exigirCodigo(t, 200)
	})
}
