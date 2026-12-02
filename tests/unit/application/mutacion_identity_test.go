package application_test

// Pruebas anadidas por la mutacion real (Q3 ampliado) sobre refresh, revocacion de sesiones y
// login. Cada prueba cierra un mutante superviviente que revelaba una laguna: replay por flag,
// estados desconocidos, coherencia localizador/sesion, epoca de revocacion (A6), orden de
// validaciones (la validacion debe actuar ANTES de intentar rotar), propiedad y CAS.

import (
	"context"
	"errors"
	"sync"
	"testing"
	"time"

	appIdentity "github.com/nexumpr/Nexum-Backend/internal/application/identity"
)

// issuerEpoca registra la epoca con la que se emite el access token.
type issuerEpoca struct{ epocas []int64 }

func (i *issuerEpoca) IssueAccessToken(_ context.Context, _, _ string, epoca int64, _ time.Time) (string, string, error) {
	i.epocas = append(i.epocas, epoca)
	return "jwt", "jti", nil
}

func refrescar(t *testing.T, store appIdentity.RefreshStore, issuer appIdentity.AccessTokenIssuer) error {
	t.Helper()
	_, err := newRefreshService(store, issuer).Refresh(context.Background(), appIdentity.RefreshCommand{RefreshToken: refreshPlainOld})
	return err
}

func TestMutRefreshLocalizadorUsadoConEstadoActivoEsReplay(t *testing.T) {
	store := seedRefreshStore()
	store.locators[appIdentity.HashToken(refreshPlainOld)].Used = true // Status sigue ACTIVE
	store.rotateErr = errors.New("no debe llegar a rotar")
	err := refrescar(t, store, &fakeIssuer{token: "jwt", jti: "jti"})
	if !errors.Is(err, appIdentity.ErrRefreshReplay) || len(store.revokeCalls) != 1 {
		t.Fatalf("Used=true debe ser replay y revocar la familia: err=%v revocaciones=%d", err, len(store.revokeCalls))
	}
}

func TestMutRefreshEstadoDesconocidoDelLocalizadorSeRechaza(t *testing.T) {
	store := seedRefreshStore()
	store.locators[appIdentity.HashToken(refreshPlainOld)].Status = "SUSPENDED"
	err := refrescar(t, store, &fakeIssuer{token: "jwt", jti: "jti"})
	if !errors.Is(err, appIdentity.ErrInvalidRefreshToken) || len(store.rotateCalls) != 0 {
		t.Fatalf("estado desconocido debe rechazarse sin rotar: err=%v rotaciones=%d", err, len(store.rotateCalls))
	}
}

func TestMutRefreshIncoherenciaDeUsuarioOSesionEntreLocalizadorYSesion(t *testing.T) {
	for nombre, alterar := range map[string]func(*appIdentity.RefreshSession){
		"otro usuario": func(s *appIdentity.RefreshSession) { s.UserID = "otro-usuario" },
		"otra sesion":  func(s *appIdentity.RefreshSession) { s.SessionID = "otra-sesion" },
	} {
		store := seedRefreshStore()
		alterar(store.sessions[sessionKey(refreshUserID, refreshSessionID)])
		store.rotateErr = errors.New("no debe llegar a rotar")
		err := refrescar(t, store, &fakeIssuer{token: "jwt", jti: "jti"})
		if !errors.Is(err, appIdentity.ErrInvalidRefreshToken) {
			t.Errorf("%s: se esperaba ErrInvalidRefreshToken sin rotar; obtuvo %v", nombre, err)
		}
	}
}

// Las validaciones deben decidir ANTES de intentar rotar: si la rotacion se intentara, el
// error del almacen (503) enmascararia el rechazo correcto.
func TestMutRefreshSesionRevocadaSeRechazaAntesDeRotar(t *testing.T) {
	store := seedRefreshStore()
	store.sessions[sessionKey(refreshUserID, refreshSessionID)].Status = "REVOKED"
	store.rotateErr = errors.New("no debe llegar a rotar")
	if err := refrescar(t, store, &fakeIssuer{token: "jwt", jti: "jti"}); !errors.Is(err, appIdentity.ErrInvalidRefreshToken) {
		t.Fatalf("sesion revocada: %v", err)
	}
}

func TestMutRefreshDigestDistintoEsReplayAntesDeRotar(t *testing.T) {
	store := seedRefreshStore()
	store.sessions[sessionKey(refreshUserID, refreshSessionID)].RefreshHash = appIdentity.HashToken("otro")
	store.rotateErr = errors.New("no debe llegar a rotar")
	if err := refrescar(t, store, &fakeIssuer{token: "jwt", jti: "jti"}); !errors.Is(err, appIdentity.ErrRefreshReplay) {
		t.Fatalf("digest distinto: %v", err)
	}
}

func TestMutRefreshEpocaDeSesionDistintaDelPerfilNoRenueva(t *testing.T) {
	store := seedRefreshStore()
	store.sessions[sessionKey(refreshUserID, refreshSessionID)].SessionEpoch = 3
	store.users[refreshUserID].SessionEpoch = 4 // cambio de contrasena posterior (A6)
	store.rotateErr = errors.New("no debe llegar a rotar")
	if err := refrescar(t, store, &fakeIssuer{token: "jwt", jti: "jti"}); !errors.Is(err, appIdentity.ErrInvalidRefreshToken) {
		t.Fatalf("epoca desalineada debe rechazarse: %v", err)
	}
}

func TestMutRefreshPropagaLaEpocaYLaExpiracionAbsolutaDeLaSesion(t *testing.T) {
	store := seedRefreshStore()
	sesion := store.sessions[sessionKey(refreshUserID, refreshSessionID)]
	sesion.SessionEpoch = 5
	store.users[refreshUserID].SessionEpoch = 5
	sesion.ExpiresAt = fixedRefreshNow.Add(10 * 24 * time.Hour) // distinta de now + TTL
	issuer := &issuerEpoca{}
	if err := refrescar(t, store, issuer); err != nil {
		t.Fatal(err)
	}
	rot := store.rotateCalls[0]
	if rot.SessionEpoch != 5 {
		t.Fatalf("la rotacion debe conservar la epoca de la sesion: %d", rot.SessionEpoch)
	}
	if !rot.ExpiresAt.Equal(fixedRefreshNow.Add(10 * 24 * time.Hour)) {
		t.Fatalf("rotar no extiende la expiracion absoluta: %v", rot.ExpiresAt)
	}
	if len(issuer.epocas) != 1 || issuer.epocas[0] != 5 {
		t.Fatalf("el access token nuevo debe llevar la epoca de la sesion: %v", issuer.epocas)
	}
}

// locatorQueSeConsume simula una carrera: la primera lectura del localizador lo ve ACTIVE y las
// siguientes (tras perder el CAS) lo ven consumido por otra rotacion.
type locatorQueSeConsume struct {
	*fakeRefreshStore
	mu sync.Mutex
	n  int
}

func (l *locatorQueSeConsume) LocateRefresh(ctx context.Context, digest string) (*appIdentity.RefreshLocator, error) {
	loc, err := l.fakeRefreshStore.LocateRefresh(ctx, digest)
	l.mu.Lock()
	l.n++
	n := l.n
	l.mu.Unlock()
	if loc != nil && n > 1 {
		loc.Used = true
	}
	return loc, err
}

func TestMutRefreshConflictoCasConConsumoPosteriorRevocaLaFamilia(t *testing.T) {
	base := seedRefreshStore()
	base.rotateErr = appIdentity.ErrRefreshConflict
	store := &locatorQueSeConsume{fakeRefreshStore: base}
	err := refrescar(t, store, &fakeIssuer{token: "jwt", jti: "jti"})
	if !errors.Is(err, appIdentity.ErrRefreshReplay) || len(base.revokeCalls) != 1 {
		t.Fatalf("consumo detectado tras perder el CAS es replay: err=%v revocaciones=%d", err, len(base.revokeCalls))
	}
}

// --- E009: revocacion con propiedad -------------------------------------------------------

type revocacionGuionizada struct {
	cargas    []*appIdentity.RevokeSessionRecord
	i         int
	revokeErr error
}

func (r *revocacionGuionizada) LoadSessionForRevoke(context.Context, string, string) (*appIdentity.RevokeSessionRecord, error) {
	registro := r.cargas[r.i]
	if r.i < len(r.cargas)-1 {
		r.i++
	}
	return registro, nil
}

func (r *revocacionGuionizada) RevokeOwnedSession(context.Context, appIdentity.SessionRevocation) error {
	return r.revokeErr
}

func registroE009(usuario, estado string) *appIdentity.RevokeSessionRecord {
	return &appIdentity.RevokeSessionRecord{UserID: usuario, SessionID: e009Sesion, Status: estado, Version: 1, HasVersion: true}
}

func TestMutE009RegistroAjenoDevueltoPorElAlmacenNoSeRevoca(t *testing.T) {
	// Defensa en profundidad: aunque el almacen devuelva un registro de otro titular, no se revoca.
	almacen := &revocacionGuionizada{cargas: []*appIdentity.RevokeSessionRecord{registroE009(e009Otro, appIdentity.StatusActive)}}
	err := appIdentity.NewSessionRevokeService(almacen).RevokeOwnedSession(context.Background(), e009Usuario, e009Sesion, e009Ahora)
	if !errors.Is(err, appIdentity.ErrSessionRevokeNotFound) {
		t.Fatalf("registro ajeno debe ser 404: %v", err)
	}
}

func TestMutE009ErrorNoCasDelAlmacenEsNoDisponible(t *testing.T) {
	almacen := &revocacionGuionizada{
		cargas:    []*appIdentity.RevokeSessionRecord{registroE009(e009Usuario, appIdentity.StatusActive)},
		revokeErr: errors.New("fallo de dependencia"),
	}
	err := appIdentity.NewSessionRevokeService(almacen).RevokeOwnedSession(context.Background(), e009Usuario, e009Sesion, e009Ahora)
	if !errors.Is(err, appIdentity.ErrSessionRevokeUnavailable) {
		t.Fatalf("un error que no es CAS debe fallar cerrado como no disponible: %v", err)
	}
}

func TestMutE009ConflictoCasRelecturaAjenaOEsRevocada(t *testing.T) {
	// Tras perder el CAS, la relectura ajena es 404 y la relectura ya revocada es 204 idempotente.
	ajena := &revocacionGuionizada{
		cargas: []*appIdentity.RevokeSessionRecord{
			registroE009(e009Usuario, appIdentity.StatusActive), registroE009(e009Otro, appIdentity.StatusActive),
		},
		revokeErr: appIdentity.ErrSessionRevokeConflict,
	}
	if err := appIdentity.NewSessionRevokeService(ajena).RevokeOwnedSession(context.Background(), e009Usuario, e009Sesion, e009Ahora); !errors.Is(err, appIdentity.ErrSessionRevokeNotFound) {
		t.Fatalf("relectura ajena: %v", err)
	}
	ganada := &revocacionGuionizada{
		cargas: []*appIdentity.RevokeSessionRecord{
			registroE009(e009Usuario, appIdentity.StatusActive), registroE009(e009Usuario, appIdentity.StatusRevoked),
		},
		revokeErr: appIdentity.ErrSessionRevokeConflict,
	}
	if err := appIdentity.NewSessionRevokeService(ganada).RevokeOwnedSession(context.Background(), e009Usuario, e009Sesion, e009Ahora); err != nil {
		t.Fatalf("otra peticion ya la revoco: debe ser 204 idempotente: %v", err)
	}
	sigueActiva := &revocacionGuionizada{
		cargas:    []*appIdentity.RevokeSessionRecord{registroE009(e009Usuario, appIdentity.StatusActive)},
		revokeErr: appIdentity.ErrSessionRevokeConflict,
	}
	if err := appIdentity.NewSessionRevokeService(sigueActiva).RevokeOwnedSession(context.Background(), e009Usuario, e009Sesion, e009Ahora); !errors.Is(err, appIdentity.ErrSessionRevokeConflict) {
		t.Fatalf("sigue activa tras el CAS: debe ser 409: %v", err)
	}
}

// --- E002: login ---------------------------------------------------------------------------

type hasherContador struct {
	mockSimpleHasher
	verificaciones int
}

func (h *hasherContador) VerifyPassword(password, hash string) (bool, error) {
	h.verificaciones++
	return h.mockSimpleHasher.VerifyPassword(password, hash)
}

func TestMutLoginUsuarioInexistenteHaceTrabajoSenuelo(t *testing.T) {
	hasher := &hasherContador{}
	svc := appIdentity.NewLoginService(&fakeLoginStore{}, hasher, &fakeIssuer{token: "jwt", jti: "jti"})
	_, err := svc.Login(context.Background(), appIdentity.LoginCommand{Email: "nadie@example.com", Password: syntheticPhrase})
	if !errors.Is(err, appIdentity.ErrInvalidCredentials) {
		t.Fatalf("usuario inexistente: %v", err)
	}
	if hasher.verificaciones != 1 {
		t.Fatalf("debe verificarse contra el hash senuelo para igualar tiempos: %d", hasher.verificaciones)
	}
}

func TestMutLoginPersisteEpocaEstadoYExpiracionDeLaSesion(t *testing.T) {
	identidad := storedIdentity()
	identidad.SessionEpoch = 7
	store := &fakeLoginStore{identity: identidad}
	issuer := &issuerEpoca{}
	svc := newLoginService(store, issuer)
	if _, err := svc.Login(context.Background(), appIdentity.LoginCommand{Email: "usuario.prueba@example.com", Password: syntheticPhrase}); err != nil {
		t.Fatal(err)
	}
	registro := store.saved[0]
	if registro.SessionEpoch != 7 {
		t.Fatalf("la sesion debe nacer con la epoca del perfil: %d", registro.SessionEpoch)
	}
	if len(issuer.epocas) != 1 || issuer.epocas[0] != 7 {
		t.Fatalf("el access token debe llevar la epoca del perfil: %v", issuer.epocas)
	}
	if registro.Status != "ACTIVE" {
		t.Fatalf("la sesion nueva debe nacer ACTIVE: %q", registro.Status)
	}
	if !registro.ExpiresAt.Equal(fixedLoginNow.Add(appIdentity.RefreshTokenTTL)) {
		t.Fatalf("expiracion de sesion = %v; se esperaba now + RefreshTokenTTL", registro.ExpiresAt)
	}
}

func TestMutLoginErrorDeAlmacenEnLaBusquedaEsNoDisponible(t *testing.T) {
	store := &fakeLoginStore{lookupErr: errors.New("dynamodb caido")}
	svc := newLoginService(store, &fakeIssuer{token: "jwt", jti: "jti"})
	_, err := svc.Login(context.Background(), appIdentity.LoginCommand{Email: "usuario.prueba@example.com", Password: syntheticPhrase})
	if !errors.Is(err, appIdentity.ErrLoginUnavailable) {
		t.Fatalf("un fallo del almacen no es credencial invalida: %v", err)
	}
}
