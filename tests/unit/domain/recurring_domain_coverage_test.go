package domain_test

import (
	"errors"
	"strings"
	"testing"
	"time"

	"github.com/nexumpr/Nexum-Backend/internal/domain/identity"
	"github.com/nexumpr/Nexum-Backend/internal/domain/recurring"
)

func TestRecurringParseType(t *testing.T) {
	for _, raw := range []string{"income", " expense ", "saving"} {
		if _, err := recurring.ParseType(raw); err != nil {
			t.Errorf("ParseType(%q): %v", raw, err)
		}
	}
	for _, raw := range []string{"", "INCOME", "transferencia"} {
		if _, err := recurring.ParseType(raw); !errors.Is(err, recurring.ErrInvalidType) {
			t.Errorf("ParseType(%q): se esperaba ErrInvalidType, got %v", raw, err)
		}
	}
}

func TestRecurringParseFrequency(t *testing.T) {
	casos := map[string]identity.Frequency{
		"biweekly": identity.FrequencyFortnightly,
		"yearly":   identity.FrequencyAnnual,
		"monthly":  identity.FrequencyMonthly,
	}
	for raw, esperado := range casos {
		got, err := recurring.ParseFrequency(raw)
		if err != nil || got != esperado {
			t.Errorf("ParseFrequency(%q) = %q, %v", raw, got, err)
		}
	}
	if _, err := recurring.ParseFrequency("hourly"); !errors.Is(err, recurring.ErrInvalidFrequency) {
		t.Fatalf("frecuencia invalida: %v", err)
	}
}

func TestRecurringValidateNameAndAmount(t *testing.T) {
	if got, err := recurring.ValidateName("  Renta  "); err != nil || got != "Renta" {
		t.Fatalf("ValidateName = %q, %v", got, err)
	}
	if _, err := recurring.ValidateName("   "); !errors.Is(err, recurring.ErrInvalidName) {
		t.Fatalf("nombre vacio: %v", err)
	}
	if _, err := recurring.ValidateName(strings.Repeat("a", recurring.MaxNameRunes+1)); !errors.Is(err, recurring.ErrInvalidName) {
		t.Fatalf("nombre largo: %v", err)
	}
	if err := recurring.ValidateAmount(0); !errors.Is(err, recurring.ErrInvalidAmount) {
		t.Fatalf("importe cero: %v", err)
	}
	if err := recurring.ValidateAmount(recurring.MaxAmountCents + 1); !errors.Is(err, recurring.ErrInvalidAmount) {
		t.Fatalf("importe sobre maximo: %v", err)
	}
	if err := recurring.ValidateAmount(recurring.MaxAmountCents); err != nil {
		t.Fatalf("importe maximo valido: %v", err)
	}
}

func TestRecurringParseDate(t *testing.T) {
	for _, raw := range []string{"2026-1-01", "2026-13-01", "2026-02-30", "no-fecha"} {
		if _, err := recurring.ParseDate(raw); !errors.Is(err, recurring.ErrInvalidDate) {
			t.Errorf("ParseDate(%q): se esperaba ErrInvalidDate, got %v", raw, err)
		}
	}
	got, err := recurring.ParseDate(" 2026-02-28 ")
	if err != nil {
		t.Fatalf("ParseDate valida: %v", err)
	}
	if got.Hour() != 0 || got.Minute() != 0 || got.Location() != time.UTC {
		t.Fatalf("fecha no normalizada: %v", got)
	}
	if recurring.FormatDate(got) != "2026-02-28" {
		t.Fatalf("FormatDate = %q", recurring.FormatDate(got))
	}
}

func TestRecurringPeriodsMonths(t *testing.T) {
	casos := map[identity.Frequency]int{
		identity.FrequencyMonthly:    1,
		identity.FrequencyBimonthly:  2,
		identity.FrequencyQuarterly:  3,
		identity.FrequencySemiannual: 6,
		identity.FrequencyAnnual:     12,
	}
	for f, esperado := range casos {
		got, err := recurring.PeriodsMonths(f)
		if err != nil || got != esperado {
			t.Errorf("PeriodsMonths(%q) = %d, %v", f, got, err)
		}
	}
	if _, err := recurring.PeriodsMonths(identity.FrequencyWeekly); !errors.Is(err, recurring.ErrInvalidFrequency) {
		t.Fatalf("semanal no es mensual: %v", err)
	}
}

func TestRecurringAddPeriods(t *testing.T) {
	if _, err := recurring.AddPeriods(time.Now(), identity.FrequencyMonthly, -1); !errors.Is(err, recurring.ErrInvalidDate) {
		t.Fatalf("periodos negativos: %v", err)
	}
	base := time.Date(2026, 1, 31, 18, 30, 0, 0, time.UTC)
	casos := []struct {
		freq     identity.Frequency
		periodos int
		esperado string
	}{
		{identity.FrequencyWeekly, 1, "2026-02-07"},
		{identity.FrequencyFortnightly, 1, "2026-02-14"},
		{identity.FrequencyMonthly, 1, "2026-02-28"},
		{identity.FrequencyQuarterly, 1, "2026-04-30"},
		{identity.FrequencyAnnual, 1, "2027-01-31"},
	}
	for _, c := range casos {
		got, err := recurring.AddPeriods(base, c.freq, c.periodos)
		if err != nil {
			t.Fatalf("AddPeriods(%q): %v", c.freq, err)
		}
		if recurring.FormatDate(got) != c.esperado {
			t.Errorf("AddPeriods(%q) = %s, want %s", c.freq, recurring.FormatDate(got), c.esperado)
		}
	}
	if _, err := recurring.AddPeriods(base, identity.Frequency("daily"), 1); !errors.Is(err, recurring.ErrInvalidFrequency) {
		t.Fatalf("frecuencia no soportada: %v", err)
	}
	bisiesto := time.Date(2024, 2, 29, 0, 0, 0, 0, time.UTC)
	got, err := recurring.AddPeriods(bisiesto, identity.FrequencyAnnual, 1)
	if err != nil || recurring.FormatDate(got) != "2025-02-28" {
		t.Fatalf("29 feb + 1 año = %v, %v", recurring.FormatDate(got), err)
	}
}

func TestRecurringValidateSchedule(t *testing.T) {
	inicio := recurring.DateOnly(time.Date(2026, 1, 31, 0, 0, 0, 0, time.UTC))
	if err := recurring.ValidateSchedule(inicio, inicio.AddDate(0, 0, -1), identity.FrequencyMonthly); !errors.Is(err, recurring.ErrIncoherentSchedule) {
		t.Fatalf("fecha anterior: %v", err)
	}
	if err := recurring.ValidateSchedule(inicio, inicio.AddDate(0, 0, 14), identity.FrequencyWeekly); err != nil {
		t.Fatalf("semanal multiple: %v", err)
	}
	if err := recurring.ValidateSchedule(inicio, inicio.AddDate(0, 0, 10), identity.FrequencyWeekly); !errors.Is(err, recurring.ErrIncoherentSchedule) {
		t.Fatalf("semanal no multiple: %v", err)
	}
	if err := recurring.ValidateSchedule(inicio, inicio.AddDate(0, 0, 14), identity.FrequencyFortnightly); err != nil {
		t.Fatalf("quincenal: %v", err)
	}
	febrero := time.Date(2026, 2, 28, 0, 0, 0, 0, time.UTC)
	if err := recurring.ValidateSchedule(inicio, febrero, identity.FrequencyMonthly); err != nil {
		t.Fatalf("mensual con recorte: %v", err)
	}
	if err := recurring.ValidateSchedule(inicio, time.Date(2026, 3, 1, 0, 0, 0, 0, time.UTC), identity.FrequencyMonthly); !errors.Is(err, recurring.ErrIncoherentSchedule) {
		t.Fatalf("mensual fuera de cadencia: %v", err)
	}
	if err := recurring.ValidateSchedule(inicio, febrero, identity.Frequency("daily")); !errors.Is(err, recurring.ErrInvalidFrequency) {
		t.Fatalf("frecuencia invalida: %v", err)
	}
}

func TestRecurringValidateDueDay(t *testing.T) {
	next := time.Date(2026, 2, 28, 0, 0, 0, 0, time.UTC)
	if err := recurring.ValidateDueDay(nil, identity.FrequencyMonthly, next); err != nil {
		t.Fatalf("nil: %v", err)
	}
	cero, veintinueve := 0, 29
	if err := recurring.ValidateDueDay(&cero, identity.FrequencyMonthly, next); !errors.Is(err, recurring.ErrInvalidDueDay) {
		t.Fatalf("dia 0: %v", err)
	}
	if err := recurring.ValidateDueDay(&veintinueve, identity.FrequencyMonthly, next); !errors.Is(err, recurring.ErrInvalidDueDay) {
		t.Fatalf("dia 29: %v", err)
	}
	cinco := 5
	if err := recurring.ValidateDueDay(&cinco, identity.FrequencyWeekly, next); !errors.Is(err, recurring.ErrInvalidDueDay) {
		t.Fatalf("semanal con dueDay: %v", err)
	}
	veintiocho := 28
	if err := recurring.ValidateDueDay(&veintiocho, identity.FrequencyMonthly, next); err != nil {
		t.Fatalf("coincidente: %v", err)
	}
	veintisiete := 27
	if err := recurring.ValidateDueDay(&veintisiete, identity.FrequencyMonthly, next); !errors.Is(err, recurring.ErrIncoherentSchedule) {
		t.Fatalf("no coincidente: %v", err)
	}
}

func TestRecurringValidateTypeChange(t *testing.T) {
	if err := recurring.ValidateTypeChange("income", " income "); err != nil {
		t.Fatalf("mismo tipo: %v", err)
	}
	if err := recurring.ValidateTypeChange("income", "expense"); !errors.Is(err, recurring.ErrTypeImmutable) {
		t.Fatalf("tipo distinto: %v", err)
	}
}

func TestRecurringNextOccurrence(t *testing.T) {
	inicio := time.Date(2026, 1, 31, 0, 0, 0, 0, time.UTC)
	got, err := recurring.NextOccurrenceOnOrAfter(inicio, identity.FrequencyMonthly, time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC))
	if err != nil || recurring.FormatDate(got) != "2026-01-31" {
		t.Fatalf("today <= start: %v, %v", recurring.FormatDate(got), err)
	}
	got, err = recurring.NextOccurrenceOnOrAfter(inicio, identity.FrequencyMonthly, time.Date(2026, 3, 1, 0, 0, 0, 0, time.UTC))
	if err != nil || recurring.FormatDate(got) != "2026-03-31" {
		t.Fatalf("mensual: %v, %v", recurring.FormatDate(got), err)
	}
	semanal := time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC)
	got, err = recurring.NextOccurrenceOnOrAfter(semanal, identity.FrequencyWeekly, time.Date(2026, 1, 10, 0, 0, 0, 0, time.UTC))
	if err != nil || recurring.FormatDate(got) != "2026-01-15" {
		t.Fatalf("semanal: %v, %v", recurring.FormatDate(got), err)
	}
	got, err = recurring.NextOccurrenceOnOrAfter(semanal, identity.FrequencyFortnightly, time.Date(2026, 1, 20, 0, 0, 0, 0, time.UTC))
	if err != nil || recurring.FormatDate(got) != "2026-01-29" {
		t.Fatalf("quincenal: %v, %v", recurring.FormatDate(got), err)
	}
	if _, err := recurring.NextOccurrenceOnOrAfter(inicio, identity.Frequency("daily"), time.Date(2026, 3, 1, 0, 0, 0, 0, time.UTC)); !errors.Is(err, recurring.ErrInvalidFrequency) {
		t.Fatalf("frecuencia invalida: %v", err)
	}
}
