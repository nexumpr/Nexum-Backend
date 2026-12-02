package application_test

// Pruebas anadidas por la mutacion real (Q3 ampliado) sobre la idempotencia de movimientos
// (hash v1/v2 y comparacion con el cuerpo almacenado), el titular y la clave de idempotencia,
// y sobre el cambio de contrasena (sujeto vacio y mapeo del conflicto CAS).

import (
	"context"
	"errors"
	"testing"
	"time"

	appIdentity "github.com/nexumpr/Nexum-Backend/internal/application/identity"
	appMovements "github.com/nexumpr/Nexum-Backend/internal/application/movements"
)

func TestMutHashV2CadaCampoSemanticoCambiaElHash(t *testing.T) {
	base := movComandoValido()
	hashBase := appMovements.PayloadHashV2(base)
	variaciones := map[string]func(*appMovements.CreateCommand){
		"tipo":        func(c *appMovements.CreateCommand) { c.Type = "income" },
		"importe":     func(c *appMovements.CreateCommand) { c.Amount = "1000.01" },
		"divisa":      func(c *appMovements.CreateCommand) { c.Currency = "USD" },
		"categoria":   func(c *appMovements.CreateCommand) { c.CategoryID = "rent" },
		"descripcion": func(c *appMovements.CreateCommand) { c.Description = "otro concepto" },
		"fecha":       func(c *appMovements.CreateCommand) { c.OccurredAt = "2026-11-05T17:00:01Z" },
	}
	for campo, tocar := range variaciones {
		otro := base
		tocar(&otro)
		if appMovements.PayloadHashV2(otro) == hashBase {
			t.Errorf("v2: cambiar %s debe cambiar el hash (mismo hash = replay indebido en vez de 409)", campo)
		}
	}
	otraClave := base
	otraClave.IdempotencyKey = "otra-clave"
	if appMovements.PayloadHashV2(otraClave) != hashBase {
		t.Error("v2: la clave de idempotencia no forma parte del hash del contenido")
	}
}

func TestMutHashV1CadaCampoSemanticoCambiaElHash(t *testing.T) {
	base := movComandoValido()
	hashBase := appMovements.PayloadHash(base)
	variaciones := map[string]func(*appMovements.CreateCommand){
		"importe": func(c *appMovements.CreateCommand) { c.Amount = "1000.01" },
		"divisa":  func(c *appMovements.CreateCommand) { c.Currency = "USD" },
		"tipo":    func(c *appMovements.CreateCommand) { c.Type = "income" },
		"fecha":   func(c *appMovements.CreateCommand) { c.OccurredAt = "2026-11-05T17:00:01Z" },
	}
	for campo, tocar := range variaciones {
		otro := base
		tocar(&otro)
		if appMovements.PayloadHash(otro) == hashBase {
			t.Errorf("v1: cambiar %s debe cambiar el hash", campo)
		}
	}
}

func TestMutHashV2FronterasEntreCamposNoColisionan(t *testing.T) {
	// Con el prefijo de longitud ("<n>:<valor>;") estos dos comandos son distintos; sin el, ambos
	// serializarian "0:a;0:b;0:c;" y una clave reutilizada con otro contenido haria replay.
	a := movComandoValido()
	a.CategoryID, a.Description = "a;0:b", "c"
	b := movComandoValido()
	b.CategoryID, b.Description = "a", "b;0:c"
	if appMovements.PayloadHashV2(a) == appMovements.PayloadHashV2(b) {
		t.Fatal("v2 no debe colisionar por desplazamiento de frontera entre campos")
	}
}

func TestMutIdempotenciaLegadaExigeHashYCuerpoCoincidentes(t *testing.T) {
	original := appMovements.Movement{
		ID: movID, Type: "expense", AmountCents: 100000, Currency: "MXN", CategoryID: "food",
		Description: "Ejemplo", OccurredAt: time.Date(2026, 11, 5, 17, 0, 0, 0, time.UTC), Version: 1,
	}
	cuerpo, err := appMovements.MarshalMovement(original)
	if err != nil {
		t.Fatal(err)
	}
	escritura := func(tocar func(*appMovements.Movement)) appMovements.CreateWrite {
		m := original
		if tocar != nil {
			tocar(&m)
		}
		return appMovements.CreateWrite{Movement: m, PayloadHash: "hash-v1"}
	}
	if !appMovements.IdempotencyMatches("hash-v1", "", string(cuerpo), escritura(nil)) {
		t.Fatal("misma operacion (hash v1 y cuerpo coincidentes) debe ser replay")
	}
	casos := map[string]struct {
		hashAlmacenado string
		w              appMovements.CreateWrite
	}{
		"hash v1 distinto":                  {"otro-hash", escritura(nil)},
		"importe distinto en el cuerpo":     {"hash-v1", escritura(func(m *appMovements.Movement) { m.AmountCents = 100001 })},
		"divisa distinta en el cuerpo":      {"hash-v1", escritura(func(m *appMovements.Movement) { m.Currency = "USD" })},
		"categoria distinta en el cuerpo":   {"hash-v1", escritura(func(m *appMovements.Movement) { m.CategoryID = "rent" })},
		"descripcion distinta en el cuerpo": {"hash-v1", escritura(func(m *appMovements.Movement) { m.Description = "otra" })},
		"tipo distinto en el cuerpo":        {"hash-v1", escritura(func(m *appMovements.Movement) { m.Type = "income" })},
	}
	for nombre, c := range casos {
		if appMovements.IdempotencyMatches(c.hashAlmacenado, "", string(cuerpo), c.w) {
			t.Errorf("%s: no debe ser replay (debe responder 409)", nombre)
		}
	}
}

func TestMutCrearSinTitularNoEscribeYPropagaLaClaveDeIdempotencia(t *testing.T) {
	store := &movStore{}
	servicio := movServicio(store)
	if _, err := servicio.Create(context.Background(), "   ", movComandoValido()); !errors.Is(err, appMovements.ErrUnauthorized) {
		t.Fatalf("titular vacio: %v", err)
	}
	if len(store.creates) != 0 {
		t.Fatal("sin titular no se escribe")
	}
	if _, err := servicio.Create(context.Background(), movUsuario, movComandoValido()); err != nil {
		t.Fatal(err)
	}
	escritura := store.ultimaEscritura(t)
	if escritura.IdempotencyKey != movClave || escritura.UserID != movUsuario {
		t.Fatalf("la clave y el titular deben llegar al almacen: %+v", escritura)
	}
}

// --- E007: cambio de contrasena ------------------------------------------------------------

func TestMutE007SinSujetoVerificadoNoLeeNiEscribe(t *testing.T) {
	store := &e007Store{profile: e007PerfilValido()}
	cmd := e007Comando()
	cmd.UserID = "   "
	err := e007Servicio(store, e007Hasher{}).Change(context.Background(), cmd)
	if !errors.Is(err, appIdentity.ErrPasswordChangeUnauthorized) {
		t.Fatalf("sin sujeto: %v", err)
	}
	if store.lecturas != 0 || store.aplicado != nil {
		t.Fatalf("sin sujeto no se lee ni se escribe: lecturas=%d aplicado=%v", store.lecturas, store.aplicado)
	}
}

func TestMutE007ConflictoCasSeReportaComoConflicto(t *testing.T) {
	store := &e007Store{profile: e007PerfilValido(), applyErr: appIdentity.ErrPasswordChangeConflict}
	err := e007Servicio(store, e007Hasher{}).Change(context.Background(), e007Comando())
	if !errors.Is(err, appIdentity.ErrPasswordChangeConflict) {
		t.Fatalf("el conflicto CAS no es una caida de dependencia: %v", err)
	}
	store.applyErr = errors.New("fallo de dependencia")
	if err := e007Servicio(store, e007Hasher{}).Change(context.Background(), e007Comando()); !errors.Is(err, appIdentity.ErrPasswordChangeUnavailable) {
		t.Fatalf("un error no clasificado falla cerrado: %v", err)
	}
}

func TestMutE007UnaContrasenaActualIncorrectaNoPersisteNada(t *testing.T) {
	store := &e007Store{profile: e007PerfilValido()}
	cmd := e007Comando()
	cmd.CurrentPassword = "OtraPassphrase#2026"
	err := e007Servicio(store, e007Hasher{}).Change(context.Background(), cmd)
	if !errors.Is(err, appIdentity.ErrPasswordChangeActualIncorrecta) || store.aplicado != nil {
		t.Fatalf("contrasena actual incorrecta: err=%v aplicado=%v", err, store.aplicado)
	}
}
