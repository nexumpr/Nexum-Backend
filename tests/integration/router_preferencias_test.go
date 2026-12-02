package integration_test

// Integración HTTP nivel 1 de E068/E069 (preferencias personales) y E057/E058 (preferencias de
// notificación) sobre el Router real, servicios reales y almacenes con estado que reproducen el
// contrato de los puertos (lectura perezosa con materialización de defaults, CAS por versión,
// partición por titular). No es DynamoDB.

import (
	"context"
	"net/http"
	"sync"
	"testing"
	"time"

	appNotifPrefs "github.com/nexumpr/Nexum-Backend/internal/application/notificationprefs"
	appPrefs "github.com/nexumpr/Nexum-Backend/internal/application/preferences"
	nexumhttp "github.com/nexumpr/Nexum-Backend/internal/transport/http"
)

type preferenciasStore struct {
	mu    sync.Mutex
	datos map[string]appPrefs.Preferences
}

func (s *preferenciasStore) LoadPreferences(_ context.Context, u string) (*appPrefs.Preferences, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	p, ok := s.datos[u]
	if !ok {
		return nil, nil
	}
	return &p, nil
}

func (s *preferenciasStore) CreatePreferences(_ context.Context, u string, d appPrefs.Preferences, _ time.Time) (*appPrefs.Preferences, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if _, ok := s.datos[u]; ok {
		return nil, appPrefs.ErrPreferencesConflict
	}
	s.datos[u] = d
	return &d, nil
}

func (s *preferenciasStore) UpdatePreferences(_ context.Context, u string, up appPrefs.Update) (*appPrefs.Preferences, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	p, ok := s.datos[u]
	if !ok || p.Version != up.ExpectedVersion {
		return nil, appPrefs.ErrPreferencesVersionConflict
	}
	p.Locale, p.Timezone, p.Version = up.Locale, up.Timezone, p.Version+1
	s.datos[u] = p
	return &p, nil
}

type notifPreferenciasStore struct {
	mu    sync.Mutex
	datos map[string]appNotifPrefs.Preferences
}

func (s *notifPreferenciasStore) Load(_ context.Context, u string) (*appNotifPrefs.Preferences, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	p, ok := s.datos[u]
	if !ok {
		return nil, nil
	}
	return &p, nil
}

func (s *notifPreferenciasStore) Create(_ context.Context, u string, d appNotifPrefs.Preferences, _ time.Time) (*appNotifPrefs.Preferences, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.datos[u] = d
	return &d, nil
}

func (s *notifPreferenciasStore) Update(_ context.Context, u string, up appNotifPrefs.Update) (*appNotifPrefs.Preferences, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	p, ok := s.datos[u]
	if !ok || p.Version != up.ExpectedVersion {
		return nil, appNotifPrefs.ErrVersionConflict
	}
	nuevo := up.Value
	nuevo.Version = p.Version + 1
	s.datos[u] = nuevo
	return &nuevo, nil
}

func TestRouterPreferenciasPersonalesE068E069(t *testing.T) {
	e := nuevoEntornoHTTP(t)
	almacen := &preferenciasStore{datos: map[string]appPrefs.Preferences{}}
	servicio := appPrefs.NewService(almacen).WithClock(func() time.Time { return liAhora })
	e.router.HandleFunc(http.MethodGet, "/users/me/preferences", nexumhttp.NewPreferencesHandler(servicio, e.tokens, e.sesiones, nil, e.logger).ServeHTTP)
	e.router.HandleFunc(http.MethodPatch, "/users/me/preferences", nexumhttp.NewPreferencesPatchHandler(servicio, e.tokens, e.sesiones, nil, e.logger).ServeHTTP)
	a, b := e.tokenA(), e.tokenB()

	e.exigirSinCredencial(t, "GET", "/users/me/preferences", "")
	e.exigirSinCredencial(t, "PATCH", "/users/me/preferences", `{"locale":"en-US"}`)

	t.Run("E068_primera_lectura_materializa_defaults", func(t *testing.T) {
		r := e.llamar("GET", "/users/me/preferences", a, "", nil)
		r.exigirCodigo(t, 200)
		o := r.objeto(t)
		exigirClaves(t, "E068", o, "locale", "timezone", "timeZone", "version")
		exigirWire(t, "E068.locale", cadena(t, "E068", o, "locale"), "es-MX")
		exigirWire(t, "E068.timezone", cadena(t, "E068", o, "timezone"), "America/Mexico_City")
		if o["version"].(float64) != 1 {
			t.Fatalf("version inicial: %v", o["version"])
		}
		if len(almacen.datos) != 1 {
			t.Fatal("la lectura debe persistir los defaults del titular A y no más")
		}
	})
	t.Run("E069_precondiciones_validacion_y_efecto", func(t *testing.T) {
		e.llamar("PATCH", "/users/me/preferences", a, `{"locale":"en-US"}`, nil).exigirError(t, 428, "PRECONDITION_REQUIRED")
		e.llamar("PATCH", "/users/me/preferences", a, `{"locale":"en-US"}`, map[string]string{"If-Match": `"v9"`}).exigirError(t, 412, "VERSION_CONFLICT")
		e.llamar("PATCH", "/users/me/preferences", a, `{"locale":"zz"}`, map[string]string{"If-Match": `"v1"`}).exigirCodigo(t, 422)
		e.llamar("PATCH", "/users/me/preferences", a, `{"timezone":"No/Existe"}`, map[string]string{"If-Match": `"v1"`}).exigirCodigo(t, 422)
		e.llamar("PATCH", "/users/me/preferences", a, `{"otro":1}`, map[string]string{"If-Match": `"v1"`}).exigirCodigo(t, 400)
		if almacen.datos[tokUsuarioA].Version != 1 || almacen.datos[tokUsuarioA].Locale != "es-MX" {
			t.Fatal("las solicitudes rechazadas no pueden modificar el estado")
		}
		r := e.llamar("PATCH", "/users/me/preferences", a, `{"locale":"en-US"}`, map[string]string{"If-Match": `"v1"`})
		r.exigirCodigo(t, 200)
		o := r.objeto(t)
		exigirWire(t, "E069.locale", cadena(t, "E069", o, "locale"), "en-US")
		exigirWire(t, "E069.timezone.no_modificada", cadena(t, "E069", o, "timezone"), "America/Mexico_City")
		if o["version"].(float64) != 2 {
			t.Fatalf("versión inesperada: %v", o["version"])
		}
		e.llamar("PATCH", "/users/me/preferences", a, `{"locale":"es-MX"}`, map[string]string{"If-Match": `"v1"`}).exigirError(t, 412, "VERSION_CONFLICT")
		// PATCH vacío: sin escritura y sin cambio de versión.
		vacio := e.llamar("PATCH", "/users/me/preferences", a, `{}`, map[string]string{"If-Match": `"v2"`})
		vacio.exigirCodigo(t, 200)
		if almacen.datos[tokUsuarioA].Version != 2 {
			t.Fatal("un PATCH vacío no incrementa la versión")
		}
		g := e.llamar("GET", "/users/me/preferences", a, "", nil).objeto(t)
		exigirWire(t, "E068.tras_E069", cadena(t, "E068", g, "locale"), "en-US")
	})
	t.Run("aislamiento_entre_titulares", func(t *testing.T) {
		gb := e.llamar("GET", "/users/me/preferences", b, "", nil).objeto(t)
		exigirWire(t, "E068.B.locale", cadena(t, "E068", gb, "locale"), "es-MX")
		if gb["version"].(float64) != 1 {
			t.Fatalf("B conserva sus defaults: %v", gb["version"])
		}
		e.llamar("PATCH", "/users/me/preferences", b, `{"timezone":"America/Monterrey"}`, map[string]string{"If-Match": `"v1"`}).exigirCodigo(t, 200)
		ga := e.llamar("GET", "/users/me/preferences", a, "", nil).objeto(t)
		exigirWire(t, "E068.A.timezone.intacta", cadena(t, "E068", ga, "timezone"), "America/Mexico_City")
	})
}

func TestRouterPreferenciasNotificacionE057E058(t *testing.T) {
	e := nuevoEntornoHTTP(t)
	almacen := &notifPreferenciasStore{datos: map[string]appNotifPrefs.Preferences{}}
	servicio := appNotifPrefs.NewService(almacen).WithClock(func() time.Time { return liAhora })
	h := nexumhttp.NewNotificationPreferencesHandler(servicio, e.tokens, e.sesiones, nil, e.logger)
	e.router.HandleFunc(http.MethodGet, "/notification-preferences", h.ServeHTTP)
	e.router.HandleFunc(http.MethodPut, "/notification-preferences", h.ServeHTTP)
	a, b := e.tokenA(), e.tokenB()
	e.exigirSinCredencial(t, "GET", "/notification-preferences", "")
	e.exigirSinCredencial(t, "PUT", "/notification-preferences", `{"pushEnabled":true}`)

	t.Run("E057_defaults_del_contrato", func(t *testing.T) {
		r := e.llamar("GET", "/notification-preferences", a, "", nil)
		r.exigirCodigo(t, 200)
		o := r.objeto(t)
		if o["pushEnabled"] != false || o["emailEnabled"] != false || o["reminderEnabled"] != true ||
			o["budgetAlerts"] != true || o["goalUpdates"] != true || o["recurringReminders"] != true ||
			o["streakReminders"] != false || o["version"].(float64) != 1 {
			t.Fatalf("defaults inesperados: %v", o)
		}
	})
	t.Run("E058_actualiza_y_conserva_version_monotona", func(t *testing.T) {
		cuerpo := `{"pushEnabled":true,"emailEnabled":false,"reminderEnabled":true,"budgetAlerts":false,"goalUpdates":true,"recurringReminders":true,"streakReminders":true,"timeZone":"America/Mexico_City","quietHours":{"enabled":true,"start":"22:00","end":"07:00"}}`
		e.llamar("PUT", "/notification-preferences", a, `{"pushEnabled":"si"}`, nil).exigirCodigo(t, 400)
		e.llamar("PUT", "/notification-preferences", a, `{"quietHours":{"enabled":true,"start":"25:99","end":"07:00"},"pushEnabled":true,"emailEnabled":false,"reminderEnabled":true,"budgetAlerts":true,"goalUpdates":true,"recurringReminders":true,"streakReminders":false}`, nil).exigirCodigo(t, 422)
		if almacen.datos[tokUsuarioA].Version != 1 {
			t.Fatal("los rechazos no escriben")
		}
		r := e.llamar("PUT", "/notification-preferences", a, cuerpo, nil)
		r.exigirCodigo(t, 200)
		o := r.objeto(t)
		if o["pushEnabled"] != true || o["budgetAlerts"] != false || o["streakReminders"] != true || o["version"].(float64) != 2 {
			t.Fatalf("estado resultante inesperado: %v", o)
		}
		g := e.llamar("GET", "/notification-preferences", a, "", nil).objeto(t)
		qh, _ := g["quietHours"].(map[string]any)
		if g["pushEnabled"] != true || qh["start"] != "22:00" || qh["end"] != "07:00" {
			t.Fatalf("E057 debe reflejar E058: %v", g)
		}
	})
	t.Run("aislamiento_entre_titulares", func(t *testing.T) {
		g := e.llamar("GET", "/notification-preferences", b, "", nil).objeto(t)
		if g["pushEnabled"] != false || g["version"].(float64) != 1 {
			t.Fatalf("B conserva sus defaults: %v", g)
		}
	})
}
