// Command harness levanta una API HTTP real en loopback para el escaneo DAST de
// H09 (FRENTE B). No es parte del runtime de producción y no se compone en
// cmd/server.
//
// Propósito:
//   - Reutilizar el Router y la cadena de middleware REALES (Trace, RequestLog,
//     Recovery, SecurityHeaders, CORS) tal como los monta NewHTTPServer.
//   - Montar handlers reales del producto donde existe un doble de prueba
//     intercambiable, con datos 100 % sintéticos y un usuario sintético.
//   - Emitir un JWT RS256 firmado con una clave generada en ejecución para que
//     ZAP pueda inyectarlo mediante ZAP_AUTH_HEADER_VALUE y ejercitar rutas
//     protegidas de verdad (respuestas 200 autenticadas).
//
// Límites de seguridad:
//   - Escucha exclusivamente en 127.0.0.1 (se rechaza cualquier otra dirección).
//   - No consulta AWS, Redis, SES ni Internet.
//   - No escribe datos financieros reales: los almacenes son mapas en memoria.
//   - El token se escribe en un archivo fuera del repositorio y NUNCA se imprime
//     por stdout/stderr ni se registra en la auditoría.
package main

import (
	"context"
	"crypto/rand"
	"crypto/rsa"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"log/slog"
	"net"
	"net/http"
	"os"
	"os/signal"
	"strings"
	"sync"
	"syscall"
	"time"

	appIdentity "github.com/nexumpr/Nexum-Backend/internal/application/identity"
	appPrefs "github.com/nexumpr/Nexum-Backend/internal/application/notificationprefs"
	appPrivacy "github.com/nexumpr/Nexum-Backend/internal/application/privacy"
	appProfile "github.com/nexumpr/Nexum-Backend/internal/application/profile"
	"github.com/nexumpr/Nexum-Backend/internal/infrastructure/security"
	infratelemetry "github.com/nexumpr/Nexum-Backend/internal/infrastructure/telemetry"
	"github.com/nexumpr/Nexum-Backend/internal/ports"
	nexumhttp "github.com/nexumpr/Nexum-Backend/internal/transport/http"
	"github.com/nexumpr/Nexum-Backend/internal/transport/http/middleware"
	pkgtelemetry "github.com/nexumpr/Nexum-Backend/pkg/telemetry"
	memorystore "github.com/nexumpr/Nexum-Backend/tests/support/memorystore"
)

const (
	// usuarioSintetico y sesionSintetica identifican al único sujeto del harness.
	usuarioSintetico = "dast-user-synthetic-0001"
	sesionSintetica  = "dast-session-synthetic-0001"
	nombreSintetico  = "DAST Synthetic"
	correoSintetico  = "dast@example.invalid"
)

// auditoria registra una línea por petición. Nunca incluye cabeceras ni cuerpos.
type auditoria struct {
	mu      sync.Mutex
	destino io.Writer
}

type registroAuditoria struct {
	Timestamp  string `json:"ts"`
	Method     string `json:"method"`
	Path       string `json:"path"`
	Status     int    `json:"status"`
	Authorized bool   `json:"authorized"`
	Bytes      int    `json:"bytes"`
}

// envuelve el writer para capturar el estado sin alterar el comportamiento.
type respuestaGrabada struct {
	http.ResponseWriter
	estado int
	bytes  int
}

func (r *respuestaGrabada) WriteHeader(codigo int) {
	if r.estado == 0 {
		r.estado = codigo
	}
	r.ResponseWriter.WriteHeader(codigo)
}

func (r *respuestaGrabada) Write(datos []byte) (int, error) {
	if r.estado == 0 {
		r.estado = http.StatusOK
	}
	n, err := r.ResponseWriter.Write(datos)
	r.bytes += n
	return n, err
}

func (a *auditoria) middleware(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		grabada := &respuestaGrabada{ResponseWriter: w}
		next.ServeHTTP(grabada, r)
		estado := grabada.estado
		if estado == 0 {
			estado = http.StatusOK
		}
		linea := registroAuditoria{
			Timestamp:  time.Now().UTC().Format(time.RFC3339Nano),
			Method:     r.Method,
			Path:       r.URL.Path,
			Status:     estado,
			Authorized: strings.HasPrefix(strings.TrimSpace(r.Header.Get("Authorization")), "Bearer "),
			Bytes:      grabada.bytes,
		}
		datos, err := json.Marshal(linea)
		if err != nil {
			return
		}
		a.mu.Lock()
		_, _ = a.destino.Write(append(datos, '\n'))
		a.mu.Unlock()
	})
}

// limitadorPermisivo evita que las cuotas interfieran con el escaneo. El 429 ya
// está cubierto por pruebas dedicadas y no es el objeto de este harness.
type limitadorPermisivo struct{}

func (limitadorPermisivo) Allow(context.Context, string, string) (bool, time.Duration, error) {
	return true, 0, nil
}

// hasherSintetico satisface el puerto de hashing sin Argon2id: el harness nunca
// valida credenciales reales y el coste de Argon2id ralentizaría el escaneo.
type hasherSintetico struct{}

func (hasherSintetico) HashPassword(password string) (string, error) {
	return "synthetic:" + password, nil
}

func (hasherSintetico) VerifyPassword(password, hash string) (bool, error) {
	return hash == "synthetic:"+password, nil
}

// autorizadorSintetico implementa ports.SessionAuthorizer para el único sujeto
// del harness. Cualquier otra sesión se rechaza.
type autorizadorSintetico struct{}

func (autorizadorSintetico) AuthorizeSession(_ context.Context, userID, sessionID string, epoch int64) error {
	if userID == usuarioSintetico && sessionID == sesionSintetica && epoch == 0 {
		return nil
	}
	return ports.ErrSessionUnauthorized
}

// perfilMemoria implementa appProfile.Store y appProfile.UpdateStore.
type perfilMemoria struct {
	mu       sync.Mutex
	registro appProfile.Record
}

func nuevoPerfilMemoria() *perfilMemoria {
	return &perfilMemoria{registro: appProfile.Record{
		UserID:        usuarioSintetico,
		Email:         correoSintetico,
		DisplayName:   nombreSintetico,
		EmailVerified: true,
		CreatedAt:     time.Date(2026, 1, 2, 3, 4, 5, 0, time.UTC),
		HasCreatedAt:  true,
		Version:       1,
		HasVersion:    true,
	}}
}

func (p *perfilMemoria) LoadProfile(_ context.Context, userID string) (*appProfile.Record, error) {
	p.mu.Lock()
	defer p.mu.Unlock()
	if userID != p.registro.UserID {
		return nil, nil
	}
	copia := p.registro
	return &copia, nil
}

func (p *perfilMemoria) UpdateProfile(_ context.Context, entrada appProfile.UpdateInput) (*appProfile.Record, error) {
	p.mu.Lock()
	defer p.mu.Unlock()
	if entrada.UserID != p.registro.UserID {
		return nil, appProfile.ErrProfileNotFound
	}
	if entrada.ExpectedVersion != p.registro.Version {
		return nil, appProfile.ErrProfileCASFailed
	}
	p.registro.DisplayName = entrada.DisplayName
	p.registro.Version++
	copia := p.registro
	return &copia, nil
}

// preferenciasMemoria implementa appPrefs.Store y appPrefs.UpdateStore.
type preferenciasMemoria struct {
	mu    sync.Mutex
	items map[string]appPrefs.Preferences
}

func nuevasPreferenciasMemoria() *preferenciasMemoria {
	return &preferenciasMemoria{items: make(map[string]appPrefs.Preferences)}
}

func (p *preferenciasMemoria) Load(_ context.Context, userID string) (*appPrefs.Preferences, error) {
	p.mu.Lock()
	defer p.mu.Unlock()
	valor, ok := p.items[userID]
	if !ok {
		return nil, nil
	}
	copia := valor
	return &copia, nil
}

func (p *preferenciasMemoria) Create(_ context.Context, userID string, defaults appPrefs.Preferences, _ time.Time) (*appPrefs.Preferences, error) {
	p.mu.Lock()
	defer p.mu.Unlock()
	if actual, ok := p.items[userID]; ok {
		copia := actual
		return &copia, nil
	}
	defaults.Version = appPrefs.DefaultVersion
	p.items[userID] = defaults
	copia := defaults
	return &copia, nil
}

func (p *preferenciasMemoria) Update(_ context.Context, userID string, update appPrefs.Update) (*appPrefs.Preferences, error) {
	p.mu.Lock()
	defer p.mu.Unlock()
	actual, ok := p.items[userID]
	if !ok {
		return nil, appPrefs.ErrUnavailable
	}
	if actual.Version != update.ExpectedVersion {
		return nil, appPrefs.ErrVersionConflict
	}
	nuevo := update.Value
	nuevo.Version = actual.Version + 1
	p.items[userID] = nuevo
	copia := nuevo
	return &copia, nil
}

func main() {
	if err := ejecutar(); err != nil {
		fmt.Fprintf(os.Stderr, "harness DAST: %v\n", err)
		os.Exit(1)
	}
}

func ejecutar() error {
	direccion := flag.String("addr", "127.0.0.1:0", "dirección de escucha; solo se admite loopback")
	archivoToken := flag.String("token-file", "", "ruta fuera del repositorio donde escribir el JWT sintético")
	archivoListo := flag.String("ready-file", "", "ruta donde publicar la URL real una vez escuchando")
	archivoAuditoria := flag.String("audit-file", "", "ruta del JSONL de auditoría de peticiones")
	flag.Parse()

	host, _, err := net.SplitHostPort(*direccion)
	if err != nil {
		return fmt.Errorf("dirección inválida: %w", err)
	}
	switch host {
	case "127.0.0.1", "localhost", "::1":
	default:
		return fmt.Errorf("el harness solo escucha en loopback; recibido %q", host)
	}
	if *archivoToken == "" || *archivoAuditoria == "" {
		return fmt.Errorf("--token-file y --audit-file son obligatorios")
	}

	destinoAuditoria, err := os.OpenFile(*archivoAuditoria, os.O_CREATE|os.O_WRONLY|os.O_APPEND, 0o600)
	if err != nil {
		return fmt.Errorf("no se pudo abrir la auditoría: %w", err)
	}
	defer func() { _ = destinoAuditoria.Close() }()
	audit := &auditoria{destino: destinoAuditoria}

	llave, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		return fmt.Errorf("no se pudo generar la clave RSA: %w", err)
	}
	proveedor, err := security.NewRSATokenProvider(llave, "dast-synthetic-key")
	if err != nil {
		return fmt.Errorf("no se pudo construir el proveedor de tokens: %w", err)
	}
	ahora := time.Now().UTC()
	token, err := proveedor.GenerateAccessToken(context.Background(), ports.TokenClaims{
		Subject:   usuarioSintetico,
		SessionID: sesionSintetica,
		IssuedAt:  ahora,
		// El validador productivo limita la vida del access token a 15 minutos
		// (security.MaxAccessTokenSegundos). Se usa 14 para dejar margen de reloj.
		ExpiresAt: ahora.Add(14 * time.Minute),
	})
	if err != nil {
		return fmt.Errorf("no se pudo firmar el token sintético: %w", err)
	}
	if err := os.WriteFile(*archivoToken, []byte(token), 0o600); err != nil {
		return fmt.Errorf("no se pudo escribir el token: %w", err)
	}

	logger := pkgtelemetry.NewJSONLogger(io.Discard, slog.LevelError)
	metricas := infratelemetry.NewMetrics()

	router := nexumhttp.NewRouter()
	router.RegisterMetrics(metricas)

	// Readiness sintética: el harness no tiene DynamoDB/Redis, así que registra
	// una comprobación explícita de sustitución. No se declara disponibilidad de
	// servicios reales en ningún reporte.
	health := nexumhttp.NewHealthRegistry(2 * time.Second)
	health.RegisterDependency("harness-sintetico", func(context.Context) error { return nil })
	router.RegisterHealth(health)

	// Catálogos públicos (E022/E023) con el cargador sin Redis.
	cargador := func(_ context.Context, _ string, _ time.Duration, load func() ([]byte, error)) ([]byte, error) {
		return load()
	}
	router.HandleFunc(http.MethodGet, "/catalogs/categories", nexumhttp.NewCategoriesHandler(nil, cargador, logger).ServeHTTP)
	router.HandleFunc(http.MethodGet, "/catalogs/frequencies", nexumhttp.NewFrequenciesHandler(nil, cargador, logger).ServeHTTP)

	// Contenido editorial público (E070/E071).
	router.HandleFunc(http.MethodGet, "/help/faq", nexumhttp.NewFAQHandler(nil, logger).ServeHTTP)
	router.HandleFunc(http.MethodGet, "/education/tips", nexumhttp.NewTipsHandler(nil, logger).ServeHTTP)

	// Aviso de privacidad (E015) con la fecha efectiva aprobada.
	proveedorAviso, err := appPrivacy.ProveedorDesdeEntorno(func(string) string {
		return "2026-11-18T00:00:00Z"
	})
	if err != nil {
		return fmt.Errorf("aviso de privacidad no disponible: %w", err)
	}
	router.HandleFunc(http.MethodGet, "/privacy/notices/current", nexumhttp.NewPrivacyNoticeHandler(proveedorAviso, logger).ServeHTTP)

	// Registro real (E001) contra el doble de `tests/support/memorystore`.
	registro := appIdentity.NewRegisterService(memorystore.NewRegistrationStore(), hasherSintetico{}).
		WithClock(func() time.Time { return nowUTC() })
	router.HandleFunc(http.MethodPost, "/auth/register",
		nexumhttp.NewRegisterHandler(registro, limitadorPermisivo{}, logger).ServeHTTP)

	// Perfil propio (E012/E013) con almacén en memoria.
	perfil := nuevoPerfilMemoria()
	servicioPerfil := appProfile.NewService(perfil).WithUpdateStore(perfil)
	router.HandleFunc(http.MethodGet, "/users/me",
		nexumhttp.NewProfileHandler(servicioPerfil, proveedor, autorizadorSintetico{}, nil, logger).ServeHTTP)
	router.HandleFunc(http.MethodPatch, "/users/me",
		nexumhttp.NewProfileHandler(servicioPerfil, proveedor, autorizadorSintetico{}, nil, logger).ServeHTTP)

	// Preferencias de notificación (E057/E058).
	preferencias := nuevasPreferenciasMemoria()
	servicioPrefs := appPrefs.NewService(preferencias)
	handlerPrefs := nexumhttp.NewNotificationPreferencesHandler(servicioPrefs, proveedor, autorizadorSintetico{}, nil, logger)
	router.HandleFunc(http.MethodGet, "/notification-preferences", handlerPrefs.ServeHTTP)
	router.HandleFunc(http.MethodPut, "/notification-preferences", handlerPrefs.ServeHTTP)

	// Demo bootstrap (E074) deshabilitado explícitamente y voz (E075) con texto
	// sintético. Ambos pasan por la cadena JWT real.
	router.HandleFunc(http.MethodGet, "/demo/bootstrap",
		nexumhttp.NewDemoBootstrapHandler(false, proveedor, autorizadorSintetico{}, nil, logger).ServeHTTP)
	router.HandleFunc(http.MethodPost, "/voice/parse",
		nexumhttp.NewVoiceParseHandler(proveedor, autorizadorSintetico{}, nil, logger).ServeHTTP)

	// El spider de ZAP exige que la URL semilla responda 200. La raiz "/" no es
	// una operacion del contrato; el harness responde un identificador estable
	// (nunca datos de negocio) para que el escaneo no registre un warning.
	handlerInterno := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/" {
			w.Header().Set("Content-Type", "application/json; charset=utf-8")
			w.WriteHeader(http.StatusOK)
			_, _ = w.Write([]byte(`{"service":"nexum-backend-dast","status":"ok"}`))
			return
		}
		router.ServeHTTP(w, r)
	})

	cadena := middleware.Chain(
		handlerInterno,
		middleware.TraceMiddleware(),
		middleware.RequestLogger(middleware.RequestLogOptions{
			Logger:        logger,
			Service:       "nexum-backend-dast",
			Environment:   "dast",
			InstanceID:    "dast-harness",
			Metrics:       metricas,
			RouteResolver: router.TemplateFor,
		}),
		middleware.Recovery(logger),
		middleware.SecurityHeaders(false),
		middleware.CORS(middleware.DefaultCORSOptions()),
	)

	escucha, err := net.Listen("tcp", *direccion)
	if err != nil {
		return fmt.Errorf("no se pudo escuchar en %s: %w", *direccion, err)
	}
	servidor := &http.Server{
		Handler:           audit.middleware(cadena),
		ReadHeaderTimeout: 5 * time.Second,
		ReadTimeout:       15 * time.Second,
		WriteTimeout:      30 * time.Second,
		IdleTimeout:       60 * time.Second,
	}

	url := "http://" + escucha.Addr().String()
	if *archivoListo != "" {
		listo := map[string]string{"url": url, "subject": usuarioSintetico, "startedAt": ahora.Format(time.RFC3339)}
		datos, _ := json.Marshal(listo)
		if err := os.WriteFile(*archivoListo, datos, 0o600); err != nil {
			return fmt.Errorf("no se pudo escribir el archivo de arranque: %w", err)
		}
	}
	fmt.Fprintf(os.Stderr, "harness DAST escuchando en %s\n", url)

	errores := make(chan error, 1)
	go func() {
		errores <- servidor.Serve(escucha)
	}()

	senales := make(chan os.Signal, 1)
	signal.Notify(senales, os.Interrupt, syscall.SIGTERM)
	select {
	case sig := <-senales:
		fmt.Fprintf(os.Stderr, "harness DAST: señal %s, cerrando\n", sig)
	case err := <-errores:
		if err != nil && !strings.Contains(err.Error(), "http: Server closed") {
			return fmt.Errorf("servidor detenido: %w", err)
		}
	}

	ctx, cancelar := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancelar()
	_ = servidor.Shutdown(ctx)
	audit.mu.Lock()
	_ = destinoAuditoria.Sync()
	audit.mu.Unlock()
	return nil
}

// nowUTC permite sustituir el reloj en pruebas futuras sin tocar el flujo.
func nowUTC() time.Time { return time.Now().UTC() }
