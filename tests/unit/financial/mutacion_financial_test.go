package financial_test

// Pruebas anadidas por la mutacion real (Q3 ampliado) sobre el calculo financiero
// (internal/domain/financial): cierran lagunas de limites, factores y reparto con remanente.

import (
	"testing"

	domainFinancial "github.com/nexumpr/Nexum-Backend/internal/domain/financial"
)

func TestCalculoMensualRechazaCualquierImporteNegativo(t *testing.T) {
	for _, centavos := range []int64{-1, -100} {
		if _, err := domainFinancial.CalculateMonthlyEquivalent(centavos, domainFinancial.FreqMonthly); err == nil {
			t.Fatalf("importe %d debe rechazarse", centavos)
		}
	}
}

func TestCalculoMensualFactoresExactosPorFrecuencia(t *testing.T) {
	casos := []struct {
		freq     domainFinancial.Frequency
		importe  int64
		esperado int64
	}{
		{domainFinancial.FreqDaily, 1200, 36500},      // x365/12
		{domainFinancial.FreqWeekly, 1200, 5200},      // x52/12
		{domainFinancial.FreqFortnightly, 1000, 2000}, // x2
		{domainFinancial.FreqMonthly, 1000, 1000},     // x1
		{domainFinancial.FreqBimonthly, 1000, 500},    // x1/2
		{domainFinancial.FreqQuarterly, 1000, 333},    // x1/3 redondeo HALF_UP
		{domainFinancial.FreqSemiannual, 1200, 200},   // x1/6
		{domainFinancial.FreqAnnual, 1200, 100},       // x1/12
		{domainFinancial.FreqOnce, 1000, 0},           // factor 0
		{domainFinancial.FreqSemiannual, 1000, 167},   // 166.67 -> HALF_UP
		{domainFinancial.FreqBimonthly, 5, 3},         // 2.5 -> HALF_UP
		{domainFinancial.FreqQuarterly, 1, 0},         // 0.33 -> 0
	}
	for _, c := range casos {
		got, err := domainFinancial.CalculateMonthlyEquivalent(c.importe, c.freq)
		if err != nil || got != c.esperado {
			t.Fatalf("%s(%d)=%d,%v; se esperaba %d", c.freq, c.importe, got, err, c.esperado)
		}
	}
}

func TestFrecuenciaDesconocidaSeRechaza(t *testing.T) {
	if _, _, err := domainFinancial.FrequencyFactor("DECADE"); err == nil {
		t.Fatal("una frecuencia desconocida debe devolver error")
	}
	if _, err := domainFinancial.CalculateMonthlyEquivalent(1000, "DECADE"); err == nil {
		t.Fatal("el calculo con frecuencia desconocida debe devolver error")
	}
}

func TestRepartoRechazaMontoNegativo(t *testing.T) {
	if _, err := domainFinancial.DistributeEquitably(-1, nil); err == nil {
		t.Fatal("-1 centavo debe rechazarse")
	}
}

func TestRepartoConRemanenteAsignaUnCentavoSoloALasPrimerasMetas(t *testing.T) {
	metas := []domainFinancial.GoalTarget{
		{GoalID: "c", TargetCents: 1000}, {GoalID: "a", TargetCents: 1000}, {GoalID: "b", TargetCents: 1000},
	}
	res, err := domainFinancial.DistributeEquitably(10, metas) // base 3, remanente 1
	if err != nil {
		t.Fatal(err)
	}
	if res.Allocations["a"] != 4 || res.Allocations["b"] != 3 || res.Allocations["c"] != 3 || res.UndistributedCents != 0 {
		t.Fatalf("reparto 10/3 incorrecto: %+v sobrante=%d", res.Allocations, res.UndistributedCents)
	}
}

func TestRepartoNoDescartaMetasConCapacidadMinima(t *testing.T) {
	metas := []domainFinancial.GoalTarget{
		{GoalID: "a", CurrentSavedCents: 999, TargetCents: 1000}, // falta exactamente 1 centavo
	}
	res, err := domainFinancial.DistributeEquitably(5, metas)
	if err != nil {
		t.Fatal(err)
	}
	if res.Allocations["a"] != 1 || res.UndistributedCents != 4 {
		t.Fatalf("meta con 1 centavo de capacidad: %+v sobrante=%d", res.Allocations, res.UndistributedCents)
	}
}

func TestRepartoReportaElSobranteCuandoTodasSeSaturan(t *testing.T) {
	metas := []domainFinancial.GoalTarget{
		{GoalID: "a", CurrentSavedCents: 90, TargetCents: 100},
		{GoalID: "b", CurrentSavedCents: 95, TargetCents: 100},
	}
	res, err := domainFinancial.DistributeEquitably(100, metas)
	if err != nil {
		t.Fatal(err)
	}
	if res.Allocations["a"] != 10 || res.Allocations["b"] != 5 || res.UndistributedCents != 85 {
		t.Fatalf("saturacion incorrecta: %+v sobrante=%d", res.Allocations, res.UndistributedCents)
	}
}

func TestRepartoMetaConCapacidadMayorQueElRepartoBaseNoSeSatura(t *testing.T) {
	metas := []domainFinancial.GoalTarget{
		{GoalID: "a", TargetCents: 1000}, {GoalID: "b", TargetCents: 4}, {GoalID: "c", TargetCents: 1000},
	}
	res, err := domainFinancial.DistributeEquitably(10, metas) // base 3, remanente 1: b (indice 1) recibe 3, no 4
	if err != nil {
		t.Fatal(err)
	}
	if res.Allocations["a"] != 4 || res.Allocations["b"] != 3 || res.Allocations["c"] != 3 {
		t.Fatalf("reparto incorrecto: %+v", res.Allocations)
	}
}
