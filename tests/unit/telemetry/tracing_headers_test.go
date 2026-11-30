package telemetry_test

import (
	"net/http"
	"net/http/httptest"
	"regexp"
	"strings"
	"testing"

	infraTelemetry "github.com/nexumpr/Nexum-Backend/internal/infrastructure/telemetry"
	"github.com/nexumpr/Nexum-Backend/internal/transport/http/middleware"
)

const (
	traceValido  = "4bf92f3577b34da6a3ce929d0e0e4736"
	parentValido = "00f067aa0ba902b7"
)

var traceparentCanonico = regexp.MustCompile(`^00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}$`)

func peticionConTrace(traceparent string, requestID string) *http.Request {
	req := httptest.NewRequest(http.MethodGet, "/api/v1/health/live", nil)
	if traceparent != "" {
		req.Header.Set(infraTelemetry.TraceParentHeader, traceparent)
	}
	if requestID != "" {
		req.Header.Set(infraTelemetry.RequestIDHeader, requestID)
	}
	return req
}

func esHexMinuscula(valor string) bool {
	if valor == "" {
		return false
	}
	for i := 0; i < len(valor); i++ {
		c := valor[i]
		if (c < '0' || c > '9') && (c < 'a' || c > 'f') {
			return false
		}
	}
	return true
}

func esTodoCeros(valor string) bool {
	return valor != "" && strings.Trim(valor, "0") == ""
}

func TestTraceparentValidoSePropaga(t *testing.T) {
	span := infraTelemetry.ExtractOrGenerateTraceContext(
		peticionConTrace("00-"+traceValido+"-"+parentValido+"-01", "req-1"),
	)
	if span.TraceID != traceValido {
		t.Errorf("traceId esperado %q, obtenido %q", traceValido, span.TraceID)
	}
	if span.ParentSpanID != parentValido {
		t.Errorf("parentSpanId esperado %q, obtenido %q", parentValido, span.ParentSpanID)
	}
	if span.TraceFlags != "01" {
		t.Errorf("traceFlags esperado 01, obtenido %q", span.TraceFlags)
	}
	if len(span.SpanID) != 16 || !esHexMinuscula(span.SpanID) || esTodoCeros(span.SpanID) {
		t.Errorf("spanId debe ser 16 hex no nulo, obtenido %q", span.SpanID)
	}
	if span.RequestID != "req-1" {
		t.Errorf("requestId esperado req-1, obtenido %q", span.RequestID)
	}
}

func TestTraceparentInvalidoGeneraContextoRaiz(t *testing.T) {
	casos := map[string]string{
		"basura":              "basura",
		"sin flags":           "00-" + traceValido + "-" + parentValido,
		"trace-id corto":      "00-corto-" + parentValido + "-01",
		"trace-id no hex":     "00-" + strings.Repeat("z", 32) + "-" + parentValido + "-01",
		"trace-id mayusculas": "00-" + strings.ToUpper(traceValido) + "-" + parentValido + "-01",
		"trace-id nulo":       "00-" + strings.Repeat("0", 32) + "-" + parentValido + "-01",
		"parent nulo":         "00-" + traceValido + "-" + strings.Repeat("0", 16) + "-01",
		"flags no hex":        "00-" + traceValido + "-" + parentValido + "-zz",
		"version futura":      "01-" + traceValido + "-" + parentValido + "-01",
		"version ff":          "ff-" + traceValido + "-" + parentValido + "-01",
		"espacios":            " 00-" + traceValido + "-" + parentValido + "-01",
	}
	for nombre, cabecera := range casos {
		t.Run(nombre, func(t *testing.T) {
			span := infraTelemetry.ExtractOrGenerateTraceContext(peticionConTrace(cabecera, ""))
			if span.TraceID == traceValido || strings.Contains(span.TraceID, "zzzz") {
				t.Fatalf("cabecera inválida %q no debe propagarse; traceId=%q", cabecera, span.TraceID)
			}
			if len(span.TraceID) != 32 || !esHexMinuscula(span.TraceID) || esTodoCeros(span.TraceID) {
				t.Errorf("traceId generado inválido: %q", span.TraceID)
			}
			if len(span.SpanID) != 16 || !esHexMinuscula(span.SpanID) || esTodoCeros(span.SpanID) {
				t.Errorf("spanId generado inválido: %q", span.SpanID)
			}
			if span.TraceFlags != "01" {
				t.Errorf("traceFlags del contexto raíz debe ser 01, obtenido %q", span.TraceFlags)
			}
			if !traceparentCanonico.MatchString(span.W3CTraceparent()) {
				t.Errorf("traceparent generado no canónico: %q", span.W3CTraceparent())
			}
		})
	}
}

func TestRequestIDSeguroSeConserva(t *testing.T) {
	for _, requestID := range []string{
		"req-1",
		"550e8400-e29b-41d4-a716-446655440000",
		"trace:plataforma.abc_DEF-123",
		strings.Repeat("a", 128),
	} {
		span := infraTelemetry.ExtractOrGenerateTraceContext(peticionConTrace("", requestID))
		if span.RequestID != requestID {
			t.Errorf("requestId seguro %q debe conservarse, obtenido %q", requestID, span.RequestID)
		}
	}
}

func TestRequestIDNoSeguroSeSustituye(t *testing.T) {
	for _, requestID := range []string{
		strings.Repeat("a", 129),
		"con espacio",
		"con/slash",
		"con;comando",
		"con\nsalto",
		"conñ",
	} {
		span := infraTelemetry.ExtractOrGenerateTraceContext(peticionConTrace("", requestID))
		if span.RequestID == requestID {
			t.Fatalf("requestId no seguro %q no debe propagarse", requestID)
		}
		if len(span.RequestID) != 32 || !esHexMinuscula(span.RequestID) || esTodoCeros(span.RequestID) {
			t.Errorf("requestId generado inválido para %q: %q", requestID, span.RequestID)
		}
	}
}

func TestTraceIDForResponseNoPropagaCabecerasNoSeguras(t *testing.T) {
	req := peticionConTrace("", strings.Repeat("x", 5000))
	if got := middleware.TraceIDForResponse(req); got != "" {
		t.Errorf("un X-Request-ID no seguro no debe llegar al envelope: %q", got)
	}
	req.Header.Del(infraTelemetry.RequestIDHeader)
	req.Header.Set("X-Trace-ID", "con espacio")
	if got := middleware.TraceIDForResponse(req); got != "" {
		t.Errorf("un X-Trace-ID no seguro no debe llegar al envelope: %q", got)
	}
	reqValida := peticionConTrace("", "req-1")
	if got := middleware.TraceIDForResponse(reqValida); got != "req-1" {
		t.Errorf("requestId seguro esperado req-1, obtenido %q", got)
	}
}

func TestMiddlewareSoloPropagaIdentificadoresSaneados(t *testing.T) {
	handler := middleware.TraceMiddleware()(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusNoContent)
	}))

	// Entrada hostil: requestId gigante y traceparent no hexadecimal.
	req := peticionConTrace(
		"00-"+strings.Repeat("z", 32)+"-"+parentValido+"-01",
		strings.Repeat("b", 5000),
	)
	rec := httptest.NewRecorder()
	handler.ServeHTTP(rec, req)

	requestID := rec.Header().Get(infraTelemetry.RequestIDHeader)
	if len(requestID) != 32 || !esHexMinuscula(requestID) || esTodoCeros(requestID) {
		t.Errorf("X-Request-ID de respuesta no saneado: %q", requestID)
	}
	traceparent := rec.Header().Get(infraTelemetry.TraceParentHeader)
	if !traceparentCanonico.MatchString(traceparent) || strings.Contains(traceparent, "zzzz") {
		t.Errorf("traceparent de respuesta no saneado: %q", traceparent)
	}

	// Entrada válida: se conserva el requestId y el trace-id recibido.
	reqValida := peticionConTrace("00-"+traceValido+"-"+parentValido+"-01", "req-plataforma-1")
	recValida := httptest.NewRecorder()
	handler.ServeHTTP(recValida, reqValida)
	if got := recValida.Header().Get(infraTelemetry.RequestIDHeader); got != "req-plataforma-1" {
		t.Errorf("requestId válido no propagado: %q", got)
	}
	if got := recValida.Header().Get(infraTelemetry.TraceParentHeader); !strings.HasPrefix(got, "00-"+traceValido+"-") || !traceparentCanonico.MatchString(got) {
		t.Errorf("traceparent válido no propagado correctamente: %q", got)
	}
}
