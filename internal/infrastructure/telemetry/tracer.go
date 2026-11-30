package telemetry

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"net/http"
	"strings"
	"sync/atomic"
	"time"
)

type contextKey string

const (
	TraceParentHeader            = "traceparent"
	RequestIDHeader              = "x-request-id"
	traceContextKey   contextKey = "nexum-trace-context"

	// Límites de endurecimiento (D-110-01): el cliente no puede imponer
	// identificadores arbitrariamente largos ni valores no hexadecimales.
	maxRequestIDLength = 128
	traceIDHexLength   = 32
	spanIDHexLength    = 16
	traceFlagsHexLen   = 2
	traceVersionHexLen = 2
	traceVersionActual = "00"
)

// fallbackSequence solo se usa si el sistema no entrega entropía (nunca en Linux).
// Mantiene identificadores hexadecimales no nulos y únicos dentro del proceso.
var fallbackSequence uint64

// TraceSpan encapsula el identificador de rastreo W3C y metadatos de span local.
type TraceSpan struct {
	TraceID      string            `json:"trace_id"`
	SpanID       string            `json:"span_id"`
	ParentSpanID string            `json:"parent_span_id,omitempty"`
	TraceFlags   string            `json:"trace_flags"`
	RequestID    string            `json:"request_id"`
	Name         string            `json:"name"`
	StartTime    time.Time         `json:"start_time"`
	EndTime      time.Time         `json:"end_time,omitempty"`
	Attributes   map[string]string `json:"attributes,omitempty"`
	Err          error             `json:"-"`
}

// ExtractOrGenerateTraceContext extrae la cabecera traceparent W3C o genera un nuevo contexto.
// Formato W3C: version (00) - trace_id (32 hex) - parent_id (16 hex) - trace_flags (02 hex)
//
// D-110-01: solo se acepta un `traceparent` estrictamente válido (versión 00,
// identificadores hexadecimales en minúscula y no nulos). Cualquier variante
// inválida genera un contexto raíz nuevo en lugar de propagar datos no confiables.
// El `x-request-id` se acepta únicamente con longitud acotada y caracteres
// seguros; en caso contrario se sustituye por uno generado por el servidor.
func ExtractOrGenerateTraceContext(req *http.Request) *TraceSpan {
	span := &TraceSpan{
		RequestID:  sanitizeRequestID(req.Header.Get(RequestIDHeader)),
		StartTime:  time.Now(),
		Attributes: make(map[string]string),
	}
	if span.RequestID == "" {
		span.RequestID = generateRandomHex(16)
	}

	if traceID, parentID, flags, ok := parseTraceparent(req.Header.Get(TraceParentHeader)); ok {
		span.TraceID = traceID
		span.ParentSpanID = parentID
		span.TraceFlags = flags
		span.SpanID = generateRandomHex(8) // Nuevo span ID para el servidor local
		return span
	}

	// Generar nuevo contexto W3C raíz
	span.TraceID = generateRandomHex(16) // 16 bytes = 32 caracteres hex
	span.SpanID = generateRandomHex(8)   // 8 bytes = 16 caracteres hex
	span.TraceFlags = "01"               // Grabado / muestreado
	return span
}

// parseTraceparent valida la cabecera W3C completa. La versión futura se rechaza
// de forma deliberada: se prefiere generar un rastro nuevo antes que interpretar
// un formato que este servicio no conoce.
func parseTraceparent(raw string) (traceID, parentID, flags string, ok bool) {
	parts := strings.Split(raw, "-")
	if len(parts) != 4 {
		return "", "", "", false
	}
	if !isLowerHex(parts[0], traceVersionHexLen) || parts[0] != traceVersionActual {
		return "", "", "", false
	}
	if !isLowerHex(parts[1], traceIDHexLength) || isAllZero(parts[1]) {
		return "", "", "", false
	}
	if !isLowerHex(parts[2], spanIDHexLength) || isAllZero(parts[2]) {
		return "", "", "", false
	}
	if !isLowerHex(parts[3], traceFlagsHexLen) {
		return "", "", "", false
	}
	return parts[1], parts[2], parts[3], true
}

// SanitizeRequestID aplica la política de D-110-01 a cualquier identificador de
// correlación que llegue por cabecera. Devuelve cadena vacía si no es seguro;
// el llamador debe generar uno propio en ese caso.
func SanitizeRequestID(raw string) string { return sanitizeRequestID(raw) }

// sanitizeRequestID acepta solo identificadores acotados y con caracteres
// imprimibles seguros para logs y cabeceras. El espacio interno, los controles
// y cualquier símbolo fuera de [A-Za-z0-9._:-] se rechazan.
func sanitizeRequestID(raw string) string {
	id := strings.TrimSpace(raw)
	if id == "" || len(id) > maxRequestIDLength {
		return ""
	}
	for i := 0; i < len(id); i++ {
		c := id[i]
		switch {
		case c >= 'a' && c <= 'z', c >= 'A' && c <= 'Z', c >= '0' && c <= '9':
		case c == '-', c == '_', c == '.', c == ':':
		default:
			return ""
		}
	}
	return id
}

func isLowerHex(value string, length int) bool {
	if len(value) != length {
		return false
	}
	for i := 0; i < len(value); i++ {
		c := value[i]
		if (c < '0' || c > '9') && (c < 'a' || c > 'f') {
			return false
		}
	}
	return true
}

func isAllZero(value string) bool {
	for i := 0; i < len(value); i++ {
		if value[i] != '0' {
			return false
		}
	}
	return value != ""
}

// InjectTraceContextContext injecta el TraceSpan en el context.Context.
func InjectTraceContext(ctx context.Context, span *TraceSpan) context.Context {
	return context.WithValue(ctx, traceContextKey, span)
}

// FromContext obtiene el TraceSpan del contexto o nil si no existe.
func FromContext(ctx context.Context) *TraceSpan {
	if ctx == nil {
		return nil
	}
	span, ok := ctx.Value(traceContextKey).(*TraceSpan)
	if !ok {
		return nil
	}
	return span
}

// StartChildSpan crea un span hijo manteniendo el mismo TraceID pero con nuevo SpanID.
func StartChildSpan(ctx context.Context, name string) (context.Context, *TraceSpan) {
	parent := FromContext(ctx)
	child := &TraceSpan{
		Name:       name,
		StartTime:  time.Now(),
		Attributes: make(map[string]string),
	}

	if parent != nil {
		child.TraceID = parent.TraceID
		child.ParentSpanID = parent.SpanID
		child.TraceFlags = parent.TraceFlags
		child.RequestID = parent.RequestID
	} else {
		child.TraceID = generateRandomHex(16)
		child.TraceFlags = "01"
		child.RequestID = generateRandomHex(16)
	}
	child.SpanID = generateRandomHex(8)

	return InjectTraceContext(ctx, child), child
}

// End finaliza el span registrando el tiempo de fin.
func (s *TraceSpan) End() {
	s.EndTime = time.Now()
}

// SetAttribute añade un metadato seguro al span, ignorando datos sensibles.
func (s *TraceSpan) SetAttribute(key, value string) {
	if s.Attributes == nil {
		s.Attributes = make(map[string]string)
	}
	s.Attributes[key] = RedactSensitiveString(value)
}

// W3CTraceparent devuelve la representación canónica W3C traceparent.
func (s *TraceSpan) W3CTraceparent() string {
	return fmt.Sprintf("00-%s-%s-%s", s.TraceID, s.SpanID, s.TraceFlags)
}

func generateRandomHex(byteCount int) string {
	b := make([]byte, byteCount)
	if _, err := rand.Read(b); err == nil {
		return hex.EncodeToString(b)
	}
	// Fallback fail-safe si el SO no entrega entropía: nunca se devuelven ceros
	// (W3C prohíbe trace-id/span-id nulos). Incluye tiempo, proceso y secuencia.
	seq := atomic.AddUint64(&fallbackSequence, 1)
	sum := sha256.Sum256([]byte(fmt.Sprintf("%d-%d-%d", time.Now().UnixNano(), byteCount, seq)))
	out := hex.EncodeToString(sum[:])
	if len(out) < byteCount*2 {
		for len(out) < byteCount*2 {
			next := sha256.Sum256([]byte(out))
			out += hex.EncodeToString(next[:])
		}
	}
	return out[:byteCount*2]
}
