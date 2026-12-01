package application_test

import (
	"context"
	"errors"
	"testing"

	appIdentity "github.com/nexumpr/Nexum-Backend/internal/application/identity"
	appPrivacy "github.com/nexumpr/Nexum-Backend/internal/application/privacy"
	"github.com/nexumpr/Nexum-Backend/internal/infrastructure/security"
	memorystore "github.com/nexumpr/Nexum-Backend/tests/support/memorystore"
)

// Conjunto cerrado de versiones publicadas: v2 (histórica) y v3 (vigente), con el SHA-256
// del texto embebido de cada una.
func TestVersionesPublicadasConjuntoCerradoYHash(t *testing.T) {
	versiones := appPrivacy.VersionesPublicadas()
	if len(versiones) != 2 || versiones[0].Version != "2026-11-v2" || versiones[1].Version != "2026-11-v3" {
		t.Fatalf("conjunto inesperado: %+v", versiones)
	}
	const shaV2 = "68f1052a4bcab70a6d8803552dccc67d8b5a23c5b383b5480a83f31e408505c9"
	const shaV3 = "5799dc9d59a89411a217d7ef500f47fc360b18310d214d81bb8f4ef3982aab73"
	if versiones[0].SHA256 != shaV2 || versiones[1].SHA256 != shaV3 {
		t.Fatalf("hash inesperado: %+v", versiones)
	}
	// v2 no declara datos financieros más allá del ingreso base; v3 sí (sección 3.2).
	if versiones[0].Scope != "account,base-income" || versiones[1].Scope != "account,financial-data" {
		t.Fatalf("alcance inesperado: %+v", versiones)
	}
}

func TestRegistroAceptaV2YV3ConEvidenciaInterna(t *testing.T) {
	casos := []struct{ version, scope string }{
		{"2026-11-v2", "account,base-income"},
		{"2026-11-v3", "account,financial-data"},
	}
	for i, c := range casos {
		store := memorystore.NewRegistrationStore()
		svc := newSequenceService(store, security.NewArgon2Hasher(nil))
		cmd := validCommand(idempotencyKey("aviso", i+1))
		cmd.Privacy.NoticeVersion = c.version
		result, err := svc.Register(context.Background(), cmd)
		if err != nil || result.Status != 201 {
			t.Fatalf("%s debe aceptarse: %v", c.version, err)
		}
		registro, ok := store.Registration(decodeResponse(t, result.Body).User.ID)
		if !ok {
			t.Fatalf("%s: registro no persistido", c.version)
		}
		publicada, _ := appPrivacy.BuscarVersionPublicada(c.version)
		if registro.ConsentNoticeVersion != c.version || registro.ConsentNoticeSHA256 != publicada.SHA256 ||
			registro.ConsentScope != c.scope {
			t.Fatalf("%s: evidencia incorrecta: %+v", c.version, registro)
		}
	}
}

func TestRegistroRechazaVersionNoPublicada(t *testing.T) {
	invalidas := []string{
		"", "   ", "2026-11 ", " 2026-11", "2026-1", "2026-11-v4", "2026-11-V3", "2026-11-V2",
		" 2026-11-v3", "2026-11-v3 ", "2026-11-v3 ", "2026-12-v3", "v3",
	}
	for i, version := range invalidas {
		store := memorystore.NewRegistrationStore()
		svc := newSequenceService(store, security.NewArgon2Hasher(nil))
		cmd := validCommand(idempotencyKey("aviso-invalido", i+1))
		cmd.Privacy.NoticeVersion = version
		_, err := svc.Register(context.Background(), cmd)
		var violacion *appIdentity.FieldViolation
		if !errors.As(err, &violacion) || violacion.Field != "privacy.noticeVersion" {
			t.Fatalf("%q debe producir FieldViolation de privacy.noticeVersion: %v", version, err)
		}
		// Vacía/solo espacios conserva su motivo 400 previo; el resto es regla de negocio (422).
		if version != "" && version != "   " && !violacion.Business {
			t.Fatalf("%q debe ser violación de negocio (422): %+v", version, violacion)
		}
		if store.RecordsCount() != 0 {
			t.Fatalf("%q no debe persistir nada", version)
		}
	}
}

// Alias legado exacto: se conserva tal cual, sin hash ni alcance, con noticeAlias=legacy.
func TestRegistroAceptaAliasLegadoSinEvidenciaDeTexto(t *testing.T) {
	store := memorystore.NewRegistrationStore()
	svc := newSequenceService(store, security.NewArgon2Hasher(nil))
	cmd := validCommand(idempotencyKey("alias", 1))
	cmd.Privacy.NoticeVersion = "2026-11"
	result, err := svc.Register(context.Background(), cmd)
	if err != nil || result.Status != 201 {
		t.Fatalf("el alias legado debe aceptarse: %v", err)
	}
	registro, _ := store.Registration(decodeResponse(t, result.Body).User.ID)
	if registro.ConsentNoticeVersion != "2026-11" || registro.ConsentNoticeSHA256 != "" ||
		registro.ConsentScope != "" || registro.ConsentNoticeAlias != "legacy" {
		t.Fatalf("el alias no debe atribuirse a v2 ni inventar evidencia: %+v", registro)
	}
	// v2 y v3 no llevan alias.
	for i, v := range []string{"2026-11-v2", "2026-11-v3"} {
		s := memorystore.NewRegistrationStore()
		c := validCommand(idempotencyKey("alias-pub", i+1))
		c.Privacy.NoticeVersion = v
		res, err := newSequenceService(s, security.NewArgon2Hasher(nil)).Register(context.Background(), c)
		if err != nil {
			t.Fatalf("%s: %v", v, err)
		}
		r, _ := s.Registration(decodeResponse(t, res.Body).User.ID)
		if r.ConsentNoticeAlias != "" {
			t.Fatalf("%s no debe llevar alias: %+v", v, r)
		}
	}
}

func TestE017AliasLegadoSinShaNiScopeYReaceptacionV3(t *testing.T) {
	escritor := &e017Escritor{}
	svc := e017Servicio(escritor)
	for _, version := range []string{"2026-11", "2026-11-v3", "2026-11-v3"} {
		if _, err := svc.Record(context.Background(),
			e017Comando(version, appPrivacy.ConsentPurposePrivacyNotice, e017Bool(true))); err != nil {
			t.Fatalf("%s debe aceptarse (E017 repetido incluido): %v", version, err)
		}
	}
	d := escritor.decisiones
	if len(d) != 3 {
		t.Fatalf("el historial conserva todas las filas: %+v", d)
	}
	if d[0].NoticeVersion != "2026-11" || d[0].NoticeSHA256 != "" || d[0].Scope != "" || d[0].NoticeAlias != "legacy" {
		t.Fatalf("alias mal registrado: %+v", d[0])
	}
	if d[1].NoticeAlias != "" || d[1].NoticeSHA256 == "" || d[1].Scope != "account,financial-data" {
		t.Fatalf("v3 debe conservar sha y scope: %+v", d[1])
	}
}
