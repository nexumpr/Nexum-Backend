package security_test

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	infraCache "github.com/nexumpr/Nexum-Backend/internal/infrastructure/cache"
	transport "github.com/nexumpr/Nexum-Backend/internal/transport/http"
)

// El limitador heredado `middleware.RateLimiter` se retiró el 2026-11-30: contaba en memoria
// por proceso (dos nodos no coordinaban), usaba `X-Forwarded-For` completo como clave y
// emitía `RATE_LIMIT_EXCEEDED`, fuera del enum contractual. No estaba cableado en ninguna
// ruta. La cuota viva es la distribuida y solo se aplica en el borde HTTP con
// `LimitarPorIP` (rutas públicas) o `LimitarPorUsuario` (rutas autenticadas).
//
// Esta prueba fija la propiedad que antes se caracterizaba como defecto: el identificador de
// cuota es el visor de la cadena de confianza (penúltimo salto de XFF, añadido por
// CloudFront), nunca el primer elemento controlable por el cliente.

type cuotaObservada struct {
	permitido bool
	retry     time.Duration
	clases    []string
	ids       []string
}

func (c *cuotaObservada) Allow(_ context.Context, clase, identificador string) (bool, time.Duration, error) {
	c.clases = append(c.clases, clase)
	c.ids = append(c.ids, identificador)
	return c.permitido, c.retry, nil
}

func peticionConCadena(xff string) *http.Request {
	req := httptest.NewRequest(http.MethodGet, "/api/v1/help/faq", nil)
	// Peer: ALB interno de la VPC (privado).
	req.RemoteAddr = "10.42.1.10:443"
	if xff != "" {
		req.Header.Set("X-Forwarded-For", xff)
	}
	return req
}

func TestCuotaPorIPUsaElVisorDeLaCadenaConfiable(t *testing.T) {
	cuota := &cuotaObservada{permitido: true}
	handler := transport.LimitarPorIP(cuota, "public_content",
		func(w http.ResponseWriter, _ *http.Request) { w.WriteHeader(http.StatusOK) })

	// 6.6.6.6 es controlable por el cliente y debe ignorarse: el visor real es el penúltimo.
	rec := httptest.NewRecorder()
	handler(rec, peticionConCadena("6.6.6.6, 198.51.100.9, 10.42.1.10"))
	if rec.Code != http.StatusOK {
		t.Fatalf("con visor válido y cuota disponible se esperaba 200, obtenido %d", rec.Code)
	}
	if len(cuota.ids) != 1 || cuota.ids[0] != "198.51.100.9" {
		t.Fatalf("la clave de cuota debe ser el visor CloudFront: %v", cuota.ids)
	}
	if cuota.clases[0] != "public_content" {
		t.Fatalf("clase inesperada: %q", cuota.clases[0])
	}
}

func TestCuotaPorIPDenegadaEmiteContrato(t *testing.T) {
	cuota := &cuotaObservada{permitido: false, retry: 42 * time.Second}
	handler := transport.LimitarPorIP(cuota, "public_content",
		func(w http.ResponseWriter, _ *http.Request) { w.WriteHeader(http.StatusOK) })

	rec := httptest.NewRecorder()
	handler(rec, peticionConCadena("198.51.100.9, 10.42.1.10"))
	if rec.Code != http.StatusTooManyRequests {
		t.Fatalf("se esperaba 429, obtenido %d", rec.Code)
	}
	if rec.Header().Get("Retry-After") != "42" {
		t.Fatalf("Retry-After inesperado: %q", rec.Header().Get("Retry-After"))
	}
	if cuerpo := rec.Body.String(); !strings.Contains(cuerpo, "RATE_LIMITED") {
		t.Fatalf("el 429 debe usar RATE_LIMITED: %s", cuerpo)
	}
}

func TestCuotaPorIPIgnoraCadenaNoAcreditable(t *testing.T) {
	cuota := &cuotaObservada{permitido: false, retry: time.Minute}
	handler := transport.LimitarPorIP(cuota, "public_content",
		func(w http.ResponseWriter, _ *http.Request) { w.WriteHeader(http.StatusOK) })

	casos := []struct {
		nombre string
		xff    string
	}{
		{"un solo salto", "203.0.113.7"},
		{"visor privado", "10.1.2.3, 10.42.1.10"},
		{"cadena vacía", " , "},
		{"ip inválida", "no-es-ip, 10.42.1.10"},
	}
	for _, caso := range casos {
		t.Run(caso.nombre, func(t *testing.T) {
			rec := httptest.NewRecorder()
			handler(rec, peticionConCadena(caso.xff))
			// Sin cadena acreditable no se inventa un identificador compartido: el control de
			// identidad del endpoint rechaza la petición (400 en E001) y aquí no se aplica cuota.
			if rec.Code != http.StatusOK {
				t.Fatalf("no debe aplicarse cuota sin cadena acreditable: %d", rec.Code)
			}
		})
	}
	if len(cuota.ids) != 0 {
		t.Fatalf("el limitador no debe invocarse sin visor verificable: %v", cuota.ids)
	}
}

// Demuestra coordinación simulada del limitador de A-080 mediante caché compartida.
// NO demuestra Redis real ni dos instancias AWS.
func TestInfraRateLimitCoordinaPorCacheCompartida(t *testing.T) {
	compartida := infraCache.NewMemoryDistributedCache()
	nodoA := infraCache.NewRateLimiter(compartida)
	nodoB := infraCache.NewRateLimiter(compartida)
	ctx := context.Background()

	permitidas := 0
	denegadas := 0
	for i := 0; i < 4; i++ {
		limiter := nodoA
		if i%2 == 1 {
			limiter = nodoB
		}
		allowed, _, _, err := limiter.CheckLimit(ctx, "auth", "10.0.0.1", 2, time.Minute, true)
		if err != nil && !errors.Is(err, infraCache.ErrRateLimitExceeded) {
			t.Fatalf("error inesperado: %v", err)
		}
		if allowed && err == nil {
			permitidas++
		} else {
			denegadas++
		}
	}
	if permitidas != 2 || denegadas != 2 {
		t.Errorf("con caché compartida se esperaban 2/2; obtenido %d permitidas y %d denegadas", permitidas, denegadas)
	}
}
