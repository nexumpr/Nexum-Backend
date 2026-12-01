package dynamo_test

import (
	"context"
	"errors"
	"testing"

	"github.com/aws/aws-sdk-go-v2/service/dynamodb/types"

	dynamoAdapter "github.com/nexumpr/Nexum-Backend/internal/adapters/dynamo"
	appMovements "github.com/nexumpr/Nexum-Backend/internal/application/movements"
	domainDynamo "github.com/nexumpr/Nexum-Backend/internal/domain/dynamo"
)

// Riesgo residual de la comparacion v1 y limites de la convivencia. Resultados sobre el doble
// `movDynamo`; NO se atribuyen a DynamoDB ni a un binario v0.23.0 reales.

func sembrarLegado(d *movDynamo, v1 string, atributos map[string]types.AttributeValue) {
	pk, sk := domainDynamo.UserIdempotencyKeys(movDynUsuario, appMovements.OperationCreateMovement, movDynClave)
	base := map[string]types.AttributeValue{
		"entityType": strAttr("IDEMPOTENCY_RECORD"), "userId": strAttr(movDynUsuario),
		"payloadHash": strAttr(v1), "httpStatus": numAttr(201), "expiresAt": numAttr(movDynAhora.Unix() + 1000000),
	}
	for k, v := range atributos {
		base[k] = v
	}
	d.sembrar(pk, sk, base)
}

// Registro historico sin responseBody: la equivalencia no se puede comprobar. Tanto el reintento
// legitimo como la colision v1 reciben ErrConflict (409): nunca replay ni 500, sin duplicar.
func TestIdemV2LegadoSinResponseBodyFallaCerrado(t *testing.T) {
	d := newMovDynamo()
	st := dynamoAdapter.NewMovementsStore(d, movDynTabla)
	a, b := cmdMov("a|b", "c"), cmdMov("a", "b|c")
	wa := escrituraDesdeComando(t, movDynUsuario, "018f90ef-08e5-7a68-b09f-000000000201", movDynClave, a, true)
	sembrarLegado(d, wa.PayloadHash, nil)
	for nombre, c := range map[string]appMovements.CreateCommand{"legitimo": a, "colision": b} {
		_, err := st.CreateMovement(context.Background(), escrituraDesdeComando(t, movDynUsuario, "018f90ef-08e5-7a68-b09f-000000000202", movDynClave, c, true))
		if !errors.Is(err, appMovements.ErrConflict) {
			t.Fatalf("%s: se esperaba ErrConflict, obtuvo %v", nombre, err)
		}
	}
	if contarMov(d, movDynUsuario) != 0 {
		t.Fatal("no debe crearse ningun movimiento")
	}
}

// Cuerpo no vacio pero sin informacion interpretable del payload ({}, JSON sin id, texto,
// truncado): falla cerrado con ErrConflict para colision y reintento; jamas replay del cuerpo.
func TestIdemV2LegadoCuerpoNoInterpretableDa409(t *testing.T) {
	for _, cuerpo := range []string{`{}`, `{"foo":1}`, `no-es-json`, `{"id":"018f90ef","type":"expen`, `{"type":"expense","amount":"1000.00"}`} {
		for nombre, c := range map[string]appMovements.CreateCommand{"colision": cmdMov("a", "b|c"), "legitimo": cmdMov("a|b", "c")} {
			d := newMovDynamo()
			st := dynamoAdapter.NewMovementsStore(d, movDynTabla)
			wa := escrituraDesdeComando(t, movDynUsuario, "018f90ef-08e5-7a68-b09f-000000000211", movDynClave, cmdMov("a|b", "c"), true)
			sembrarLegado(d, wa.PayloadHash, map[string]types.AttributeValue{"responseBody": strAttr(cuerpo)})
			r, err := st.CreateMovement(context.Background(), escrituraDesdeComando(t, movDynUsuario, "018f90ef-08e5-7a68-b09f-000000000212", movDynClave, c, true))
			if !errors.Is(err, appMovements.ErrConflict) || r != nil {
				t.Fatalf("%s con cuerpo %q: se esperaba ErrConflict sin replay: %+v %v", nombre, cuerpo, r, err)
			}
			if contarMov(d, movDynUsuario) != 0 {
				t.Fatal("no debe crearse ningun movimiento")
			}
		}
	}
}

// Registro historico v1 CON cuerpo valido e interpretable: el reintento identico sigue siendo
// replay y la colision v1 recibe 409.
func TestIdemV2LegadoCuerpoValidoReplayLegitimoYColision409(t *testing.T) {
	d := newMovDynamo()
	st := dynamoAdapter.NewMovementsStore(d, movDynTabla)
	a := cmdMov("a|b", "c")
	wa := escrituraDesdeComando(t, movDynUsuario, "018f90ef-08e5-7a68-b09f-000000000231", movDynClave, a, true)
	cuerpo := string(wa.ResponseBody)
	sembrarLegado(d, wa.PayloadHash, map[string]types.AttributeValue{"responseBody": strAttr(cuerpo)})
	r, err := st.CreateMovement(context.Background(), escrituraDesdeComando(t, movDynUsuario, "018f90ef-08e5-7a68-b09f-000000000232", movDynClave, a, true))
	if err != nil || r == nil || !r.Replayed || string(r.Body) != cuerpo {
		t.Fatalf("reintento legitimo debe ser replay: %+v %v", r, err)
	}
	_, err = st.CreateMovement(context.Background(), escrituraDesdeComando(t, movDynUsuario, "018f90ef-08e5-7a68-b09f-000000000233", movDynClave, cmdMov("a", "b|c"), true))
	if !errors.Is(err, appMovements.ErrConflict) {
		t.Fatalf("colision con cuerpo valido: se esperaba ErrConflict, obtuvo %v", err)
	}
	if contarMov(d, movDynUsuario) != 0 {
		t.Fatal("no debe crearse ningun movimiento")
	}
}

// Cuerpo con id pero incompleto: falla cerrada con 409, tambien para el reintento legitimo
// (falso positivo aceptado a cambio de no reproducir otra operacion).
func TestIdemV2LegadoCuerpoIncompletoDa409(t *testing.T) {
	d := newMovDynamo()
	st := dynamoAdapter.NewMovementsStore(d, movDynTabla)
	a := cmdMov("a|b", "c")
	wa := escrituraDesdeComando(t, movDynUsuario, "018f90ef-08e5-7a68-b09f-000000000221", movDynClave, a, true)
	sembrarLegado(d, wa.PayloadHash, map[string]types.AttributeValue{
		"responseBody": strAttr(`{"id":"018f90ef-08e5-7a68-b09f-000000000221"}`),
	})
	_, err := st.CreateMovement(context.Background(), escrituraDesdeComando(t, movDynUsuario, "018f90ef-08e5-7a68-b09f-000000000222", movDynClave, a, true))
	if !errors.Is(err, appMovements.ErrConflict) {
		t.Fatalf("cuerpo incompleto: se esperaba ErrConflict, obtuvo %v", err)
	}
}

// Convivencia nuevo/viejo (simulada). COMPATIBILIDAD OPERATIVA: el runtime viejo reconoce el
// reintento legitimo de un registro del candidato (probado en TestIdemV2ConvivenciaYRollbackConV023).
// SEGURIDAD EFECTIVA: un registro escrito por el candidato sigue expuesto a la colision v1 cuando
// lo lee el runtime viejo (solo compara payloadHash). El candidato, en cambio, la bloquea.
func TestIdemV2SeguridadEfectivaDependeDelRuntimeQueLee(t *testing.T) {
	d := newMovDynamo()
	st := dynamoAdapter.NewMovementsStore(d, movDynTabla)
	a, b := cmdMov("a|b", "c"), cmdMov("a", "b|c")
	if _, err := st.CreateMovement(context.Background(), escrituraDesdeComando(t, movDynUsuario, "018f90ef-08e5-7a68-b09f-000000000231", movDynClave, a, true)); err != nil {
		t.Fatal(err)
	}
	if got := runtimeAntiguoV1(d, movDynUsuario, movDynClave, appMovements.PayloadHash(b)); got != "replay" {
		t.Fatalf("v0.23.0 (simulado) sigue vulnerable a la colision v1: %s", got)
	}
	if _, err := st.CreateMovement(context.Background(), escrituraDesdeComando(t, movDynUsuario, "018f90ef-08e5-7a68-b09f-000000000232", movDynClave, b, true)); !errors.Is(err, appMovements.ErrConflict) {
		t.Fatalf("el candidato debe dar 409 ante la colision: %v", err)
	}
	// Ambos hashes viven en el MISMO registro (un solo Put dentro de la misma TransactWrite).
	pk, sk := domainDynamo.UserIdempotencyKeys(movDynUsuario, appMovements.OperationCreateMovement, movDynClave)
	item := d.leer(pk, sk)
	if mapaString(item, "payloadHash") != appMovements.PayloadHash(a) || mapaString(item, "payloadHashV2") != appMovements.PayloadHashV2(a) {
		t.Fatalf("el registro debe contener v1 y v2 a la vez: %v", item)
	}
	if contarMov(d, movDynUsuario) != 1 {
		t.Fatal("sin duplicados")
	}
}
