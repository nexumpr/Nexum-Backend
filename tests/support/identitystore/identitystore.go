// Package identitystore es un doble de prueba con ESTADO COMPARTIDO para los flujos de identidad
// (E001-E011). Un único propietario de datos implementa a la vez los puertos de aplicación:
// RegisterStore, LoginStore, RefreshStore, LogoutStore, SessionsStore, SessionRevokeStore,
// PasswordChangeStore, ResetConfirmStore, ports.ResetStore (cola de recuperación),
// EmailVerificationConfirmStore y ports.SessionAuthorizer.
//
// NO es DynamoDB y NO se compone en cmd/server: reproduce las reglas documentadas de los puertos
// (CAS por versión de sesión, localizador de refresh consumido/revocado, época de sesión A6,
// consumo de un solo uso de los tokens, partición por titular, sin Scan). No acredita persistencia
// DynamoDB productiva ni sustituye a tests/unit/dynamo.
package identitystore

import (
	"context"
	"errors"
	"sort"
	"strings"
	"sync"
	"time"

	appAccount "github.com/nexumpr/Nexum-Backend/internal/application/account"
	appIdentity "github.com/nexumpr/Nexum-Backend/internal/application/identity"
	"github.com/nexumpr/Nexum-Backend/internal/ports"
	memorystore "github.com/nexumpr/Nexum-Backend/tests/support/memorystore"
)

// Usuario es el perfil persistido (USER#<id>/PROFILE).
type Usuario struct {
	ID            string
	Email         string
	Nombre        string
	Hash          string
	Estado        string
	EmailVerified bool
	Version       int64
	SessionEpoch  int64
	Configurado   bool
}

type sesion struct {
	appIdentity.SessionRecord
	Version      int64
	LastUsedAt   time.Time
	RevokeReason string
	RevokedAt    time.Time
}

type localizador struct {
	UserID, SessionID, FamilyID, Status string
	ExpiresAt                           time.Time
}

type tokenReset struct {
	UserID  string
	Expira  time.Time
	Usado   bool
	Trabajo string
}

type tokenVerif struct {
	UserID, Email string
	Expira        time.Time
	Usado         bool
}

// Trabajo es un envío de recuperación en la cola durable.
type Trabajo struct {
	ports.ResetTrabajo
	Estado    string
	MessageID string
	Fence     int
	Owner     string
	Lease     time.Time
}

// Store es el propietario único del estado de identidad.
type Store struct {
	mu       sync.Mutex
	registro *memorystore.RegistrationStore
	// Reloj usado para caducidad lógica de tokens y sesiones (mismo que los servicios).
	Reloj func() time.Time

	usuarios      map[string]*Usuario
	porEmail      map[string]string
	sesiones      map[string]*sesion
	refresh       map[string]*localizador
	resets        map[string]*tokenReset
	cola          map[string]*Trabajo
	verifs        map[string]*tokenVerif
	eliminaciones map[string]*Eliminacion
	NoDisponib    bool
}

// New crea el almacén vacío.
func New() *Store {
	return &Store{
		registro: memorystore.NewRegistrationStore(),
		usuarios: map[string]*Usuario{}, porEmail: map[string]string{},
		sesiones: map[string]*sesion{}, refresh: map[string]*localizador{},
		resets: map[string]*tokenReset{}, cola: map[string]*Trabajo{}, verifs: map[string]*tokenVerif{}, eliminaciones: map[string]*Eliminacion{},
		Reloj: func() time.Time { return time.Now().UTC() },
	}
}

func (s *Store) ahora() time.Time { return s.Reloj().UTC() }

func clave(u, sid string) string { return u + "/" + sid }

func norm(e string) string { return strings.ToLower(strings.TrimSpace(e)) }

// Sembrar crea un usuario directamente (equivale a un perfil previo a la prueba).
func (s *Store) Sembrar(u Usuario) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if u.Estado == "" {
		u.Estado = "ACTIVE"
	}
	if u.Version == 0 {
		u.Version = 1
	}
	c := u
	s.usuarios[u.ID] = &c
	s.porEmail[norm(u.Email)] = u.ID
}

// Usuario devuelve una copia del perfil (para aserciones).
func (s *Store) Usuario(id string) (Usuario, bool) {
	s.mu.Lock()
	defer s.mu.Unlock()
	u, ok := s.usuarios[id]
	if !ok {
		return Usuario{}, false
	}
	return *u, true
}

// SesionEstado devuelve estado y motivo de revocación de una sesión.
func (s *Store) SesionEstado(user, sid string) (estado, motivo string, existe bool) {
	s.mu.Lock()
	defer s.mu.Unlock()
	x, ok := s.sesiones[clave(user, sid)]
	if !ok {
		return "", "", false
	}
	return x.Status, x.RevokeReason, true
}

// LocalizadorEstado devuelve el estado del localizador de refresh por digest.
func (s *Store) LocalizadorEstado(digest string) (string, bool) {
	s.mu.Lock()
	defer s.mu.Unlock()
	l, ok := s.refresh[digest]
	if !ok {
		return "", false
	}
	return l.Status, true
}

// ---- RegisterStore (E001) ----

// CreateOrReplay delega en el doble de E001 y, si se creó la cuenta, la hace autenticable (E002).
func (s *Store) CreateOrReplay(ctx context.Context, key, op, hash string, rec appIdentity.RegistrationRecord, resp appIdentity.StoredResponse, ttl time.Duration) (*appIdentity.StoredResponse, error) {
	r, err := s.registro.CreateOrReplay(ctx, key, op, hash, rec, resp, ttl)
	if err != nil || r != nil {
		return r, err
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	s.usuarios[rec.UserID] = &Usuario{
		ID: rec.UserID, Email: rec.Email, Nombre: rec.Name, Hash: rec.PasswordHash, Estado: "ACTIVE",
		EmailVerified: rec.EmailVerified, Version: 1, Configurado: rec.OnboardingConfigured,
	}
	s.porEmail[norm(rec.Email)] = rec.UserID
	return nil, nil
}

// ---- LoginStore (E002) ----

func (s *Store) LookupIdentity(_ context.Context, email string) (*appIdentity.StoredIdentity, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	id, ok := s.porEmail[norm(email)]
	if !ok {
		return nil, nil
	}
	u := s.usuarios[id]
	return &appIdentity.StoredIdentity{
		UserID: u.ID, Email: u.Email, DisplayName: u.Nombre, PasswordHash: u.Hash,
		EmailVerified: u.EmailVerified, Status: u.Estado, SessionEpoch: u.SessionEpoch,
	}, nil
}

func (s *Store) OnboardingConfigured(_ context.Context, userID string) (bool, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if u, ok := s.usuarios[userID]; ok {
		return u.Configurado, nil
	}
	return false, nil
}

func (s *Store) CreateSession(_ context.Context, r appIdentity.SessionRecord) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.NoDisponib {
		return errors.New("almacen no disponible")
	}
	k := clave(r.UserID, r.SessionID)
	if _, ok := s.sesiones[k]; ok {
		return errors.New("sesion duplicada")
	}
	s.sesiones[k] = &sesion{SessionRecord: r, Version: 1, LastUsedAt: r.CreatedAt}
	s.refresh[r.RefreshHash] = &localizador{UserID: r.UserID, SessionID: r.SessionID, FamilyID: r.FamilyID, Status: appIdentity.StatusActive, ExpiresAt: r.ExpiresAt}
	return nil
}

// ---- RefreshStore (E003) ----

func (s *Store) LocateRefresh(_ context.Context, digest string) (*appIdentity.RefreshLocator, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	l, ok := s.refresh[digest]
	if !ok {
		return nil, nil
	}
	return &appIdentity.RefreshLocator{
		UserID: l.UserID, SessionID: l.SessionID, FamilyID: l.FamilyID, Status: l.Status,
		Used: l.Status == appIdentity.StatusConsumed, ExpiresAt: l.ExpiresAt, HasExpiry: true,
	}, nil
}

func (s *Store) LoadSession(_ context.Context, userID, sessionID string) (*appIdentity.RefreshSession, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	x, ok := s.sesiones[clave(userID, sessionID)]
	if !ok {
		return nil, nil
	}
	return &appIdentity.RefreshSession{
		UserID: x.UserID, SessionID: x.SessionID, FamilyID: x.FamilyID, RefreshHash: x.RefreshHash,
		AccessJTI: x.AccessJTI, Status: x.Status, DeviceID: x.DeviceID, DeviceName: x.DeviceName,
		Platform: x.Platform, CreatedAt: x.CreatedAt, LastUsedAt: x.LastUsedAt, ExpiresAt: x.ExpiresAt,
		HasExpiry: true, Version: x.Version, SessionEpoch: x.SessionEpoch,
	}, nil
}

func (s *Store) LoadUserProfile(_ context.Context, userID string) (*appIdentity.RefreshUser, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	u, ok := s.usuarios[userID]
	if !ok {
		return nil, nil
	}
	return &appIdentity.RefreshUser{UserID: u.ID, Status: u.Estado, SessionEpoch: u.SessionEpoch}, nil
}

// RotateRefresh es todo-o-nada: exige localizador ACTIVE, sesión ACTIVE con la versión leída,
// perfil ACTIVE con la misma época.
func (s *Store) RotateRefresh(_ context.Context, r appIdentity.RefreshRotation) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	x, ok := s.sesiones[clave(r.UserID, r.SessionID)]
	l, okL := s.refresh[r.OldDigest]
	u, okU := s.usuarios[r.UserID]
	if !ok || !okL || !okU || l.Status != appIdentity.StatusActive || x.Status != appIdentity.StatusActive ||
		x.Version != r.ExpectedVersion || x.RefreshHash != r.OldDigest ||
		u.Estado != "ACTIVE" || u.SessionEpoch != r.SessionEpoch {
		return appIdentity.ErrRefreshConflict
	}
	l.Status = appIdentity.StatusConsumed
	s.refresh[r.NewDigest] = &localizador{UserID: r.UserID, SessionID: r.SessionID, FamilyID: r.FamilyID, Status: appIdentity.StatusActive, ExpiresAt: r.ExpiresAt}
	x.RefreshHash = r.NewDigest
	x.AccessJTI = r.NewAccessJTI
	x.Version = r.NewVersion
	x.LastUsedAt = r.Now
	return nil
}

// RevokeFamily revoca la sesión y todos los localizadores de la familia.
func (s *Store) RevokeFamily(_ context.Context, r appIdentity.RefreshRevocation) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	if x, ok := s.sesiones[clave(r.UserID, r.SessionID)]; ok && x.Status == appIdentity.StatusActive {
		x.Status = appIdentity.StatusRevoked
		x.RevokeReason = appIdentity.RevokeReasonReplay
		x.RevokedAt = r.Now
		x.Version++
	}
	for _, l := range s.refresh {
		if l.FamilyID == r.FamilyID && l.UserID == r.UserID {
			l.Status = appIdentity.StatusRevoked
		}
	}
	return nil
}

// ---- LogoutStore (E004) ----

func (s *Store) LoadLogoutSession(_ context.Context, userID, sessionID string) (*appIdentity.LogoutSession, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	x, ok := s.sesiones[clave(userID, sessionID)]
	if !ok {
		return nil, nil
	}
	return &appIdentity.LogoutSession{
		UserID: x.UserID, SessionID: x.SessionID, FamilyID: x.FamilyID, RefreshHash: x.RefreshHash,
		Status: x.Status, ExpiresAt: x.ExpiresAt, HasExpiry: true, Version: x.Version, HasVersion: true,
	}, nil
}

func (s *Store) revocar(userID, sessionID, refreshHash, motivo string, ahora time.Time, v int64, conV bool) bool {
	x, ok := s.sesiones[clave(userID, sessionID)]
	if !ok || x.Status != appIdentity.StatusActive || (conV && x.Version != v) || x.RefreshHash != refreshHash {
		return false
	}
	x.Status = appIdentity.StatusRevoked
	x.RevokeReason = motivo
	x.RevokedAt = ahora
	x.Version++
	if l, ok := s.refresh[refreshHash]; ok && l.Status == appIdentity.StatusActive {
		l.Status = appIdentity.StatusRevoked
	}
	return true
}

func (s *Store) RevokeLogoutSession(_ context.Context, r appIdentity.LogoutRevocation) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	if !s.revocar(r.UserID, r.SessionID, r.RefreshHash, r.Reason, r.Now, r.ExpectedVersion, r.HasVersion) {
		return appIdentity.ErrLogoutConflict
	}
	return nil
}

// ---- SessionsStore (E008) ----

// ListUserSessions pagina la partición del usuario por SK ascendente, sin Scan.
func (s *Store) ListUserSessions(_ context.Context, userID, startSK string, limit int) ([]appIdentity.SessionListRecord, string, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	var todas []appIdentity.SessionListRecord
	for _, x := range s.sesiones {
		if x.UserID != userID {
			continue
		}
		sk := "SESSION#" + x.SessionID
		if startSK != "" && sk <= startSK {
			continue
		}
		todas = append(todas, appIdentity.SessionListRecord{SortKey: sk, SessionID: x.SessionID, CreatedAt: x.CreatedAt, LastSeenAt: x.LastUsedAt, Status: x.Status})
	}
	sort.Slice(todas, func(i, j int) bool { return todas[i].SortKey < todas[j].SortKey })
	if len(todas) > limit {
		return todas[:limit], todas[limit-1].SortKey, nil
	}
	return todas, "", nil
}

// ---- SessionRevokeStore (E009) ----

func (s *Store) LoadSessionForRevoke(_ context.Context, userID, sessionID string) (*appIdentity.RevokeSessionRecord, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	x, ok := s.sesiones[clave(userID, sessionID)]
	if !ok {
		return nil, nil
	}
	return &appIdentity.RevokeSessionRecord{
		UserID: x.UserID, SessionID: x.SessionID, RefreshHash: x.RefreshHash, Status: x.Status,
		Version: x.Version, HasVersion: true, ExpiresAt: x.ExpiresAt, HasExpiry: true,
	}, nil
}

func (s *Store) RevokeOwnedSession(_ context.Context, r appIdentity.SessionRevocation) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	if !s.revocar(r.UserID, r.SessionID, r.RefreshHash, r.Reason, r.Now, r.ExpectedVersion, r.HasVersion) {
		return appIdentity.ErrSessionRevokeConflict
	}
	return nil
}

// ---- ports.SessionAuthorizer (middleware de todas las rutas protegidas) ----

// AuthorizeSession acepta sólo sesión existente, del sujeto, ACTIVE, vigente y con la época del perfil.
func (s *Store) AuthorizeSession(_ context.Context, userID, sessionID string, epoch int64) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	x, ok := s.sesiones[clave(userID, sessionID)]
	u, okU := s.usuarios[userID]
	if !ok || !okU || x.Status != appIdentity.StatusActive || !s.ahora().Before(x.ExpiresAt) ||
		u.Estado != "ACTIVE" || epoch != u.SessionEpoch {
		return ports.ErrSessionUnauthorized
	}
	return nil
}

// ---- PasswordChangeStore (E007) ----

func (s *Store) LoadPasswordChangeProfile(_ context.Context, userID string) (*appIdentity.PasswordChangeProfile, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	u, ok := s.usuarios[userID]
	if !ok {
		return nil, nil
	}
	return &appIdentity.PasswordChangeProfile{UserID: u.ID, Status: u.Estado, PasswordHash: u.Hash, Version: u.Version, HasVersion: true, SessionEpoch: u.SessionEpoch}, nil
}

func (s *Store) ApplyPasswordChange(_ context.Context, a appIdentity.PasswordChangeApplication) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	u, ok := s.usuarios[a.UserID]
	if !ok || (a.HasVersion && u.Version != a.ExpectedVersion) || u.SessionEpoch != a.ExpectedSessionEpoch {
		return appIdentity.ErrPasswordChangeConflict
	}
	u.Hash = a.PasswordHash
	u.SessionEpoch = a.NextSessionEpoch
	u.Version++
	return nil
}

// ---- ports.ResetStore (E005: cola) y ResetConfirmStore (E006) ----

func (s *Store) Admitir(_ context.Context, a ports.ResetAdmission) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.NoDisponib {
		return errors.New("almacen no disponible")
	}
	if _, ok := s.resets[a.TokenHash]; ok {
		return errors.New("token duplicado")
	}
	s.resets[a.TokenHash] = &tokenReset{UserID: a.UserID, Expira: a.ExpiraEn, Trabajo: a.OutboxID}
	// Sin cuenta se persisten las mismas dos acciones, pero sin destino ni sello: no hay envío.
	if a.UserID != "" {
		s.cola[a.OutboxID] = &Trabajo{
			ResetTrabajo: ports.ResetTrabajo{OutboxID: a.OutboxID, UserID: a.UserID, Destino: a.Destino, TokenSello: a.TokenSello, ExpiraEn: a.ExpiraEn},
			Estado:       "PENDIENTE",
		}
	}
	return nil
}

func (s *Store) Pendientes(_ context.Context, ahora time.Time, limite int) ([]ports.ResetTrabajo, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	var out []ports.ResetTrabajo
	for _, t := range s.cola {
		if t.Estado == "PENDIENTE" || (t.Estado == "ENVIANDO" && !t.Lease.After(ahora)) {
			out = append(out, t.ResetTrabajo)
		}
		if len(out) >= limite {
			break
		}
	}
	return out, nil
}

func (s *Store) Reclamar(_ context.Context, id, owner string, ahora time.Time, lease time.Duration) (int, bool, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	t, ok := s.cola[id]
	if !ok || !(t.Estado == "PENDIENTE" || (t.Estado == "ENVIANDO" && !t.Lease.After(ahora))) {
		return 0, false, nil
	}
	t.Estado, t.Owner, t.Lease = "ENVIANDO", owner, ahora.Add(lease)
	t.Fence++
	return t.Fence, true, nil
}

func (s *Store) MarcarEnviado(_ context.Context, tr ports.ResetTrabajo, msgID string, _ time.Time) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	t, ok := s.cola[tr.OutboxID]
	if !ok || t.Estado != "ENVIANDO" || t.Owner != tr.Owner || t.Fence != tr.Fence {
		return errors.New("fence obsoleto")
	}
	t.Estado, t.MessageID = "ENVIADO", msgID
	return nil
}

func (s *Store) Reintentar(_ context.Context, tr ports.ResetTrabajo, intentos int, _ time.Time, _ time.Time, fallido bool) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	t, ok := s.cola[tr.OutboxID]
	if !ok {
		return errors.New("trabajo inexistente")
	}
	t.Intentos = intentos
	if fallido {
		t.Estado = "FALLIDO"
	} else {
		t.Estado = "PENDIENTE"
	}
	return nil
}

// EstadoTrabajo devuelve el estado de la cola por OutboxID (aserciones).
func (s *Store) EstadoTrabajo(id string) (string, bool) {
	s.mu.Lock()
	defer s.mu.Unlock()
	t, ok := s.cola[id]
	if !ok {
		return "", false
	}
	return t.Estado, true
}

// TrabajosEnCola cuenta los trabajos persistidos (con cuenta existente).
func (s *Store) TrabajosEnCola() int {
	s.mu.Lock()
	defer s.mu.Unlock()
	return len(s.cola)
}

// ResetsAdmitidos cuenta los tokens RESET# persistidos (con o sin cuenta).
func (s *Store) ResetsAdmitidos() int {
	s.mu.Lock()
	defer s.mu.Unlock()
	return len(s.resets)
}

// BuscarCuenta es el appIdentity.BuscarCuenta de E005 sobre el perfil.
func (s *Store) BuscarCuenta(_ context.Context, email string) (string, bool, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	id, ok := s.porEmail[norm(email)]
	return id, ok, nil
}

func (s *Store) LoadResetToken(_ context.Context, hash string, now time.Time) (*appIdentity.ResetTokenRecord, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	t, ok := s.resets[hash]
	if !ok || t.UserID == "" || !now.Before(t.Expira) {
		return nil, nil
	}
	return &appIdentity.ResetTokenRecord{UserID: t.UserID, ExpiresAt: t.Expira, HasExpiry: true, Used: t.Usado}, nil
}

func (s *Store) LoadResetProfile(_ context.Context, userID string) (*appIdentity.ResetProfile, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	u, ok := s.usuarios[userID]
	if !ok {
		return nil, nil
	}
	return &appIdentity.ResetProfile{UserID: u.ID, Status: u.Estado, Version: u.Version, HasVersion: true, SessionEpoch: u.SessionEpoch}, nil
}

func (s *Store) ApplyReset(_ context.Context, a appIdentity.ResetApplication) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	t, ok := s.resets[a.TokenHash]
	u, okU := s.usuarios[a.UserID]
	if !ok || !okU || t.Usado || (a.HasVersion && u.Version != a.ExpectedVersion) || u.SessionEpoch != a.ExpectedSessionEpoch {
		return appIdentity.ErrResetEnProceso
	}
	t.Usado = true
	u.Hash = a.PasswordHash
	u.SessionEpoch = a.NextSessionEpoch
	u.Version++
	return nil
}

// ---- EmailVerificationConfirmStore (E010/E011) ----

func (s *Store) LoadEmailVerificationProfile(_ context.Context, userID string) (*appIdentity.EmailVerificationProfile, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	u, ok := s.usuarios[userID]
	if !ok {
		return nil, nil
	}
	return &appIdentity.EmailVerificationProfile{UserID: u.ID, Email: u.Email, Status: u.Estado, EmailVerified: u.EmailVerified, Version: u.Version, HasVersion: true}, nil
}

func (s *Store) SaveEmailVerificationToken(_ context.Context, t appIdentity.EmailVerificationToken) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	if _, ok := s.verifs[t.TokenHash]; ok {
		return appIdentity.ErrEmailVerificationTokenDuplicado
	}
	s.verifs[t.TokenHash] = &tokenVerif{UserID: t.UserID, Email: t.Email, Expira: t.ExpiresAt}
	return nil
}

// TokensVerificacion cuenta los tokens persistidos (aserciones).
func (s *Store) TokensVerificacion() int {
	s.mu.Lock()
	defer s.mu.Unlock()
	return len(s.verifs)
}

func (s *Store) LoadEmailVerificationToken(_ context.Context, hash string) (*appIdentity.EmailVerificationTokenRecord, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	t, ok := s.verifs[hash]
	if !ok {
		return nil, nil
	}
	return &appIdentity.EmailVerificationTokenRecord{
		UserID: t.UserID, Email: t.Email, Purpose: appIdentity.EmailVerificationPurpose,
		EntityType: appIdentity.EmailVerificationEntityType, ExpiresAt: t.Expira, HasExpiry: true, Used: t.Usado,
	}, nil
}

func (s *Store) ConfirmEmailVerification(_ context.Context, c appIdentity.EmailVerificationConfirmation) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	t, ok := s.verifs[c.TokenHash]
	u, okU := s.usuarios[c.UserID]
	if !ok || !okU || t.Usado || u.EmailVerified || (c.HasVersion && u.Version != c.ExpectedVersion) {
		return appIdentity.ErrEmailVerificationConflicto
	}
	t.Usado = true
	u.EmailVerified = true
	u.Version++
	return nil
}

// ---- DeletionStore (E014) ----

// Eliminacion es el control del trabajo de purga que crea la solicitud (CONTROL + cola).
type Eliminacion struct {
	UserID, RequestID, EmailHash string
	Pedida                       time.Time
}

// LoadDeletionProfile lee el perfil para la solicitud de eliminación.
func (s *Store) LoadDeletionProfile(_ context.Context, userID string) (*appAccount.DeletionProfile, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	u, ok := s.usuarios[userID]
	if !ok {
		return nil, nil
	}
	return &appAccount.DeletionProfile{UserID: u.ID, Status: u.Estado, PasswordHash: u.Hash, Email: u.Email, Version: u.Version, HasVersion: true, SessionEpoch: u.SessionEpoch}, nil
}

// ScheduleDeletion es todo-o-nada: perfil a DELETION_PENDING con época y versión incrementadas
// (lo que invalida las sesiones) más el control del trabajo; falla si el perfil cambió o ya no está ACTIVE.
func (s *Store) ScheduleDeletion(_ context.Context, a appAccount.DeletionApplication) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	u, ok := s.usuarios[a.UserID]
	if !ok || u.Estado != "ACTIVE" || (a.HasVersion && u.Version != a.ExpectedVersion) || u.SessionEpoch != a.ExpectedSessionEpoch {
		return appAccount.ErrDeletionConflict
	}
	if _, dup := s.eliminaciones[a.UserID]; dup {
		return appAccount.ErrDeletionConflict
	}
	u.Estado = "DELETION_PENDING"
	u.SessionEpoch++
	u.Version++
	s.eliminaciones[a.UserID] = &Eliminacion{UserID: a.UserID, RequestID: a.RequestID, EmailHash: a.EmailHash, Pedida: a.Now}
	return nil
}

// EliminacionPedida devuelve el control del trabajo de purga del titular (aserciones).
func (s *Store) EliminacionPedida(userID string) (Eliminacion, bool) {
	s.mu.Lock()
	defer s.mu.Unlock()
	e, ok := s.eliminaciones[userID]
	if !ok {
		return Eliminacion{}, false
	}
	return *e, true
}
