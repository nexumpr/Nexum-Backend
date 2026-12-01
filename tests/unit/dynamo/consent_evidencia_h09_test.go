package dynamo_test

import (
	"context"
	"testing"
	"time"

	"github.com/aws/aws-sdk-go-v2/service/dynamodb/types"

	dynamoAdapter "github.com/nexumpr/Nexum-Backend/internal/adapters/dynamo"
	appIdentity "github.com/nexumpr/Nexum-Backend/internal/application/identity"
	appPrivacy "github.com/nexumpr/Nexum-Backend/internal/application/privacy"
)

// E017: la evidencia se escribe en el mismo PutItem condicional, E016 devuelve el mismo DTO y
// el historial conserva v2 y v3 sin bloquear al usuario con v2.
func TestE017EvidenciaAtomicaYReaceptacionV2aV3(t *testing.T) {
	m := newMemoriaConsentWrite()
	escritor := dynamoAdapter.NewConsentWriteStore(m, e017Tabla)
	lector := dynamoAdapter.NewConsentsStore(m, e017Tabla)

	v2, _ := appPrivacy.BuscarVersionPublicada("2026-11-v2")
	v3, _ := appPrivacy.BuscarVersionPublicada("2026-11-v3")

	d2 := e017Decision(e017UserA, e017Base, true)
	d2.NoticeVersion, d2.Purpose = v2.Version, appPrivacy.ConsentPurposePrivacyNotice
	d2.NoticeSHA256, d2.Scope = v2.SHA256, v2.Scope
	if err := escritor.AppendConsent(context.Background(), d2); err != nil {
		t.Fatalf("v2 fallo: %v", err)
	}
	if m.escrituras != 1 || m.ultimaCondicion != "attribute_not_exists(PK)" {
		t.Fatalf("una sola escritura condicional: %d %q", m.escrituras, m.ultimaCondicion)
	}
	if mapaString(m.ultimoItem, "noticeSha256") != v2.SHA256 || mapaString(m.ultimoItem, "scope") != v2.Scope {
		t.Fatalf("evidencia ausente en el mismo item: %+v", m.ultimoItem)
	}

	// El usuario con v2 sigue operando: acepta v3 (y la repetición no rompe el historial).
	d3 := e017Decision(e017UserA, e017Base.Add(time.Hour), true)
	d3.ID = "018f90ef-08e5-4a68-b09f-0000000000a3"
	d3.NoticeVersion, d3.Purpose = v3.Version, appPrivacy.ConsentPurposePrivacyNotice
	d3.NoticeSHA256, d3.Scope = v3.SHA256, v3.Scope
	if err := escritor.AppendConsent(context.Background(), d3); err != nil {
		t.Fatalf("v3 fallo: %v", err)
	}
	d3b := d3
	d3b.ID = "018f90ef-08e5-4a68-b09f-0000000000a4"
	d3b.RecordedAt, d3b.CreatedAt = d3.RecordedAt.Add(time.Minute), d3.CreatedAt.Add(time.Minute)
	if err := escritor.AppendConsent(context.Background(), d3b); err != nil {
		t.Fatalf("aceptacion repetida de v3 no debe romperse: %v", err)
	}

	pagina, _, err := lector.ListUserConsents(context.Background(), e017UserA, "", appPrivacy.ConsentsDefaultLimit)
	if err != nil || len(pagina) != 3 {
		t.Fatalf("E016 debe devolver el historial completo: %d %v", len(pagina), err)
	}
	vistas := map[string]bool{}
	for _, r := range pagina {
		vistas[r.NoticeVersion] = true
		if r.ID == "" || r.Purpose != appPrivacy.ConsentPurposePrivacyNotice || !r.Granted || r.RecordedAt.IsZero() {
			t.Fatalf("DTO de E016 alterado por los atributos nuevos: %+v", r)
		}
	}
	if !vistas["2026-11-v2"] || !vistas["2026-11-v3"] {
		t.Fatalf("el historial debe conservar v2 y v3: %+v", vistas)
	}
}

// Registro histórico sin atributos nuevos: se escribe y se lee igual que antes.
func TestE016LeeRegistroHistoricoSinEvidencia(t *testing.T) {
	m := newMemoriaConsentWrite()
	escritor := dynamoAdapter.NewConsentWriteStore(m, e017Tabla)
	lector := dynamoAdapter.NewConsentsStore(m, e017Tabla)
	if err := escritor.AppendConsent(context.Background(), e017Decision(e017UserA, e017Base, true)); err != nil {
		t.Fatalf("escritura fallo: %v", err)
	}
	if _, ok := m.ultimoItem["noticeSha256"]; ok {
		t.Fatal("sin evidencia en la decision no debe escribirse noticeSha256")
	}
	if _, ok := m.ultimoItem["scope"]; ok {
		t.Fatal("sin evidencia en la decision no debe escribirse scope")
	}
	pagina, _, err := lector.ListUserConsents(context.Background(), e017UserA, "", appPrivacy.ConsentsDefaultLimit)
	if err != nil || len(pagina) != 1 || pagina[0].NoticeVersion != "2026-11" {
		t.Fatalf("registro historico debe leerse igual: %+v %v", pagina, err)
	}
}

// Alta: la evidencia viaja en el mismo item CONSENT de la transacción existente.
func TestRegistroEscribeEvidenciaEnLaMismaTransaccion(t *testing.T) {
	for _, c := range []struct {
		nombre, version, scope string
	}{
		{"v3", "2026-11-v3", "account,financial-data"},
		{"alias", "2026-11", ""},
	} {
		fake := &fakeDynamo{}
		store := dynamoAdapter.NewRegistrationStore(fake, "NEXUM_CORE_TEST")
		record := registrationRecord()
		record.ConsentNoticeVersion = c.version
		if c.nombre == "alias" {
			record.ConsentNoticeAlias = "legacy"
		}
		if c.scope != "" {
			publicada, _ := appPrivacy.BuscarVersionPublicada(c.version)
			record.ConsentNoticeSHA256, record.ConsentScope = publicada.SHA256, publicada.Scope
		}
		if _, err := store.CreateOrReplay(context.Background(), folioIdem, appIdentity.RegisterOperation,
			"payload-hash", record, storedResponse(), time.Hour); err != nil {
			t.Fatalf("%s: transaccion fallo: %v", c.nombre, err)
		}
		if fake.transactCalls != 1 || len(fake.transactInput.TransactItems) != totalItems(0) {
			t.Fatalf("%s: debe seguir siendo una unica transaccion de %d acciones", c.nombre, totalItems(0))
		}
		consent := fake.transactInput.TransactItems[idxConsent].Put.Item
		sha, tieneSha := consent["noticeSha256"].(*types.AttributeValueMemberS)
		scope, tieneScope := consent["scope"].(*types.AttributeValueMemberS)
		if c.scope == "" {
			alias, tieneAlias := consent["noticeAlias"].(*types.AttributeValueMemberS)
			if tieneSha || tieneScope || !tieneAlias || alias.Value != "legacy" {
				t.Fatalf("%s: no debe inventar evidencia: %+v", c.nombre, consent)
			}
			continue
		}
		if !tieneSha || !tieneScope || len(sha.Value) != 64 || scope.Value != c.scope {
			t.Fatalf("%s: evidencia ausente o incorrecta: %+v", c.nombre, consent)
		}
	}
}

// E017 con alias: sin sha/scope, con noticeAlias; se lee en E016 con el mismo DTO y la
// reaceptación de v3 conserva todas las filas.
func TestE017AliasPersisteNoticeAliasYE016MismoDTO(t *testing.T) {
	m := newMemoriaConsentWrite()
	escritor := dynamoAdapter.NewConsentWriteStore(m, e017Tabla)
	lector := dynamoAdapter.NewConsentsStore(m, e017Tabla)

	alias := e017Decision(e017UserA, e017Base, true)
	alias.Purpose, alias.NoticeAlias = appPrivacy.ConsentPurposePrivacyNotice, "legacy"
	if err := escritor.AppendConsent(context.Background(), alias); err != nil {
		t.Fatalf("alias fallo: %v", err)
	}
	if mapaString(m.ultimoItem, "noticeAlias") != "legacy" || mapaString(m.ultimoItem, "noticeVersion") != "2026-11" {
		t.Fatalf("alias no conservado: %+v", m.ultimoItem)
	}
	if _, ok := m.ultimoItem["noticeSha256"]; ok {
		t.Fatal("el alias no debe tener noticeSha256")
	}
	if _, ok := m.ultimoItem["scope"]; ok {
		t.Fatal("el alias no debe tener scope")
	}

	v3, _ := appPrivacy.BuscarVersionPublicada("2026-11-v3")
	d3 := e017Decision(e017UserA, e017Base.Add(time.Hour), true)
	d3.ID = "018f90ef-08e5-4a68-b09f-0000000000b3"
	d3.NoticeVersion, d3.Purpose = v3.Version, appPrivacy.ConsentPurposePrivacyNotice
	d3.NoticeSHA256, d3.Scope = v3.SHA256, v3.Scope
	if err := escritor.AppendConsent(context.Background(), d3); err != nil {
		t.Fatalf("v3 tras alias fallo: %v", err)
	}
	pagina, _, err := lector.ListUserConsents(context.Background(), e017UserA, "", appPrivacy.ConsentsDefaultLimit)
	if err != nil || len(pagina) != 2 {
		t.Fatalf("E016 debe devolver ambas filas: %d %v", len(pagina), err)
	}
	for _, r := range pagina {
		if r.ID == "" || r.NoticeVersion == "" || r.Purpose != appPrivacy.ConsentPurposePrivacyNotice || !r.Granted {
			t.Fatalf("DTO alterado: %+v", r)
		}
	}
}
