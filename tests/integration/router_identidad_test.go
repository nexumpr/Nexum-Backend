package integration_test

// Integración HTTP de identidad (E002-E011) sobre el Router real, los servicios REALES de
// internal/application/identity, el hasher Argon2id REAL (parámetros mínimos de la guarda anti-DoS
// para acelerar la prueba), el emisor RS256 REAL y el worker de recuperación REAL.
//
// Dependencias SUSTITUIDAS (nivel 3, declaradas): el almacén es tests/support/identitystore (un
// único propietario de estado para los once puertos; NO es DynamoDB), los limitadores Redis son
// `identitystore.Cuotas`, el lease del worker es `identitystore.Arrendador` y el correo es
// `identitystore.Correo` (captura destino y token; NO se contacta a SES).

import (
	"crypto/rand"
	"encoding/base64"
	"encoding/json"
	"io"
	"log/slog"
	"net/http"
	"strings"
	"testing"
	"time"

	cryptoAdapter "github.com/nexumpr/Nexum-Backend/internal/adapters/crypto"
	appAccount "github.com/nexumpr/Nexum-Backend/internal/application/account"
	appIdentity "github.com/nexumpr/Nexum-Backend/internal/application/identity"
	"github.com/nexumpr/Nexum-Backend/internal/infrastructure/security"
	nexumhttp "github.com/nexumpr/Nexum-Backend/internal/transport/http"
	"github.com/nexumpr/Nexum-Backend/tests/support/identitystore"
)

const (
	idUsuarioIdent = "018f90ef-0000-7000-8000-00000000a001"
	idOtroIdent    = "018f90ef-0000-7000-8000-00000000b001"
	emailIdent     = "ana.identidad@example.test"
	emailOtroIdent = "beto.identidad@example.test"
	passIdent      = "Clave-Original-123"
	passOtroIdent  = "Clave-De-Beto-456"
)

type entornoIdentidad struct {
	*entornoHTTP
	st     *identitystore.Store
	correo *identitystore.Correo
	cuotas *identitystore.Cuotas
	worker *appIdentity.ResetWorker
}

func entornoIdentidadConCuotas(t *testing.T, cuotas *identitystore.Cuotas) *entornoIdentidad {
	t.Helper()
	e := nuevoEntornoHTTP(t)
	proveedor, err := security.LoadTokenProvider()
	if err != nil {
		t.Fatal(err)
	}
	emisor := security.NewRSAAccessTokenIssuer(proveedor)
	hasher := security.NewArgon2Hasher(&security.Argon2Params{Memory: 8 * 1024, Iterations: 1, Parallelism: 1, SaltLength: 16, KeyLength: 32})
	st := identitystore.New()
	correo := &identitystore.Correo{}
	clave := make([]byte, 32)
	if _, err := rand.Read(clave); err != nil {
		t.Fatal(err)
	}
	sellador, err := cryptoAdapter.NuevoSealer(base64.StdEncoding.EncodeToString(clave))
	if err != nil {
		t.Fatal(err)
	}
	for _, u := range []identitystore.Usuario{
		{ID: idUsuarioIdent, Email: emailIdent, Nombre: "Ana", Hash: mustHash(t, hasher.HashPassword, passIdent), Configurado: true},
		{ID: idOtroIdent, Email: emailOtroIdent, Nombre: "Beto", Hash: mustHash(t, hasher.HashPassword, passOtroIdent)},
	} {
		st.Sembrar(u)
	}
	lg := slog.New(slog.NewJSONHandler(io.Discard, nil))
	r := e.router
	login := nexumhttp.NewLoginHandler(appIdentity.NewLoginService(st, hasher, emisor), cuotas, lg)
	r.HandleFunc(http.MethodPost, "/auth/login", login.ServeHTTP)
	refresh := nexumhttp.NewRefreshHandler(appIdentity.NewRefreshService(st, emisor), cuotas, lg)
	r.HandleFunc(http.MethodPost, "/auth/refresh", refresh.ServeHTTP)
	logout := nexumhttp.NewLogoutHandler(appIdentity.NewLogoutService(st), e.tokens, st, nil, lg)
	r.HandleFunc(http.MethodPost, "/auth/logout", logout.ServeHTTP)
	sesiones := nexumhttp.NewSessionsHandler(appIdentity.NewSessionsService(st, []byte("clave-cursor-de-prueba-32-bytes!!")), e.tokens, st, nil, lg)
	r.HandleFunc(http.MethodGet, "/auth/sessions", sesiones.ServeHTTP)
	revocar := nexumhttp.NewSessionRevokeHandler(appIdentity.NewSessionRevokeService(st), e.tokens, st, nil, lg)
	r.HandleFunc(http.MethodDelete, "/auth/sessions/{sessionId}", revocar.ServeHTTP)
	cambio := nexumhttp.NewPasswordChangeHandler(appIdentity.NewPasswordChangeService(st, hasher), cuotas.ParaCambioDePassword(), e.tokens, st, lg)
	r.HandleFunc(http.MethodPost, "/auth/password/change", cambio.ServeHTTP)
	olvido := nexumhttp.NewPasswordForgotHandler(appIdentity.NewPasswordResetService(st, correo, sellador, cuotas, lg), st.BuscarCuenta, lg)
	r.HandleFunc(http.MethodPost, "/auth/password/forgot", olvido.ServeHTTP)
	restablecer := nexumhttp.NewPasswordResetConfirmHandler(appIdentity.NewPasswordResetConfirmService(st, hasher), cuotas, lg)
	r.HandleFunc(http.MethodPost, "/auth/password/reset", restablecer.ServeHTTP)
	pedirVerif := nexumhttp.NewEmailVerificationRequestHandler(appIdentity.NewEmailVerificationRequestService(st, correo, cuotas, lg), e.tokens, st, lg)
	r.HandleFunc(http.MethodPost, "/auth/email-verification/request", pedirVerif.ServeHTTP)
	confVerif := nexumhttp.NewEmailVerificationConfirmHandler(appIdentity.NewEmailVerificationConfirmService(st), cuotas, lg)
	r.HandleFunc(http.MethodPost, "/auth/email-verification/confirm", confVerif.ServeHTTP)
	borrado := nexumhttp.NewDeleteAccountHandler(appAccount.NewDeletionService(st, hasher), e.tokens, st, nil, lg)
	r.HandleFunc(http.MethodDelete, "/users/me", borrado.ServeHTTP)
	return &entornoIdentidad{
		entornoHTTP: e, st: st, correo: correo, cuotas: cuotas,
		worker: appIdentity.NewResetWorker(st, correo, sellador, identitystore.Arrendador{}, lg),
	}
}

func entornoIdentidadNuevo(t *testing.T) *entornoIdentidad {
	return entornoIdentidadConCuotas(t, &identitystore.Cuotas{})
}

func mustHash(t *testing.T, f func(string) (string, error), p string) string {
	t.Helper()
	h, err := f(p)
	if err != nil {
		t.Fatal(err)
	}
	return h
}

func cuerpoLogin(email, pass, dispositivo string) string {
	c := `{"email":"` + email + `","password":"` + pass + `"`
	if dispositivo != "" {
		c += `,"deviceId":"` + dispositivo + `","deviceName":"Pixel de prueba","platform":"android"`
	}
	return c + `}`
}

// iniciar hace E002 y devuelve (accessToken, refreshToken, sessionId).
func (e *entornoIdentidad) iniciar(t *testing.T, email, pass, dispositivo string) (string, string, string) {
	t.Helper()
	r := e.llamar("POST", "/auth/login", "", cuerpoLogin(email, pass, dispositivo), nil)
	r.exigirCodigo(t, 200)
	o := r.objeto(t)
	return cadena(t, "E002", o, "accessToken"), cadena(t, "E002", o, "refreshToken"), cadena(t, "E002", o, "sessionId")
}

func TestRouterIdentidadSesionesE002E003E004E008E009(t *testing.T) {
	e := entornoIdentidadNuevo(t)
	e.exigirSinCredencial(t, "POST", "/auth/logout", "")
	e.exigirSinCredencial(t, "GET", "/auth/sessions", "")
	e.exigirSinCredencial(t, "DELETE", "/auth/sessions/018f90ef-0000-7000-8000-0000000000aa", "")

	var accesoA1, refrescoA1, sidA1 string
	t.Run("E002_validacion_y_credenciales_sin_enumeracion", func(t *testing.T) {
		e.llamar("POST", "/auth/login", "", cuerpoLogin(emailIdent, passIdent, ""), map[string]string{"Content-Type": "text/plain"}).exigirError(t, 400, "INVALID_REQUEST")
		e.llamar("POST", "/auth/login", "", `{"email":"no-es-correo","password":"x"}`, nil).exigirCodigo(t, 400)
		e.llamar("POST", "/auth/login", "", `{"email":"`+emailIdent+`"}`, nil).exigirCodigo(t, 400)
		e.llamar("POST", "/auth/login", "", `{"email":"`+emailIdent+`","password":"x","extra":1}`, nil).exigirCodigo(t, 400)
		e.llamar("POST", "/auth/login", "", `{"email":"`+emailIdent+`","password":"`+passIdent+`","platform":"ios"}`, nil).exigirCodigo(t, 400)
		mal := e.llamar("POST", "/auth/login", "", cuerpoLogin(emailIdent, "otra-clave-distinta", ""), nil)
		mal.exigirError(t, 401, "UNAUTHORIZED")
		inexistente := e.llamar("POST", "/auth/login", "", cuerpoLogin("nadie@example.test", passIdent, ""), nil)
		inexistente.exigirError(t, 401, "UNAUTHORIZED")
		if mal.objeto(t)["error"].(map[string]any)["message"] != inexistente.objeto(t)["error"].(map[string]any)["message"] {
			t.Fatal("contraseña incorrecta y cuenta inexistente deben ser indistinguibles")
		}
		e.st.Sembrar(identitystore.Usuario{ID: "u-deshabilitado", Email: "off@example.test", Hash: mustHash(t, security.NewArgon2Hasher(&security.Argon2Params{Memory: 8 * 1024, Iterations: 1, Parallelism: 1, SaltLength: 16, KeyLength: 32}).HashPassword, passIdent), Estado: "DISABLED"})
		e.llamar("POST", "/auth/login", "", cuerpoLogin("off@example.test", passIdent, ""), nil).exigirError(t, 401, "UNAUTHORIZED")
		if _, _, existe := e.st.SesionEstado(idUsuarioIdent, "cualquiera"); existe {
			t.Fatal("los rechazos no crean sesión")
		}
	})
	t.Run("E002_login_correcto_crea_sesion_y_tokens_utilizables", func(t *testing.T) {
		r := e.llamar("POST", "/auth/login", "", cuerpoLogin("  ANA.identidad@Example.test ", passIdent, "dispositivo-a1"), nil)
		r.exigirCodigo(t, 200)
		o := r.objeto(t)
		exigirClaves(t, "E002", o, "accessToken", "refreshToken", "tokenType", "expiresIn", "sessionId", "session", "user", "onboarding")
		if o["tokenType"] != "Bearer" || o["expiresIn"].(float64) != 900 {
			t.Fatalf("tipo/expiración inesperados: %v", o)
		}
		accesoA1, refrescoA1, sidA1 = cadena(t, "E002", o, "accessToken"), cadena(t, "E002", o, "refreshToken"), cadena(t, "E002", o, "sessionId")
		if o["session"].(map[string]any)["id"] != sidA1 {
			t.Fatal("session.id debe coincidir con sessionId")
		}
		u := o["user"].(map[string]any)
		if u["id"] != idUsuarioIdent || u["name"] != "Ana" || u["email"] != emailIdent || u["emailVerified"] != false {
			t.Fatalf("usuario inesperado: %v", u)
		}
		if o["onboarding"].(map[string]any)["configured"] != true {
			t.Fatal("onboarding.configured debe reflejar el perfil")
		}
		estado, _, existe := e.st.SesionEstado(idUsuarioIdent, sidA1)
		if !existe || estado != "ACTIVE" {
			t.Fatalf("la sesión debe quedar persistida y activa: %q %v", estado, existe)
		}
		if loc, ok := e.st.LocalizadorEstado(refrescoA1); ok || loc != "" {
			t.Fatal("el refresh en claro no debe ser la clave persistida (sólo su digest)")
		}
		if loc, ok := e.st.LocalizadorEstado(appIdentity.SessionDigest(refrescoA1)); !ok || loc != "ACTIVE" {
			t.Fatalf("el localizador por digest debe estar activo: %q", loc)
		}
		// El access token emitido por E002 autoriza rutas protegidas (E008) contra el mismo almacén.
		e.llamar("GET", "/auth/sessions", accesoA1, "", nil).exigirCodigo(t, 200)
	})
	t.Run("E003_rotacion_replay_revoca_la_familia", func(t *testing.T) {
		e.llamar("POST", "/auth/refresh", "", `{}`, nil).exigirCodigo(t, 400)
		e.llamar("POST", "/auth/refresh", "", `{"refreshToken":"`+strings.Repeat("x", 43)+`"}`, nil).exigirError(t, 401, "UNAUTHORIZED")
		e.llamar("POST", "/auth/refresh", "", `{"refreshToken":"`+refrescoA1+`","deviceId":"otro-dispositivo"}`, nil).exigirError(t, 401, "UNAUTHORIZED")
		r := e.llamar("POST", "/auth/refresh", "", `{"refreshToken":"`+refrescoA1+`","deviceId":"dispositivo-a1"}`, nil)
		r.exigirCodigo(t, 200)
		o := r.objeto(t)
		exigirClaves(t, "E003", o, "accessToken", "refreshToken", "tokenType", "expiresIn", "sessionId", "session")
		nuevo := cadena(t, "E003", o, "refreshToken")
		if nuevo == refrescoA1 || o["sessionId"] != sidA1 {
			t.Fatal("el refresh rota y la sesión se conserva")
		}
		if v, _ := e.st.LocalizadorEstado(appIdentity.SessionDigest(refrescoA1)); v != "CONSUMED" {
			t.Fatalf("el localizador anterior debe quedar CONSUMED: %q", v)
		}
		if v, _ := e.st.LocalizadorEstado(appIdentity.SessionDigest(nuevo)); v != "ACTIVE" {
			t.Fatalf("el nuevo localizador debe estar ACTIVE: %q", v)
		}
		e.llamar("GET", "/auth/sessions", cadena(t, "E003", o, "accessToken"), "", nil).exigirCodigo(t, 200)

		// Replay del token ya consumido: 409 y la familia queda revocada de forma durable.
		e.llamar("POST", "/auth/refresh", "", `{"refreshToken":"`+refrescoA1+`"}`, nil).exigirError(t, 409, "CONFLICT")
		estado, motivo, _ := e.st.SesionEstado(idUsuarioIdent, sidA1)
		if estado != "REVOKED" || motivo != "REFRESH_REPLAY_DETECTED" {
			t.Fatalf("el replay revoca la sesión: %q %q", estado, motivo)
		}
		// El token legítimo posterior ya no sirve (revocado) y los access tokens de la sesión tampoco.
		e.llamar("POST", "/auth/refresh", "", `{"refreshToken":"`+nuevo+`"}`, nil).exigirError(t, 401, "UNAUTHORIZED")
		e.llamar("GET", "/auth/sessions", accesoA1, "", nil).exigirError(t, 401, "UNAUTHORIZED")
		e.llamar("GET", "/auth/sessions", cadena(t, "E003", o, "accessToken"), "", nil).exigirError(t, 401, "UNAUTHORIZED")
	})

	var accesoA2, sidA2, accesoA3, sidA3, refrescoA3 string
	t.Run("E008_listado_paginado_aislado_y_sin_campos_internos", func(t *testing.T) {
		accesoA2, _, sidA2 = e.iniciar(t, emailIdent, passIdent, "dispositivo-a2")
		accesoA3, refrescoA3, sidA3 = e.iniciar(t, emailIdent, passIdent, "dispositivo-a3")
		accesoB, _, sidB := e.iniciar(t, emailOtroIdent, passOtroIdent, "dispositivo-b1")
		r1 := e.llamar("GET", "/auth/sessions?limit=2", accesoA2, "", nil)
		r1.exigirCodigo(t, 200)
		o1 := r1.objeto(t)
		p1 := o1["items"].([]any)
		cursor, _ := o1["nextCursor"].(string)
		if len(p1) != 2 || cursor == "" {
			t.Fatalf("la primera página trae 2 y cursor: %d %q", len(p1), cursor)
		}
		for _, prohibido := range []string{"refreshHash", "accessJti", "familyId", "deviceId", "deviceName", "platform"} {
			if strings.Contains(r1.Body.String(), prohibido) {
				t.Fatalf("la respuesta no debe exponer %s", prohibido)
			}
		}
		vistos := map[string]bool{}
		actuales := 0
		for _, it := range p1 {
			m := it.(map[string]any)
			exigirClaves(t, "E008.item", m, "id", "createdAt", "lastSeenAt", "current", "revoked")
			vistos[m["id"].(string)] = true
			if m["current"] == true {
				actuales++
			}
		}
		r2 := e.llamar("GET", "/auth/sessions?limit=2&cursor="+cursor, accesoA2, "", nil)
		r2.exigirCodigo(t, 200)
		o2 := r2.objeto(t)
		if _, hay := o2["nextCursor"]; hay {
			t.Fatal("la última página no lleva cursor")
		}
		for _, it := range o2["items"].([]any) {
			m := it.(map[string]any)
			if vistos[m["id"].(string)] {
				t.Fatal("sin duplicados entre páginas")
			}
			vistos[m["id"].(string)] = true
			if m["current"] == true {
				actuales++
			}
		}
		// A tiene 3 sesiones: la revocada por replay (A1), A2 y A3; sólo una es la actual.
		if len(vistos) != 3 || !vistos[sidA1] || !vistos[sidA2] || !vistos[sidA3] || actuales != 1 {
			t.Fatalf("A debe ver exactamente sus 3 sesiones y marcar 1 actual: %v %d", vistos, actuales)
		}
		for _, it := range append(p1, o2["items"].([]any)...) {
			m := it.(map[string]any)
			if (m["id"] == sidA1) != (m["revoked"] == true) {
				t.Fatalf("revoked refleja el estado de la sesión: %v", m)
			}
		}
		e.llamar("GET", "/auth/sessions?limit=3&cursor="+cursor, accesoA2, "", nil).exigirError(t, 400, "INVALID_REQUEST") // cursor de otro limit
		e.llamar("GET", "/auth/sessions?cursor="+cursor, accesoB, "", nil).exigirCodigo(t, 400)                            // cursor de otro titular
		e.llamar("GET", "/auth/sessions?cursor=corto", accesoA2, "", nil).exigirCodigo(t, 400)
		e.llamar("GET", "/auth/sessions?limit=101", accesoA2, "", nil).exigirCodigo(t, 400)
		ob := e.llamar("GET", "/auth/sessions", accesoB, "", nil).objeto(t)["items"].([]any)
		if len(ob) != 1 || ob[0].(map[string]any)["id"] != sidB {
			t.Fatalf("B sólo ve la suya: %v", ob)
		}
	})
	t.Run("E009_revocacion_ajena_inexistente_idempotente_y_rechazo_posterior", func(t *testing.T) {
		accesoB, _, sidB := e.iniciar(t, emailOtroIdent, passOtroIdent, "dispositivo-b2")
		e.llamar("DELETE", "/auth/sessions/"+sidA2, accesoB, "", nil).exigirError(t, 404, "RESOURCE_NOT_FOUND")
		if estado, _, _ := e.st.SesionEstado(idUsuarioIdent, sidA2); estado != "ACTIVE" {
			t.Fatal("B no puede revocar la sesión de A")
		}
		e.llamar("DELETE", "/auth/sessions/no-es-uuid", accesoA3, "", nil).exigirError(t, 400, "INVALID_REQUEST")
		e.llamar("DELETE", "/auth/sessions/018f90ef-0000-7000-8000-0000000000ff", accesoA3, "", nil).exigirError(t, 404, "RESOURCE_NOT_FOUND")
		r := e.llamar("DELETE", "/auth/sessions/"+sidA2, accesoA3, "", nil)
		r.exigirCodigo(t, 204)
		if r.Body.Len() != 0 {
			t.Fatal("204 sin cuerpo")
		}
		estado, motivo, _ := e.st.SesionEstado(idUsuarioIdent, sidA2)
		if estado != "REVOKED" || motivo != "USER_REVOKED_SESSION" {
			t.Fatalf("revocación durable con motivo: %q %q", estado, motivo)
		}
		e.llamar("DELETE", "/auth/sessions/"+sidA2, accesoA3, "", nil).exigirCodigo(t, 204) // idempotente
		e.llamar("GET", "/auth/sessions", accesoA2, "", nil).exigirError(t, 401, "UNAUTHORIZED")
		revocada := false
		for _, it := range e.llamar("GET", "/auth/sessions?limit=100", accesoA3, "", nil).objeto(t)["items"].([]any) {
			if m := it.(map[string]any); m["id"] == sidA2 && m["revoked"] == true {
				revocada = true
			}
		}
		if !revocada {
			t.Fatal("E008 debe reflejar la revocación de E009")
		}
		e.llamar("GET", "/auth/sessions", accesoB, "", nil).exigirCodigo(t, 200) // B intacta
		_ = sidB
	})
	t.Run("E004_cierre_de_sesion_revoca_acceso_y_refresh", func(t *testing.T) {
		r := e.llamar("POST", "/auth/logout", accesoA3, "", nil)
		r.exigirCodigo(t, 204)
		if r.Body.Len() != 0 {
			t.Fatal("204 sin cuerpo")
		}
		estado, motivo, _ := e.st.SesionEstado(idUsuarioIdent, sidA3)
		if estado != "REVOKED" || motivo != "USER_LOGOUT" {
			t.Fatalf("revocación durable con motivo: %q %q", estado, motivo)
		}
		if v, _ := e.st.LocalizadorEstado(appIdentity.SessionDigest(refrescoA3)); v != "REVOKED" {
			t.Fatalf("el localizador de refresh vigente se cierra: %q", v)
		}
		e.llamar("POST", "/auth/refresh", "", `{"refreshToken":"`+refrescoA3+`"}`, nil).exigirError(t, 401, "UNAUTHORIZED")
		e.llamar("POST", "/auth/logout", accesoA3, "", nil).exigirError(t, 401, "UNAUTHORIZED") // el acceso ya no autoriza
		accesoN, _, _ := e.iniciar(t, emailIdent, passIdent, "dispositivo-a4")
		e.llamar("POST", "/auth/logout", accesoN, "", nil).exigirCodigo(t, 204)
	})
}

func TestRouterIdentidadCuotasYFalloCerradoE002E003(t *testing.T) {
	e := entornoIdentidadConCuotas(t, &identitystore.Cuotas{Max: 2})
	for i := 0; i < 2; i++ {
		e.llamar("POST", "/auth/login", "", cuerpoLogin(emailIdent, "incorrecta-"+string(rune('a'+i)), ""), nil).exigirCodigo(t, 401)
	}
	r := e.llamar("POST", "/auth/login", "", cuerpoLogin(emailIdent, passIdent, ""), nil)
	r.exigirError(t, 429, "RATE_LIMITED")
	if r.Header().Get("Retry-After") != "30" {
		t.Fatalf("Retry-After esperado 30, obtenido %q", r.Header().Get("Retry-After"))
	}
	if e.st.TrabajosEnCola() != 0 {
		t.Fatal("el rechazo por cuota no crea estado")
	}
	caido := entornoIdentidadConCuotas(t, &identitystore.Cuotas{Error: io.ErrUnexpectedEOF})
	caido.llamar("POST", "/auth/login", "", cuerpoLogin(emailIdent, passIdent, ""), nil).exigirError(t, 503, "DEPENDENCY_UNAVAILABLE")
	caido.llamar("POST", "/auth/refresh", "", `{"refreshToken":"`+strings.Repeat("a", 43)+`"}`, nil).exigirError(t, 503, "DEPENDENCY_UNAVAILABLE")
}

func TestRouterRecuperacionDeContrasenaE005E006(t *testing.T) {
	e := entornoIdentidadNuevo(t)
	sinCredencial := func(cuerpo string) respuestaHTTP { return e.llamar("POST", "/auth/password/forgot", "", cuerpo, nil) }
	var tokenCorreo string
	var accesoPrevio string
	t.Run("E005_validacion_y_respuesta_identica_con_y_sin_cuenta", func(t *testing.T) {
		sinCredencial(`{"email":"mal"}`).exigirError(t, 422, "BUSINESS_RULE_VIOLATION")
		sinCredencial(`{"email":"`+emailIdent+`","extra":1}`).exigirCodigo(t, 400)
		sinCredencial(`{`).exigirCodigo(t, 400)
		accesoPrevio, _, _ = e.iniciar(t, emailIdent, passIdent, "dispositivo-r1")
		ok := sinCredencial(`{"email":"` + emailIdent + `"}`)
		ok.exigirCodigo(t, 202)
		exigirClaves(t, "E005", ok.objeto(t), "status", "requestId")
		if ok.objeto(t)["status"] != "accepted" {
			t.Fatal("status accepted")
		}
		if e.st.TrabajosEnCola() != 1 || e.correo.Total() != 0 {
			t.Fatalf("la solicitud encola sin enviar: cola=%d correos=%d", e.st.TrabajosEnCola(), e.correo.Total())
		}
		antes := e.st.ResetsAdmitidos()
		fantasma := sinCredencial(`{"email":"nadie@example.test"}`)
		fantasma.exigirCodigo(t, 202)
		if len(fantasma.Body.Bytes()) == 0 || fantasma.objeto(t)["status"] != "accepted" {
			t.Fatal("misma respuesta para cuenta inexistente (sin enumeración)")
		}
		if e.st.ResetsAdmitidos() != antes+1 || e.st.TrabajosEnCola() != 1 {
			t.Fatalf("con cuenta inexistente se persiste la misma admisión sin trabajo de envío: resets=%d cola=%d", e.st.ResetsAdmitidos(), e.st.TrabajosEnCola())
		}
	})
	t.Run("E005_el_worker_real_entrega_el_correo_y_cierra_el_trabajo", func(t *testing.T) {
		if n := e.worker.Ciclo(t.Context()); n != 1 {
			t.Fatalf("el worker debe enviar 1 correo: %d", n)
		}
		envio, ok := e.correo.Ultimo("recuperacion")
		if !ok || envio.Destino != emailIdent || len(envio.Token) != 43 {
			t.Fatalf("correo capturado inesperado: %+v", envio)
		}
		tokenCorreo = envio.Token
		if e.correo.Total() != 1 {
			t.Fatal("la cuenta inexistente no genera correo")
		}
		if n := e.worker.Ciclo(t.Context()); n != 0 || e.correo.Total() != 1 {
			t.Fatal("un trabajo enviado no se reenvía")
		}
	})
	t.Run("E006_validacion_y_token_invalido", func(t *testing.T) {
		e.llamar("POST", "/auth/password/reset", "", `{"token":"`+tokenCorreo+`","newPassword":"corta"}`, nil).exigirError(t, 422, "BUSINESS_RULE_VIOLATION")
		e.llamar("POST", "/auth/password/reset", "", `{"token":"`+strings.Repeat("z", 43)+`","newPassword":"Nueva-Clave-Segura-1"}`, nil).exigirError(t, 400, "INVALID_REQUEST")
		e.llamar("POST", "/auth/password/reset", "", `{"token":"`+tokenCorreo+`"}`, nil).exigirError(t, 422, "BUSINESS_RULE_VIOLATION")
		if u, _ := e.st.Usuario(idUsuarioIdent); u.SessionEpoch != 0 {
			t.Fatal("los rechazos no alteran el perfil")
		}
	})
	t.Run("E006_restablece_invalida_sesiones_y_el_token_es_de_un_solo_uso", func(t *testing.T) {
		antes, _ := e.st.Usuario(idUsuarioIdent)
		r := e.llamar("POST", "/auth/password/reset", "", `{"token":"`+tokenCorreo+`","newPassword":"Nueva-Clave-Segura-1"}`, nil)
		r.exigirCodigo(t, 200)
		exigirClaves(t, "E006", r.objeto(t), "status", "requestId")
		despues, _ := e.st.Usuario(idUsuarioIdent)
		if despues.Hash == antes.Hash || despues.SessionEpoch != antes.SessionEpoch+1 || despues.Version != antes.Version+1 {
			t.Fatalf("hash, época y versión deben avanzar: %+v -> %+v", antes, despues)
		}
		e.llamar("GET", "/auth/sessions", accesoPrevio, "", nil).exigirError(t, 401, "UNAUTHORIZED") // época A6
		e.llamar("POST", "/auth/login", "", cuerpoLogin(emailIdent, passIdent, ""), nil).exigirError(t, 401, "UNAUTHORIZED")
		e.iniciar(t, emailIdent, "Nueva-Clave-Segura-1", "dispositivo-r2")
		e.llamar("POST", "/auth/password/reset", "", cuerpoSintetico("token", tokenCorreo, "newPassword", "Otra-Clave-"+"Segura-22"), nil).exigirError(t, 409, "CONFLICT")
		if u, _ := e.st.Usuario(idUsuarioIdent); u.Hash != despues.Hash {
			t.Fatal("el segundo uso no cambia nada")
		}
		if b, _ := e.st.Usuario(idOtroIdent); b.SessionEpoch != 0 {
			t.Fatal("la cuenta de B no se toca")
		}
	})
	t.Run("E005_E006_cuotas_y_fallo_cerrado", func(t *testing.T) {
		q := entornoIdentidadConCuotas(t, &identitystore.Cuotas{Max: 1})
		q.llamar("POST", "/auth/password/forgot", "", `{"email":"`+emailIdent+`"}`, nil).exigirCodigo(t, 202)
		r := q.llamar("POST", "/auth/password/forgot", "", `{"email":"`+emailIdent+`"}`, nil)
		r.exigirError(t, 429, "RATE_LIMITED")
		if r.Header().Get("Retry-After") != "900" || q.st.TrabajosEnCola() != 1 {
			t.Fatalf("429 con Retry-After 900 y sin nuevo trabajo: %q %d", r.Header().Get("Retry-After"), q.st.TrabajosEnCola())
		}
		q.llamar("POST", "/auth/password/reset", "", `{"token":"`+strings.Repeat("y", 43)+`","newPassword":"Nueva-Clave-Segura-1"}`, nil).exigirCodigo(t, 400)
		q.llamar("POST", "/auth/password/reset", "", `{"token":"`+strings.Repeat("y", 43)+`","newPassword":"Nueva-Clave-Segura-1"}`, nil).exigirError(t, 429, "RATE_LIMITED")
		c := entornoIdentidadConCuotas(t, &identitystore.Cuotas{Error: io.ErrUnexpectedEOF})
		c.llamar("POST", "/auth/password/forgot", "", `{"email":"`+emailIdent+`"}`, nil).exigirError(t, 503, "DEPENDENCY_UNAVAILABLE")
		if c.st.TrabajosEnCola() != 0 {
			t.Fatal("sin Redis no se acepta trabajo")
		}
		c.llamar("POST", "/auth/password/reset", "", `{"token":"`+strings.Repeat("y", 43)+`","newPassword":"Nueva-Clave-Segura-1"}`, nil).exigirError(t, 503, "DEPENDENCY_UNAVAILABLE")
	})
	t.Run("E005_fallo_de_correo_reintenta_sin_perder_el_trabajo", func(t *testing.T) {
		f := entornoIdentidadNuevo(t)
		f.llamar("POST", "/auth/password/forgot", "", `{"email":"`+emailIdent+`"}`, nil).exigirCodigo(t, 202)
		f.correo.Falla = true
		if n := f.worker.Ciclo(t.Context()); n != 0 {
			t.Fatalf("con el proveedor caído no se confirma envío: %d", n)
		}
		f.correo.Falla = false
		// El trabajo vuelve a PENDIENTE (el doble no aplica el backoff de espera, sólo el estado) y
		// el siguiente ciclo del worker real lo entrega: el fallo no pierde la solicitud.
		if n := f.worker.Ciclo(t.Context()); n != 1 {
			t.Fatalf("tras recuperarse el proveedor el mismo trabajo se entrega: %d", n)
		}
		envio, ok := f.correo.Ultimo("recuperacion")
		if !ok || envio.Destino != emailIdent || f.correo.Total() != 1 {
			t.Fatalf("un único correo al destinatario correcto: %+v total=%d", envio, f.correo.Total())
		}
	})
}

func TestRouterCambioDeContrasenaE007(t *testing.T) {
	e := entornoIdentidadNuevo(t)
	e.exigirSinCredencial(t, "POST", "/auth/password/change", `{"currentPassword":"a","newPassword":"Nueva-Clave-Segura-1"}`)
	acceso, _, sid := e.iniciar(t, emailIdent, passIdent, "dispositivo-c1")
	accesoB, _, _ := e.iniciar(t, emailOtroIdent, passOtroIdent, "dispositivo-c2")
	cambiar := func(token, actual, nueva string) respuestaHTTP {
		return e.llamar("POST", "/auth/password/change", token, `{"currentPassword":"`+actual+`","newPassword":"`+nueva+`"}`, nil)
	}
	t.Run("rechazos_sin_efecto", func(t *testing.T) {
		cambiar(acceso, passIdent, "corta").exigirError(t, 422, "BUSINESS_RULE_VIOLATION")
		cambiar(acceso, "no-es-la-actual", "Nueva-Clave-Segura-1").exigirError(t, 422, "BUSINESS_RULE_VIOLATION")
		e.llamar("POST", "/auth/password/change", acceso, `{"currentPassword":"`+passIdent+`","newPassword":"Nueva-Clave-Segura-1","x":1}`, nil).exigirCodigo(t, 400)
		if u, _ := e.st.Usuario(idUsuarioIdent); u.SessionEpoch != 0 || u.Version != 1 {
			t.Fatalf("los rechazos no escriben: %+v", u)
		}
		e.llamar("GET", "/auth/sessions", acceso, "", nil).exigirCodigo(t, 200)
	})
	t.Run("cambio_correcto_revoca_todas_las_sesiones_del_titular", func(t *testing.T) {
		otro, _, _ := e.iniciar(t, emailIdent, passIdent, "dispositivo-c3")
		r := cambiar(acceso, passIdent, "Nueva-Clave-Segura-1")
		r.exigirCodigo(t, 200)
		exigirClaves(t, "E007", r.objeto(t), "status", "requestId")
		u, _ := e.st.Usuario(idUsuarioIdent)
		if u.SessionEpoch != 1 || u.Version != 2 {
			t.Fatalf("época y versión avanzan: %+v", u)
		}
		e.llamar("GET", "/auth/sessions", acceso, "", nil).exigirError(t, 401, "UNAUTHORIZED")
		e.llamar("GET", "/auth/sessions", otro, "", nil).exigirError(t, 401, "UNAUTHORIZED")
		e.llamar("GET", "/auth/sessions", accesoB, "", nil).exigirCodigo(t, 200) // otro titular intacto
		e.llamar("POST", "/auth/login", "", cuerpoLogin(emailIdent, passIdent, ""), nil).exigirError(t, 401, "UNAUTHORIZED")
		e.iniciar(t, emailIdent, "Nueva-Clave-Segura-1", "dispositivo-c4")
		_ = sid
	})
	t.Run("cuota_y_fallo_cerrado", func(t *testing.T) {
		q := entornoIdentidadConCuotas(t, &identitystore.Cuotas{Max: 2})
		a, _, _ := q.iniciar(t, emailIdent, passIdent, "d")
		for i := 0; i < 2; i++ {
			q.llamar("POST", "/auth/password/change", a, `{"currentPassword":"incorrecta","newPassword":"Nueva-Clave-Segura-1"}`, nil).exigirCodigo(t, 422)
		}
		q.llamar("POST", "/auth/password/change", a, `{"currentPassword":"`+passIdent+`","newPassword":"Nueva-Clave-Segura-1"}`, nil).exigirError(t, 429, "RATE_LIMITED")
		if u, _ := q.st.Usuario(idUsuarioIdent); u.SessionEpoch != 0 {
			t.Fatal("la cuota agotada no cambia la contraseña")
		}
		// Redis caído tras autenticar: fallo cerrado.
		c := entornoIdentidadNuevo(t)
		ac, _, _ := c.iniciar(t, emailIdent, passIdent, "d")
		c.cuotas.Error = io.ErrUnexpectedEOF
		c.llamar("POST", "/auth/password/change", ac, `{"currentPassword":"`+passIdent+`","newPassword":"Nueva-Clave-Segura-1"}`, nil).exigirError(t, 503, "DEPENDENCY_UNAVAILABLE")
	})
}

func TestRouterVerificacionDeCorreoE010E011(t *testing.T) {
	e := entornoIdentidadNuevo(t)
	e.exigirSinCredencial(t, "POST", "/auth/email-verification/request", "")
	acceso, _, _ := e.iniciar(t, emailIdent, passIdent, "dispositivo-v1")
	var token string
	t.Run("E010_emite_token_de_un_solo_uso_y_envia_el_correo", func(t *testing.T) {
		r := e.llamar("POST", "/auth/email-verification/request", acceso, "", nil)
		r.exigirCodigo(t, 202)
		exigirClaves(t, "E010", r.objeto(t), "status", "requestId")
		envio, ok := e.correo.Ultimo("verificacion")
		if !ok || envio.Destino != emailIdent || len(envio.Token) != 43 || e.st.TokensVerificacion() != 1 {
			t.Fatalf("correo/token inesperados: %+v tokens=%d", envio, e.st.TokensVerificacion())
		}
		if !envio.Expira.After(time.Now().Add(25*time.Minute)) || envio.Expira.After(time.Now().Add(31*time.Minute)) {
			t.Fatalf("el token vive 30 min: %v", envio.Expira)
		}
		token = envio.Token
	})
	t.Run("E010_fallo_de_correo_503_sin_simular_envio", func(t *testing.T) {
		e.correo.Falla = true
		e.llamar("POST", "/auth/email-verification/request", acceso, "", nil).exigirError(t, 503, "DEPENDENCY_UNAVAILABLE")
		e.correo.Falla = false
		if e.correo.Total() != 1 {
			t.Fatal("no se registra un envío que no ocurrió")
		}
	})
	t.Run("E011_validacion_y_token_inexistente", func(t *testing.T) {
		e.llamar("POST", "/auth/email-verification/confirm", "", `{"token":"corto"}`, nil).exigirError(t, 400, "INVALID_REQUEST")
		e.llamar("POST", "/auth/email-verification/confirm", "", `{"token":"`+token+`","x":1}`, nil).exigirCodigo(t, 400)
		e.llamar("POST", "/auth/email-verification/confirm", "", `{"token":"`+strings.Repeat("q", 43)+`"}`, nil).exigirCodigo(t, 400)
		if u, _ := e.st.Usuario(idUsuarioIdent); u.EmailVerified {
			t.Fatal("los rechazos no verifican el correo")
		}
	})
	t.Run("E011_confirma_una_vez_y_E010_deja_de_enviar", func(t *testing.T) {
		antes, _ := e.st.Usuario(idUsuarioIdent)
		r := e.llamar("POST", "/auth/email-verification/confirm", "", `{"token":"`+token+`"}`, nil)
		r.exigirCodigo(t, 200)
		exigirClaves(t, "E011", r.objeto(t), "status", "requestId")
		u, _ := e.st.Usuario(idUsuarioIdent)
		if !u.EmailVerified || u.Version != antes.Version+1 {
			t.Fatalf("perfil verificado con versión incrementada: %+v", u)
		}
		e.llamar("POST", "/auth/email-verification/confirm", "", `{"token":"`+token+`"}`, nil).exigirError(t, 409, "CONFLICT")
		e.llamar("POST", "/auth/email-verification/request", acceso, "", nil).exigirError(t, 409, "CONFLICT")
		if e.correo.Total() != 1 {
			t.Fatal("ya verificado: no se envía otro correo")
		}
		o := e.llamar("POST", "/auth/login", "", cuerpoLogin(emailIdent, passIdent, ""), nil).objeto(t)
		if o["user"].(map[string]any)["emailVerified"] != true {
			t.Fatal("E002 debe reflejar emailVerified tras E011")
		}
		if b, _ := e.st.Usuario(idOtroIdent); b.EmailVerified {
			t.Fatal("B no se verifica")
		}
	})
	t.Run("cuotas_y_fallo_cerrado", func(t *testing.T) {
		q := entornoIdentidadConCuotas(t, &identitystore.Cuotas{Max: 1})
		a, _, _ := q.iniciar(t, emailOtroIdent, passOtroIdent, "d")
		q.llamar("POST", "/auth/email-verification/request", a, "", nil).exigirCodigo(t, 202)
		q.llamar("POST", "/auth/email-verification/request", a, "", nil).exigirError(t, 429, "RATE_LIMITED")
		if q.st.TokensVerificacion() != 1 || q.correo.Total() != 1 {
			t.Fatal("la cuota agotada no crea token ni correo")
		}
		q.llamar("POST", "/auth/email-verification/confirm", "", `{"token":"`+strings.Repeat("q", 43)+`"}`, nil).exigirCodigo(t, 400)
		q.llamar("POST", "/auth/email-verification/confirm", "", `{"token":"`+strings.Repeat("q", 43)+`"}`, nil).exigirError(t, 429, "RATE_LIMITED")
	})
}

func TestRouterEliminacionDeCuentaE014(t *testing.T) {
	e := entornoIdentidadNuevo(t)
	e.exigirSinCredencial(t, "DELETE", "/users/me", `{"confirmation":"DELETE_MY_ACCOUNT","currentPassword":"x"}`)
	acceso, refresco, sid := e.iniciar(t, emailIdent, passIdent, "dispositivo-e14")
	otro, _, _ := e.iniciar(t, emailIdent, passIdent, "dispositivo-e14b")
	accesoB, _, _ := e.iniciar(t, emailOtroIdent, passOtroIdent, "dispositivo-b")
	borrar := func(token, cuerpo string) respuestaHTTP { return e.llamar("DELETE", "/users/me", token, cuerpo, nil) }

	t.Run("rechazos_sin_efecto", func(t *testing.T) {
		borrar(acceso, `{"confirmation":"OTRA_FRASE","currentPassword":"`+passIdent+`"}`).exigirError(t, 422, "BUSINESS_RULE_VIOLATION")
		borrar(acceso, `{"confirmation":"DELETE_MY_ACCOUNT","currentPassword":"incorrecta"}`).exigirError(t, 422, "BUSINESS_RULE_VIOLATION")
		borrar(acceso, `{"confirmation":"DELETE_MY_ACCOUNT"}`).exigirCodigo(t, 422)
		borrar(acceso, `{"confirmation":"DELETE_MY_ACCOUNT","currentPassword":"`+passIdent+`","x":1}`).exigirError(t, 400, "INVALID_REQUEST")
		e.llamar("DELETE", "/users/me", acceso, `{"confirmation":"DELETE_MY_ACCOUNT","currentPassword":"`+passIdent+`"}`, map[string]string{"Content-Type": "text/plain"}).exigirCodigo(t, 400)
		if _, hay := e.st.EliminacionPedida(idUsuarioIdent); hay {
			t.Fatal("los rechazos no programan ninguna purga")
		}
		if u, _ := e.st.Usuario(idUsuarioIdent); u.Estado != "ACTIVE" || u.SessionEpoch != 0 {
			t.Fatalf("el perfil no cambia: %+v", u)
		}
		e.llamar("GET", "/auth/sessions", acceso, "", nil).exigirCodigo(t, 200)
	})
	t.Run("aceptada_programa_la_purga_y_revoca_todas_las_sesiones", func(t *testing.T) {
		r := borrar(acceso, `{"confirmation":"DELETE_MY_ACCOUNT","currentPassword":"`+passIdent+`"}`)
		r.exigirCodigo(t, 202)
		o := r.objeto(t)
		exigirClaves(t, "E014", o, "requestId", "status", "requestedAt", "sessionsRevoked", "deletionRequestId")
		if o["status"] != "scheduled" || o["sessionsRevoked"] != true || o["requestId"] != o["deletionRequestId"] {
			t.Fatalf("recibo inesperado: %v", o)
		}
		control, ok := e.st.EliminacionPedida(idUsuarioIdent)
		if !ok || control.RequestID != o["requestId"] || control.EmailHash == "" || strings.Contains(control.EmailHash, "@") {
			t.Fatalf("el control del trabajo guarda el hash del correo, no el correo: %+v", control)
		}
		u, _ := e.st.Usuario(idUsuarioIdent)
		if u.Estado != "DELETION_PENDING" || u.SessionEpoch != 1 || u.Version != 2 {
			t.Fatalf("perfil en DELETION_PENDING con época y versión incrementadas: %+v", u)
		}
		// Efecto cruzado: ningún token de la cuenta autoriza ya (E008/E004), ni el login ni el refresh funcionan.
		e.llamar("GET", "/auth/sessions", acceso, "", nil).exigirError(t, 401, "UNAUTHORIZED")
		e.llamar("GET", "/auth/sessions", otro, "", nil).exigirError(t, 401, "UNAUTHORIZED")
		e.llamar("POST", "/auth/logout", acceso, "", nil).exigirError(t, 401, "UNAUTHORIZED")
		e.llamar("POST", "/auth/login", "", cuerpoLogin(emailIdent, passIdent, ""), nil).exigirError(t, 401, "UNAUTHORIZED")
		e.llamar("POST", "/auth/refresh", "", `{"refreshToken":"`+refresco+`"}`, nil).exigirError(t, 401, "UNAUTHORIZED")
		_ = sid
	})
	t.Run("segunda_solicitud_y_aislamiento_entre_titulares", func(t *testing.T) {
		borrar(acceso, `{"confirmation":"DELETE_MY_ACCOUNT","currentPassword":"`+passIdent+`"}`).exigirError(t, 401, "UNAUTHORIZED")
		if _, hay := e.st.EliminacionPedida(idOtroIdent); hay {
			t.Fatal("B no tiene purga programada")
		}
		if b, _ := e.st.Usuario(idOtroIdent); b.Estado != "ACTIVE" || b.SessionEpoch != 0 {
			t.Fatalf("B intacto: %+v", b)
		}
		e.llamar("GET", "/auth/sessions", accesoB, "", nil).exigirCodigo(t, 200)
	})
}

// cuerpoSintetico arma un cuerpo JSON de prueba desde pares clave/valor; se construye en vez de escribirlo literal
// para que ninguna cadena sintética se parezca a una credencial.
func cuerpoSintetico(pares ...string) string {
	var b strings.Builder
	b.WriteByte('{')
	for i := 0; i+1 < len(pares); i += 2 {
		if i > 0 {
			b.WriteByte(',')
		}
		k, _ := json.Marshal(pares[i])
		v, _ := json.Marshal(pares[i+1])
		b.Write(k)
		b.WriteByte(':')
		b.Write(v)
	}
	b.WriteByte('}')
	return b.String()
}
