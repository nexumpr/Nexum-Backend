package dynamo_test

import (
	"context"
	"errors"
	"sync"
	"testing"

	"github.com/aws/aws-sdk-go-v2/service/dynamodb/types"

	dynamoAdapter "github.com/nexumpr/Nexum-Backend/internal/adapters/dynamo"
	appMovements "github.com/nexumpr/Nexum-Backend/internal/application/movements"
	domainDynamo "github.com/nexumpr/Nexum-Backend/internal/domain/dynamo"
)

// Pruebas de idempotencia v1/v2 sobre el doble con estado `movDynamo`. Los resultados describen
// el comportamiento del adaptador frente a ese doble; NO se atribuyen a DynamoDB productivo.

func escrituraDesdeComando(t *testing.T, usuario, id, clave string, c appMovements.CreateCommand, conV2 bool) appMovements.CreateWrite {
	t.Helper()
	c.IdempotencyKey = clave
	ocurrido, ok := appMovements.ParseStoredOccurredAt(c.OccurredAt)
	if !ok {
		t.Fatalf("occurredAt invalido: %q", c.OccurredAt)
	}
	mov := appMovements.Movement{
		ID: id, Type: c.Type, AmountCents: appMovements.AmountCents(c.Amount), Currency: c.Currency,
		CategoryID: c.CategoryID, Description: c.Description, OccurredAt: ocurrido, Version: 1,
	}
	w := movDynEscritura(usuario, mov, appMovements.PayloadHash(c), clave, movDynAhora)
	if conV2 {
		w.PayloadHashV2 = appMovements.PayloadHashV2(c)
	}
	return w
}

func cmdMov(categoria, descripcion string) appMovements.CreateCommand {
	return appMovements.CreateCommand{
		Type: "expense", Amount: "1000.00", Currency: "MXN", CategoryID: categoria,
		Description: descripcion, OccurredAt: "2026-11-05T17:00:00.000Z",
	}
}

func contarMov(d *movDynamo, usuario string) int {
	return d.contar(domainDynamo.PrefixUser+usuario, domainDynamo.PrefixMovement)
}

// runtimeAntiguoV1 reproduce la decision de v0.23.0 sobre un registro ya almacenado: compara el
// atributo `payloadHash` con el v1 calculado y solo eso. Devuelve "crear" si no hay registro.
func runtimeAntiguoV1(d *movDynamo, usuario, clave, v1 string) string {
	pk, sk := domainDynamo.UserIdempotencyKeys(usuario, appMovements.OperationCreateMovement, clave)
	item := d.leer(pk, sk)
	if item == nil {
		return "crear"
	}
	if mapaString(item, "payloadHash") == v1 {
		return "replay"
	}
	return "409"
}

func TestIdemV2ColisionV1YaNoDuplicaNiReproduceOtraOperacion(t *testing.T) {
	d := newMovDynamo()
	st := dynamoAdapter.NewMovementsStore(d, movDynTabla)
	a := cmdMov("a|b", "c")
	b := cmdMov("a", "b|c")
	if appMovements.PayloadHash(a) != appMovements.PayloadHash(b) {
		t.Fatal("precondicion: v1 colisiona")
	}
	if _, err := st.CreateMovement(context.Background(), escrituraDesdeComando(t, movDynUsuario, "018f90ef-08e5-7a68-b09f-0000000000a1", movDynClave, a, true)); err != nil {
		t.Fatal(err)
	}
	_, err := st.CreateMovement(context.Background(), escrituraDesdeComando(t, movDynUsuario, "018f90ef-08e5-7a68-b09f-0000000000a2", movDynClave, b, true))
	if !errors.Is(err, appMovements.ErrConflict) {
		t.Fatalf("misma clave con payload distinto (colision v1) debe ser 409: %v", err)
	}
	if contarMov(d, movDynUsuario) != 1 {
		t.Fatal("no debe haber segundo movimiento")
	}
}

func TestIdemV2ReintentoIdenticoReplayYSinDobleContabilizacion(t *testing.T) {
	d := newMovDynamo()
	st := dynamoAdapter.NewMovementsStore(d, movDynTabla)
	w := escrituraDesdeComando(t, movDynUsuario, "018f90ef-08e5-7a68-b09f-0000000000b1", movDynClave, cmdMov("a|b", "c"), true)
	if _, err := st.CreateMovement(context.Background(), w); err != nil {
		t.Fatal(err)
	}
	r, err := st.CreateMovement(context.Background(), w)
	if err != nil || !r.Replayed || string(r.Body) != string(w.ResponseBody) {
		t.Fatalf("replay esperado: %+v %v", r, err)
	}
	if contarMov(d, movDynUsuario) != 1 {
		t.Fatal("el reintento no debe duplicar")
	}
	pk, sk := domainDynamo.UserIdempotencyKeys(movDynUsuario, appMovements.OperationCreateMovement, movDynClave)
	item := d.leer(pk, sk)
	if mapaString(item, "payloadHash") != w.PayloadHash || mapaString(item, "payloadHashV2") != w.PayloadHashV2 {
		t.Fatal("el registro debe persistir v1 (compat v0.23.0) y v2")
	}
}

func TestIdemV2AislamientoEntreTitulares(t *testing.T) {
	d := newMovDynamo()
	st := dynamoAdapter.NewMovementsStore(d, movDynTabla)
	c := cmdMov("a|b", "c")
	if _, err := st.CreateMovement(context.Background(), escrituraDesdeComando(t, movDynUsuario, "018f90ef-08e5-7a68-b09f-0000000000c1", movDynClave, c, true)); err != nil {
		t.Fatal(err)
	}
	r, err := st.CreateMovement(context.Background(), escrituraDesdeComando(t, movDynUsuarioB, "018f90ef-08e5-7a68-b09f-0000000000c2", movDynClave, c, true))
	if err != nil || r.Replayed {
		t.Fatalf("otro titular no recibe replay: %+v %v", r, err)
	}
	if contarMov(d, movDynUsuario) != 1 || contarMov(d, movDynUsuarioB) != 1 {
		t.Fatal("cada titular tiene su movimiento")
	}
}

func TestIdemV2Concurrencia(t *testing.T) {
	d := newMovDynamo()
	st := dynamoAdapter.NewMovementsStore(d, movDynTabla)
	w := escrituraDesdeComando(t, movDynUsuario, "018f90ef-08e5-7a68-b09f-0000000000d1", movDynClave, cmdMov("a|b", "c"), true)
	var wg sync.WaitGroup
	var mu sync.Mutex
	creados, replays := 0, 0
	for i := 0; i < 16; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			r, err := st.CreateMovement(context.Background(), w)
			mu.Lock()
			defer mu.Unlock()
			if err != nil {
				t.Errorf("fallo inesperado: %v", err)
			} else if r.Replayed {
				replays++
			} else {
				creados++
			}
		}()
	}
	wg.Wait()
	if creados != 1 || replays != 15 || contarMov(d, movDynUsuario) != 1 {
		t.Fatalf("creados=%d replays=%d movimientos=%d", creados, replays, contarMov(d, movDynUsuario))
	}
}

// Registro historico v1 (escrito por v0.23.0, sin payloadHashV2).
func TestIdemV2RegistroHistoricoV1(t *testing.T) {
	d := newMovDynamo()
	st := dynamoAdapter.NewMovementsStore(d, movDynTabla)
	a := cmdMov("a|b", "c")
	if _, err := st.CreateMovement(context.Background(), escrituraDesdeComando(t, movDynUsuario, "018f90ef-08e5-7a68-b09f-0000000000e1", movDynClave, a, false)); err != nil {
		t.Fatal(err)
	}
	// Reintento legitimo contra el registro legado: replay, sin duplicar.
	r, err := st.CreateMovement(context.Background(), escrituraDesdeComando(t, movDynUsuario, "018f90ef-08e5-7a68-b09f-0000000000e2", movDynClave, a, true))
	if err != nil || !r.Replayed {
		t.Fatalf("reintento legitimo de registro v1 debe ser replay: %+v %v", r, err)
	}
	// Colision historica: v1 coincide pero el payload real (cuerpo almacenado) difiere -> 409.
	_, err = st.CreateMovement(context.Background(), escrituraDesdeComando(t, movDynUsuario, "018f90ef-08e5-7a68-b09f-0000000000e3", movDynClave, cmdMov("a", "b|c"), true))
	if !errors.Is(err, appMovements.ErrConflict) {
		t.Fatalf("la colision v1 historica debe detectarse con el payload real: %v", err)
	}
	if contarMov(d, movDynUsuario) != 1 {
		t.Fatal("sin duplicados")
	}
}

// Si el cuerpo almacenado no es interpretable no se puede comprobar la equivalencia del payload:
// falla cerrado con ErrConflict (409), nunca replay.
func TestIdemV2LimitacionCuerpoNoInterpretable(t *testing.T) {
	d := newMovDynamo()
	st := dynamoAdapter.NewMovementsStore(d, movDynTabla)
	c := cmdMov("a|b", "c")
	pk, sk := domainDynamo.UserIdempotencyKeys(movDynUsuario, appMovements.OperationCreateMovement, movDynClave)
	w := escrituraDesdeComando(t, movDynUsuario, "018f90ef-08e5-7a68-b09f-0000000000f1", movDynClave, c, true)
	d.sembrar(pk, sk, map[string]types.AttributeValue{
		"entityType": strAttr("IDEMPOTENCY_RECORD"), "userId": strAttr(movDynUsuario),
		"payloadHash": strAttr(w.PayloadHash), "httpStatus": numAttr(201),
		"responseBody": strAttr("no-es-json"), "expiresAt": numAttr(movDynAhora.Unix() + 1000000),
	})
	r, err := st.CreateMovement(context.Background(), w)
	if !errors.Is(err, appMovements.ErrConflict) || r != nil {
		t.Fatalf("se esperaba ErrConflict sin replay: %+v %v", r, err)
	}
}

// (a) Solicitud atendida por el candidato (escribe v1+v2) reintentada contra v0.23.0 (solo v1).
// (b) Rollback: el registro del candidato sigue siendo reconocido por el runtime antiguo; y un
// registro escrito por el antiguo es reconocido por el candidato (roll-forward).
func TestIdemV2ConvivenciaYRollbackConV023(t *testing.T) {
	d := newMovDynamo()
	st := dynamoAdapter.NewMovementsStore(d, movDynTabla)
	c := cmdMov("a|b", "c")
	w := escrituraDesdeComando(t, movDynUsuario, "018f90ef-08e5-7a68-b09f-000000000101", movDynClave, c, true)
	if _, err := st.CreateMovement(context.Background(), w); err != nil {
		t.Fatal(err)
	}
	if got := runtimeAntiguoV1(d, movDynUsuario, movDynClave, appMovements.PayloadHash(c)); got != "replay" {
		t.Fatalf("v0.23.0 debe reconocer el registro del candidato (sin 409 falso ni doble ejecucion): %s", got)
	}
	if got := runtimeAntiguoV1(d, movDynUsuario, movDynClave, appMovements.PayloadHash(cmdMov("a", "z"))); got != "409" {
		t.Fatalf("payload distinto sigue siendo 409 en v0.23.0: %s", got)
	}
	if contarMov(d, movDynUsuario) != 1 {
		t.Fatal("sin duplicados")
	}

	// Registro escrito por v0.23.0 (solo v1) leido por el candidato tras roll-forward.
	c2 := cmdMov("x", "y")
	if _, err := st.CreateMovement(context.Background(), escrituraDesdeComando(t, movDynUsuario, "018f90ef-08e5-7a68-b09f-000000000102", "clave-sintetica-de-prueba-0002", c2, false)); err != nil {
		t.Fatal(err)
	}
	r, err := st.CreateMovement(context.Background(), escrituraDesdeComando(t, movDynUsuario, "018f90ef-08e5-7a68-b09f-000000000103", "clave-sintetica-de-prueba-0002", c2, true))
	if err != nil || !r.Replayed {
		t.Fatalf("el candidato debe reconocer registros de v0.23.0: %+v %v", r, err)
	}
	if contarMov(d, movDynUsuario) != 2 {
		t.Fatal("dos movimientos esperados en total")
	}
}
