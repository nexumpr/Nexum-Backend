package main

// Arnés de la evidencia de seguridad por endpoint (Frente A, H09).
//
// Qué es real: el Router real con los `montar*` y constructores reales de las 75 operaciones
// (E001-E075), tokens RS256 reales, el `LogoutStore` real como autorizador de sesión, los
// servicios de aplicación y los adaptadores DynamoDB reales (el SDK habla HTTP con el stub).
// Qué es falso: DynamoDB, sustituido por un servidor HTTP local (httptest) SIN estado propio que
// registra cada petición que emiten los adaptadores y responde "no existe" a lecturas y
// "condición fallida" a escrituras; los limitadores y el remitente de correo son dobles en
// memoria. NO acredita persistencia real, aislamiento contra DynamoDB ni despliegue (NOT_RUN).
//
// El aislamiento A/B se verifica sobre las CLAVES que emiten los adaptadores reales: ninguna
// petición a DynamoDB puede mencionar al titular B ni al identificador ajeno fuera de la
// partición `USER#<A>` del titular autenticado, y ninguna escritura puede prosperar.

import (
	"bytes"
	"context"
	"crypto/rand"
	"crypto/rsa"
	"crypto/x509"
	"encoding/base64"
	"encoding/json"
	"encoding/pem"
	"errors"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/aws/aws-sdk-go-v2/aws"
	"github.com/aws/aws-sdk-go-v2/credentials"
	"github.com/aws/aws-sdk-go-v2/service/dynamodb"

	cryptoAdapter "github.com/nexumpr/Nexum-Backend/internal/adapters/crypto"
	dynamoAdapter "github.com/nexumpr/Nexum-Backend/internal/adapters/dynamo"
	appIdentity "github.com/nexumpr/Nexum-Backend/internal/application/identity"
	cacheinfra "github.com/nexumpr/Nexum-Backend/internal/infrastructure/cache"
	"github.com/nexumpr/Nexum-Backend/internal/infrastructure/security"
	nexumhttp "github.com/nexumpr/Nexum-Backend/internal/transport/http"
	"github.com/nexumpr/Nexum-Backend/internal/transport/http/middleware"
)

const (
	titularA = "usuario-A"
	titularB = "usuario-B"
)

// peticionDynamo es una petición recibida por el stub de DynamoDB.
type peticionDynamo struct {
	Operacion string
	Cuerpo    string
}

// grabadorDynamo registra todo lo que emiten los adaptadores reales.
type grabadorDynamo struct {
	mu          sync.Mutex
	peticiones  []peticionDynamo
	escrituraOK atomic.Int64 // escrituras que el stub aceptó (debe ser 0)
}

func (g *grabadorDynamo) registrar(op, cuerpo string) {
	g.mu.Lock()
	defer g.mu.Unlock()
	g.peticiones = append(g.peticiones, peticionDynamo{op, cuerpo})
}

func (g *grabadorDynamo) reiniciar() {
	g.mu.Lock()
	defer g.mu.Unlock()
	g.peticiones = nil
}

func (g *grabadorDynamo) copia() []peticionDynamo {
	g.mu.Lock()
	defer g.mu.Unlock()
	return append([]peticionDynamo(nil), g.peticiones...)
}

func esEscrituraDynamo(op string) bool {
	switch op {
	case "PutItem", "UpdateItem", "DeleteItem", "TransactWriteItems", "BatchWriteItem":
		return true
	}
	return false
}

// stubDynamoSeguridad: sesión ACTIVE (o REVOKED si contiene "revocada"), perfil ACTIVE, resto de
// lecturas vacías y toda escritura rechazada por condición (modelo de "no existe en esta partición").
func stubDynamoSeguridad(t *testing.T, g *grabadorDynamo) *dynamodb.Client {
	t.Helper()
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/x-amz-json-1.0")
		cuerpo, _ := io.ReadAll(r.Body)
		op := r.Header.Get("X-Amz-Target")
		op = op[strings.LastIndex(op, ".")+1:]
		g.registrar(op, string(cuerpo))
		var in struct{ Key map[string]map[string]string }
		_ = json.Unmarshal(cuerpo, &in)
		sk := in.Key["SK"]["S"]
		pk := in.Key["PK"]["S"]
		switch {
		case op == "GetItem" && strings.HasPrefix(sk, "SESSION#") && !strings.HasPrefix(sk, "SESSION#sesion-"):
			_, _ = io.WriteString(w, `{}`) // sesión inexistente (p. ej. un UUID ajeno)
		case op == "GetItem" && strings.HasPrefix(sk, "SESSION#"):
			estado, dueno := "ACTIVE", strings.TrimPrefix(pk, "USER#")
			if strings.Contains(sk, "revocada") {
				estado = "REVOKED"
			}
			if strings.Contains(sk, "ajena") { // sesión que pertenece a otro titular
				dueno = titularB
			}
			_, _ = io.WriteString(w, `{"Item":{"entityType":{"S":"USER_SESSION"},"status":{"S":"`+estado+
				`"},"userId":{"S":"`+dueno+`"},"sessionId":{"S":"`+strings.TrimPrefix(sk, "SESSION#")+`"}}}`)
		case op == "GetItem" && sk == "PROFILE":
			_, _ = io.WriteString(w, `{"Item":{"entityType":{"S":"USER_PROFILE"},"status":{"S":"ACTIVE"}}}`)
		case op == "GetItem":
			_, _ = io.WriteString(w, `{}`)
		case op == "Query":
			_, _ = io.WriteString(w, `{"Items":[],"Count":0,"ScannedCount":0}`)
		case op == "TransactWriteItems":
			w.WriteHeader(http.StatusBadRequest)
			_, _ = io.WriteString(w, `{"__type":"com.amazonaws.dynamodb.v20120810#TransactionCanceledException","message":"Transaction cancelled","CancellationReasons":[{"Code":"ConditionalCheckFailed","Message":"The conditional request failed"}]}`)
		case esEscrituraDynamo(op):
			w.WriteHeader(http.StatusBadRequest)
			_, _ = io.WriteString(w, `{"__type":"com.amazonaws.dynamodb.v20120810#ConditionalCheckFailedException","message":"The conditional request failed"}`)
		default:
			w.WriteHeader(http.StatusInternalServerError)
			_, _ = io.WriteString(w, `{"__type":"com.amazon.coral.service#InternalFailure","message":"stub"}`)
		}
	}))
	t.Cleanup(srv.Close)
	return dynamodb.New(dynamodb.Options{
		Region: "us-east-1", BaseEndpoint: aws.String(srv.URL), Retryer: aws.NopRetryer{},
		Credentials: credentials.NewStaticCredentialsProvider("AKIASEGLOCAL", "seg-local", ""),
	})
}

// limitadorFalso implementa todas las interfaces de cuota de los handlers públicos y protegidos.
// Permite hasta `max` solicitudes por identificador y luego deniega con Retry-After.
type limitadorFalso struct {
	mu    sync.Mutex
	max   int
	veces map[string]int
	falla bool
}

func nuevoLimitadorFalso(max int) *limitadorFalso {
	return &limitadorFalso{max: max, veces: map[string]int{}}
}

func (l *limitadorFalso) contar(clave string) (bool, time.Duration, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	if l.falla {
		return false, 0, context.DeadlineExceeded
	}
	l.veces[clave]++
	if l.veces[clave] > l.max {
		return false, 30 * time.Second, nil
	}
	return true, 0, nil
}

func (l *limitadorFalso) Allow(_ context.Context, class, id string) (bool, time.Duration, error) {
	return l.contar(class + "|" + id)
}
func (l *limitadorFalso) AllowLogin(_ context.Context, ip, _ string) (bool, time.Duration, error) {
	return l.contar("login|" + ip)
}
func (l *limitadorFalso) AllowRefresh(_ context.Context, ip, _ string) (bool, time.Duration, error) {
	return l.contar("refresh|" + ip)
}
func (l *limitadorFalso) AllowResetConfirm(_ context.Context, ip string) (bool, time.Duration, error) {
	return l.contar("reset|" + ip)
}
func (l *limitadorFalso) AllowEmailVerificationConfirm(_ context.Context, ip string) (bool, time.Duration, error) {
	return l.contar("verify|" + ip)
}
func (l *limitadorFalso) Permitir(_ context.Context, clave string) (bool, time.Duration, error) {
	return l.contar("permitir|" + clave)
}

// limitadorPortsFalso adapta la interfaz ports.Limitador (Permitir devuelve 2 valores).
type limitadorPortsFalso struct{ l *limitadorFalso }

func (p limitadorPortsFalso) Permitir(ctx context.Context, clave string) (bool, error) {
	ok, _, err := p.l.contar("ports|" + clave)
	return ok, err
}

type correoFalso struct{ enviados atomic.Int64 }

func (c *correoFalso) EnviarRecuperacion(context.Context, string, string, time.Time) (string, error) {
	c.enviados.Add(1)
	return "msg-falso", nil
}

func (c *correoFalso) EnviarVerificacion(context.Context, string, string, time.Time) (string, error) {
	c.enviados.Add(1)
	return "msg-falso", nil
}

// entornoSeguridad es el router completo (75 operaciones montadas) más la cadena global del servidor.
type entornoSeguridad struct {
	*entornoMatriz
	cadena     http.Handler
	grabador   *grabadorDynamo
	limitador  *limitadorFalso
	correo     *correoFalso
	sesiones   *dynamoAdapter.LogoutStore
	registrado map[string]bool
}

func nuevoEntornoSeguridad(t *testing.T) *entornoSeguridad {
	t.Helper()
	clave, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		t.Fatal(err)
	}
	der, err := x509.MarshalPKCS8PrivateKey(clave)
	if err != nil {
		t.Fatal(err)
	}
	material := pem.EncodeToMemory(&pem.Block{Type: "PRIVATE " + "KEY", Bytes: der})
	t.Setenv(security.EnvJWTPrivatePEMB64, base64.StdEncoding.EncodeToString(material))
	t.Setenv(security.EnvJWTKeyID, "kid-matriz")
	t.Setenv(cacheinfra.EnvLoginHMACKeyB64, base64.StdEncoding.EncodeToString(bytes.Repeat([]byte{9}, 48)))
	tokens, err := security.LoadTokenProvider()
	if err != nil {
		t.Fatal(err)
	}
	t.Setenv("E015_EFFECTIVE_AT", "2026-12-01T00:00:00Z")
	g := &grabadorDynamo{}
	cliente := stubDynamoSeguridad(t, g)
	const tabla = "tabla-seguridad-local"
	sesiones := dynamoAdapter.NewLogoutStore(cliente, tabla)
	logger := slog.New(slog.NewJSONHandler(io.Discard, nil))
	router := nexumhttp.NewRouter()
	lim := nuevoLimitadorFalso(1 << 30)
	correo := &correoFalso{}

	// Salud (E072/E073) con una dependencia que falla de forma controlada.
	health := nexumhttp.NewHealthRegistry(time.Second)
	health.RegisterDependency("dynamodb", func(context.Context) error {
		return errors.New("conexion rechazada 10.0.3.7:6379 arn:aws:dynamodb:us-east-2:123456789012:table/secreta token=abc")
	})
	router.RegisterHealth(health)

	// E001-E003: constructores y servicios reales (idénticos a main.go) con cuota doble.
	hasher := security.NewArgon2Hasher(nil)
	registroStore := dynamoAdapter.NewRegistrationStore(cliente, tabla)
	router.HandleFunc(http.MethodPost, "/auth/register",
		nexumhttp.NewRegisterHandler(appIdentity.NewRegisterService(registroStore, hasher), lim, logger).ServeHTTP)
	emisor := security.NewRSAAccessTokenIssuer(tokens)
	router.HandleFunc(http.MethodPost, "/auth/login",
		nexumhttp.NewLoginHandler(appIdentity.NewLoginService(dynamoAdapter.NewSessionStore(cliente, tabla), hasher, emisor), lim, logger).ServeHTTP)
	router.HandleFunc(http.MethodPost, "/auth/refresh",
		nexumhttp.NewRefreshHandler(appIdentity.NewRefreshService(dynamoAdapter.NewRefreshStore(cliente, tabla), emisor), lim, logger).ServeHTTP)
	router.HandleFunc(http.MethodPost, "/auth/logout",
		nexumhttp.NewLogoutHandler(appIdentity.NewLogoutService(sesiones), tokens, sesiones, nil, logger).ServeHTTP)

	// E005 (fail-closed real: sin sellador/SES/Redis no hay servicio) y E006/E011 con cuota doble.
	sellador, errSellador := cryptoAdapter.NuevoSealer(base64.StdEncoding.EncodeToString(bytes.Repeat([]byte{5}, 32)))
	if errSellador != nil {
		t.Fatal(errSellador)
	}
	servicioE005 := appIdentity.NewPasswordResetService(dynamoAdapter.NewPasswordResetStore(cliente, tabla), correo, sellador, limitadorPortsFalso{lim}, logger)
	router.HandleFunc(http.MethodPost, "/auth/password/forgot",
		nexumhttp.NewPasswordForgotHandler(servicioE005, dynamoAdapter.NewIdentityLookup(cliente, tabla).BuscarPorEmail, logger).ServeHTTP)
	router.HandleFunc(http.MethodPost, "/auth/password/reset",
		nexumhttp.NewPasswordResetConfirmHandler(
			appIdentity.NewPasswordResetConfirmService(dynamoAdapter.NewPasswordResetConfirmStore(cliente, tabla), hasher), lim, logger).ServeHTTP)
	router.HandleFunc(http.MethodPost, "/auth/email-verification/confirm",
		nexumhttp.NewEmailVerificationConfirmHandler(
			appIdentity.NewEmailVerificationConfirmService(dynamoAdapter.NewEmailVerificationStore(cliente, tabla)), lim, logger).ServeHTTP)

	// E007 y E010 protegidos por Bearer + sesión autoritativa, con cuota doble (en la matriz
	// transversal sin Redis solo se alcanza el 503 fail-closed).
	router.HandleFunc(http.MethodPost, "/auth/password/change",
		nexumhttp.NewPasswordChangeHandler(
			appIdentity.NewPasswordChangeService(dynamoAdapter.NewPasswordChangeStore(cliente, tabla), hasher), lim, tokens, sesiones, logger).ServeHTTP)
	servicioE010 := appIdentity.NewEmailVerificationRequestService(dynamoAdapter.NewEmailVerificationStore(cliente, tabla), correo, limitadorPortsFalso{lim}, logger)
	router.HandleFunc(http.MethodPost, "/auth/email-verification/request",
		nexumhttp.NewEmailVerificationRequestHandler(servicioE010, tokens, sesiones, logger).ServeHTTP)
	montarE008(router, cliente, nil, tabla, logger)
	montarE009(router, cliente, nil, tokens, sesiones, tabla, logger)

	cursor := bytes.Repeat([]byte{7}, 32)
	montarOleada1(&dependenciasOleada{Router: router, Logger: logger, Dynamo: cliente, Tabla: tabla})
	montarOleada2(&dependenciasOleada2{Router: router, Logger: logger, Dynamo: cliente, Tabla: tabla, Tokens: tokens, Authorizer: sesiones, PurgaLista: true, PurgaActiva: func() bool { return true }})
	montarOleada3(&dependenciasOleada3{Router: router, Logger: logger, Dynamo: cliente, Tabla: tabla, Tokens: tokens, Authorizer: sesiones})
	sellaPush, errPush := cryptoAdapter.NuevoSealer(base64.StdEncoding.EncodeToString(bytes.Repeat([]byte{6}, 32)))
	if errPush != nil {
		t.Fatal(errPush)
	}
	montarOleada4(&dependenciasOleada4{Router: router, Logger: logger, Dynamo: cliente, Tabla: tabla, Tokens: tokens, Authorizer: sesiones, CursorKey: cursor, PushSealer: sellaPush})
	montarOleada5(&dependenciasOleada5{Router: router, Logger: logger, Dynamo: cliente, Tabla: tabla, Tokens: tokens, Authorizer: sesiones, CursorKey: cursor})

	montadas := map[string]bool{}
	for _, r := range router.Routes() {
		montadas[r.Method+" /api/v1"+strings.TrimPrefix(r.Pattern, "/api/v1")] = true
	}
	// Misma cadena global que NewHTTPServer (sin RequestLogger, que no afecta a seguridad).
	cadena := middleware.Chain(router,
		middleware.TraceMiddleware(),
		middleware.Recovery(logger),
		middleware.SecurityHeaders(false),
		middleware.CORS(middleware.DefaultCORSOptions()),
	)
	return &entornoSeguridad{
		entornoMatriz: &entornoMatriz{router: router, clave: clave}, cadena: cadena,
		grabador: g, limitador: lim, correo: correo, sesiones: sesiones, registrado: montadas,
	}
}

// peticionSeg describe una petición de prueba con cabeceras adicionales.
type peticionSeg struct {
	metodo, ruta, bearer, ctype, cuerpo string
	cabeceras                           map[string]string
	remoto                              string   // RemoteAddr (por defecto loopback)
	xff                                 []string // valores de X-Forwarded-For (una cabecera por valor)
}

func (e *entornoSeguridad) enviar(p peticionSeg) (rec *httptest.ResponseRecorder, panico bool) {
	var rd io.Reader
	if p.cuerpo != "" {
		rd = strings.NewReader(p.cuerpo)
	}
	req := httptest.NewRequest(p.metodo, p.ruta, rd)
	req.RemoteAddr = "127.0.0.1:4444"
	if p.remoto != "" {
		req.RemoteAddr = p.remoto
	}
	for _, v := range p.xff {
		req.Header.Add("X-Forwarded-For", v)
	}
	if p.bearer != "" {
		req.Header.Set("Authorization", p.bearer)
	}
	if p.ctype != "" {
		req.Header.Set("Content-Type", p.ctype)
	}
	for k, v := range p.cabeceras {
		req.Header.Set(k, v)
	}
	rec = httptest.NewRecorder()
	defer func() {
		if recover() != nil {
			panico = true
		}
	}()
	e.cadena.ServeHTTP(rec, req)
	return rec, false
}

func (e *entornoSeguridad) tokenDe(t *testing.T, sub string) string {
	t.Helper()
	return "Bearer " + e.valido(t, sub, "sesion-"+sub)
}

// codigoErrorSeg extrae error.code del sobre contractual.
func codigoErrorSeg(rec *httptest.ResponseRecorder) string {
	var sobre struct {
		Error struct {
			Code string `json:"code"`
		} `json:"error"`
	}
	_ = json.Unmarshal(rec.Body.Bytes(), &sobre)
	return sobre.Error.Code
}
