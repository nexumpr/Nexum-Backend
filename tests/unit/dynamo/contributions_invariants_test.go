package dynamo_test

// Invariante fintech de metas sobre el adaptador REAL (H09-F / Q17).
//
//   saved == openingSaved + sum(allocations de aportaciones activas)
//
// La prueba usa `dynamoAdapter.ContributionsStore` contra el doble con estado que interpreta
// las transacciones EXACTAS del adaptador, de modo que comprueba la aritmetica persistida y
// no una reimplementacion en memoria. Cubre alta de aportaciones a dos metas, una segunda
// aportacion acumulativa y la reversion de la primera: `openingSaved` no cambia nunca y el
// ahorro vuelve exactamente al valor de apertura mas lo que sigue activo.
//
// No duplica ninguna prueba existente: E044/E047 ya cubren atomicidad, capacidad y replay;
// esta cubre conservacion del invariante.

import (
	"context"
	"testing"

	"github.com/aws/aws-sdk-go-v2/service/dynamodb/types"
	dynamoAdapter "github.com/nexumpr/Nexum-Backend/internal/adapters/dynamo"
	appContrib "github.com/nexumpr/Nexum-Backend/internal/application/contributions"
)

// metaPeriodico devuelve el item persistido de una meta. Falla si no existe: una meta
// ausente no puede sostener el invariante.
func metaPeriodico(t *testing.T, memoria *memoriaAportacionesDynamo, goalID string) map[string]types.AttributeValue {
	t.Helper()
	item, ok := memoria.items[claveDe(mustGoalKeys(e04xUsuario, goalID))]
	if !ok {
		t.Fatalf("la meta %s no existe en el almacen", goalID)
	}
	return item
}

func TestE044InvarianteAhorroEsAperturaMasAsignaciones(t *testing.T) {
	ctx := context.Background()
	memoria := nuevaMemoriaAportaciones()

	// Meta 1: apertura 50.00. Meta 2: apertura 0.00.
	const apertura1 int64 = 5000
	meta1 := metaItem(e04xUsuario, e04xMeta1, 100000, apertura1, "active")
	meta1["openingSavedCents"] = numberAttrAporte(apertura1)
	memoria.items[claveDe(mustGoalKeys(e04xUsuario, e04xMeta1))] = meta1
	meta2 := metaItem(e04xUsuario, e04xMeta2, 100000, 0, "active")
	meta2["openingSavedCents"] = numberAttrAporte(0)
	memoria.items[claveDe(mustGoalKeys(e04xUsuario, e04xMeta2))] = meta2

	store := dynamoAdapter.NewContributionsStore(memoria, e04xTabla)

	// Alta 1: 10.00 a la meta 1 y 20.00 a la meta 2.
	primera := escrituraAporteConIDs(t, 3000, []appContrib.Allocation{
		{GoalID: e04xMeta1, AmountCents: 1000},
		{GoalID: e04xMeta2, AmountCents: 2000},
	}, e04xAporte, e04xMov)
	if _, err := store.CreateContribution(ctx, primera); err != nil {
		t.Fatalf("alta 1: %v", err)
	}

	// Alta 2: 15.00 a la meta 1. El snapshot debe llevar la version vigente (2) que exige la
	// condicion optimista del adaptador.
	segunda := escrituraAporteConIDs(t, 1500, []appContrib.Allocation{
		{GoalID: e04xMeta1, AmountCents: 1500},
	}, "018f90ef-08e5-7a68-b09f-0000000000c2", "018f90ef-08e5-7a68-b09f-0000000000d2")
	segunda.IdempotencyKey = "idem-key-000000000002"
	segunda.Goals[e04xMeta1] = appContrib.GoalSnapshot{
		ID:          e04xMeta1,
		TargetCents: 100000,
		Status:      "active",
		Version:     numeroAporte(metaPeriodico(t, memoria, e04xMeta1)["version"]),
	}
	if _, err := store.CreateContribution(ctx, segunda); err != nil {
		t.Fatalf("alta 2: %v", err)
	}

	comprobar := func(etapa string, asignaciones1, asignaciones2 int64) {
		t.Helper()
		if got := numeroAporte(metaPeriodico(t, memoria, e04xMeta1)["savedAmountCents"]); got != apertura1+asignaciones1 {
			t.Fatalf("%s: saved meta 1 = %d, se esperaba apertura %d + asignaciones %d = %d",
				etapa, got, apertura1, asignaciones1, apertura1+asignaciones1)
		}
		if got := numeroAporte(metaPeriodico(t, memoria, e04xMeta2)["savedAmountCents"]); got != asignaciones2 {
			t.Fatalf("%s: saved meta 2 = %d, se esperaba apertura 0 + asignaciones %d",
				etapa, got, asignaciones2)
		}
		// El ahorro de apertura es historia del alta y no lo toca ninguna aportacion.
		if got := numeroAporte(metaPeriodico(t, memoria, e04xMeta1)["openingSavedCents"]); got != apertura1 {
			t.Fatalf("%s: openingSaved de la meta 1 cambio a %d", etapa, got)
		}
		if got := numeroAporte(metaPeriodico(t, memoria, e04xMeta2)["openingSavedCents"]); got != 0 {
			t.Fatalf("%s: openingSaved de la meta 2 cambio a %d", etapa, got)
		}
	}

	comprobar("tras dos altas", 1000+1500, 2000)
	if activas := numeroAporte(metaPeriodico(t, memoria, e04xMeta1)["activeContributions"]); activas != 2 {
		t.Fatalf("meta 1 debia tener 2 aportaciones activas, tiene %d", activas)
	}
	if activas := numeroAporte(metaPeriodico(t, memoria, e04xMeta2)["activeContributions"]); activas != 1 {
		t.Fatalf("meta 2 debia tener 1 aportacion activa, tiene %d", activas)
	}

	// Reversion de la primera aportacion: libera 10.00 de la meta 1 y 20.00 de la meta 2.
	cargada, err := store.LoadContribution(ctx, e04xUsuario, e04xAporte)
	if err != nil || cargada == nil {
		t.Fatalf("carga de la aportacion: %v/%v", err, cargada)
	}
	siguiente := *cargada
	siguiente.Status = appContrib.StatusReversed
	siguiente.Version = cargada.Version + 1
	siguiente.ReversedAt = e04xAhora
	siguiente.ReverseReason = "Correccion autorizada"
	body, err := siguiente.Body()
	if err != nil {
		t.Fatalf("body de reversion: %v", err)
	}
	if _, err := store.ReverseContribution(ctx, appContrib.ReverseWrite{
		UserID:         e04xUsuario,
		Previous:       *cargada,
		Next:           siguiente,
		IdempotencyKey: "idem-rev-invariante-01",
		Operation:      appContrib.OperationReverse,
		PayloadHash:    appContrib.ReversePayloadHash(cargada.ID, siguiente.ReverseReason),
		ResponseBody:   body,
		Location:       "/api/v1/goal-contributions/" + cargada.ID,
		Now:            e04xAhora,
		ExpiresAt:      e04xAhora.Add(appContrib.IdempotencyTTL),
	}); err != nil {
		t.Fatalf("reversion: %v", err)
	}

	comprobar("tras revertir la primera", 1500, 0)
	if activas := numeroAporte(metaPeriodico(t, memoria, e04xMeta2)["activeContributions"]); activas != 0 {
		t.Fatalf("meta 2 debia quedar sin aportaciones activas, tiene %d", activas)
	}
}
