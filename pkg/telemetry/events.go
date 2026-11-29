package telemetry

// H09-3: eventos canonicos de observabilidad para CloudWatch metric filters.
//
// Los filtros del modulo `observabilidad` esperan EXACTAMENTE estos campos en
// el JSON de log (top-level, sin anidar):
//
//	{ $.event = "startup" }                          -> build_version, node
//	{ $.event = "worker_heartbeat" && $.worker = X } -> lease_held, processed, failed
//	{ $.event = "fcm_send" && $.status = "error" }   -> error_class, http_code
//	{ $.event = "scheduler_tick" }                   -> schedule_lag_seconds, ...
//
// Nunca se incluyen tokens, credenciales, correos ni identificadores de usuario:
// solo contadores agregados, clases de error y estados.

import (
	"context"
	"log/slog"
	"os"
	"runtime/debug"
	"strings"
	"time"
)

const (
	// EventStartup se emite una vez por proceso al arrancar.
	EventStartup = "startup"
	// EventWorkerHeartbeat se emite periodicamente por cada worker activo.
	EventWorkerHeartbeat = "worker_heartbeat"
	// EventFCMSend se emite por cada intento de envio push (ok/error).
	EventFCMSend = "fcm_send"
	// EventSchedulerTick se emite en cada ciclo del scheduler de recordatorios.
	EventSchedulerTick = "scheduler_tick"
	// EventAWSError se emite cuando una dependencia AWS devuelve AccessDenied.
	EventAWSError = "aws_error"
	// EventBuildIdentity se emite al arrancar con la conciliacion entre la version
	// declarada del despliegue y la revision VCS embebida en el binario.
	EventBuildIdentity = "build_identity"
)

const (
	WorkerFCM      = "fcm_outbox"
	WorkerSched    = "scheduler"
	WorkerReadAll  = "readall"
	WorkerPurge    = "purge"
	DefaultLatido  = 60 * time.Second
	claveVersion   = "NEXUM_BUILD_VERSION"
	claveNodeID    = "NEXUM_NODE_ID"
	claveRevision  = "vcs.revision"
	versionUnknown = "unknown"
)

// EventLogger emite los eventos canonicos. Es seguro con logger nil (no hace nada).
type EventLogger struct {
	logger *slog.Logger
}

// NewEventLogger construye el emisor sobre el logger estructurado existente.
func NewEventLogger(logger *slog.Logger) *EventLogger {
	return &EventLogger{logger: logger}
}

// BuildVersion devuelve la version del binario sin inventarla. El orden importa:
//
//  1. NEXUM_BUILD_VERSION, que el bootstrap deriva de la ruta S3 del release
//     publicado (`releases/vX.Y.Z+sha12/...`). Es el unico valor con la forma
//     exacta que exigen los metric filters (`vX.Y.Z+sha12`); el SHA corto de
//     `-buildvcs` tiene 7 caracteres y nunca coincidiria con `version_esperada`.
//  2. Informacion embebida por el build (-buildvcs).
//  3. `unknown` explicito, nunca vacio.
func BuildVersion() string {
	if version := strings.TrimSpace(os.Getenv(claveVersion)); version != "" {
		return version
	}
	if info, ok := debug.ReadBuildInfo(); ok {
		version := strings.TrimSpace(info.Main.Version)
		if version != "" && version != "(devel)" {
			return version
		}
		for _, ajuste := range info.Settings {
			if ajuste.Key == "vcs.revision" && len(ajuste.Value) >= 7 {
				return ajuste.Value[:7]
			}
		}
	}
	return versionUnknown
}

// NodeID devuelve un identificador de nodo no sensible (hostname de la EC2).
func NodeID() string {
	if valor := strings.TrimSpace(os.Getenv(claveNodeID)); valor != "" {
		return valor
	}
	if host, err := os.Hostname(); err == nil && strings.TrimSpace(host) != "" {
		return host
	}
	return versionUnknown
}

// Estados de la conciliacion de identidad del release.
const (
	// IdentidadCoincide: el sha del release declarado es prefijo de la revision
	// con la que se compilo el binario.
	IdentidadCoincide = "COINCIDE"
	// IdentidadDiscrepancia: el artefacto NO proviene del commit que declara.
	IdentidadDiscrepancia = "DISCREPANCIA"
	// IdentidadSinRevision: el binario no lleva `vcs.revision` (build sin VCS).
	IdentidadSinRevision = "SIN_REVISION_EMBEBIDA"
	// IdentidadSinSha: la version declarada no tiene sufijo `+<sha>`.
	IdentidadSinSha = "VERSION_SIN_SHA"
	// IdentidadNoAplica: no hay version declarada; se usa la embebida.
	IdentidadNoAplica = "NO_APLICA"
)

// IdentidadRelease es la conciliacion entre lo que el despliegue declara y lo que
// el binario lleva grabado. El SHA de un commit no es un secreto: puede figurar en
// logs y metricas.
type IdentidadRelease struct {
	VersionDeclarada string
	RevisionEmbebida string
	ShaDeclarado     string
	Estado           string
}

// RevisionEmbebida devuelve la revision VCS completa que `-buildvcs` grabo en el
// binario, o cadena vacia si el build no la incluye.
func RevisionEmbebida() string {
	info, ok := debug.ReadBuildInfo()
	if !ok {
		return ""
	}
	for _, ajuste := range info.Settings {
		if ajuste.Key == claveRevision {
			return strings.TrimSpace(ajuste.Value)
		}
	}
	return ""
}

// ReconciliarIdentidadRelease comprueba que el binario se compilo desde el commit
// que el release declara. `NEXUM_BUILD_VERSION` lo deriva el bootstrap de la ruta
// S3 publicada (`releases/vX.Y.Z+sha12/...`), pero una variable de entorno no
// demuestra por si sola el origen del artefacto: la prueba es que su sufijo sha
// sea prefijo de la revision real embebida por el compilador.
//
// Una discrepancia es un defecto de cadena de suministro (artefacto de otro
// commit, promocion cruzada, ruta manipulada), no un detalle cosmetico.
func ReconciliarIdentidadRelease(version, revision string) IdentidadRelease {
	identidad := IdentidadRelease{
		VersionDeclarada: strings.TrimSpace(version),
		RevisionEmbebida: strings.TrimSpace(revision),
		Estado:           IdentidadNoAplica,
	}
	if identidad.VersionDeclarada == "" || identidad.VersionDeclarada == versionUnknown {
		return identidad
	}
	if i := strings.LastIndex(identidad.VersionDeclarada, "+"); i >= 0 {
		identidad.ShaDeclarado = strings.ToLower(strings.TrimSpace(identidad.VersionDeclarada[i+1:]))
	}
	if identidad.ShaDeclarado == "" || !esShaHex(identidad.ShaDeclarado) {
		identidad.Estado = IdentidadSinSha
		return identidad
	}
	if identidad.RevisionEmbebida == "" {
		identidad.Estado = IdentidadSinRevision
		return identidad
	}
	if strings.HasPrefix(strings.ToLower(identidad.RevisionEmbebida), identidad.ShaDeclarado) {
		identidad.Estado = IdentidadCoincide
		return identidad
	}
	identidad.Estado = IdentidadDiscrepancia
	return identidad
}

func esShaHex(valor string) bool {
	if len(valor) < 7 || len(valor) > 40 {
		return false
	}
	for _, caracter := range valor {
		if (caracter < '0' || caracter > '9') && (caracter < 'a' || caracter > 'f') {
			return false
		}
	}
	return true
}

// BuildIdentity registra la conciliacion. Una discrepancia se emite como ERROR
// para que sea visible en CloudWatch y en la consola de arranque; no se oculta
// como advertencia. El proceso sigue sirviendo para no provocar una caida por un
// problema de etiquetado, pero el hecho queda registrado y es detectable.
func (e *EventLogger) BuildIdentity(ctx context.Context, identidad IdentidadRelease) {
	if e == nil || e.logger == nil {
		return
	}
	atributos := []any{
		slog.String("event", EventBuildIdentity),
		slog.String("build_version", identidad.VersionDeclarada),
		slog.String("vcs_revision", identidad.RevisionEmbebida),
		slog.String("declared_sha", identidad.ShaDeclarado),
		slog.String("build_identity", identidad.Estado),
	}
	if identidad.Estado == IdentidadDiscrepancia {
		e.logger.ErrorContext(ctx, "el binario no proviene del commit declarado", atributos...)
		return
	}
	e.logger.InfoContext(ctx, "identidad de release", atributos...)
}

// Startup registra el arranque una sola vez.
func (e *EventLogger) Startup(ctx context.Context, version, node string) {
	if e == nil || e.logger == nil {
		return
	}
	e.logger.InfoContext(ctx, "arranque del proceso",
		slog.String("event", EventStartup),
		slog.String("build_version", version),
		slog.String("node", node),
	)
}

// WorkerHeartbeat registra el latido de un worker activo.
func (e *EventLogger) WorkerHeartbeat(ctx context.Context, worker string, leaseHeld bool, processed, failed int64) {
	if e == nil || e.logger == nil {
		return
	}
	e.logger.InfoContext(ctx, "latido de worker",
		slog.String("event", EventWorkerHeartbeat),
		slog.String("worker", worker),
		slog.Bool("lease_held", leaseHeld),
		slog.Int64("processed", processed),
		slog.Int64("failed", failed),
	)
}

// FCMSend registra un intento de envio push sin token ni credencial.
func (e *EventLogger) FCMSend(ctx context.Context, ok bool, errorClass string, httpCode int) {
	if e == nil || e.logger == nil {
		return
	}
	estado := "error"
	if ok {
		estado = "ok"
		errorClass = ""
		httpCode = 0
	}
	atributos := []slog.Attr{
		slog.String("event", EventFCMSend),
		slog.String("status", estado),
	}
	if !ok {
		if errorClass == "" {
			errorClass = "DESCONOCIDO"
		}
		atributos = append(atributos, slog.String("error_class", errorClass))
		if httpCode > 0 {
			atributos = append(atributos, slog.Int("http_code", httpCode))
		}
	}
	e.logger.LogAttrs(ctx, slog.LevelInfo, "envio FCM", atributos...)
}

// SchedulerTick registra un ciclo del scheduler con contadores agregados.
func (e *EventLogger) SchedulerTick(ctx context.Context, lagSeconds int64, reclamadas, encoladas, completadas, abandonadas int) {
	if e == nil || e.logger == nil {
		return
	}
	e.logger.InfoContext(ctx, "ciclo del scheduler",
		slog.String("event", EventSchedulerTick),
		slog.Int64("schedule_lag_seconds", lagSeconds),
		slog.Int("reclamadas", reclamadas),
		slog.Int("encoladas", encoladas),
		slog.Int("completadas", completadas),
		slog.Int("abandonadas", abandonadas),
	)
}

// AWSError registra un AccessDenied u otro error de dependencia AWS por codigo.
func (e *EventLogger) AWSError(ctx context.Context, code string) {
	if e == nil || e.logger == nil {
		return
	}
	if strings.TrimSpace(code) == "" {
		code = "DESCONOCIDO"
	}
	e.logger.WarnContext(ctx, "error de AWS",
		slog.String("event", EventAWSError),
		slog.String("error_code", code),
	)
}

// Latir emite worker_heartbeat cada intervalo hasta cancelar el contexto. No
// bloquea el apagado: el llamador no espera a esta goroutine.
func Latir(ctx context.Context, logger *slog.Logger, worker string, intervalo time.Duration) {
	if ctx == nil {
		return
	}
	if intervalo <= 0 {
		intervalo = DefaultLatido
	}
	emisor := NewEventLogger(logger)
	emisor.WorkerHeartbeat(ctx, worker, false, 0, 0)
	ticker := time.NewTicker(intervalo)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
			emisor.WorkerHeartbeat(ctx, worker, false, 0, 0)
		}
	}
}
