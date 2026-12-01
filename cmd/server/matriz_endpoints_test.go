package main

// Matriz parametrizada de controles transversales sobre las 75 operaciones del OpenAPI.
//
// Qué es real: el Router real con los `montar*` reales de E004, E007-E010 y las oleadas 1-5,
// tokens RS256 reales (`security.LoadTokenProvider` con una clave generada en la prueba) y el
// `LogoutStore` real como autorizador de sesión. Qué es falso: DynamoDB, sustituido por un
// servidor HTTP de bucle local (httptest) que solo sabe responder GetItem de sesión/perfil de
// usuarios sintéticos y falla (500) en cualquier otra operación; no hay Redis. NO acredita
// persistencia real, aislamiento A/B contra DynamoDB ni despliegue AWS (certificación NOT_RUN);
// el aislamiento A/B con libro mayor con estado vive en tests/unit/transport y tests/integration.

import (
	"bytes"
	"crypto"
	"crypto/hmac"
	"crypto/rand"
	"crypto/rsa"
	"crypto/sha256"
	"crypto/x509"
	"encoding/base64"
	"encoding/json"
	"encoding/pem"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"testing"
	"time"

	"github.com/aws/aws-sdk-go-v2/aws"
	"github.com/aws/aws-sdk-go-v2/credentials"
	"github.com/aws/aws-sdk-go-v2/service/dynamodb"

	dynamoAdapter "github.com/nexumpr/Nexum-Backend/internal/adapters/dynamo"
	appIdentity "github.com/nexumpr/Nexum-Backend/internal/application/identity"
	cacheinfra "github.com/nexumpr/Nexum-Backend/internal/infrastructure/cache"
	"github.com/nexumpr/Nexum-Backend/internal/infrastructure/security"
	nexumhttp "github.com/nexumpr/Nexum-Backend/internal/transport/http"
)

type opMatriz struct {
	ID        string
	Metodo    string
	Ruta      string
	Publica   bool
	ConCuerpo bool
}

// soloFalloCerradoMatriz: operaciones cuyo montaje exige un limitador Redis; sin Redis responden
// 503 DEPENDENCY_UNAVAILABLE ANTES de evaluar el Bearer. No es una fuga (nunca 2xx ni datos), pero
// la matriz no puede probar su 401 aquí: lo prueban password_change_test.go y
// email_verification_request_test.go con limitador fake. Se exige exactamente 503 fail-closed.
var soloFalloCerradoMatriz = map[string]string{
	"E007": "password_change_test.go", "E010": "email_verification_request_test.go",
}

var toleradosMatriz = map[string]int{"E074": http.StatusOK, "E012": http.StatusInternalServerError, "E021": http.StatusInternalServerError}

type entornoMatriz struct {
	router *nexumhttp.Router
	clave  *rsa.PrivateKey
}

// dynamoStubMatriz responde GetItem de sesión y perfil; una sesión cuyo id contiene
// "revocada" figura como REVOKED. Cualquier otra operación devuelve 500 (fail-closed).
func dynamoStubMatriz(t *testing.T) *dynamodb.Client {
	t.Helper()
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/x-amz-json-1.0")
		var in struct{ Key map[string]map[string]string }
		_ = json.NewDecoder(r.Body).Decode(&in)
		sk := in.Key["SK"]["S"]
		if strings.HasSuffix(r.Header.Get("X-Amz-Target"), ".GetItem") {
			switch {
			case strings.HasPrefix(sk, "SESSION#"):
				estado := "ACTIVE"
				if strings.Contains(sk, "revocada") {
					estado = "REVOKED"
				}
				_, _ = io.WriteString(w, `{"Item":{"entityType":{"S":"USER_SESSION"},"status":{"S":"`+estado+`"}}}`)
				return
			case sk == "PROFILE":
				_, _ = io.WriteString(w, `{"Item":{"entityType":{"S":"USER_PROFILE"},"status":{"S":"ACTIVE"}}}`)
				return
			}
		}
		w.WriteHeader(http.StatusInternalServerError)
		_, _ = io.WriteString(w, `{"__type":"com.amazon.coral.service#InternalFailure","message":"stub"}`)
	}))
	t.Cleanup(srv.Close)
	return dynamodb.New(dynamodb.Options{
		Region: "us-east-1", BaseEndpoint: aws.String(srv.URL), Retryer: aws.NopRetryer{},
		Credentials: credentials.NewStaticCredentialsProvider("AKIAMATRIZLOCAL", "matriz-local", ""),
	})
}

func cargarOperacionesMatriz(t *testing.T) []opMatriz {
	t.Helper()
	datos, err := os.ReadFile(filepath.Join("..", "..", "sdd", "03-endpoints", "openapi", "nexum-api-v1.json"))
	if err != nil {
		t.Fatalf("OpenAPI no legible: %v", err)
	}
	var doc struct {
		Paths map[string]map[string]struct {
			OperationID string            `json:"operationId"`
			Security    []json.RawMessage `json:"security"`
			RequestBody json.RawMessage   `json:"requestBody"`
		} `json:"paths"`
	}
	if err := json.Unmarshal(datos, &doc); err != nil {
		t.Fatal(err)
	}
	var ops []opMatriz
	for ruta, metodos := range doc.Paths {
		for metodo, op := range metodos {
			if !strings.HasPrefix(op.OperationID, "nexum_e") {
				continue
			}
			ops = append(ops, opMatriz{
				ID: strings.ToUpper(strings.TrimPrefix(op.OperationID, "nexum_")), Metodo: strings.ToUpper(metodo),
				Ruta: ruta, Publica: op.Security != nil && len(op.Security) == 0, ConCuerpo: len(op.RequestBody) > 0,
			})
		}
	}
	sort.Slice(ops, func(i, j int) bool { return ops[i].ID < ops[j].ID })
	return ops
}

func nuevoEntornoMatriz(t *testing.T) *entornoMatriz {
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
	cliente := dynamoStubMatriz(t)
	const tabla = "tabla-matriz-local"
	sesiones := dynamoAdapter.NewLogoutStore(cliente, tabla)
	logger := slog.New(slog.NewJSONHandler(io.Discard, nil))
	router := nexumhttp.NewRouter()

	logoutSvc := appIdentity.NewLogoutService(sesiones)
	router.HandleFunc(http.MethodPost, "/auth/logout",
		nexumhttp.NewLogoutHandler(logoutSvc, tokens, sesiones, nil, logger).ServeHTTP)
	montarE007(router, cliente, nil, tabla, logger)
	montarE008(router, cliente, nil, tabla, logger)
	montarE009(router, cliente, nil, tokens, sesiones, tabla, logger)
	montarE010(router, cliente, nil, tabla, logger)

	cursor := bytes.Repeat([]byte{7}, 32)
	montarOleada1(&dependenciasOleada{Router: router, Logger: logger, Dynamo: cliente, Tabla: tabla})
	montarOleada2(&dependenciasOleada2{Router: router, Logger: logger, Dynamo: cliente, Tabla: tabla, Tokens: tokens, Authorizer: sesiones, PurgaLista: true, PurgaActiva: func() bool { return true }})
	montarOleada3(&dependenciasOleada3{Router: router, Logger: logger, Dynamo: cliente, Tabla: tabla, Tokens: tokens, Authorizer: sesiones})
	montarOleada4(&dependenciasOleada4{Router: router, Logger: logger, Dynamo: cliente, Tabla: tabla, Tokens: tokens, Authorizer: sesiones, CursorKey: cursor})
	montarOleada5(&dependenciasOleada5{Router: router, Logger: logger, Dynamo: cliente, Tabla: tabla, Tokens: tokens, Authorizer: sesiones, CursorKey: cursor})
	return &entornoMatriz{router: router, clave: clave}
}

func b64(b []byte) string { return base64.RawURLEncoding.EncodeToString(b) }

// firmar construye un JWT con cabecera/payload arbitrarios; alg decide la firma.
func (e *entornoMatriz) firmar(t *testing.T, cabecera, payload map[string]any, alg string) string {
	t.Helper()
	h, _ := json.Marshal(cabecera)
	p, _ := json.Marshal(payload)
	entrada := b64(h) + "." + b64(p)
	switch alg {
	case "none":
		return entrada + "."
	case "HS256": // confusión de algoritmo: HMAC con el módulo público como secreto
		m := hmac.New(sha256.New, e.clave.PublicKey.N.Bytes())
		m.Write([]byte(entrada))
		return entrada + "." + b64(m.Sum(nil))
	}
	d := sha256.Sum256([]byte(entrada))
	firma, err := rsa.SignPKCS1v15(rand.Reader, e.clave, crypto.SHA256, d[:])
	if err != nil {
		t.Fatal(err)
	}
	return entrada + "." + b64(firma)
}

func claimsMatriz(sub, sid string, iat, exp time.Time) map[string]any {
	return map[string]any{
		"iss": security.DefaultIssuer, "aud": security.DefaultAudience, "sub": sub, "sid": sid,
		"iat": iat.Unix(), "nbf": iat.Unix(), "exp": exp.Unix(), "jti": "jti-" + sid,
	}
}

func (e *entornoMatriz) valido(t *testing.T, sub, sid string) string {
	now := time.Now().UTC()
	return e.firmar(t, map[string]any{"alg": "RS256", "typ": "JWT", "kid": "kid-matriz"}, claimsMatriz(sub, sid, now, now.Add(10*time.Minute)), "RS256")
}

func rutaConcretaMatriz(ruta, id string) string {
	var sb strings.Builder
	for i := 0; i < len(ruta); i++ {
		if ruta[i] == '{' {
			sb.WriteString(id)
			i += strings.IndexByte(ruta[i:], '}')
			continue
		}
		sb.WriteByte(ruta[i])
	}
	return sb.String()
}

func (e *entornoMatriz) ejecutar(op opMatriz, id, auth, ctype, cuerpo string) (rec *httptest.ResponseRecorder, panico bool) {
	var rd io.Reader
	if cuerpo != "" {
		rd = strings.NewReader(cuerpo)
	}
	req := httptest.NewRequest(op.Metodo, rutaConcretaMatriz(op.Ruta, id), rd)
	if auth != "" {
		req.Header.Set("Authorization", auth)
	}
	if ctype != "" {
		req.Header.Set("Content-Type", ctype)
	}
	rec = httptest.NewRecorder()
	defer func() {
		if recover() != nil {
			panico = true
		}
	}()
	e.router.ServeHTTP(rec, req)
	return rec, false
}

var marcasInternasMatriz = []string{"goroutine ", "panic:", ".go:", "dynamodb", "aws-sdk", "arn:aws", "runtime error", "nil pointer", "stack trace"}

func exigirSinInternosMatriz(t *testing.T, rec *httptest.ResponseRecorder) {
	t.Helper()
	cuerpo := strings.ToLower(rec.Body.String())
	for _, m := range marcasInternasMatriz {
		if strings.Contains(cuerpo, m) {
			t.Errorf("el cuerpo de error expone %q: %.200s", m, rec.Body.String())
		}
	}
}

func protegidasMontadasMatriz(t *testing.T, e *entornoMatriz, ops []opMatriz) []opMatriz {
	t.Helper()
	montadas := map[string]bool{}
	for _, r := range e.router.Routes() {
		montadas[r.Method+" /api/v1"+strings.TrimPrefix(r.Pattern, "/api/v1")] = true
	}
	var salida []opMatriz
	for _, op := range ops {
		if op.Publica {
			continue
		}
		if !montadas[op.Metodo+" "+op.Ruta] {
			t.Errorf("%s %s %s protegida y no montada en el router de la matriz", op.ID, op.Metodo, op.Ruta)
			continue
		}
		salida = append(salida, op)
	}
	return salida
}

func TestMatrizContratoOperaciones75(t *testing.T) {
	ops := cargarOperacionesMatriz(t)
	if len(ops) != 75 {
		t.Fatalf("operaciones=%d, esperadas 75", len(ops))
	}
	publicas := 0
	for _, op := range ops {
		if op.Publica {
			publicas++
		}
	}
	if publicas != 13 {
		t.Fatalf("publicas=%d, esperadas 13 (62 Bearer)", publicas)
	}
	e := nuevoEntornoMatriz(t)
	if got := len(protegidasMontadasMatriz(t, e, ops)); got != 62 {
		t.Fatalf("protegidas montadas en la matriz=%d, esperadas 62", got)
	}
}

func TestMatrizAutenticacionPorOperacionProtegida(t *testing.T) {
	e := nuevoEntornoMatriz(t)
	ops := protegidasMontadasMatriz(t, e, cargarOperacionesMatriz(t))
	ahora := time.Now().UTC()
	cab := map[string]any{"alg": "RS256", "typ": "JWT", "kid": "kid-matriz"}
	valido := e.valido(t, "usuario-A", "sesion-A")
	partes := strings.Split(valido, ".")
	// Alterado: payload de B con la firma de A.
	otroJSON, _ := json.Marshal(claimsMatriz("usuario-B", "sesion-A", ahora, ahora.Add(10*time.Minute)))
	vigente := claimsMatriz("usuario-A", "sesion-A", ahora, ahora.Add(time.Minute))
	caos := map[string]string{
		"sin_cabecera":    "",
		"esquema_basic":   "Basic dXNlcjpwYXNz",
		"bearer_basura":   "Bearer no-es-un-jwt",
		"bearer_vacio":    "Bearer ",
		"alterado":        "Bearer " + partes[0] + "." + b64(otroJSON) + "." + partes[2],
		"expirado":        "Bearer " + e.firmar(t, cab, claimsMatriz("usuario-A", "sesion-A", ahora.Add(-2*time.Hour), ahora.Add(-time.Hour)), "RS256"),
		"alg_none":        "Bearer " + e.firmar(t, map[string]any{"alg": "none", "typ": "JWT", "kid": "kid-matriz"}, vigente, "none"),
		"alg_hs256":       "Bearer " + e.firmar(t, map[string]any{"alg": "HS256", "typ": "JWT", "kid": "kid-matriz"}, vigente, "HS256"),
		"alg_rs512_label": "Bearer " + e.firmar(t, map[string]any{"alg": "RS512", "typ": "JWT", "kid": "kid-matriz"}, vigente, "RS256"),
		"kid_desconocido": "Bearer " + e.firmar(t, map[string]any{"alg": "RS256", "typ": "JWT", "kid": "otro"}, vigente, "RS256"),
		"sin_sid":         "Bearer " + e.firmar(t, cab, claimsMatriz("usuario-A", "", ahora, ahora.Add(time.Minute)), "RS256"),
		"sesion_revocada": "Bearer " + e.valido(t, "usuario-A", "sesion-revocada"),
	}

	for _, op := range ops {
		for nombre, auth := range caos {
			t.Run(op.ID+"/"+nombre, func(t *testing.T) {
				rec, panico := e.ejecutar(op, "id-x", auth, "application/json", "")
				if panico {
					t.Fatalf("panic sin recuperar")
				}
				if _, solo503 := soloFalloCerradoMatriz[op.ID]; solo503 && rec.Code == http.StatusServiceUnavailable &&
					strings.Contains(rec.Body.String(), "DEPENDENCY_UNAVAILABLE") {
					return
				}
				if rec.Code != http.StatusUnauthorized {
					t.Fatalf("%s %s: esperado 401, obtenido %d: %.160s", op.Metodo, op.Ruta, rec.Code, rec.Body.String())
				}
				exigirSinInternosMatriz(t, rec)
			})
		}
	}
}

// Con credencial válida y sin almacenes (fail-closed), ninguna operación puede entregar 2xx
// ni 5xx distinto de 503, ni exponer internos.
func TestMatrizEntradaInvalidaYFalloCerradoPorOperacion(t *testing.T) {
	e := nuevoEntornoMatriz(t)
	ops := protegidasMontadasMatriz(t, e, cargarOperacionesMatriz(t))
	token := "Bearer " + e.valido(t, "usuario-A", "sesion-A")
	type caso struct{ nombre, ctype, cuerpo string }
	for _, op := range ops {
		casos := []caso{{"sin_cuerpo", "", ""}}
		if op.ConCuerpo {
			casos = append(casos,
				caso{"json_malformado", "application/json", `{"a":`},
				caso{"content_type_invalido", "text/plain", `{}`},
				caso{"campo_desconocido", "application/json", `{"__campo_desconocido__":1}`},
			)
		}
		for _, c := range casos {
			t.Run(op.ID+"/"+c.nombre, func(t *testing.T) {
				rec, panico := e.ejecutar(op, "otro-titular-id", token, c.ctype, c.cuerpo)
				if panico {
					t.Fatalf("panic sin recuperar")
				}
				t.Logf("SONDEO %s %s %d", op.ID, c.nombre, rec.Code)
				// E074 sirve un sandbox estático sin datos del titular (200 legítimo). E012/E021 leen el
				// perfil: el stub devuelve un ítem deliberadamente incompleto y el contrato exige 500
				// genérico ante un perfil incoherente.
				if tolerado, ok := toleradosMatriz[op.ID]; ok && rec.Code == tolerado {
					exigirSinInternosMatriz(t, rec)
					return
				}
				if rec.Code >= 200 && rec.Code < 300 {
					t.Fatalf("2xx sin persistencia: %d %.160s", rec.Code, rec.Body.String())
				}
				if rec.Code != http.StatusServiceUnavailable && (rec.Code < 400 || rec.Code >= 500) {
					t.Fatalf("estado no contractual: %d %.160s", rec.Code, rec.Body.String())
				}
				var sobre struct {
					Error struct {
						Code string `json:"code"`
					} `json:"error"`
				}
				if err := json.Unmarshal(rec.Body.Bytes(), &sobre); err != nil || sobre.Error.Code == "" {
					t.Fatalf("el error no usa el sobre contractual {error:{code}}: %.160s", rec.Body.String())
				}
				exigirSinInternosMatriz(t, rec)
			})
		}
	}
}
