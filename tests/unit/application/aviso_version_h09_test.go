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
	const shaV3 = "248136eabac50e578e8207640a89ef6964fb0aa8081244ac714ba388909ec00e"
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
		"", "   ", "2026-11", "2026-11-v4", "2026-11-V3", "2026-11-V2",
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
