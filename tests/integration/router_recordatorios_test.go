package integration_test

// Integración HTTP nivel 1 de E064-E067 (recordatorios) sobre el Router real, servicio real y un
// almacén con estado que reproduce el puerto reminders.Store (idempotencia por titular, CAS por
// versión, tombstone, orden por clave, sin Scan). No es DynamoDB.

import (
	"context"
	"fmt"
	"net/http"
	"net/url"
	"sort"
	"sync"
	"testing"
	"time"

	appReminders "github.com/nexumpr/Nexum-Backend/internal/application/reminders"
	nexumhttp "github.com/nexumpr/Nexum-Backend/internal/transport/http"
)

type recordatoriosStore struct {
	mu    sync.Mutex
	datos map[string]map[string]*appReminders.Reminder
	idem  map[string]appReminders.IdempotencyRecord
}

func (s *recordatoriosStore) List(_ context.Context, q appReminders.ListQuery) (*appReminders.ListResult, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	var ids []string
	for id, r := range s.datos[q.UserID] {
		if r.Deleted || (q.Active != nil && r.Active != *q.Active) {
			continue
		}
		if q.After != nil && "REMINDER#"+id <= q.After.SK {
			continue
		}
		ids = append(ids, id)
	}
	sort.Strings(ids)
	res := &appReminders.ListResult{}
	for i, id := range ids {
		if i == q.Limit {
			res.NextKey = &appReminders.Key{PK: "USER#" + q.UserID, SK: "REMINDER#" + res.Items[len(res.Items)-1].ID}
			break
		}
		res.Items = append(res.Items, *s.datos[q.UserID][id])
	}
	return res, nil
}

func (s *recordatoriosStore) Get(_ context.Context, u, id string) (*appReminders.Reminder, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	r, ok := s.datos[u][id]
	if !ok {
		return nil, nil
	}
	c := *r
	return &c, nil
}

func (s *recordatoriosStore) FindIdempotency(_ context.Context, u, k string) (*appReminders.IdempotencyRecord, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	r, ok := s.idem[u+"|"+k]
	if !ok {
		return nil, nil
	}
	return &r, nil
}

func (s *recordatoriosStore) Create(_ context.Context, in appReminders.CreateInput) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	if _, ok := s.idem[in.UserID+"|"+in.KeyHash]; ok {
		return appReminders.ErrConflict
	}
	due, err := time.Parse(time.RFC3339, in.DueAt)
	if err != nil {
		return appReminders.ErrInvalidRequest
	}
	if s.datos[in.UserID] == nil {
		s.datos[in.UserID] = map[string]*appReminders.Reminder{}
	}
	s.datos[in.UserID][in.ID] = &appReminders.Reminder{ID: in.ID, Title: in.Title, DueAt: due, Timezone: in.Timezone, Active: true, Version: 1, Frequency: in.Frequency}
	s.idem[in.UserID+"|"+in.KeyHash] = appReminders.IdempotencyRecord{ReminderID: in.ID, PayloadHash: in.PayloadHash}
	return nil
}

func (s *recordatoriosStore) Update(_ context.Context, in appReminders.UpdateInput) (*appReminders.Reminder, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	r, ok := s.datos[in.UserID][in.ID]
	if !ok || r.Deleted {
		return nil, appReminders.ErrNotFound
	}
	if r.Version != in.ExpectedVersion {
		return nil, appReminders.ErrConflict
	}
	if in.Title != nil {
		r.Title = *in.Title
	}
	if in.DueAt != nil {
		due, err := time.Parse(time.RFC3339, *in.DueAt)
		if err != nil {
			return nil, appReminders.ErrInvalidRequest
		}
		r.DueAt = due
	}
	if in.Active != nil {
		r.Active = *in.Active
	}
	if in.Frequency.Set {
		r.Frequency = in.Frequency.Value
	}
	r.Version++
	c := *r
	return &c, nil
}

func (s *recordatoriosStore) Delete(_ context.Context, u, id string, v int64) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	r, ok := s.datos[u][id]
	if !ok {
		return appReminders.ErrNotFound
	}
	if r.Version != v {
		return appReminders.ErrConflict
	}
	r.Deleted, r.Active = true, false
	r.Version++
	return nil
}

func TestRouterRecordatoriosE064aE067(t *testing.T) {
	e := nuevoEntornoHTTP(t)
	almacen := &recordatoriosStore{datos: map[string]map[string]*appReminders.Reminder{}, idem: map[string]appReminders.IdempotencyRecord{}}
	var mu sync.Mutex
	n := 0
	servicio := appReminders.NewService(almacen, []byte(liClaveCursor)).
		WithClock(func() time.Time { return liAhora }).
		WithIDGenerator(func() (string, error) {
			mu.Lock()
			defer mu.Unlock()
			n++
			return fmt.Sprintf("018f90ef-08e5-7a68-b09b-%012d", n), nil
		})
	r, tk, se, lg := e.router, e.tokens, e.sesiones, e.logger
	r.HandleFunc(http.MethodGet, "/reminders", nexumhttp.NewRemindersListHandler(servicio, tk, se, nil, lg).ServeHTTP)
	r.HandleFunc(http.MethodPost, "/reminders", nexumhttp.NewRemindersCreateHandler(servicio, tk, se, nil, lg).ServeHTTP)
	r.HandleFunc(http.MethodPatch, "/reminders/{reminderId}", nexumhttp.NewRemindersPatchHandler(servicio, tk, se, nil, lg).ServeHTTP)
	r.HandleFunc(http.MethodDelete, "/reminders/{reminderId}", nexumhttp.NewRemindersDeleteHandler(servicio, tk, se, nil, lg).ServeHTTP)
	a, b := e.tokenA(), e.tokenB()
	cuerpo := func(titulo string) string {
		return `{"title":"` + titulo + `","dueAt":"2026-12-01T15:00:00Z","timezone":"America/Mexico_City","frequency":"monthly"}`
	}

	e.exigirSinCredencial(t, "GET", "/reminders", "")
	e.exigirSinCredencial(t, "POST", "/reminders", cuerpo("x"))
	e.exigirSinCredencial(t, "PATCH", "/reminders/x", `{"title":"x"}`)
	e.exigirSinCredencial(t, "DELETE", "/reminders/x", "")

	var id string
	t.Run("E065_alta_validacion_y_replay", func(t *testing.T) {
		e.llamar("POST", "/reminders", a, cuerpo("Pagar luz"), nil).exigirError(t, 400, "INVALID_REQUEST")
		e.llamar("POST", "/reminders", a, `{"title":"","dueAt":"2026-12-01T15:00:00Z","timezone":"America/Mexico_City"}`, idem("idem-recordatorio-00001")).exigirCodigo(t, 400)
		e.llamar("POST", "/reminders", a, `{"title":"x","dueAt":"ayer","timezone":"America/Mexico_City"}`, idem("idem-recordatorio-00001")).exigirCodigo(t, 400)
		e.llamar("POST", "/reminders", a, `{"title":"x","dueAt":"2026-12-01T15:00:00Z","timezone":"No/Existe"}`, idem("idem-recordatorio-00001")).exigirCodigo(t, 422)
		if len(almacen.datos[tokUsuarioA]) != 0 {
			t.Fatal("solicitudes inválidas no escriben")
		}
		res := e.llamar("POST", "/reminders", a, cuerpo("Pagar luz"), idem("idem-recordatorio-00001"))
		res.exigirCodigo(t, 201)
		o := res.objeto(t)
		id = cadena(t, "E065", o, "id")
		exigirWire(t, "E065.dueAt", cadena(t, "E065", o, "dueAt"), "2026-12-01T15:00:00Z")
		if o["active"] != true || o["version"].(float64) != 1 || o["frequency"] != "monthly" || res.Header().Get("Location") == "" {
			t.Fatalf("estado inicial inesperado: %v loc=%q", o, res.Header().Get("Location"))
		}
		rp := e.llamar("POST", "/reminders", a, cuerpo("Pagar luz"), idem("idem-recordatorio-00001"))
		if rp.Code != 200 && rp.Code != 201 {
			t.Fatalf("replay: %d", rp.Code)
		}
		if len(almacen.datos[tokUsuarioA]) != 1 {
			t.Fatal("el replay no crea otro recordatorio")
		}
		e.llamar("POST", "/reminders", a, cuerpo("Otro titulo"), idem("idem-recordatorio-00001")).exigirError(t, 409, "CONFLICT")
	})
	t.Run("E066_modificacion_parcial_y_precondiciones", func(t *testing.T) {
		e.llamar("PATCH", "/reminders/"+id, a, `{"title":"Luz CFE"}`, nil).exigirError(t, 428, "PRECONDITION_REQUIRED")
		e.llamar("PATCH", "/reminders/"+id, a, `{"title":"Luz CFE"}`, map[string]string{"If-Match": `"v9"`}).exigirError(t, 412, "VERSION_CONFLICT")
		e.llamar("PATCH", "/reminders/"+id, b, `{"title":"Hack"}`, map[string]string{"If-Match": `"v1"`}).exigirError(t, 404, "NOT_FOUND")
		res := e.llamar("PATCH", "/reminders/"+id, a, `{"title":"Luz CFE","active":false}`, map[string]string{"If-Match": `"v1"`})
		res.exigirCodigo(t, 200)
		o := res.objeto(t)
		exigirWire(t, "E066.title", cadena(t, "E066", o, "title"), "Luz CFE")
		exigirWire(t, "E066.dueAt.no_modificado", cadena(t, "E066", o, "dueAt"), "2026-12-01T15:00:00Z")
		exigirWire(t, "E066.timezone.no_modificada", cadena(t, "E066", o, "timezone"), "America/Mexico_City")
		if o["active"] != false || o["version"].(float64) != 2 || res.Header().Get("ETag") != `"v2"` {
			t.Fatalf("estado inesperado: %v", o)
		}
		e.llamar("PATCH", "/reminders/"+id, a, `{"title":"Otra"}`, map[string]string{"If-Match": `"v1"`}).exigirError(t, 412, "VERSION_CONFLICT")
	})
	t.Run("E064_listado_filtro_paginacion_y_aislamiento", func(t *testing.T) {
		for i, t2 := range []string{"Agua", "Gas"} {
			e.llamar("POST", "/reminders", a, cuerpo(t2), idem(fmt.Sprintf("idem-recordatorio-a%04d", i))).exigirCodigo(t, 201)
		}
		e.llamar("POST", "/reminders", b, cuerpo("De B"), idem("idem-recordatorio-b0001")).exigirCodigo(t, 201)
		p1 := e.llamar("GET", "/reminders?limit=2", a, "", nil)
		p1.exigirCodigo(t, 200)
		o1 := p1.objeto(t)
		cursor, _ := o1["nextCursor"].(string)
		if len(o1["items"].([]any)) != 2 || cursor == "" {
			t.Fatalf("página 1: %v", o1)
		}
		o2 := e.llamar("GET", "/reminders?limit=2&cursor="+url.QueryEscape(cursor), a, "", nil).objeto(t)
		vistos := map[string]bool{}
		for _, it := range append(o1["items"].([]any), o2["items"].([]any)...) {
			rid := it.(map[string]any)["id"].(string)
			if vistos[rid] {
				t.Fatalf("duplicado: %s", rid)
			}
			vistos[rid] = true
		}
		if len(vistos) != 3 {
			t.Fatalf("A tiene 3 recordatorios: %d", len(vistos))
		}
		if c := len(e.llamar("GET", "/reminders?active=true", a, "", nil).objeto(t)["items"].([]any)); c != 2 {
			t.Fatalf("activos: %d", c)
		}
		e.llamar("GET", "/reminders?limit=2&cursor="+url.QueryEscape(cursor), b, "", nil).exigirError(t, 400, "INVALID_REQUEST")
		e.llamar("GET", "/reminders?limit=2&active=true&cursor="+url.QueryEscape(cursor), a, "", nil).exigirError(t, 400, "INVALID_REQUEST")
		if c := len(e.llamar("GET", "/reminders", b, "", nil).objeto(t)["items"].([]any)); c != 1 {
			t.Fatalf("B ve sólo el suyo: %d", c)
		}
	})
	t.Run("E067_eliminacion_idempotente_y_resto_intacto", func(t *testing.T) {
		e.llamar("DELETE", "/reminders/"+id, b, "", nil).exigirError(t, 404, "NOT_FOUND")
		res := e.llamar("DELETE", "/reminders/"+id, a, "", nil)
		res.exigirCodigo(t, 204)
		if res.Body.Len() != 0 {
			t.Fatal("204 sin cuerpo")
		}
		e.llamar("DELETE", "/reminders/"+id, a, "", nil).exigirCodigo(t, 204)
		e.llamar("PATCH", "/reminders/"+id, a, `{"title":"Revivir"}`, map[string]string{"If-Match": `"v3"`}).exigirError(t, 404, "NOT_FOUND")
		if c := len(e.llamar("GET", "/reminders", a, "", nil).objeto(t)["items"].([]any)); c != 2 {
			t.Fatalf("el eliminado no se lista y los demás quedan: %d", c)
		}
		e.llamar("DELETE", "/reminders/018f90ef-08e5-7a68-b09b-ffffffffffff", a, "", nil).exigirError(t, 404, "NOT_FOUND")
	})
}
