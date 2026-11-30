package integration_test

// Aislamiento entre titulares en los agregados de Oleada 3, reutilizando el libro mayor con
// estado compartido de `financial_integrity_test.go` (mismo paquete).
//
// Qué es real: los servicios de aplicación (`financialsummary`, `budgetset`, `budgetusage`,
// `dashboard`) sin sustituir, con reloj determinista y proyecciones de contrato.
//
// Qué NO es real: no hay DynamoDB, Redis ni HTTP de red. `libroMayor` reproduce las reglas
// documentadas de los adaptadores (partición por usuario, CAS por versión, sin Scan), pero no
// acredita persistencia real ni despliegue. La verificación cloud sigue siendo NOT_RUN.

import (
	"context"
	"testing"

	appBudget "github.com/nexumpr/Nexum-Backend/internal/application/budgetset"
	appMovements "github.com/nexumpr/Nexum-Backend/internal/application/movements"
)

func TestIntegracionAislamientoE026E050E051EntreTitulares(t *testing.T) {
	libro := nuevoLibroMayor("UTC")

	// Titular A.
	libro.sembrarMovimiento(liUsuario, appMovements.Movement{
		ID: "mov-a-income", Type: appMovements.TypeIncome, AmountCents: 50000,
		Currency: "MXN", CategoryID: "ingreso", OccurredAt: liDia(3), Version: 1,
	})
	libro.sembrarMovimiento(liUsuario, appMovements.Movement{
		ID: "mov-a-expense", Type: appMovements.TypeExpense, AmountCents: 10000,
		Currency: "MXN", CategoryID: "comida", OccurredAt: liDia(4), Version: 1,
	})
	libro.sembrarMovimiento(liUsuario, appMovements.Movement{
		ID: "mov-a-saving", Type: appMovements.TypeSaving, AmountCents: 5000,
		Currency: "MXN", CategoryID: "ahorro", OccurredAt: liDia(5), Version: 1,
	})
	libro.sembrarMeta(liUsuario, metaLibro{
		ID: "meta-a", Name: "Viaje-Alfa", TargetCents: 100000, SavedCents: 5000,
		OpeningCents: 0, Currency: "MXN", TargetDate: "2026-12-31", Status: "active", Version: 1,
	})

	// Titular B: importes y categorías distintos.
	libro.sembrarMovimiento(liOtro, appMovements.Movement{
		ID: "mov-b-income", Type: appMovements.TypeIncome, AmountCents: 90000,
		Currency: "MXN", CategoryID: "ingreso", OccurredAt: liDia(6), Version: 1,
	})
	libro.sembrarMovimiento(liOtro, appMovements.Movement{
		ID: "mov-b-expense", Type: appMovements.TypeExpense, AmountCents: 4000,
		Currency: "MXN", CategoryID: "ocio", OccurredAt: liDia(7), Version: 1,
	})
	libro.sembrarMeta(liOtro, metaLibro{
		ID: "meta-b", Name: "Bici-Beta", TargetCents: 50000, SavedCents: 1000,
		OpeningCents: 0, Currency: "MXN", TargetDate: "2027-01-31", Status: "active", Version: 1,
	})

	senal := montarServicios(libro)
	ctx := context.Background()

	// Cada titular crea su propio conjunto del mismo periodo con su propio ETag inicial.
	conjuntoA, err := senal.presupuestos.Replace(ctx, appBudget.ReplaceCommand{
		UserID: liUsuario, IfMatch: `"b2026-11-0"`, Period: "2026-11", Currency: "MXN",
		Budgets: []appBudget.BudgetInput{{CategoryID: "comida", LimitAmount: "500.00"}},
	})
	if err != nil {
		t.Fatalf("E049 de A: %v", err)
	}
	exigirWire(t, "E049.A.etag", conjuntoA.ETag, `"b2026-11-1"`)
	conjuntoB, err := senal.presupuestos.Replace(ctx, appBudget.ReplaceCommand{
		UserID: liOtro, IfMatch: `"b2026-11-0"`, Period: "2026-11", Currency: "MXN",
		Budgets: []appBudget.BudgetInput{{CategoryID: "ocio", LimitAmount: "100.00"}},
	})
	if err != nil {
		t.Fatalf("E049 de B: %v", err)
	}
	exigirWire(t, "E049.B.etag", conjuntoB.ETag, `"b2026-11-1"`)

	// E026: los agregados no se mezclan.
	resumenA, err := senal.summary.Summary(ctx, liUsuario, "2026-11")
	if err != nil {
		t.Fatalf("E026 de A: %v", err)
	}
	exigirCentavos(t, "E026.A.income", resumenA.Income, 50000)
	exigirCentavos(t, "E026.A.expenses", resumenA.Expenses, 10000)
	exigirCentavos(t, "E026.A.savings", resumenA.Savings, 5000)
	exigirCentavos(t, "E026.A.net", resumenA.Net, 35000)

	resumenB, err := senal.summary.Summary(ctx, liOtro, "2026-11")
	if err != nil {
		t.Fatalf("E026 de B: %v", err)
	}
	exigirCentavos(t, "E026.B.income", resumenB.Income, 90000)
	exigirCentavos(t, "E026.B.expenses", resumenB.Expenses, 4000)
	exigirCentavos(t, "E026.B.savings", resumenB.Savings, 0)
	exigirCentavos(t, "E026.B.net", resumenB.Net, 86000)

	// E050: el uso consume los egresos y los límites de cada titular.
	usoA, err := senal.uso.Usage(ctx, liUsuario, "2026-11")
	if err != nil {
		t.Fatalf("E050 de A: %v", err)
	}
	if len(usoA) != 1 || usoA[0].CategoryID != "comida" || usoA[0].UsedCents != 10000 || usoA[0].LimitCents != 50000 {
		t.Fatalf("E050 de A inesperado: %+v", usoA)
	}
	usoB, err := senal.uso.Usage(ctx, liOtro, "2026-11")
	if err != nil {
		t.Fatalf("E050 de B: %v", err)
	}
	if len(usoB) != 1 || usoB[0].CategoryID != "ocio" || usoB[0].UsedCents != 4000 || usoB[0].LimitCents != 10000 {
		t.Fatalf("E050 de B inesperado: %+v", usoB)
	}

	// E051: metas y resumen propios, coherentes con E026.
	tableroA, err := senal.dashboard.Get(ctx, liUsuario, "2026-11")
	if err != nil {
		t.Fatalf("E051 de A: %v", err)
	}
	if len(tableroA.Goals) != 1 || tableroA.Goals[0].ID != "meta-a" || tableroA.Goals[0].Name != "Viaje-Alfa" {
		t.Fatalf("E051 de A listó metas ajenas: %+v", tableroA.Goals)
	}
	exigirWire(t, "E051.A.summary.net", tableroA.Summary.Net, "350.00")
	for _, movimiento := range tableroA.LatestMovements {
		if movimiento.ID != "mov-a-income" && movimiento.ID != "mov-a-expense" && movimiento.ID != "mov-a-saving" {
			t.Fatalf("E051 de A devolvió un movimiento ajeno: %+v", movimiento)
		}
	}

	tableroB, err := senal.dashboard.Get(ctx, liOtro, "2026-11")
	if err != nil {
		t.Fatalf("E051 de B: %v", err)
	}
	if len(tableroB.Goals) != 1 || tableroB.Goals[0].ID != "meta-b" || tableroB.Goals[0].Name != "Bici-Beta" {
		t.Fatalf("E051 de B listó metas ajenas: %+v", tableroB.Goals)
	}
	exigirWire(t, "E051.B.summary.net", tableroB.Summary.Net, "860.00")

	// La actualización de B no altera el conjunto de A (mismo periodo, distinto titular).
	if _, err := senal.presupuestos.Replace(ctx, appBudget.ReplaceCommand{
		UserID: liOtro, IfMatch: `"b2026-11-1"`, Period: "2026-11", Currency: "MXN",
		Budgets: []appBudget.BudgetInput{{CategoryID: "ocio", LimitAmount: "120.00"}},
	}); err != nil {
		t.Fatalf("segunda escritura de B: %v", err)
	}
	leidoA, err := senal.presupuestos.List(ctx, liUsuario, "2026-11", "", 25)
	if err != nil {
		t.Fatalf("E048 de A tras la escritura de B: %v", err)
	}
	exigirWire(t, "E048.A.etag.tras.B", leidoA.ETag, `"b2026-11-1"`)
	if len(leidoA.Items) != 1 || leidoA.Items[0].CategoryID != "comida" || leidoA.Items[0].LimitAmountCents != 50000 {
		t.Fatalf("la escritura de B alteró el conjunto de A: %+v", leidoA.Items)
	}
}
