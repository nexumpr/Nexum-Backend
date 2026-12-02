package dynamo_test

// Pruebas anadidas por la mutacion real (Q3 ampliado) sobre LogoutStore.AuthorizeSession y el
// CAS de revocacion: propiedad de la sesion (IDOR), expiracion, tipo de entidad, estado de la
// cuenta y exigencia de estado ACTIVE y version esperada en la transaccion condicional.

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/aws/aws-sdk-go-v2/service/dynamodb/types"

	dynamoAdapter "github.com/nexumpr/Nexum-Backend/internal/adapters/dynamo"
	appIdentity "github.com/nexumpr/Nexum-Backend/internal/application/identity"
	domainDynamo "github.com/nexumpr/Nexum-Backend/internal/domain/dynamo"
	"github.com/nexumpr/Nexum-Backend/internal/ports"
)

func sembrarSesionManual(m *memoriaDynamo, userID, sessionID string, tocar func(map[string]types.AttributeValue)) {
	pk, sk := domainDynamo.UserSessionKeys(userID, sessionID)
	item := map[string]types.AttributeValue{
		"entityType":  strAttr("USER_SESSION"),
		"userId":      strAttr(userID),
		"sessionId":   strAttr(sessionID),
		"familyId":    strAttr("familia"),
		"refreshHash": strAttr(appIdentity.HashToken(e004RefreshA)),
		"status":      strAttr(appIdentity.StatusActive),
		"version":     numAttr(3),
		"expiresAt":   numAttr(time.Now().UTC().Add(24 * time.Hour).Unix()),
	}
	if tocar != nil {
		tocar(item)
	}
	m.sembrar(pk, sk, item)
}

func TestMutAuthorizeSessionRechazaEstadosNoUtilizables(t *testing.T) {
	casos := map[string]func(map[string]types.AttributeValue){
		"sesion de otro usuario (IDOR)": func(i map[string]types.AttributeValue) { i["userId"] = strAttr(e004Otra) },
		"sesion expirada": func(i map[string]types.AttributeValue) {
			i["expiresAt"] = numAttr(time.Now().UTC().Add(-time.Hour).Unix())
		},
		"tipo de entidad distinto": func(i map[string]types.AttributeValue) { i["entityType"] = strAttr("USER_PROFILE") },
		"sesion revocada":          func(i map[string]types.AttributeValue) { i["status"] = strAttr(appIdentity.StatusRevoked) },
	}
	for nombre, tocar := range casos {
		m := newMemoriaDynamo()
		e004SembrarPerfil(m, e004Usuario)
		sembrarSesionManual(m, e004Usuario, "sesion-x", tocar)
		err := dynamoAdapter.NewLogoutStore(m, e004Tabla).AuthorizeSession(context.Background(), e004Usuario, "sesion-x", 0)
		if !errors.Is(err, ports.ErrSessionUnauthorized) {
			t.Errorf("%s: se esperaba ErrSessionUnauthorized; obtuvo %v", nombre, err)
		}
	}
	// Baseline: la sesion bien formada y vigente autoriza.
	m := newMemoriaDynamo()
	e004SembrarPerfil(m, e004Usuario)
	sembrarSesionManual(m, e004Usuario, "sesion-x", nil)
	if err := dynamoAdapter.NewLogoutStore(m, e004Tabla).AuthorizeSession(context.Background(), e004Usuario, "sesion-x", 0); err != nil {
		t.Fatalf("baseline: %v", err)
	}
}

func TestMutAuthorizeSessionExigeEpocaYCuentaActiva(t *testing.T) {
	m := newMemoriaDynamo()
	pk, sk := domainDynamo.UserKeys(e004Usuario)
	m.sembrar(pk, sk, map[string]types.AttributeValue{
		"entityType": strAttr("USER_PROFILE"), "userId": strAttr(e004Usuario),
		"status": strAttr(appIdentity.StatusActive), "sessionEpoch": numAttr(2),
	})
	sembrarSesionManual(m, e004Usuario, "sesion-x", nil)
	store := dynamoAdapter.NewLogoutStore(m, e004Tabla)
	if err := store.AuthorizeSession(context.Background(), e004Usuario, "sesion-x", 1); !errors.Is(err, ports.ErrSessionUnauthorized) {
		t.Fatalf("epoca del token desalineada: %v", err)
	}
	if err := store.AuthorizeSession(context.Background(), e004Usuario, "sesion-x", 2); err != nil {
		t.Fatalf("epoca alineada: %v", err)
	}
	m.sembrar(pk, sk, map[string]types.AttributeValue{
		"entityType": strAttr("USER_PROFILE"), "userId": strAttr(e004Usuario),
		"status": strAttr("SUSPENDED"), "sessionEpoch": numAttr(2),
	})
	if err := store.AuthorizeSession(context.Background(), e004Usuario, "sesion-x", 2); !errors.Is(err, ports.ErrSessionUnauthorized) {
		t.Fatalf("cuenta no ACTIVE: %v", err)
	}
}

func TestMutAuthorizeSessionIdentificadorVacioSeRechazaSeaCualSeaElOtro(t *testing.T) {
	m := newMemoriaDynamo()
	store := dynamoAdapter.NewLogoutStore(m, e004Tabla)
	for _, par := range [][2]string{{"", "sesion-x"}, {e004Usuario, ""}} {
		if err := store.AuthorizeSession(context.Background(), par[0], par[1], 0); !errors.Is(err, ports.ErrSessionUnauthorized) {
			t.Errorf("(%q,%q): %v", par[0], par[1], err)
		}
	}
}

func TestMutRevocarConVersionObsoletaOEstadoNoActivoEsConflicto(t *testing.T) {
	ctx := context.Background()
	store := func(m *memoriaDynamo) *dynamoAdapter.LogoutStore { return dynamoAdapter.NewLogoutStore(m, e004Tabla) }
	revocacion := func(version int64) appIdentity.LogoutRevocation {
		return appIdentity.LogoutRevocation{
			UserID: e004Usuario, SessionID: "sesion-x", RefreshHash: "", ExpectedVersion: version,
			HasVersion: true, Now: e004Ahora,
		}
	}

	m := newMemoriaDynamo()
	sembrarSesionManual(m, e004Usuario, "sesion-x", nil) // version 3
	if err := store(m).RevokeLogoutSession(ctx, revocacion(2)); !errors.Is(err, appIdentity.ErrLogoutConflict) {
		t.Fatalf("version esperada obsoleta debe ser conflicto CAS: %v", err)
	}
	if estado := stringAttrDe(e004EstadoSesion(m, e004Usuario, "sesion-x"), "status"); estado != appIdentity.StatusActive {
		t.Fatalf("un CAS perdido no debe modificar la sesion: %q", estado)
	}

	revocada := newMemoriaDynamo()
	sembrarSesionManual(revocada, e004Usuario, "sesion-x", func(i map[string]types.AttributeValue) {
		i["status"] = strAttr(appIdentity.StatusRevoked)
	})
	if err := store(revocada).RevokeLogoutSession(ctx, revocacion(3)); !errors.Is(err, appIdentity.ErrLogoutConflict) {
		t.Fatalf("una sesion ya revocada no se reescribe (conflicto): %v", err)
	}

	ok := newMemoriaDynamo()
	sembrarSesionManual(ok, e004Usuario, "sesion-x", nil)
	if err := store(ok).RevokeLogoutSession(ctx, revocacion(3)); err != nil {
		t.Fatalf("version vigente y sesion ACTIVE deben revocarse: %v", err)
	}
	if estado := stringAttrDe(e004EstadoSesion(ok, e004Usuario, "sesion-x"), "status"); estado != appIdentity.StatusRevoked {
		t.Fatalf("sesion debe quedar REVOKED: %q", estado)
	}
}

func TestMutAuthorizeSessionConUsuarioVacioNoAutorizaAunqueExistaUnItemConClaveVacia(t *testing.T) {
	m := newMemoriaDynamo()
	e004SembrarPerfil(m, "")
	sembrarSesionManual(m, "", "sesion-x", nil)
	err := dynamoAdapter.NewLogoutStore(m, e004Tabla).AuthorizeSession(context.Background(), "", "sesion-x", 0)
	if !errors.Is(err, ports.ErrSessionUnauthorized) {
		t.Fatalf("un sujeto vacio nunca autoriza: %v", err)
	}
}
