package integration_test

// Integración HTTP nivel 1 de E072 y E073 sobre el Router real con el registro de salud real y
// dependencias de prueba controladas (sin DynamoDB ni Redis reales).

import (
	"context"
	"errors"
	"net/http"
	"strings"
	"testing"
	"time"

	nexumhttp "github.com/nexumpr/Nexum-Backend/internal/transport/http"
)

func entornoSalud(t *testing.T, hr *nexumhttp.HealthRegistry) *entornoHTTP {
	t.Helper()
	e := nuevoEntornoHTTP(t)
	e.router.RegisterHealth(hr)
	return e
}

func exigirEsquemaHealth(t *testing.T, r respuestaHTTP) {
	t.Helper()
	o := r.objeto(t)
	exigirClaves(t, "Health", o, "status", "service", "timestamp")
	if o["status"] != "ok" || o["service"] != nexumhttp.HealthServiceName {
		t.Fatalf("Health inesperado: %v", o)
	}
	if _, err := time.Parse(time.RFC3339, cadena(t, "Health", o, "timestamp")); err != nil {
		t.Fatalf("timestamp no RFC3339: %v", err)
	}
	if r.Header().Get("Cache-Control") != "no-store" {
		t.Fatalf("Cache-Control inesperado: %q", r.Header().Get("Cache-Control"))
	}
}

func TestRouterSaludE072E073(t *testing.T) {
	hr := nexumhttp.NewHealthRegistry(200 * time.Millisecond)
	e := entornoSalud(t, hr)

	t.Run("E072_vivacidad_200_sin_credencial_ni_dependencias", func(t *testing.T) {
		r := e.llamar("GET", "/health/live", "", "", nil)
		r.exigirCodigo(t, 200)
		exigirEsquemaHealth(t, r)
	})
	t.Run("E073_sin_dependencias_registradas_503", func(t *testing.T) {
		e.llamar("GET", "/health/ready", "", "", nil).exigirError(t, 503, "DEPENDENCY_UNAVAILABLE")
	})

	var caida error
	hr.RegisterDependency("persistencia-prueba", func(context.Context) error { return caida })

	t.Run("E073_dependencia_sana_200", func(t *testing.T) {
		r := e.llamar("GET", "/health/ready", "", "", nil)
		r.exigirCodigo(t, 200)
		exigirEsquemaHealth(t, r)
	})
	t.Run("E073_dependencia_caida_503_sin_detalle_interno", func(t *testing.T) {
		caida = errors.New("dynamodb: tabla-secreta no responde")
		r := e.llamar("GET", "/health/ready", "", "", nil)
		r.exigirError(t, 503, "DEPENDENCY_UNAVAILABLE")
		if strings.Contains(r.Body.String(), "tabla-secreta") || strings.Contains(r.Body.String(), "persistencia-prueba") {
			t.Fatalf("el 503 no debe exponer dependencias: %s", r.Body.String())
		}
		// La vivacidad no depende de las dependencias.
		e.llamar("GET", "/health/live", "", "", nil).exigirCodigo(t, 200)
		caida = nil
	})
	t.Run("E073_dependencia_lenta_503_por_timeout", func(t *testing.T) {
		hr2 := nexumhttp.NewHealthRegistry(50 * time.Millisecond)
		hr2.RegisterDependency("lenta", func(ctx context.Context) error {
			select {
			case <-time.After(2 * time.Second):
				return nil
			case <-ctx.Done():
				return ctx.Err()
			}
		})
		e2 := entornoSalud(t, hr2)
		inicio := time.Now()
		e2.llamar("GET", "/health/ready", "", "", nil).exigirError(t, 503, "DEPENDENCY_UNAVAILABLE")
		if time.Since(inicio) > time.Second {
			t.Fatal("el timeout acotado no se respetó")
		}
	})
	t.Run("E073_apagado_503_y_E072_sigue_200", func(t *testing.T) {
		hr.BeginShutdown()
		e.llamar("GET", "/health/ready", "", "", nil).exigirError(t, 503, "DEPENDENCY_UNAVAILABLE")
		e.llamar("GET", "/health/live", "", "", nil).exigirCodigo(t, 200)
	})
	t.Run("metodo_no_permitido_405_con_Allow", func(t *testing.T) {
		r := e.llamar(http.MethodPost, "/health/live", "", "", nil)
		r.exigirCodigo(t, 405)
		if !strings.Contains(r.Body.String(), "METHOD_NOT_ALLOWED") {
			t.Fatalf("405 sin código: %s", r.Body.String())
		}
		if r.Header().Get("Allow") == "" {
			t.Fatal("405 sin Allow")
		}
	})
}
