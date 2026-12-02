package integration_test

// Integración HTTP nivel 1 de E018/E019 (onboarding) sobre el Router real, servicio real y un
// almacén con estado que reproduce el puerto (creación con versión 1, CAS por versión, ítem por
// titular). Sin DynamoDB.

import (
	"context"
	"net/http"
	"sync"
	"testing"
	"time"

	appOnboarding "github.com/nexumpr/Nexum-Backend/internal/application/onboarding"
	nexumhttp "github.com/nexumpr/Nexum-Backend/internal/transport/http"
)

type onboardingStore struct {
	mu    sync.Mutex
	datos map[string]*appOnboarding.Record
}

func (s *onboardingStore) GetOnboarding(_ context.Context, u string) (*appOnboarding.Record, bool, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	r, ok := s.datos[u]
	if !ok {
		return nil, false, nil
	}
	c := *r
	return &c, true, nil
}

func registroDesde(w appOnboarding.Write, version int64) *appOnboarding.Record {
	return &appOnboarding.Record{
		CompletedSteps: w.CompletedSteps, Version: version, HasVersion: true,
		MicrophoneRaw: w.MicrophoneRaw, NotificationsRaw: w.NotificationsRaw,
		Configured: w.Configured, CompletedAt: w.CompletedAt,
	}
}

func (s *onboardingStore) CreateOnboarding(_ context.Context, u string, w appOnboarding.Write) (*appOnboarding.Record, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if _, ok := s.datos[u]; ok {
		return nil, appOnboarding.ErrConflict
	}
	r := registroDesde(w, 1)
	s.datos[u] = r
	c := *r
	return &c, nil
}

func (s *onboardingStore) UpdateOnboarding(_ context.Context, u string, w appOnboarding.Write) (*appOnboarding.Record, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	actual, ok := s.datos[u]
	if !ok || (w.HasVersion && actual.Version != w.ExpectedVersion) {
		return nil, appOnboarding.ErrConflict
	}
	r := registroDesde(w, actual.Version+1)
	s.datos[u] = r
	c := *r
	return &c, nil
}

func TestRouterOnboardingE018E019(t *testing.T) {
	e := nuevoEntornoHTTP(t)
	almacen := &onboardingStore{datos: map[string]*appOnboarding.Record{}}
	servicio := appOnboarding.NewService(almacen).WithClock(func() time.Time { return liAhora })
	h := nexumhttp.NewOnboardingHandler(servicio, e.tokens, e.sesiones, nil, e.logger)
	e.router.HandleFunc(http.MethodGet, "/users/me/onboarding", h.ServeGet)
	e.router.HandleFunc(http.MethodPatch, "/users/me/onboarding", h.ServePatch)
	a, b := e.tokenA(), e.tokenB()
	e.exigirSinCredencial(t, "GET", "/users/me/onboarding", "")
	e.exigirSinCredencial(t, "PATCH", "/users/me/onboarding", `{"completedSteps":["profile"]}`)

	t.Run("E018_sin_estado_404", func(t *testing.T) {
		e.llamar("GET", "/users/me/onboarding", a, "", nil).exigirError(t, 404, "NOT_FOUND")
	})
	t.Run("E019_validacion_y_creacion", func(t *testing.T) {
		e.llamar("PATCH", "/users/me/onboarding", a, `{"completedSteps":["inexistente"]}`, nil).exigirCodigo(t, 422)
		e.llamar("PATCH", "/users/me/onboarding", a, `{"campo":1}`, nil).exigirCodigo(t, 400)
		if len(almacen.datos) != 0 {
			t.Fatal("los rechazos no escriben")
		}
		r := e.llamar("PATCH", "/users/me/onboarding", a, `{"completedSteps":["income","profile"],"microphone":true}`, nil)
		r.exigirCodigo(t, 200)
		o := r.objeto(t)
		exigirClaves(t, "E019", o, "completedSteps", "done", "version", "microphone", "notifications", "configured", "completedAt")
		pasos := o["completedSteps"].([]any)
		if len(pasos) != 2 || pasos[0] != "profile" || pasos[1] != "income" {
			t.Fatalf("los pasos deben quedar en orden canónico: %v", pasos)
		}
		if o["done"] != false || o["microphone"] != true || o["notifications"] != false || o["completedAt"] != nil || o["version"].(float64) != 1 {
			t.Fatalf("estado inesperado: %v", o)
		}
	})
	t.Run("E019_completar_conserva_campos_no_enviados_y_E018_lo_refleja", func(t *testing.T) {
		r := e.llamar("PATCH", "/users/me/onboarding", a, `{"completedSteps":["profile","income","privacy","permissions"],"notifications":true}`, nil)
		r.exigirCodigo(t, 200)
		o := r.objeto(t)
		if o["done"] != true || o["microphone"] != true || o["notifications"] != true || o["version"].(float64) != 2 {
			t.Fatalf("microphone debe conservarse y done=true: %v", o)
		}
		marca, _ := o["completedAt"].(string)
		if marca != "2026-11-19T12:00:00Z" && marca != "2026-11-19T12:00:00.000Z" {
			t.Fatalf("completedAt debe fijarse al completar: %v", o["completedAt"])
		}
		// Un PATCH posterior no mueve completedAt mientras siga completo.
		r2 := e.llamar("PATCH", "/users/me/onboarding", a, `{"completedSteps":["profile","income","privacy","permissions"],"configured":true}`, nil)
		r2.exigirCodigo(t, 200)
		if r2.objeto(t)["completedAt"] != o["completedAt"] {
			t.Fatal("completedAt debe conservarse")
		}
		g := e.llamar("GET", "/users/me/onboarding", a, "", nil)
		g.exigirCodigo(t, 200)
		go2 := g.objeto(t)
		if go2["configured"] != true || go2["done"] != true || go2["version"].(float64) != 3 {
			t.Fatalf("E018 debe reflejar E019: %v", go2)
		}
	})
	t.Run("aislamiento_entre_titulares", func(t *testing.T) {
		e.llamar("GET", "/users/me/onboarding", b, "", nil).exigirError(t, 404, "NOT_FOUND")
	})
}
