package transport_test

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	internalhttp "github.com/nexumpr/Nexum-Backend/internal/transport/http"
)

// E002 (publica): un Content-Type distinto de application/json se rechaza con 4xx contractual
// antes de tocar credenciales; el error no refleja la contrasena ni datos internos. Cierra la
// brecha de la matriz H09 (el contrato de login ya cubria propiedad desconocida y JSON roto).
func TestLoginHandlerContentTypeInvalido(t *testing.T) {
	for _, ctype := range []string{"text/plain", "application/x-www-form-urlencoded", ""} {
		t.Run("ct="+ctype, func(t *testing.T) {
			limitador := &capturaLimiter{allow: true, retryAfter: 30 * time.Second}
			handler := internalhttp.NewLoginHandler(nuevoServicioLogin(t), limitador, silencioso())
			req := httptest.NewRequest(http.MethodPost, "/api/v1/auth/login",
				strings.NewReader(`{"email":"usuario.prueba@example.com","password":"ExamplePassphrase#2026"}`))
			if ctype != "" {
				req.Header.Set("Content-Type", ctype)
			}
			req.RemoteAddr = "10.42.1.10:443"
			rec := httptest.NewRecorder()
			handler.ServeHTTP(rec, req)

			if rec.Code != http.StatusBadRequest && rec.Code != http.StatusUnsupportedMediaType {
				t.Fatalf("esperado 400/415, obtenido %d: %s", rec.Code, rec.Body.String())
			}
			cuerpo := rec.Body.String()
			if !strings.Contains(cuerpo, `"error"`) || strings.Contains(cuerpo, "ExamplePassphrase") || strings.Contains(strings.ToLower(cuerpo), "goroutine") {
				t.Fatalf("sobre de error no contractual o con fuga: %s", cuerpo)
			}
		})
	}
}
