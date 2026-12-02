package security_test

// Pruebas anadidas por la mutacion real (Q3 ampliado) sobre el middleware de autenticacion y
// el almacen de sesiones en memoria: esquema Bearer, claims minimos, fallo cerrado sin
// autorizador, codigo TOKEN_EXPIRED, roles en el contexto, expiracion y revocacion.

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/nexumpr/Nexum-Backend/internal/application/identity"
	"github.com/nexumpr/Nexum-Backend/internal/ports"
	"github.com/nexumpr/Nexum-Backend/internal/transport/http/middleware"
)

type proveedorFijo struct {
	claims *ports.TokenClaims
	err    error
}

func (p proveedorFijo) GenerateAccessToken(context.Context, ports.TokenClaims) (string, error) {
	return "", errors.New("no usado")
}
func (p proveedorFijo) ValidateAccessToken(context.Context, string) (*ports.TokenClaims, error) {
	return p.claims, p.err
}
func (p proveedorFijo) GenerateRefreshToken(context.Context) (string, error) {
	return "", errors.New("no usado")
}

func peticion(cabecera string) (*httptest.ResponseRecorder, *http.Request) {
	r := httptest.NewRequest(http.MethodGet, "/api/v1/x", nil)
	if cabecera != "" {
		r.Header.Set("Authorization", cabecera)
	}
	return httptest.NewRecorder(), r
}

func claimsOK() *ports.TokenClaims {
	return &ports.TokenClaims{Subject: "u-1", SessionID: "s-1", Roles: []string{"USER", "ADMIN"}}
}

func servir(mw middleware.Middleware, cabecera string, llamado *bool) *httptest.ResponseRecorder {
	rec, r := peticion(cabecera)
	mw(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		*llamado = true
		w.WriteHeader(http.StatusOK)
	})).ServeHTTP(rec, r)
	return rec
}

func TestMiddlewareSoloAceptaEsquemaBearer(t *testing.T) {
	mw := middleware.AuthenticateBearer(proveedorFijo{claims: claimsOK()})
	for _, cabecera := range []string{"Basic abc", "Token abc", "abc", "Bearer"} {
		var llamado bool
		rec := servir(mw, cabecera, &llamado)
		if llamado || rec.Code != http.StatusUnauthorized {
			t.Errorf("%q: se esperaba 401 sin llegar al handler; code=%d llamado=%v", cabecera, rec.Code, llamado)
		}
	}
	var llamado bool
	if rec := servir(mw, "bearer abc", &llamado); !llamado || rec.Code != http.StatusOK {
		t.Errorf("el esquema Bearer no distingue mayusculas: code=%d", rec.Code)
	}
}

func TestMiddlewareExigeSujetoYSesionEnLosClaims(t *testing.T) {
	casos := map[string]*ports.TokenClaims{
		"claims nulos":     nil,
		"sin sujeto":       {SessionID: "s-1"},
		"sin sesion":       {Subject: "u-1"},
		"sujeto en blanco": {Subject: "  ", SessionID: "s-1"},
	}
	for nombre, claims := range casos {
		var llamado bool
		rec := servir(middleware.AuthenticateBearer(proveedorFijo{claims: claims}), "Bearer abc", &llamado)
		if llamado || rec.Code != http.StatusUnauthorized {
			t.Errorf("%s: se esperaba 401; code=%d llamado=%v", nombre, rec.Code, llamado)
		}
	}
}

func TestMiddlewareSinAutorizadorDeSesionFallaCerrado(t *testing.T) {
	var llamado bool
	rec := servir(middleware.AuthenticateBearerWithSession(proveedorFijo{claims: claimsOK()}, nil), "Bearer abc", &llamado)
	if llamado || rec.Code != http.StatusServiceUnavailable {
		t.Fatalf("sin autorizador la ruta protegida debe responder 503; code=%d llamado=%v", rec.Code, llamado)
	}
}

func TestMiddlewareDistingueTokenExpirado(t *testing.T) {
	var llamado bool
	rec := servir(middleware.AuthenticateBearer(proveedorFijo{err: ports.ErrTokenExpired}), "Bearer abc", &llamado)
	if rec.Code != http.StatusUnauthorized || !strings.Contains(rec.Body.String(), "TOKEN_EXPIRED") {
		t.Fatalf("token expirado debe dar 401 TOKEN_EXPIRED: %d %s", rec.Code, rec.Body.String())
	}
	rec = servir(middleware.AuthenticateBearer(proveedorFijo{err: ports.ErrInvalidToken}), "Bearer abc", &llamado)
	if !strings.Contains(rec.Body.String(), "INVALID_TOKEN") || strings.Contains(rec.Body.String(), "TOKEN_EXPIRED") {
		t.Fatalf("token invalido debe dar INVALID_TOKEN: %s", rec.Body.String())
	}
}

func TestMiddlewareInyectaRolesSujetoYSesionDelToken(t *testing.T) {
	mw := middleware.AuthenticateBearer(proveedorFijo{claims: claimsOK()})
	rec, r := peticion("Bearer abc")
	var roles []string
	var sid, uid string
	mw(http.HandlerFunc(func(_ http.ResponseWriter, req *http.Request) {
		roles, _ = req.Context().Value(middleware.RolesKey).([]string)
		sid, _ = middleware.SessionIDFromContext(req.Context())
		uid, _ = middleware.UserIDFromContext(req.Context())
	})).ServeHTTP(rec, r)
	if uid != "u-1" || sid != "s-1" || len(roles) != 2 || roles[0] != "USER" || roles[1] != "ADMIN" {
		t.Fatalf("contexto incorrecto: uid=%q sid=%q roles=%v", uid, sid, roles)
	}
}

type autorizadorFijo struct{ err error }

func (a autorizadorFijo) AuthorizeSession(context.Context, string, string, int64) error { return a.err }

func TestMiddlewareErroresDelAutorizadorSeMapeanFailClosed(t *testing.T) {
	casos := []struct {
		err  error
		code int
	}{
		{ports.ErrSessionUnauthorized, http.StatusUnauthorized},
		{ports.ErrSessionUnavailable, http.StatusServiceUnavailable},
		{errors.New("desconocido"), http.StatusServiceUnavailable},
	}
	for _, c := range casos {
		var llamado bool
		rec := servir(middleware.AuthenticateBearer(proveedorFijo{claims: claimsOK()}, autorizadorFijo{err: c.err}), "Bearer abc", &llamado)
		if llamado || rec.Code != c.code {
			t.Errorf("%v: code=%d llamado=%v; se esperaba %d", c.err, rec.Code, llamado, c.code)
		}
	}
}

// --- MemorySessionStore / SessionService ------------------------------------------------

func TestRotacionRechazaRefreshTokenExpirado(t *testing.T) {
	ctx := context.Background()
	almacen := identity.NewMemorySessionStore()
	servicio := identity.NewSessionService(nil, almacen)
	_ = almacen.SaveToken(ctx, identity.RefreshTokenEntity{
		TokenHash: identity.HashToken("viejo"), FamilyID: "f", SessionID: "s", UserID: "u",
		ExpiresAt: time.Now().UTC().Add(-time.Hour),
	})
	if _, err := servicio.RotateRefreshToken(ctx, "viejo"); !errors.Is(err, identity.ErrSessionRevoked) {
		t.Fatalf("un refresh token expirado no debe rotar: %v", err)
	}
}

func TestAlmacenMarcaRevocadoUnTokenGuardadoDespuesDeRevocarFamiliaOSesion(t *testing.T) {
	ctx := context.Background()
	almacen := identity.NewMemorySessionStore()
	_ = almacen.RevokeFamily(ctx, "fam-revocada")
	_ = almacen.RevokeSession(ctx, "sess-revocada")
	futuro := time.Now().UTC().Add(time.Hour)
	_ = almacen.SaveToken(ctx, identity.RefreshTokenEntity{TokenHash: "h1", FamilyID: "fam-revocada", SessionID: "s-x", ExpiresAt: futuro})
	_ = almacen.SaveToken(ctx, identity.RefreshTokenEntity{TokenHash: "h2", FamilyID: "fam-x", SessionID: "sess-revocada", ExpiresAt: futuro})
	_ = almacen.SaveToken(ctx, identity.RefreshTokenEntity{TokenHash: "h3", FamilyID: "fam-x", SessionID: "s-x", ExpiresAt: futuro})
	for hash, esperado := range map[string]bool{"h1": true, "h2": true, "h3": false} {
		tok, err := almacen.GetTokenByHash(ctx, hash)
		if err != nil || tok.IsRevoked != esperado {
			t.Errorf("%s: IsRevoked=%v err=%v; se esperaba %v", hash, tok != nil && tok.IsRevoked, err, esperado)
		}
	}
	if activa, _ := almacen.IsSessionActive(ctx, "sess-revocada"); activa {
		t.Error("una sesion revocada no debe informarse activa")
	}
	if activa, _ := almacen.IsSessionActive(ctx, "otra"); !activa {
		t.Error("una sesion no revocada debe informarse activa")
	}
}

func TestRevocarUnaFamiliaNoTocaLosTokensDeOtraFamilia(t *testing.T) {
	ctx := context.Background()
	almacen := identity.NewMemorySessionStore()
	futuro := time.Now().UTC().Add(time.Hour)
	_ = almacen.SaveToken(ctx, identity.RefreshTokenEntity{TokenHash: "a", FamilyID: "fam-a", SessionID: "sa", ExpiresAt: futuro})
	_ = almacen.SaveToken(ctx, identity.RefreshTokenEntity{TokenHash: "b", FamilyID: "fam-b", SessionID: "sb", ExpiresAt: futuro})
	_ = almacen.RevokeFamily(ctx, "fam-a")
	a, _ := almacen.GetTokenByHash(ctx, "a")
	b, _ := almacen.GetTokenByHash(ctx, "b")
	if !a.IsRevoked || b.IsRevoked {
		t.Fatalf("solo la familia revocada debe quedar revocada: a=%v b=%v", a.IsRevoked, b.IsRevoked)
	}
}

func TestMarcarUsadoPersisteYUnTokenInexistenteFalla(t *testing.T) {
	ctx := context.Background()
	almacen := identity.NewMemorySessionStore()
	_ = almacen.SaveToken(ctx, identity.RefreshTokenEntity{TokenHash: "t", FamilyID: "f", SessionID: "s", ExpiresAt: time.Now().UTC().Add(time.Hour)})
	if err := almacen.MarkTokenUsed(ctx, "t"); err != nil {
		t.Fatal(err)
	}
	tok, _ := almacen.GetTokenByHash(ctx, "t")
	if !tok.IsUsed {
		t.Fatal("el token consumido debe quedar marcado como usado")
	}
	if err := almacen.MarkTokenUsed(ctx, "no-existe"); !errors.Is(err, identity.ErrSessionNotFound) {
		t.Fatalf("token inexistente: %v", err)
	}
}

func TestLogoutConSesionVaciaSeRechaza(t *testing.T) {
	servicio := identity.NewSessionService(nil, identity.NewMemorySessionStore())
	if err := servicio.Logout(context.Background(), ""); err == nil {
		t.Fatal("logout con sesion vacia debe rechazarse")
	}
}
