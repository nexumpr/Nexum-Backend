package integration_test

// Soporte de las pruebas de integración HTTP por endpoint (H09, Frente B).
//
// Nivel 1 (ver sdd/_control/H09/MATRIZ_INTEGRACION_ENDPOINTS.md): cada petición cruza el Router
// REAL (`nexumhttp.NewRouter`), la validación de tokens RS256 REAL (`security.LoadTokenProvider`
// con una clave generada en la prueba), el middleware de autenticación del handler REAL, el
// handler REAL y el servicio de aplicación REAL. Sólo el almacén se sustituye por un doble con
// estado (libroMayor y los almacenes de esta carpeta) y el autorizador de sesión es un doble con
// estado propio. NO se usa DynamoDB, Redis ni AWS: estas pruebas NO acreditan persistencia
// DynamoDB ni despliegue (certificación E2E AWS histórica: nivel 4, fuera de este alcance).

import (
	"bytes"
	"context"
	"crypto/rand"
	"crypto/rsa"
	"crypto/x509"
	"encoding/base64"
	"encoding/json"
	"encoding/pem"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"

	cacheinfra "github.com/nexumpr/Nexum-Backend/internal/infrastructure/cache"
	"github.com/nexumpr/Nexum-Backend/internal/infrastructure/security"
	"github.com/nexumpr/Nexum-Backend/internal/ports"
	nexumhttp "github.com/nexumpr/Nexum-Backend/internal/transport/http"
	"github.com/nexumpr/Nexum-Backend/internal/transport/http/middleware"
)

const (
	tokUsuarioA = liUsuario
	tokUsuarioB = liOtro
	sesionA1    = "sesion-a-0001"
	sesionB1    = "sesion-b-0001"
)

// sesionesDoble es el autorizador de sesión con estado: sólo autoriza pares (usuario, sesión)
// registrados y no revocados. Reproduce el contrato de ports.SessionAuthorizer.
type sesionesDoble struct {
	mu        sync.Mutex
	activas   map[string]bool
	revocadas map[string]bool
}

func nuevasSesiones() *sesionesDoble {
	return &sesionesDoble{activas: map[string]bool{}, revocadas: map[string]bool{}}
}

func (s *sesionesDoble) alta(user, sid string) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.activas[user+"/"+sid] = true
}

func (s *sesionesDoble) revocar(user, sid string) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.revocadas[user+"/"+sid] = true
}

func (s *sesionesDoble) AuthorizeSession(_ context.Context, userID, sessionID string, _ int64) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	clave := userID + "/" + sessionID
	if !s.activas[clave] || s.revocadas[clave] {
		return ports.ErrSessionUnauthorized
	}
	return nil
}

// entornoHTTP agrupa el Router real, el proveedor de tokens real y las sesiones.
type entornoHTTP struct {
	t        *testing.T
	router   *nexumhttp.Router
	tokens   ports.TokenProvider
	sesiones *sesionesDoble
	logger   *slog.Logger
}

func nuevoEntornoHTTP(t *testing.T) *entornoHTTP {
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
	t.Setenv(security.EnvJWTKeyID, "kid-integracion")
	t.Setenv(cacheinfra.EnvLoginHMACKeyB64, base64.StdEncoding.EncodeToString(bytes.Repeat([]byte{9}, 48)))
	tokens, err := security.LoadTokenProvider()
	if err != nil {
		t.Fatal(err)
	}
	sesiones := nuevasSesiones()
	sesiones.alta(tokUsuarioA, sesionA1)
	sesiones.alta(tokUsuarioB, sesionB1)
	return &entornoHTTP{
		t: t, router: nexumhttp.NewRouter(), tokens: tokens, sesiones: sesiones,
		logger: slog.New(slog.NewJSONHandler(io.Discard, nil)),
	}
}

// cadena aplica los middlewares globales reales del servidor (traza, recuperación, cabeceras).
func (e *entornoHTTP) cadena() http.Handler {
	return middleware.Chain(e.router, middleware.TraceMiddleware(), middleware.Recovery(e.logger), middleware.SecurityHeaders(false))
}

// bearer emite un access token RS256 real para (usuario, sesión).
func (e *entornoHTTP) bearer(user, sid string) string {
	e.t.Helper()
	ahora := time.Now().UTC()
	token, err := e.tokens.GenerateAccessToken(context.Background(), ports.TokenClaims{
		Subject: user, SessionID: sid, IssuedAt: ahora, ExpiresAt: ahora.Add(10 * time.Minute),
	})
	if err != nil {
		e.t.Fatalf("no se pudo emitir el token de prueba: %v", err)
	}
	return token
}

func (e *entornoHTTP) tokenA() string { return e.bearer(tokUsuarioA, sesionA1) }
func (e *entornoHTTP) tokenB() string { return e.bearer(tokUsuarioB, sesionB1) }

// respuestaHTTP es la respuesta capturada con utilidades de aserción.
type respuestaHTTP struct {
	*httptest.ResponseRecorder
}

// llamar ejecuta una petición contra el Router real. Prefija /api/v1 si no está presente.
func (e *entornoHTTP) llamar(metodo, ruta, token, cuerpo string, cabeceras map[string]string) respuestaHTTP {
	e.t.Helper()
	if !strings.HasPrefix(ruta, "/api/v1") {
		ruta = "/api/v1" + ruta
	}
	var lector io.Reader
	if cuerpo != "" {
		lector = strings.NewReader(cuerpo)
	}
	req := httptest.NewRequest(metodo, ruta, lector)
	// Par directo sin proxy: la política de IP de identidad sólo acepta un peer loopback sin XFF.
	req.RemoteAddr = "127.0.0.1:50000"
	if token != "" {
		req.Header.Set("Authorization", "Bearer "+token)
	}
	if cuerpo != "" {
		req.Header.Set("Content-Type", "application/json")
	}
	for k, v := range cabeceras {
		req.Header.Set(k, v)
	}
	rec := httptest.NewRecorder()
	e.cadena().ServeHTTP(rec, req)
	return respuestaHTTP{rec}
}

func (r respuestaHTTP) exigirCodigo(t *testing.T, esperado int) {
	t.Helper()
	if r.Code != esperado {
		t.Fatalf("estado esperado %d, obtenido %d: %.300s", esperado, r.Code, r.Body.String())
	}
}

// exigirError verifica el sobre contractual {error:{code}} con el código de error indicado.
func (r respuestaHTTP) exigirError(t *testing.T, estado int, codigo string) {
	t.Helper()
	r.exigirCodigo(t, estado)
	var sobre struct {
		Error struct {
			Code string `json:"code"`
		} `json:"error"`
	}
	if err := json.Unmarshal(r.Body.Bytes(), &sobre); err != nil {
		t.Fatalf("el error no es JSON: %v: %.200s", err, r.Body.String())
	}
	if sobre.Error.Code != codigo {
		t.Fatalf("código de error esperado %q, obtenido %q: %.200s", codigo, sobre.Error.Code, r.Body.String())
	}
}

// objeto decodifica el cuerpo como objeto JSON genérico (los importes llegan como cadenas).
func (r respuestaHTTP) objeto(t *testing.T) map[string]any {
	t.Helper()
	var salida map[string]any
	if err := json.Unmarshal(r.Body.Bytes(), &salida); err != nil {
		t.Fatalf("cuerpo no es un objeto JSON: %v: %.200s", err, r.Body.String())
	}
	return salida
}

// exigirClaves exige que el objeto tenga exactamente las claves indicadas (aditionalProperties:false).
func exigirClaves(t *testing.T, nombre string, obj map[string]any, claves ...string) {
	t.Helper()
	if len(obj) != len(claves) {
		t.Fatalf("%s: se esperaban %d campos %v y llegaron %d", nombre, len(claves), claves, len(obj))
	}
	for _, c := range claves {
		if _, ok := obj[c]; !ok {
			t.Fatalf("%s: falta el campo %q en %v", nombre, c, obj)
		}
	}
}

func cadena(t *testing.T, nombre string, obj map[string]any, campo string) string {
	t.Helper()
	valor, ok := obj[campo].(string)
	if !ok {
		t.Fatalf("%s.%s no es una cadena (los importes nunca son número JSON): %v", nombre, campo, obj[campo])
	}
	return valor
}

// exigirSinCredencial exige 401 para una operación protegida sin Bearer y con un Bearer basura.
func (e *entornoHTTP) exigirSinCredencial(t *testing.T, metodo, ruta, cuerpo string) {
	t.Helper()
	e.llamar(metodo, ruta, "", cuerpo, nil).exigirError(t, http.StatusUnauthorized, "UNAUTHORIZED")
	e.llamar(metodo, ruta, "no-es-un-jwt", cuerpo, nil).exigirError(t, http.StatusUnauthorized, "INVALID_TOKEN")
}
