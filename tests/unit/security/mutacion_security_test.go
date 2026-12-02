package security_test

// Pruebas anadidas por la mutacion real (Q3 ampliado) sobre internal/infrastructure/security:
// cada prueba cierra un mutante superviviente que revelaba una laguna de verificacion
// (claims JWT, keyring y endurecimiento de Argon2id). Los JWT se forjan firmados con la clave
// de prueba para ejercitar cada rama de validacion de forma aislada.

import (
	"context"
	"crypto"
	"crypto/rand"
	"crypto/rsa"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"errors"
	"strings"
	"testing"
	"time"

	"golang.org/x/crypto/argon2"

	"github.com/nexumpr/Nexum-Backend/internal/infrastructure/security"
	"github.com/nexumpr/Nexum-Backend/internal/ports"
)

func claveRSA(t *testing.T, bits int) *rsa.PrivateKey {
	t.Helper()
	clave, err := rsa.GenerateKey(rand.Reader, bits)
	if err != nil {
		t.Fatalf("GenerateKey(%d): %v", bits, err)
	}
	return clave
}

// forjar firma con la clave dada una cabecera y un payload arbitrarios (RS256).
func forjar(t *testing.T, clave *rsa.PrivateKey, cabecera, payload map[string]any) string {
	t.Helper()
	h, _ := json.Marshal(cabecera)
	p, _ := json.Marshal(payload)
	entrada := base64.RawURLEncoding.EncodeToString(h) + "." + base64.RawURLEncoding.EncodeToString(p)
	resumen := sha256.Sum256([]byte(entrada))
	firma, err := rsa.SignPKCS1v15(rand.Reader, clave, crypto.SHA256, resumen[:])
	if err != nil {
		t.Fatalf("firmar: %v", err)
	}
	return entrada + "." + base64.RawURLEncoding.EncodeToString(firma)
}

func cabeceraValida() map[string]any {
	return map[string]any{"alg": "RS256", "typ": "JWT", "kid": "kid-mut"}
}

func payloadValido() map[string]any {
	ahora := time.Now().UTC().Unix()
	return map[string]any{
		"iss": security.DefaultIssuer, "aud": security.DefaultAudience, "sub": "usr-1", "sid": "sess-1",
		"jti": "jti-1", "iat": ahora, "nbf": ahora, "exp": ahora + 600,
	}
}

func proveedorMut(t *testing.T) (*security.RSATokenProvider, *rsa.PrivateKey) {
	t.Helper()
	clave := claveRSA(t, 2048)
	p, err := security.NewRSATokenProvider(clave, "kid-mut")
	if err != nil {
		t.Fatal(err)
	}
	return p, clave
}

func TestJWTBaselineForjadoEsValido(t *testing.T) {
	p, clave := proveedorMut(t)
	if _, err := p.ValidateAccessToken(context.Background(), forjar(t, clave, cabeceraValida(), payloadValido())); err != nil {
		t.Fatalf("el token forjado correcto debe validarse (valida el helper): %v", err)
	}
}

func TestJWTRechazaClaimsInvalidosAunqueLaFirmaSeaCorrecta(t *testing.T) {
	ahora := time.Now().UTC().Unix()
	casos := []struct {
		nombre string
		cab    func(map[string]any)
		pay    func(map[string]any)
	}{
		{"typ distinto de JWT", func(h map[string]any) { h["typ"] = "JWE" }, nil},
		{"kid ausente", func(h map[string]any) { h["kid"] = "" }, nil},
		{"kid desconocido", func(h map[string]any) { h["kid"] = "otro" }, nil},
		{"issuer ajeno", nil, func(p map[string]any) { p["iss"] = "https://evil.example" }},
		{"audience ajena", nil, func(p map[string]any) { p["aud"] = "otra-app" }},
		{"sin sub", nil, func(p map[string]any) { p["sub"] = "  " }},
		{"sin sid", nil, func(p map[string]any) { p["sid"] = "" }},
		{"sin jti", nil, func(p map[string]any) { p["jti"] = "" }},
		{"iat no positivo", nil, func(p map[string]any) { p["iat"] = 0 }},
		{"nbf no positivo", nil, func(p map[string]any) { p["nbf"] = 0 }},
		{"exp no positivo", nil, func(p map[string]any) { p["exp"] = 0 }},
		{"nbf en el futuro", nil, func(p map[string]any) { p["nbf"] = ahora + 3600 }},
		{"iat en el futuro", nil, func(p map[string]any) { p["iat"] = ahora + 3600; p["exp"] = ahora + 4200 }},
		{"exp igual a iat", nil, func(p map[string]any) { p["iat"] = ahora; p["nbf"] = ahora; p["exp"] = ahora }},
		{"vida superior a la politica", nil, func(p map[string]any) { p["exp"] = ahora + 2000 }},
	}
	for _, c := range casos {
		p, clave := proveedorMut(t)
		cab, pay := cabeceraValida(), payloadValido()
		if c.cab != nil {
			c.cab(cab)
		}
		if c.pay != nil {
			c.pay(pay)
		}
		if _, err := p.ValidateAccessToken(context.Background(), forjar(t, clave, cab, pay)); !errors.Is(err, ports.ErrInvalidToken) {
			t.Errorf("%s: se esperaba ErrInvalidToken; obtuvo %v", c.nombre, err)
		}
	}
}

func TestJWTSoloSubOSidAusentesEsRechazadoPorSeparado(t *testing.T) {
	// Mutante T6: exigir ambos ausentes a la vez (&&) aceptaria tokens con uno solo.
	p, clave := proveedorMut(t)
	for _, campo := range []string{"sub", "sid"} {
		pay := payloadValido()
		delete(pay, campo)
		if _, err := p.ValidateAccessToken(context.Background(), forjar(t, clave, cabeceraValida(), pay)); err == nil {
			t.Errorf("token sin %s aceptado", campo)
		}
	}
}

func TestJWTLaEpocaDeRevocacionViajaFirmadaYSeRecupera(t *testing.T) {
	p, _ := proveedorMut(t)
	token, err := p.GenerateAccessToken(context.Background(), ports.TokenClaims{Subject: "u", SessionID: "s", Epoch: 7})
	if err != nil {
		t.Fatal(err)
	}
	claims, err := p.ValidateAccessToken(context.Background(), token)
	if err != nil {
		t.Fatal(err)
	}
	if claims.Epoch != 7 {
		t.Fatalf("la epoca de revocacion debe firmarse y recuperarse: %d", claims.Epoch)
	}
}

func TestJWTVidaPorDefectoYNbfDelTokenEmitido(t *testing.T) {
	p, _ := proveedorMut(t)
	ahora := time.Now().UTC()
	token, err := p.GenerateAccessToken(context.Background(), ports.TokenClaims{Subject: "u", SessionID: "s", IssuedAt: ahora})
	if err != nil {
		t.Fatal(err)
	}
	claims, err := p.ValidateAccessToken(context.Background(), token)
	if err != nil {
		t.Fatalf("un token emitido con vida por defecto debe validarse (nbf=iat): %v", err)
	}
	if vida := claims.ExpiresAt.Sub(claims.IssuedAt); vida != 15*time.Minute {
		t.Fatalf("vida por defecto = %v; se esperaban 15 minutos", vida)
	}
}

func TestJWTEmitidoNoPuedeCarecerDeSujeto(t *testing.T) {
	p, _ := proveedorMut(t)
	if _, err := p.GenerateAccessToken(context.Background(), ports.TokenClaims{SessionID: "s"}); err == nil {
		t.Fatal("no se debe emitir un token sin sujeto")
	}
}

func TestJWTEmitidoPorOtroEmisorOSinKidSeRechaza(t *testing.T) {
	p, _ := proveedorMut(t)
	token, _ := p.GenerateAccessToken(context.Background(), ports.TokenClaims{Subject: "u", SessionID: "s"})
	partes := strings.Split(token, ".")
	var cab map[string]any
	raw, _ := base64.RawURLEncoding.DecodeString(partes[0])
	_ = json.Unmarshal(raw, &cab)
	if cab["kid"] != "kid-mut" {
		t.Fatalf("la cabecera emitida debe llevar el kid activo: %v", cab["kid"])
	}
	var pay map[string]any
	raw, _ = base64.RawURLEncoding.DecodeString(partes[1])
	_ = json.Unmarshal(raw, &pay)
	if pay["iss"] != security.DefaultIssuer || pay["aud"] != security.DefaultAudience {
		t.Fatalf("emisor/audiencia emitidos incorrectos: %v %v", pay["iss"], pay["aud"])
	}
}

func TestKeyringRechazaClavesInvalidas(t *testing.T) {
	p, clave := proveedorMut(t)
	debil := claveRSA(t, 1024)
	if err := p.AddVerificationKey("debil", &debil.PublicKey); err == nil {
		t.Error("una clave publica de 1024 bits debe rechazarse")
	}
	if err := p.AddVerificationKey("", &clave.PublicKey); err == nil {
		t.Error("un kid vacio debe rechazarse")
	}
	if err := p.AddVerificationKey("   ", &clave.PublicKey); err == nil {
		t.Error("un kid en blanco debe rechazarse")
	}
	otra := claveRSA(t, 2048)
	if err := p.AddVerificationKey("kid-mut", &otra.PublicKey); err == nil {
		t.Error("un kid ya registrado con otra clave debe rechazarse")
	}
	if err := p.AddVerificationKey("kid-mut", &clave.PublicKey); err != nil {
		t.Errorf("re-registrar el mismo kid con la misma clave es idempotente: %v", err)
	}
	if err := p.AddVerificationKey("rotada", &otra.PublicKey); err != nil {
		t.Errorf("una clave valida y nueva debe aceptarse: %v", err)
	}
}

// --- Argon2id ---------------------------------------------------------------------------

func TestVerifyPasswordMensajesDeRechazoPorParametro(t *testing.T) {
	h := hasherPrueba()
	casos := []struct {
		nombre   string
		encoded  string
		contiene string
	}{
		{"memoria alta", hashCon(1<<30, 3, 2, salValida(), digestValido()), "memoria"},
		{"memoria baja", hashCon(1024, 3, 2, salValida(), digestValido()), "memoria"},
		{"iteraciones altas", hashCon(65536, 11, 2, salValida(), digestValido()), "iteraciones"},
		{"iteraciones cero", hashCon(65536, 0, 2, salValida(), digestValido()), "iteraciones"},
		{"paralelismo alto", hashCon(65536, 3, 17, salValida(), digestValido()), "paralelismo"},
		{"paralelismo cero", hashCon(65536, 3, 0, salValida(), digestValido()), "paralelismo"},
		{"sal larga", hashCon(65536, 3, 2, base64.RawStdEncoding.EncodeToString(make([]byte, 65)), digestValido()), "sal"},
		{"sal corta", hashCon(65536, 3, 2, base64.RawStdEncoding.EncodeToString(make([]byte, 7)), digestValido()), "sal"},
		{"digest invalido", hashCon(65536, 3, 2, salValida(), base64.RawStdEncoding.EncodeToString(make([]byte, 20))), "digest"},
		{"algoritmo argon2i", strings.Replace(hashCon(65536, 3, 2, salValida(), digestValido()), "argon2id", "argon2i", 1), "algoritmo"},
	}
	for _, c := range casos {
		ok, err := h.VerifyPassword("clave", c.encoded)
		if ok || err == nil || !strings.Contains(err.Error(), c.contiene) {
			t.Errorf("%s: se esperaba rechazo por %q; ok=%v err=%v", c.nombre, c.contiene, ok, err)
		}
	}
}

func TestVerifyPasswordLimitesDeParametrosAceptados(t *testing.T) {
	// Valores en el borde permitido: no deben rechazarse por validacion (fallan solo por no coincidir).
	h := hasherPrueba()
	for _, encoded := range []string{
		hashCon(8*1024, 1, 1, salValida(), digestValido()),
		hashCon(8*1024, 10, 16, salValida(), digestValido()),
		hashCon(8*1024, 1, 1, base64.RawStdEncoding.EncodeToString(make([]byte, 8)), digestValido()),
		hashCon(8*1024, 1, 1, base64.RawStdEncoding.EncodeToString(make([]byte, 64)), digestValido()),
	} {
		_, err := h.VerifyPassword("clave", encoded)
		if !errors.Is(err, ports.ErrInvalidPassword) {
			t.Errorf("parametros validos deben llegar a la comparacion (ErrInvalidPassword): %v", err)
		}
	}
}

func hashReal(t *testing.T, clave string) string {
	t.Helper()
	encoded, err := security.NewArgon2Hasher(&security.Argon2Params{Memory: 8 * 1024, Iterations: 1, Parallelism: 1, SaltLength: 16, KeyLength: 32}).HashPassword(clave)
	if err != nil {
		t.Fatal(err)
	}
	return encoded
}

func TestVerifyPasswordRechazaHashCanonicoManipulado(t *testing.T) {
	h := hasherPrueba()
	real := hashReal(t, "Clave-Real-2026")
	if ok, err := h.VerifyPassword("Clave-Real-2026", real); !ok || err != nil {
		t.Fatalf("baseline: %v %v", ok, err)
	}
	manipulados := map[string]string{
		"segmento extra":      real + "$extra",
		"version 16":          strings.Replace(real, "v=19", "v=16", 1),
		"hash sobredimension": "$argon2id$v=19$m=8192,t=1,p=1$" + strings.Repeat("A", 5000) + "$" + digestValido(),
	}
	for nombre, encoded := range manipulados {
		ok, err := h.VerifyPassword("Clave-Real-2026", encoded)
		if ok || err == nil {
			t.Errorf("%s: no debe verificarse (ok=%v err=%v)", nombre, ok, err)
		}
	}
	// El hash sobredimensionado se rechaza por la cota de longitud, antes de parsear.
	if _, err := h.VerifyPassword("x", "$argon2id$v=19$m=8192,t=1,p=1$"+strings.Repeat("A", 5000)+"$"+digestValido()); !errors.Is(err, ports.ErrInvalidPassword) {
		t.Errorf("hash sobredimensionado debe dar ErrInvalidPassword por cota de longitud: %v", err)
	}
	if _, err := h.VerifyPassword("x", strings.Replace(real, "v=19", "v=16", 1)); err == nil || !strings.Contains(err.Error(), "version") {
		t.Errorf("version distinta debe rechazarse por version: %v", err)
	}
}

func TestVerifyPasswordVaciaNuncaVerificaAunqueElHashSeaDeLaVacia(t *testing.T) {
	// Hash legitimo de la contrasena vacia (construido a mano): VerifyPassword debe rechazar la vacia.
	sal := []byte("0123456789abcdef")
	derivado := argon2.IDKey([]byte(""), sal, 1, 8*1024, 1, 32)
	encoded := hashCon(8*1024, 1, 1, base64.RawStdEncoding.EncodeToString(sal), base64.RawStdEncoding.EncodeToString(derivado))
	ok, err := hasherPrueba().VerifyPassword("", encoded)
	if ok || !errors.Is(err, ports.ErrInvalidPassword) {
		t.Fatalf("contrasena vacia debe rechazarse siempre: ok=%v err=%v", ok, err)
	}
}

func TestHashPasswordUsaSalAleatoriaDeLaLongitudConfigurada(t *testing.T) {
	h := security.NewArgon2Hasher(&security.Argon2Params{Memory: 8 * 1024, Iterations: 1, Parallelism: 1, SaltLength: 16, KeyLength: 32})
	a, _ := h.HashPassword("misma-clave")
	b, _ := h.HashPassword("misma-clave")
	saltA := mustSalt(t, a)
	if len(saltA) != 16 {
		t.Fatalf("longitud de sal = %d; se esperaban 16", len(saltA))
	}
	if string(saltA) == string(make([]byte, 16)) {
		t.Fatal("la sal no puede ser todo ceros")
	}
	if a == b {
		t.Fatal("dos hashes de la misma clave deben diferir (sal por usuario)")
	}
	if _, err := h.HashPassword(""); err == nil {
		t.Fatal("la contrasena vacia no se hashea")
	}
}

func mustSalt(t *testing.T, encoded string) []byte {
	t.Helper()
	partes := strings.Split(encoded, "$")
	sal, err := base64.RawStdEncoding.DecodeString(partes[4])
	if err != nil {
		t.Fatal(err)
	}
	return sal
}
