package telemetry

import (
	"bytes"
	"context"
	"encoding/json"
	"log/slog"
	"strings"
	"testing"
	"time"
)

func leerEventos(t *testing.T, buf *bytes.Buffer) []map[string]any {
	t.Helper()
	crudo := strings.TrimSpace(buf.String())
	if crudo == "" {
		return nil
	}
	var eventos []map[string]any
	for _, linea := range strings.Split(crudo, "\n") {
		var evento map[string]any
		if err := json.Unmarshal([]byte(linea), &evento); err != nil {
			t.Fatalf("linea no es JSON: %q: %v", linea, err)
		}
		eventos = append(eventos, evento)
	}
	return eventos
}

func nuevoEmisor(t *testing.T) (*EventLogger, *bytes.Buffer) {
	t.Helper()
	buf := &bytes.Buffer{}
	return NewEventLogger(NewJSONLogger(buf, 0)), buf
}

func TestStartupEmiteCamposDelMetricFilter(t *testing.T) {
	emisor, buf := nuevoEmisor(t)
	emisor.Startup(context.Background(), "v0.21.4+5bef784b2d1c", "i-0123456789abcdef0")

	eventos := leerEventos(t, buf)
	if len(eventos) != 1 {
		t.Fatalf("eventos=%d", len(eventos))
	}
	evento := eventos[0]
	if evento["event"] != EventStartup {
		t.Fatalf("event=%v", evento["event"])
	}
	if evento["build_version"] != "v0.21.4+5bef784b2d1c" {
		t.Fatalf("build_version=%v", evento["build_version"])
	}
	if evento["node"] != "i-0123456789abcdef0" {
		t.Fatalf("node=%v", evento["node"])
	}
}

func TestWorkerHeartbeatEmiteCamposDelMetricFilter(t *testing.T) {
	emisor, buf := nuevoEmisor(t)
	emisor.WorkerHeartbeat(context.Background(), WorkerSched, true, 7, 2)

	evento := leerEventos(t, buf)[0]
	if evento["event"] != EventWorkerHeartbeat || evento["worker"] != WorkerSched {
		t.Fatalf("evento=%v", evento)
	}
	if evento["lease_held"] != true || evento["processed"] != float64(7) || evento["failed"] != float64(2) {
		t.Fatalf("contadores=%v", evento)
	}
}

func TestFCMSendOkSinClaseNiToken(t *testing.T) {
	emisor, buf := nuevoEmisor(t)
	emisor.FCMSend(context.Background(), true, "IGNORADO", 200)

	evento := leerEventos(t, buf)[0]
	if evento["event"] != EventFCMSend || evento["status"] != "ok" {
		t.Fatalf("evento=%v", evento)
	}
	if _, existe := evento["error_class"]; existe {
		t.Fatalf("ok no debe llevar error_class: %v", evento)
	}
	if _, existe := evento["http_code"]; existe {
		t.Fatalf("ok no debe llevar http_code: %v", evento)
	}
	for clave := range evento {
		if strings.Contains(strings.ToLower(clave), "token") || strings.Contains(strings.ToLower(clave), "credential") {
			t.Fatalf("campo sensible en el evento: %s", clave)
		}
	}
}

func TestFCMSendErrorClasificado(t *testing.T) {
	emisor, buf := nuevoEmisor(t)
	emisor.FCMSend(context.Background(), false, "UNREGISTERED", 404)

	evento := leerEventos(t, buf)[0]
	if evento["event"] != EventFCMSend || evento["status"] != "error" {
		t.Fatalf("evento=%v", evento)
	}
	if evento["error_class"] != "UNREGISTERED" || evento["http_code"] != float64(404) {
		t.Fatalf("clase/codigo=%v", evento)
	}

	emisor2, buf2 := nuevoEmisor(t)
	emisor2.FCMSend(context.Background(), false, "", 0)
	evento2 := leerEventos(t, buf2)[0]
	if evento2["error_class"] != "DESCONOCIDO" {
		t.Fatalf("clase por defecto=%v", evento2)
	}
}

func TestSchedulerTickEmiteLagYContadores(t *testing.T) {
	emisor, buf := nuevoEmisor(t)
	emisor.SchedulerTick(context.Background(), 420, 3, 2, 1, 0)

	evento := leerEventos(t, buf)[0]
	if evento["event"] != EventSchedulerTick {
		t.Fatalf("evento=%v", evento)
	}
	if evento["schedule_lag_seconds"] != float64(420) {
		t.Fatalf("lag=%v", evento["schedule_lag_seconds"])
	}
	if evento["reclamadas"] != float64(3) || evento["encoladas"] != float64(2) ||
		evento["completadas"] != float64(1) || evento["abandonadas"] != float64(0) {
		t.Fatalf("contadores=%v", evento)
	}
}

func TestAWSErrorPorCodigo(t *testing.T) {
	emisor, buf := nuevoEmisor(t)
	emisor.AWSError(context.Background(), "AccessDenied")

	evento := leerEventos(t, buf)[0]
	if evento["event"] != EventAWSError || evento["error_code"] != "AccessDenied" {
		t.Fatalf("evento=%v", evento)
	}
	if evento["level"] != "WARN" {
		t.Fatalf("level=%v", evento["level"])
	}
}

func TestLatirSeDetieneConElContexto(t *testing.T) {
	buf := &bytes.Buffer{}
	logger := NewJSONLogger(buf, 0)
	ctx, cancelar := context.WithCancel(context.Background())

	go Latir(ctx, logger, WorkerFCM, 5*time.Millisecond)
	time.Sleep(40 * time.Millisecond)
	cancelar()
	time.Sleep(20 * time.Millisecond)

	antes := len(leerEventos(t, buf))
	time.Sleep(30 * time.Millisecond)
	despues := len(leerEventos(t, buf))

	if antes < 2 {
		t.Fatalf("latidos insuficientes: %d", antes)
	}
	if despues != antes {
		t.Fatalf("el latido continuo tras cancelar: %d -> %d", antes, despues)
	}
	for _, evento := range leerEventos(t, buf) {
		if evento["worker"] != WorkerFCM || evento["event"] != EventWorkerHeartbeat {
			t.Fatalf("evento inesperado: %v", evento)
		}
	}
}

func TestLoggerNilNoEntraEnPanico(t *testing.T) {
	emisor := NewEventLogger(nil)
	ctx := context.Background()
	emisor.Startup(ctx, "v", "n")
	emisor.WorkerHeartbeat(ctx, WorkerPurge, false, 0, 0)
	emisor.FCMSend(ctx, false, "X", 500)
	emisor.SchedulerTick(ctx, 0, 0, 0, 0, 0)
	emisor.AWSError(ctx, "AccessDenied")
}

func TestLaRedaccionDePIISigueActiva(t *testing.T) {
	buf := &bytes.Buffer{}
	logger := NewJSONLogger(buf, 0)
	logger.Info("prueba", "token", "secreto", "password", "secreto", "event", EventFCMSend)

	evento := leerEventos(t, buf)[0]
	if evento["token"] != RedactedMask || evento["password"] != RedactedMask {
		t.Fatalf("redaccion no aplicada: %v", evento)
	}
}

func TestBuildVersionYNodeNoVacios(t *testing.T) {
	if strings.TrimSpace(BuildVersion()) == "" {
		t.Fatal("BuildVersion vacia")
	}
	if strings.TrimSpace(NodeID()) == "" {
		t.Fatal("NodeID vacio")
	}
}

func TestBuildVersionPrefiereEntornoExplicito(t *testing.T) {
	t.Setenv("NEXUM_BUILD_VERSION", "v0.22.1+f70015366c7c")
	if got := BuildVersion(); got != "v0.22.1+f70015366c7c" {
		t.Fatalf("BuildVersion=%q, se esperaba el valor explicito del despliegue", got)
	}
}

func TestNodeIDPrefiereEntornoExplicito(t *testing.T) {
	t.Setenv("NEXUM_NODE_ID", "i-0123456789abcdef0")
	if got := NodeID(); got != "i-0123456789abcdef0" {
		t.Fatalf("NodeID=%q, se esperaba el instance-id del despliegue", got)
	}
}

// H09-90: la version declarada debe corresponder con la revision embebida por
// `-buildvcs`. Una variable de entorno, sola, no demuestra el origen del binario.
func TestReconciliarIdentidadRelease(t *testing.T) {
	casos := []struct {
		nombre   string
		version  string
		revision string
		esperado string
		shaVisto string
	}{
		{
			nombre:   "coincide el sha12 del release",
			version:  "v0.22.1+08fedef74339",
			revision: "08fedef74339c90450537e76c4e9083b848ca249",
			esperado: IdentidadCoincide,
			shaVisto: "08fedef74339",
		},
		{
			nombre:   "discrepancia: otro commit",
			version:  "v0.22.1+08fedef74339",
			revision: "a16ab955b7caea47f94ead2d7f49d409a7157a33",
			esperado: IdentidadDiscrepancia,
			shaVisto: "08fedef74339",
		},
		{
			nombre:   "sin revision embebida",
			version:  "v0.22.1+08fedef74339",
			revision: "",
			esperado: IdentidadSinRevision,
			shaVisto: "08fedef74339",
		},
		{
			nombre:   "version sin sufijo sha",
			version:  "0.22.1",
			revision: "08fedef74339c90450537e76c4e9083b848ca249",
			esperado: IdentidadSinSha,
		},
		{
			nombre:   "sin version declarada",
			version:  "",
			revision: "08fedef74339c90450537e76c4e9083b848ca249",
			esperado: IdentidadNoAplica,
		},
		{
			nombre:   "version unknown",
			version:  "unknown",
			revision: "08fedef74339c90450537e76c4e9083b848ca249",
			esperado: IdentidadNoAplica,
		},
	}
	for _, caso := range casos {
		t.Run(caso.nombre, func(t *testing.T) {
			got := ReconciliarIdentidadRelease(caso.version, caso.revision)
			if got.Estado != caso.esperado {
				t.Fatalf("estado=%q, se esperaba %q", got.Estado, caso.esperado)
			}
			if caso.shaVisto != "" && got.ShaDeclarado != caso.shaVisto {
				t.Fatalf("sha declarado=%q, se esperaba %q", got.ShaDeclarado, caso.shaVisto)
			}
		})
	}
}

func TestBuildIdentityRegistraDiscrepanciaComoError(t *testing.T) {
	var buf bytes.Buffer
	logger := NewJSONLogger(&buf, slog.LevelInfo)
	identidad := ReconciliarIdentidadRelease("v0.22.1+08fedef74339", "a16ab955b7caea47f94ead2d7f49d409a7157a33")
	NewEventLogger(logger).BuildIdentity(context.Background(), identidad)

	eventos := leerEventos(t, &buf)
	if len(eventos) != 1 {
		t.Fatalf("eventos=%d, se esperaba 1", len(eventos))
	}
	evento := eventos[0]
	if evento["event"] != EventBuildIdentity {
		t.Fatalf("event=%v", evento["event"])
	}
	if evento["build_identity"] != IdentidadDiscrepancia {
		t.Fatalf("build_identity=%v", evento["build_identity"])
	}
	if evento["level"] != "ERROR" {
		t.Fatalf("level=%v, una discrepancia no puede pasar como INFO", evento["level"])
	}
	// El SHA no es un secreto, pero no se deben filtrar tokens ni credenciales.
	if _, existe := evento["refreshToken"]; existe {
		t.Fatal("el evento no debe contener tokens")
	}
}

func TestBuildIdentityCoincidenteEsInfo(t *testing.T) {
	var buf bytes.Buffer
	logger := NewJSONLogger(&buf, slog.LevelInfo)
	identidad := ReconciliarIdentidadRelease("v0.22.1+08fedef74339", "08fedef74339c90450537e76c4e9083b848ca249")
	NewEventLogger(logger).BuildIdentity(context.Background(), identidad)

	eventos := leerEventos(t, &buf)
	if len(eventos) != 1 {
		t.Fatalf("eventos=%d, se esperaba 1", len(eventos))
	}
	if eventos[0]["level"] != "INFO" {
		t.Fatalf("level=%v", eventos[0]["level"])
	}
	if eventos[0]["build_identity"] != IdentidadCoincide {
		t.Fatalf("build_identity=%v", eventos[0]["build_identity"])
	}
}
