package integration_test

// Integración HTTP nivel 1 de E021 (GET /bootstrap) sobre el Router real. El agregado compone el
// servicio de perfil REAL (almacén `perfilesStore`, el mismo de E012/E013) y el servicio de
// resumen financiero REAL (libroMayor, el mismo de E026/E028): una modificación del perfil por
// E013 y un movimiento nuevo por E028 se observan en el siguiente E021. Sin DynamoDB.

import (
	"net/http"
	"testing"
	"time"

	appBootstrap "github.com/nexumpr/Nexum-Backend/internal/application/bootstrap"
	appSummary "github.com/nexumpr/Nexum-Backend/internal/application/financialsummary"
	appIdentity "github.com/nexumpr/Nexum-Backend/internal/application/identity"
	appProfile "github.com/nexumpr/Nexum-Backend/internal/application/profile"
	nexumhttp "github.com/nexumpr/Nexum-Backend/internal/transport/http"
)

func TestRouterBootstrapE021(t *testing.T) {
	libro := libroConMetas(t)
	e := entornoMovimientos(t, libro)
	almacen := &perfilesStore{perfil: map[string]*appProfile.Record{
		tokUsuarioA: {UserID: tokUsuarioA, Email: "ana@example.test", DisplayName: "Ana", EmailVerified: true, CreatedAt: liAhora, HasCreatedAt: true, Version: 1, HasVersion: true},
		tokUsuarioB: {UserID: tokUsuarioB, Email: "beto@example.test", DisplayName: "Beto", CreatedAt: liAhora, HasCreatedAt: true, Version: 1, HasVersion: true},
	}, ingreso: map[string]*appIdentity.IncomeSnapshot{}}
	perfiles := appProfile.NewService(almacen).WithUpdateStore(almacen)
	ph := nexumhttp.NewProfileHandler(perfiles, e.tokens, e.sesiones, nil, e.logger)
	e.router.HandleFunc(http.MethodGet, "/users/me", ph.ServeHTTP)
	e.router.HandleFunc(http.MethodPatch, "/users/me", ph.ServeHTTP)
	servicio := appBootstrap.NewService(perfiles, servicioResumen(libro), "2026-11")
	e.router.HandleFunc(http.MethodGet, "/bootstrap", nexumhttp.NewBootstrapHandler(servicio, e.tokens, e.sesiones, nil, e.logger).ServeHTTP)
	a, b := e.tokenA(), e.tokenB()
	e.exigirSinCredencial(t, "GET", "/bootstrap", "")

	t.Run("E021_agrega_perfil_resumen_y_catalogo", func(t *testing.T) {
		r := e.llamar("GET", "/bootstrap", a, "", nil)
		r.exigirCodigo(t, 200)
		if r.Header().Get("Cache-Control") != "private, no-store" {
			t.Fatalf("Cache-Control: %q", r.Header().Get("Cache-Control"))
		}
		o := r.objeto(t)
		exigirClaves(t, "E021", o, "profile", "financialSummary", "catalogVersion")
		p := o["profile"].(map[string]any)
		exigirClaves(t, "E021.profile", p, "id", "email", "displayName", "emailVerified", "createdAt", "version")
		if p["id"] != tokUsuarioA || p["displayName"] != "Ana" || p["emailVerified"] != true || o["catalogVersion"] != "2026-11" {
			t.Fatalf("perfil/catálogo inesperados: %v", o)
		}
		// El resumen coincide con lo que publica E026 para el mismo titular (misma fuente).
		directo := e.llamar("GET", "/financial-summary", a, "", nil).objeto(t)
		resumen := o["financialSummary"].(map[string]any)
		for k, v := range directo {
			if resumen[k] != v {
				t.Fatalf("financialSummary.%s=%v difiere de E026=%v", k, resumen[k], v)
			}
		}
		if resumen["income"] != "5000.00" || resumen["expenses"] != "1000.00" {
			t.Fatalf("importes del libro sembrado: %v", resumen)
		}
	})
	t.Run("E021_refleja_E013_y_E028_y_no_cruza_titulares", func(t *testing.T) {
		e.llamar("PATCH", "/users/me", a, `{"displayName":"Ana Mendez"}`, map[string]string{"If-Match": `"v1"`}).exigirCodigo(t, 200)
		e.llamar("POST", "/movements", a, cuerpoMov("expense", "250.75", "comida", "cena", "2026-11-12T10:00:00Z"), idem("idem-bootstrap-0001")).exigirCodigo(t, 201)
		o := e.llamar("GET", "/bootstrap", a, "", nil).objeto(t)
		p := o["profile"].(map[string]any)
		resumen := o["financialSummary"].(map[string]any)
		if p["displayName"] != "Ana Mendez" || p["version"].(float64) != 2 || resumen["expenses"] != "1250.75" || resumen["net"] != "3749.25" {
			t.Fatalf("E021 debe reflejar E013 y E028: %v", o)
		}
		ob := e.llamar("GET", "/bootstrap", b, "", nil).objeto(t)
		pb := ob["profile"].(map[string]any)
		rb := ob["financialSummary"].(map[string]any)
		if pb["id"] != tokUsuarioB || pb["displayName"] != "Beto" || rb["expenses"] != "0.00" {
			t.Fatalf("B no ve datos de A: %v", ob)
		}
	})
	t.Run("E021_rechaza_parametros_y_metodo_y_sin_perfil_404", func(t *testing.T) {
		e.llamar("GET", "/bootstrap?x=1", a, "", nil).exigirError(t, 400, "INVALID_REQUEST")
		delete(almacen.perfil, tokUsuarioB)
		e.llamar("GET", "/bootstrap", b, "", nil).exigirCodigo(t, 404)
	})
}

// servicioResumen es el servicio real de E026 sobre el libro, con el reloj fijo de la suite.
func servicioResumen(libro *libroMayor) *appSummary.Service {
	return appSummary.NewService(resumenDelLibro{libro}).WithClock(func() time.Time { return liAhora })
}
