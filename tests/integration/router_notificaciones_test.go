package integration_test

// Integración HTTP nivel 1 de E061-E063 (notificaciones) sobre el Router real, servicio real y el
// ReadAllWorker REAL de la aplicación procesando el trabajo asíncrono de E063 (aceptación 202 y
// después Ciclo del worker), contra un almacén con estado que reproduce el puerto WorkerStore
// (cola con lease/fence, cursor persistido, conteo de no leídas, partición por titular). No es
// DynamoDB; no hay FCM ni envíos.

import (
	"context"
	"fmt"
	"io"
	"log/slog"
	"net/http"
	"net/url"
	"sort"
	"sync"
	"testing"
	"time"

	appNotif "github.com/nexumpr/Nexum-Backend/internal/application/notifications"
	nexumhttp "github.com/nexumpr/Nexum-Backend/internal/transport/http"
)

type notificacionesStore struct {
	mu      sync.Mutex
	datos   map[string]map[string]*appNotif.Notification
	estados map[string]*appNotif.ReadAllState
	cola    map[string]*appNotif.ReadAllJob
}

func nuevoNotificacionesStore() *notificacionesStore {
	return &notificacionesStore{
		datos:   map[string]map[string]*appNotif.Notification{},
		estados: map[string]*appNotif.ReadAllState{},
		cola:    map[string]*appNotif.ReadAllJob{},
	}
}

func skNotif(n *appNotif.Notification) string {
	return n.CreatedAt.UTC().Format("2006-01-02T15:04:05.000000000Z") + "#" + n.ID
}

func (s *notificacionesStore) sembrar(u string, n appNotif.Notification) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.datos[u] == nil {
		s.datos[u] = map[string]*appNotif.Notification{}
	}
	c := n
	s.datos[u][n.ID] = &c
}

func (s *notificacionesStore) noLeidas(u string) int64 {
	var n int64
	for _, x := range s.datos[u] {
		if !x.IsRead {
			n++
		}
	}
	return n
}

// List ordena de la más reciente a la más antigua; After excluye lo ya entregado (SK menor).
func (s *notificacionesStore) List(_ context.Context, q appNotif.ListQuery) (*appNotif.ListResult, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	var items []*appNotif.Notification
	for _, n := range s.datos[q.UserID] {
		if q.IsRead != nil && n.IsRead != *q.IsRead {
			continue
		}
		if q.Type != "" && appNotif.CanonicalType(n.Type) != q.Type {
			continue
		}
		if q.After != nil && skNotif(n) >= q.After.SK {
			continue
		}
		items = append(items, n)
	}
	sort.Slice(items, func(i, j int) bool { return skNotif(items[i]) > skNotif(items[j]) })
	res := &appNotif.ListResult{}
	for i, n := range items {
		if i == q.Limit {
			res.NextKey = &appNotif.NotificationKey{PK: "USER#" + q.UserID, SK: skNotif(items[i-1])}
			break
		}
		res.Items = append(res.Items, *n)
	}
	return res, nil
}

func (s *notificacionesStore) CountUnread(_ context.Context, u string) (int64, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.noLeidas(u), nil
}

func (s *notificacionesStore) MarkRead(_ context.Context, u, id string, now time.Time) (*appNotif.Notification, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	n, ok := s.datos[u][id]
	if !ok {
		return nil, appNotif.ErrNotFound
	}
	if !n.IsRead {
		n.IsRead = true
		t := now
		n.ReadAt = &t
	}
	c := *n
	return &c, nil
}

func (s *notificacionesStore) BeginReadAll(_ context.Context, u, req string, now time.Time) (*appNotif.ReadAllState, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	k := u + "|" + req
	if e, ok := s.estados[k]; ok {
		c := *e
		return &c, nil
	}
	st := &appNotif.ReadAllState{RequestID: req, Status: appNotif.StatusPending, CreatedAt: now, InitialUnread: s.noLeidas(u)}
	s.estados[k] = st
	s.cola[k] = &appNotif.ReadAllJob{UserID: u, RequestID: req, CreatedAt: now}
	c := *st
	return &c, nil
}

func (s *notificacionesStore) LoadReadAll(_ context.Context, u, req string) (*appNotif.ReadAllState, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	st, ok := s.estados[u+"|"+req]
	if !ok {
		return nil, appNotif.ErrNotFound
	}
	c := *st
	return &c, nil
}

func (s *notificacionesStore) AdvanceReadAll(_ context.Context, u, owner string, next appNotif.ReadAllState) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	st, ok := s.estados[u+"|"+next.RequestID]
	if !ok || st.Status != appNotif.StatusPending || st.LeaseOwner != owner {
		return appNotif.ErrConflict
	}
	*st = next
	return nil
}

func (s *notificacionesStore) CompleteReadAll(_ context.Context, u, req, owner string, fence, processed int64, now time.Time) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	k := u + "|" + req
	st, ok := s.estados[k]
	if !ok || st.Status != appNotif.StatusPending || st.LeaseOwner != owner || st.Fence != fence {
		return appNotif.ErrConflict
	}
	st.Status, st.ProcessedCount = appNotif.StatusCompleted, processed
	t := now
	st.CompletedAt = &t
	delete(s.cola, k)
	return nil
}

func (s *notificacionesStore) DueReadAll(_ context.Context, now time.Time, limit int) ([]appNotif.ReadAllJob, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	var salida []appNotif.ReadAllJob
	for _, j := range s.cola {
		if j.LeaseUntil.IsZero() || !j.LeaseUntil.After(now) {
			salida = append(salida, *j)
		}
	}
	sort.Slice(salida, func(i, j int) bool { return salida[i].RequestID < salida[j].RequestID })
	if len(salida) > limit {
		salida = salida[:limit]
	}
	return salida, nil
}

func (s *notificacionesStore) ClaimReadAll(_ context.Context, job appNotif.ReadAllJob, owner string, now time.Time, lease time.Duration) (appNotif.ReadAllJob, bool, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	k := job.UserID + "|" + job.RequestID
	j, ok := s.cola[k]
	if !ok || (!j.LeaseUntil.IsZero() && j.LeaseUntil.After(now)) {
		return job, false, nil
	}
	j.LeaseOwner, j.LeaseUntil, j.Fence = owner, now.Add(lease), j.Fence+1
	if st, ok := s.estados[k]; ok {
		st.LeaseOwner, st.LeaseUntil, st.Fence = j.LeaseOwner, j.LeaseUntil, j.Fence
	}
	return *j, true, nil
}

func (s *notificacionesStore) ReleaseReadAll(_ context.Context, job appNotif.ReadAllJob, _ time.Time, retryAt time.Time) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	if j, ok := s.cola[job.UserID+"|"+job.RequestID]; ok {
		j.LeaseOwner, j.LeaseUntil, j.Attempts = "", retryAt, j.Attempts+1
	}
	return nil
}

func (s *notificacionesStore) FinishReadAll(_ context.Context, job appNotif.ReadAllJob, _ time.Time) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	delete(s.cola, job.UserID+"|"+job.RequestID)
	return nil
}

type capacidadFija int64

func (c capacidadFija) WorkersActivos(context.Context) (int64, error) { return int64(c), nil }

func TestRouterNotificacionesE061E062E063ConWorker(t *testing.T) {
	almacen := nuevoNotificacionesStore()
	tipos := []appNotif.Type{appNotif.TypeBudget, appNotif.TypeGoal, appNotif.TypeRecurring, appNotif.TypeStreak, appNotif.TypeSystem}
	for i := 0; i < 30; i++ {
		almacen.sembrar(tokUsuarioA, appNotif.Notification{
			ID: fmt.Sprintf("018f90ef-08e5-7a68-b098-%012d", i), Title: fmt.Sprintf("Aviso %02d", i), Message: "mensaje",
			Type: tipos[i%len(tipos)], CreatedAt: liAhora.Add(-time.Duration(i) * time.Hour), IsRead: i < 2,
		})
	}
	for i := 0; i < 3; i++ {
		almacen.sembrar(tokUsuarioB, appNotif.Notification{
			ID: fmt.Sprintf("018f90ef-08e5-7a68-b097-%012d", i), Title: "De B", Message: "m", Type: appNotif.TypeSystem,
			CreatedAt: liAhora.Add(-time.Duration(i) * time.Hour),
		})
	}
	e := nuevoEntornoHTTP(t)
	servicio := appNotif.NewService(almacen, []byte(liClaveCursor)).WithClock(func() time.Time { return liAhora }).
		WithIDGenerator(func() (string, error) { return "018f90ef-08e5-7a68-b096-000000000001", nil })
	clave := []byte(liClaveCursor)
	rutas := func(capacidad appNotif.CapacidadReadAll) {
		h := nexumhttp.NewNotificationsHandler(servicio, e.tokens, e.sesiones, nil, clave, e.logger)
		if capacidad != nil {
			h = h.ConCapacidadReadAll(capacidad)
		}
		e.router.HandleFunc(http.MethodGet, "/notifications", h.ServeHTTP)
		e.router.HandleFunc(http.MethodPatch, "/notifications/{notificationId}/read", h.ServeHTTP)
		e.router.HandleFunc(http.MethodPost, "/notifications/read-all", h.ServeHTTP)
	}
	rutas(nil)
	a, b := e.tokenA(), e.tokenB()
	e.exigirSinCredencial(t, "GET", "/notifications", "")
	e.exigirSinCredencial(t, "PATCH", "/notifications/x/read", "")
	e.exigirSinCredencial(t, "POST", "/notifications/read-all", "")

	t.Run("E061_listado_estructura_paginacion_filtros_y_contador", func(t *testing.T) {
		p1 := e.llamar("GET", "/notifications?limit=10", a, "", nil)
		p1.exigirCodigo(t, 200)
		o1 := p1.objeto(t)
		if o1["unreadCount"].(float64) != 28 || len(o1["items"].([]any)) != 10 {
			t.Fatalf("28 no leídas y 10 ítems esperados: %v", o1["unreadCount"])
		}
		primero := o1["items"].([]any)[0].(map[string]any)
		exigirClaves(t, "E061.item", primero, "id", "title", "message", "isRead", "createdAt")
		exigirWire(t, "E061.primero", primero["title"].(string), "Aviso 00")
		vistos := map[string]bool{}
		cursor, _ := o1["nextCursor"].(string)
		for _, it := range o1["items"].([]any) {
			vistos[it.(map[string]any)["id"].(string)] = true
		}
		for cursor != "" {
			o := e.llamar("GET", "/notifications?limit=10&cursor="+url.QueryEscape(cursor), a, "", nil).objeto(t)
			for _, it := range o["items"].([]any) {
				id := it.(map[string]any)["id"].(string)
				if vistos[id] {
					t.Fatalf("duplicado entre páginas: %s", id)
				}
				vistos[id] = true
			}
			cursor, _ = o["nextCursor"].(string)
		}
		if len(vistos) != 30 {
			t.Fatalf("A tiene 30 notificaciones: %d", len(vistos))
		}
		if n := len(e.llamar("GET", "/notifications?isRead=false&limit=100", a, "", nil).objeto(t)["items"].([]any)); n != 28 {
			t.Fatalf("isRead=false: %d", n)
		}
		if n := len(e.llamar("GET", "/notifications?type=budget&limit=100", a, "", nil).objeto(t)["items"].([]any)); n != 6 {
			t.Fatalf("type=budget: %d", n)
		}
		e.llamar("GET", "/notifications?type=otro", a, "", nil).exigirCodigo(t, 400)
		e.llamar("GET", "/notifications?limit=1000", a, "", nil).exigirCodigo(t, 400)
		e.llamar("GET", "/notifications?limit=10&cursor="+url.QueryEscape(cursor+"x"), a, "", nil).exigirCodigo(t, 400)
		ob := e.llamar("GET", "/notifications", b, "", nil).objeto(t)
		if ob["unreadCount"].(float64) != 3 || len(ob["items"].([]any)) != 3 {
			t.Fatalf("B sólo ve lo suyo: %v", ob["unreadCount"])
		}
	})
	t.Run("E062_marca_leida_idempotente_y_aislada", func(t *testing.T) {
		id := "018f90ef-08e5-7a68-b098-000000000005"
		e.llamar("PATCH", "/notifications/"+id+"/read", b, "", nil).exigirError(t, 404, "NOT_FOUND")
		if almacen.datos[tokUsuarioA][id].IsRead {
			t.Fatal("B no puede marcar la de A")
		}
		r := e.llamar("PATCH", "/notifications/"+id+"/read", a, "", nil)
		r.exigirCodigo(t, 200)
		o := r.objeto(t)
		if o["isRead"] != true || o["id"] != id {
			t.Fatalf("respuesta inesperada: %v", o)
		}
		e.llamar("PATCH", "/notifications/"+id+"/read", a, "", nil).exigirCodigo(t, 200)
		if n := e.llamar("GET", "/notifications", a, "", nil).objeto(t)["unreadCount"].(float64); n != 27 {
			t.Fatalf("el contador baja una sola vez: %v", n)
		}
		e.llamar("PATCH", "/notifications/018f90ef-08e5-7a68-b098-ffffffffffff/read", a, "", nil).exigirError(t, 404, "NOT_FOUND")
	})
	t.Run("E063_sin_capacidad_503_y_no_persiste", func(t *testing.T) {
		e.llamar("POST", "/notifications/read-all", a, "", nil).exigirError(t, 503, "DEPENDENCY_UNAVAILABLE")
		if len(almacen.estados) != 0 || len(almacen.cola) != 0 {
			t.Fatal("sin capacidad no se persiste ni se encola")
		}
	})
	t.Run("E063_aceptacion_202_y_procesamiento_asincrono_con_worker", func(t *testing.T) {
		e2 := nuevoEntornoHTTP(t)
		h := nexumhttp.NewNotificationsHandler(servicio, e2.tokens, e2.sesiones, nil, clave, e2.logger).ConCapacidadReadAll(capacidadFija(1))
		e2.router.HandleFunc(http.MethodGet, "/notifications", h.ServeHTTP)
		e2.router.HandleFunc(http.MethodPost, "/notifications/read-all", h.ServeHTTP)
		ta, tb := e2.tokenA(), e2.tokenB()
		e2.llamar("POST", "/notifications/read-all?x=1", ta, "", nil).exigirCodigo(t, 400)
		r := e2.llamar("POST", "/notifications/read-all", ta, "", nil)
		r.exigirCodigo(t, 202)
		o := r.objeto(t)
		exigirClaves(t, "E063", o, "status", "requestId")
		if o["status"] != "accepted" || o["requestId"] != "018f90ef-08e5-7a68-b096-000000000001" {
			t.Fatalf("aceptación inesperada: %v", o)
		}
		// Aceptación != procesamiento: nada se ha marcado todavía.
		if n := e2.llamar("GET", "/notifications", ta, "", nil).objeto(t)["unreadCount"].(float64); n != 27 {
			t.Fatalf("antes del worker siguen 27 sin leer: %v", n)
		}
		trabajador := appNotif.NewReadAllWorker(almacen, slog.New(slog.NewJSONHandler(io.Discard, nil))).WithClock(func() time.Time { return liAhora })
		for i := 0; i < 5 && len(almacen.cola) > 0; i++ {
			trabajador.Ciclo(context.Background())
		}
		if len(almacen.cola) != 0 {
			t.Fatal("el trabajo debe quedar cerrado y fuera de la cola")
		}
		st := almacen.estados[tokUsuarioA+"|018f90ef-08e5-7a68-b096-000000000001"]
		if st == nil || st.Status != appNotif.StatusCompleted || st.ProcessedCount != 27 || st.InitialUnread != 27 {
			t.Fatalf("estado READALL inesperado: %+v", st)
		}
		pagina := e2.llamar("GET", "/notifications?limit=100", ta, "", nil).objeto(t)
		if pagina["unreadCount"].(float64) != 0 {
			t.Fatalf("tras el worker no quedan sin leer: %v", pagina["unreadCount"])
		}
		for _, it := range pagina["items"].([]any) {
			if it.(map[string]any)["isRead"] != true {
				t.Fatalf("todas deben quedar leídas: %v", it)
			}
		}
		if n := e2.llamar("GET", "/notifications", tb, "", nil).objeto(t)["unreadCount"].(float64); n != 3 {
			t.Fatalf("las de B no se tocan: %v", n)
		}
	})
}
