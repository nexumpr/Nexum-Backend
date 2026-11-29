package domain_test

import (
	"errors"
	"strings"
	"testing"
	"time"

	"github.com/nexumpr/Nexum-Backend/internal/domain/goal"
	"github.com/nexumpr/Nexum-Backend/internal/domain/money"
)

func metaValida(t *testing.T) goal.Goal {
	t.Helper()
	g, err := goal.New(
		"user-1", "goal-1", "Viaje",
		100_000, 25_000,
		time.Date(2027, 1, 31, 0, 0, 0, 0, time.UTC),
		time.Date(2026, 11, 29, 12, 0, 0, 0, time.UTC),
	)
	if err != nil {
		t.Fatalf("meta valida: %v", err)
	}
	return g
}

func mxn(v int64) money.Money { return money.MustNew(v, "MXN") }

func TestGoalStatusTransitions(t *testing.T) {
	casos := []struct {
		from, to goal.Status
		ok       bool
	}{
		{goal.StatusActive, goal.StatusActive, true},
		{goal.StatusActive, goal.StatusAchieved, true},
		{goal.StatusActive, goal.StatusArchived, true},
		{goal.StatusAchieved, goal.StatusAchieved, true},
		{goal.StatusAchieved, goal.StatusActive, true},
		{goal.StatusAchieved, goal.StatusArchived, true},
		{goal.StatusArchived, goal.StatusArchived, true},
		{goal.StatusArchived, goal.StatusActive, true},
		{goal.StatusArchived, goal.StatusAchieved, false},
		{goal.Status("desconocido"), goal.StatusActive, false},
		{goal.Status(""), goal.StatusArchived, false},
	}
	for _, c := range casos {
		if got := c.from.CanTransitionTo(c.to); got != c.ok {
			t.Errorf("%q -> %q: got %v, want %v", c.from, c.to, got, c.ok)
		}
	}
}

func TestGoalParseStatus(t *testing.T) {
	for _, raw := range []string{"active", " achieved ", "archived"} {
		if _, err := goal.ParseStatus(raw); err != nil {
			t.Errorf("ParseStatus(%q): %v", raw, err)
		}
	}
	for _, raw := range []string{"", "ACTIVE", "borrada"} {
		if _, err := goal.ParseStatus(raw); !errors.Is(err, goal.ErrStatusInvalid) {
			t.Errorf("ParseStatus(%q): se esperaba ErrStatusInvalid, got %v", raw, err)
		}
	}
	if goal.StatusActive.String() != "active" {
		t.Fatalf("String() = %q", goal.StatusActive.String())
	}
}

func TestGoalNormalizeName(t *testing.T) {
	if got, err := goal.NormalizeName("  Viaje  "); err != nil || got != "Viaje" {
		t.Fatalf("NormalizeName = %q, %v", got, err)
	}
	if _, err := goal.NormalizeName("   "); !errors.Is(err, goal.ErrNameInvalid) {
		t.Fatalf("nombre vacio: %v", err)
	}
	if _, err := goal.NormalizeName(strings.Repeat("a", goal.NameMaxRunes)); err != nil {
		t.Fatalf("120 runas debe aceptarse: %v", err)
	}
	if _, err := goal.NormalizeName(strings.Repeat("a", goal.NameMaxRunes+1)); !errors.Is(err, goal.ErrNameInvalid) {
		t.Fatalf("121 runas debe rechazarse: %v", err)
	}
}

func TestGoalValidateTargetDate(t *testing.T) {
	if err := goal.ValidateTargetDate(time.Time{}); !errors.Is(err, goal.ErrTargetDateInvalid) {
		t.Fatalf("fecha cero: %v", err)
	}
	if err := goal.ValidateTargetDate(time.Date(0, 1, 1, 0, 0, 0, 0, time.UTC)); !errors.Is(err, goal.ErrTargetDateInvalid) {
		t.Fatalf("año cero: %v", err)
	}
	if err := goal.ValidateTargetDate(time.Date(2027, 1, 1, 0, 0, 0, 0, time.UTC)); err != nil {
		t.Fatalf("fecha valida: %v", err)
	}
}

func TestGoalValidateRechazaFilasIncoherentes(t *testing.T) {
	casos := []struct {
		nombre string
		mutar  func(goal.Goal) goal.Goal
	}{
		{"id vacio", func(g goal.Goal) goal.Goal { g.ID = " "; return g }},
		{"usuario vacio", func(g goal.Goal) goal.Goal { g.UserID = ""; return g }},
		{"nombre invalido", func(g goal.Goal) goal.Goal { g.Name = "   "; return g }},
		{"objetivo negativo", func(g goal.Goal) goal.Goal { g.TargetAmount = mxn(-1); return g }},
		{"objetivo cero", func(g goal.Goal) goal.Goal { g.TargetAmount = mxn(0); return g }},
		{"objetivo sobre maximo", func(g goal.Goal) goal.Goal {
			g.TargetAmount = mxn(goal.MaxAmountCents + 1)
			return g
		}},
		{"divisa objetivo", func(g goal.Goal) goal.Goal { g.TargetAmount = money.MustNew(100_000, "USD"); return g }},
		{"divisa ahorrado", func(g goal.Goal) goal.Goal { g.SavedAmount = money.MustNew(0, "USD"); return g }},
		{"divisa apertura", func(g goal.Goal) goal.Goal { g.OpeningSaved = money.MustNew(0, "USD"); return g }},
		{"apertura mayor que ahorrado", func(g goal.Goal) goal.Goal { g.OpeningSaved = mxn(30_000); return g }},
		{"estado invalido", func(g goal.Goal) goal.Goal { g.Status = goal.Status("borrada"); return g }},
		{"aportaciones negativas", func(g goal.Goal) goal.Goal { g.ActiveContributions = -1; return g }},
		{"tombstone activo", func(g goal.Goal) goal.Goal { g.Deleted = true; return g }},
		{"fecha cero", func(g goal.Goal) goal.Goal { g.TargetDate = time.Time{}; return g }},
		{"version cero", func(g goal.Goal) goal.Goal { g.Version = 0; return g }},
		{"creacion cero", func(g goal.Goal) goal.Goal { g.CreatedAt = time.Time{}; return g }},
	}
	for _, c := range casos {
		t.Run(c.nombre, func(t *testing.T) {
			if err := c.mutar(metaValida(t)).Validate(); !errors.Is(err, goal.ErrInconsistent) {
				t.Fatalf("se esperaba ErrInconsistent, got %v", err)
			}
		})
	}
}

func TestGoalNewErrores(t *testing.T) {
	fecha := time.Date(2027, 1, 31, 0, 0, 0, 0, time.UTC)
	ahora := time.Date(2026, 11, 29, 12, 0, 0, 0, time.UTC)
	casos := []struct {
		nombre               string
		userID, goalID, name string
		target, opening      int64
		targetDate, now      time.Time
		esperado             error
	}{
		{"usuario vacio", " ", "g", "Viaje", 100, 0, fecha, ahora, goal.ErrInconsistent},
		{"meta vacia", "u", "", "Viaje", 100, 0, fecha, ahora, goal.ErrInconsistent},
		{"nombre vacio", "u", "g", "  ", 100, 0, fecha, ahora, goal.ErrNameInvalid},
		{"objetivo cero", "u", "g", "Viaje", 0, 0, fecha, ahora, goal.ErrTargetNotPositive},
		{"objetivo sobre maximo", "u", "g", "Viaje", goal.MaxAmountCents + 1, 0, fecha, ahora, goal.ErrAmountOutOfRange},
		{"apertura negativa", "u", "g", "Viaje", 100, -1, fecha, ahora, goal.ErrOpeningOutOfRange},
		{"apertura sobre objetivo", "u", "g", "Viaje", 100, 101, fecha, ahora, goal.ErrOpeningOutOfRange},
		{"fecha invalida", "u", "g", "Viaje", 100, 0, time.Time{}, ahora, goal.ErrTargetDateInvalid},
	}
	for _, c := range casos {
		t.Run(c.nombre, func(t *testing.T) {
			if _, err := goal.New(c.userID, c.goalID, c.name, c.target, c.opening, c.targetDate, c.now); !errors.Is(err, c.esperado) {
				t.Fatalf("se esperaba %v, got %v", c.esperado, err)
			}
		})
	}
}

func TestGoalNewNormalizaYValida(t *testing.T) {
	g, err := goal.New(" u ", " g ", " Viaje ", 1_000, 250,
		time.Date(2027, 1, 31, 23, 0, 0, 0, time.UTC),
		time.Date(2026, 11, 29, 12, 0, 0, 0, time.UTC))
	if err != nil {
		t.Fatalf("New: %v", err)
	}
	if g.ID != "g" || g.UserID != "u" || g.Name != "Viaje" {
		t.Fatalf("normalizacion inesperada: %+v", g)
	}
	if g.SavedAmount.Amount() != 250 || g.OpeningSaved.Amount() != 250 {
		t.Fatalf("saved/opening inesperados: %d/%d", g.SavedAmount.Amount(), g.OpeningSaved.Amount())
	}
	if g.Status != goal.StatusActive || g.Version != 1 || g.CreatedAt.IsZero() {
		t.Fatalf("estado/version inesperados: %+v", g)
	}
	if g.FormatTargetDate() != "2027-01-31" {
		t.Fatalf("FormatTargetDate = %q", g.FormatTargetDate())
	}
	if err := g.Validate(); err != nil {
		t.Fatalf("Validate: %v", err)
	}
}

func TestGoalPatch(t *testing.T) {
	ahora := time.Date(2026, 11, 29, 12, 0, 0, 0, time.UTC)
	if !(goal.Patch{}).Empty() {
		t.Fatal("Patch vacio deberia ser Empty")
	}
	if _, err := (goal.Patch{}).Apply(metaValida(t), ahora); !errors.Is(err, goal.ErrEmptyPatch) {
		t.Fatalf("patch vacio: %v", err)
	}
	corrupta := metaValida(t)
	corrupta.Version = 0
	nombre := "Nuevo"
	if _, err := (goal.Patch{Name: &nombre}).Apply(corrupta, ahora); !errors.Is(err, goal.ErrInconsistent) {
		t.Fatalf("meta corrupta: %v", err)
	}

	actual := metaValida(t)
	nuevoNombre := "  Nuevo nombre  "
	objetivo := int64(120_000)
	fecha := time.Date(2027, 6, 30, 0, 0, 0, 0, time.UTC)
	estado := goal.StatusAchieved
	out, err := (goal.Patch{Name: &nuevoNombre, TargetCents: &objetivo, TargetDate: &fecha, Status: &estado}).Apply(actual, ahora)
	if err != nil {
		t.Fatalf("Apply valido: %v", err)
	}
	if out.Name != "Nuevo nombre" || out.TargetAmount.Amount() != objetivo || out.Status != goal.StatusAchieved {
		t.Fatalf("patch no aplicado: %+v", out)
	}
	if out.Version != actual.Version+1 || !out.UpdatedAt.Equal(ahora) {
		t.Fatalf("version/updatedAt: %d %v", out.Version, out.UpdatedAt)
	}

	casos := []struct {
		nombre   string
		patch    goal.Patch
		esperado error
	}{
		{"nombre invalido", goal.Patch{Name: strPtr("  ")}, goal.ErrNameInvalid},
		{"objetivo cero", goal.Patch{TargetCents: i64Ptr(0)}, goal.ErrTargetNotPositive},
		{"objetivo sobre maximo", goal.Patch{TargetCents: i64Ptr(goal.MaxAmountCents + 1)}, goal.ErrAmountOutOfRange},
		{"objetivo bajo ahorrado", goal.Patch{TargetCents: i64Ptr(10_000)}, goal.ErrTargetBelowSaved},
		{"fecha cero", goal.Patch{TargetDate: &time.Time{}}, goal.ErrTargetDateInvalid},
		{"estado invalido", goal.Patch{Status: statusPtr(goal.Status("borrada"))}, goal.ErrStatusInvalid},
	}
	for _, c := range casos {
		t.Run(c.nombre, func(t *testing.T) {
			if _, err := c.patch.Apply(metaValida(t), ahora); !errors.Is(err, c.esperado) {
				t.Fatalf("se esperaba %v, got %v", c.esperado, err)
			}
		})
	}

	archivada := metaValida(t)
	archivada.Status = goal.StatusArchived
	if _, err := (goal.Patch{Status: statusPtr(goal.StatusAchieved)}).Apply(archivada, ahora); !errors.Is(err, goal.ErrTransitionInvalid) {
		t.Fatalf("archived -> achieved: %v", err)
	}
}

func strPtr(s string) *string              { return &s }
func i64Ptr(v int64) *int64                { return &v }
func statusPtr(s goal.Status) *goal.Status { return &s }
