package integration_test

// Integración HTTP nivel 1 de E012/E013 (perfil) y E024/E025 (ingreso base) sobre el Router real,
// servicios reales y almacenes con estado que reproducen los puertos (lectura por titular, CAS por
// versión, 404 homogéneo). El perfil y el ingreso comparten titular como en producción: E025
// exige un perfil existente. No es DynamoDB.

import (
	"context"
	"net/http"
	"sync"
	"testing"
	"time"

	appIdentity "github.com/nexumpr/Nexum-Backend/internal/application/identity"
	appProfile "github.com/nexumpr/Nexum-Backend/internal/application/profile"
	domainIdentity "github.com/nexumpr/Nexum-Backend/internal/domain/identity"
	nexumhttp "github.com/nexumpr/Nexum-Backend/internal/transport/http"
)

type perfilesStore struct {
	mu      sync.Mutex
	perfil  map[string]*appProfile.Record
	ingreso map[string]*appIdentity.IncomeSnapshot
}

func (s *perfilesStore) LoadProfile(_ context.Context, u string) (*appProfile.Record, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	r, ok := s.perfil[u]
	if !ok {
		return nil, nil
	}
	c := *r
	return &c, nil
}

func (s *perfilesStore) UpdateProfile(_ context.Context, in appProfile.UpdateInput) (*appProfile.Record, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	r, ok := s.perfil[in.UserID]
	if !ok {
		return nil, appProfile.ErrProfileNotFound
	}
	if r.Version != in.ExpectedVersion {
		return nil, appProfile.ErrProfileCASFailed
	}
	r.DisplayName = in.DisplayName
	r.Version++
	c := *r
	return &c, nil
}

func (s *perfilesStore) LoadIncome(_ context.Context, u string) (*appIdentity.IncomeSnapshot, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	i, ok := s.ingreso[u]
	if !ok {
		return nil, nil
	}
	c := *i
	return &c, nil
}

func (s *perfilesStore) ProfileExists(_ context.Context, u string) (bool, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	_, ok := s.perfil[u]
	return ok, nil
}

func (s *perfilesStore) StoreIncome(_ context.Context, w appIdentity.IncomeStoreWrite) (*appIdentity.IncomeSnapshot, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	// Misma condición que el adaptador: con "v1" se CREA si no existe (E025 §3); con otra versión
	// el ítem debe existir con exactamente esa versión.
	previo, existe := s.ingreso[w.UserID]
	ok := existe && previo.Version == w.ExpectedVersion
	if w.ExpectedVersion == 1 {
		ok = !existe || previo.Version == 1
	}
	if !ok {
		return nil, appIdentity.ErrIncomeVersionConflict
	}
	nuevo := &appIdentity.IncomeSnapshot{AmountCents: w.AmountCents, Frequency: w.Frequency, Version: w.ExpectedVersion + 1}
	s.ingreso[w.UserID] = nuevo
	c := *nuevo
	return &c, nil
}

func TestRouterPerfilE012E013(t *testing.T) {
	e := nuevoEntornoHTTP(t)
	almacen := &perfilesStore{perfil: map[string]*appProfile.Record{
		tokUsuarioA: {UserID: tokUsuarioA, Email: "ana@example.test", DisplayName: "Ana", EmailVerified: true, CreatedAt: liAhora, HasCreatedAt: true, Version: 1, HasVersion: true},
		tokUsuarioB: {UserID: tokUsuarioB, Email: "beto@example.test", DisplayName: "Beto", CreatedAt: liAhora, HasCreatedAt: true, Version: 1, HasVersion: true},
	}, ingreso: map[string]*appIdentity.IncomeSnapshot{}}
	servicio := appProfile.NewService(almacen).WithUpdateStore(almacen)
	h := nexumhttp.NewProfileHandler(servicio, e.tokens, e.sesiones, nil, e.logger)
	e.router.HandleFunc(http.MethodGet, "/users/me", h.ServeHTTP)
	e.router.HandleFunc(http.MethodPatch, "/users/me", h.ServeHTTP)
	a, b := e.tokenA(), e.tokenB()
	e.exigirSinCredencial(t, "GET", "/users/me", "")
	e.exigirSinCredencial(t, "PATCH", "/users/me", `{"displayName":"x"}`)

	t.Run("E012_perfil_del_titular_conocido", func(t *testing.T) {
		r := e.llamar("GET", "/users/me", a, "", nil)
		r.exigirCodigo(t, 200)
		o := r.objeto(t)
		exigirClaves(t, "E012", o, "id", "email", "displayName", "emailVerified", "createdAt", "version")
		if o["id"] != tokUsuarioA || o["email"] != "ana@example.test" || o["displayName"] != "Ana" || o["emailVerified"] != true {
			t.Fatalf("perfil inesperado: %v", o)
		}
		if r.Header().Get("Cache-Control") != "private, no-store" {
			t.Fatalf("Cache-Control: %q", r.Header().Get("Cache-Control"))
		}
		ob := e.llamar("GET", "/users/me", b, "", nil).objeto(t)
		if ob["id"] != tokUsuarioB || ob["displayName"] != "Beto" {
			t.Fatalf("B debe ver su propio perfil: %v", ob)
		}
	})
	t.Run("E013_modificacion_precondiciones_y_campos_no_modificados", func(t *testing.T) {
		e.llamar("PATCH", "/users/me", a, `{"displayName":"Ana M"}`, nil).exigirError(t, 428, "PRECONDITION_REQUIRED")
		e.llamar("PATCH", "/users/me", a, `{"displayName":"Ana M"}`, map[string]string{"If-Match": `"v9"`}).exigirError(t, 412, "VERSION_CONFLICT")
		e.llamar("PATCH", "/users/me", a, `{"displayName":""}`, map[string]string{"If-Match": `"v1"`}).exigirCodigo(t, 422)
		e.llamar("PATCH", "/users/me", a, `{"email":"otro@example.test"}`, map[string]string{"If-Match": `"v1"`}).exigirCodigo(t, 400)
		if almacen.perfil[tokUsuarioA].DisplayName != "Ana" {
			t.Fatal("los rechazos no modifican el perfil")
		}
		r := e.llamar("PATCH", "/users/me", a, `{"displayName":"Ana M"}`, map[string]string{"If-Match": `"v1"`})
		r.exigirCodigo(t, 200)
		o := r.objeto(t)
		if o["displayName"] != "Ana M" || o["version"].(float64) != 2 || o["email"] != "ana@example.test" || r.Header().Get("ETag") != `"v2"` {
			t.Fatalf("estado resultante inesperado: %v", o)
		}
		e.llamar("PATCH", "/users/me", a, `{"displayName":"Otra"}`, map[string]string{"If-Match": `"v1"`}).exigirError(t, 412, "VERSION_CONFLICT")
		if g := e.llamar("GET", "/users/me", a, "", nil).objeto(t); g["displayName"] != "Ana M" {
			t.Fatalf("E012 debe reflejar E013: %v", g)
		}
		if almacen.perfil[tokUsuarioB].DisplayName != "Beto" || almacen.perfil[tokUsuarioB].Version != 1 {
			t.Fatal("B no puede verse afectado")
		}
	})
}

func TestRouterIngresoE024E025(t *testing.T) {
	e := nuevoEntornoHTTP(t)
	almacen := &perfilesStore{perfil: map[string]*appProfile.Record{
		tokUsuarioA: {UserID: tokUsuarioA, Version: 1, HasVersion: true},
	}, ingreso: map[string]*appIdentity.IncomeSnapshot{
		tokUsuarioB: {AmountCents: 1000000, Frequency: domainIdentity.FrequencyMonthly, Version: 3},
	}}
	servicio := appIdentity.NewIncomeService(almacen).WithClock(func() time.Time { return liAhora })
	e.router.HandleFunc(http.MethodGet, "/income", nexumhttp.NewIncomeGetHandler(servicio, e.tokens, e.sesiones, nil, e.logger).ServeHTTP)
	e.router.HandleFunc(http.MethodPut, "/income", nexumhttp.NewIncomePutHandler(servicio, e.tokens, e.sesiones, nil, e.logger).ServeHTTP)
	a, b := e.tokenA(), e.tokenB()
	e.exigirSinCredencial(t, "GET", "/income", "")
	e.exigirSinCredencial(t, "PUT", "/income", `{"amount":"100.00","currency":"MXN","frequency":"monthly"}`)

	e.llamar("GET", "/income", a, "", nil).exigirError(t, 404, "NOT_FOUND")
	ob := e.llamar("GET", "/income", b, "", nil)
	ob.exigirCodigo(t, 200)
	if o := ob.objeto(t); o["amount"] != "10000.00" || o["frequency"] != "monthly" || o["version"].(float64) != 3 || ob.Header().Get("ETag") != `"v3"` {
		t.Fatalf("ingreso de B inesperado: %v", o)
	}
	cuerpo := `{"amount":"18500.50","currency":"MXN","frequency":"monthly"}`
	e.llamar("PUT", "/income", a, cuerpo, nil).exigirError(t, 428, "PRECONDITION_REQUIRED")
	e.llamar("PUT", "/income", a, cuerpo, map[string]string{"If-Match": `"v5"`}).exigirError(t, 412, "VERSION_CONFLICT")
	e.llamar("PUT", "/income", a, `{"amount":"0.00","currency":"MXN","frequency":"monthly"}`, map[string]string{"If-Match": `"v1"`}).exigirCodigo(t, 422)
	e.llamar("PUT", "/income", a, `{"amount":18500.50,"currency":"MXN","frequency":"monthly"}`, map[string]string{"If-Match": `"v1"`}).exigirCodigo(t, 400)
	e.llamar("PUT", "/income", a, `{"amount":"100.00","currency":"MXN","frequency":"cada-luna"}`, map[string]string{"If-Match": `"v1"`}).exigirCodigo(t, 422)
	if _, hay := almacen.ingreso[tokUsuarioA]; hay {
		t.Fatal("los rechazos no escriben")
	}
	r := e.llamar("PUT", "/income", a, cuerpo, map[string]string{"If-Match": `"v1"`})
	r.exigirCodigo(t, 200)
	o := r.objeto(t)
	exigirWire(t, "E025.amount", cadena(t, "E025", o, "amount"), "18500.50")
	if o["version"].(float64) != 2 || r.Header().Get("ETag") != `"v2"` {
		t.Fatalf("la creación con If-Match v1 debe dejar la versión 2: %v", o["version"])
	}
	e.llamar("PUT", "/income", a, cuerpo, map[string]string{"If-Match": `"v1"`}).exigirError(t, 412, "VERSION_CONFLICT") // ya obsoleto
	r2 := e.llamar("PUT", "/income", a, `{"amount":"20000.00","currency":"MXN","frequency":"monthly"}`, map[string]string{"If-Match": `"v2"`})
	r2.exigirCodigo(t, 200)
	if r2.objeto(t)["version"].(float64) != 3 {
		t.Fatalf("la versión debe avanzar a 3: %v", r2.objeto(t))
	}
	g := e.llamar("GET", "/income", a, "", nil).objeto(t)
	exigirWire(t, "E024.tras_E025", cadena(t, "E024", g, "amount"), "20000.00")
	if ob2 := e.llamar("GET", "/income", b, "", nil).objeto(t); ob2["amount"] != "10000.00" || ob2["version"].(float64) != 3 {
		t.Fatalf("B no puede verse afectado: %v", ob2)
	}
}
