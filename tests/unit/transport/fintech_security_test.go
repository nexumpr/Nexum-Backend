package transport_test

// Matriz de seguridad y fintech a nivel HTTP para E026, E048, E049, E050, E051 y E005.
//
// Qué es real aquí:
//   - Handlers de producción (`internal/transport/http`) sin sustituir.
//   - Middleware real de autenticación + autorización de sesión.
//   - Servicios de aplicación reales (financialsummary, budgetset, budgetusage, dashboard,
//     identity) con reloj determinista.
//   - Proyecciones de contrato (Wire) y traducción de centinelas a códigos HTTP.
//
// Qué NO es real: el almacén es un doble con estado por usuario que reproduce las reglas
// documentadas de los adaptadores DynamoDB (partición `USER#<sub>`, sin Scan, CAS por versión).
// No hay red, AWS, Redis ni cuentas reales. La verificación cloud sigue siendo NOT_RUN.
//
// Cobertura añadida respecto a las suites existentes:
//   - BOLA/IDOR: A nunca observa ni modifica datos de B en agregados, presupuestos y uso.
//   - Cursor de paginación ligado al titular y a los filtros (no transferible).
//   - E005: respuesta indistinguible exista o no la cuenta (202 con el mismo esquema).
//   - Sesión revocada y fallo del autorizador de sesión (401/503) sin tocar el almacén.
//   - Dependencia caída: 503 fail-closed y cero escrituras.
//   - Precisión monetaria: centavos int64 exactos, sin float en el borde HTTP.
//   - No doble contabilización del ahorro vinculado a una aportación.
//   - Ausencia de datos sensibles en respuestas y logs.

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"log/slog"
	"math"
	"net/http"
	"net/http/httptest"
	"regexp"
	"sort"
	"strings"
	"sync"
	"testing"
	"time"

	appBudget "github.com/nexumpr/Nexum-Backend/internal/application/budgetset"
	appUsage "github.com/nexumpr/Nexum-Backend/internal/application/budgetusage"
	appContrib "github.com/nexumpr/Nexum-Backend/internal/application/contributions"
	appDashboard "github.com/nexumpr/Nexum-Backend/internal/application/dashboard"
	appSummary "github.com/nexumpr/Nexum-Backend/internal/application/financialsummary"
	appIdentity "github.com/nexumpr/Nexum-Backend/internal/application/identity"
	appMovements "github.com/nexumpr/Nexum-Backend/internal/application/movements"
	"github.com/nexumpr/Nexum-Backend/internal/ports"
	internalhttp "github.com/nexumpr/Nexum-Backend/internal/transport/http"
)

const (
	finPeriodo       = "2026-11"
	finPeriodoFuturo = "2026-12"
	finClaveCursor   = "0123456789abcdef0123456789abcdef"
)

var finAhora = time.Date(2026, 11, 19, 12, 0, 0, 0, time.UTC)

// ---------------------------------------------------------------------------------------------
// Almacén con estado por titular
// ---------------------------------------------------------------------------------------------

type finLedger struct {
	mu                sync.Mutex
	zonas             map[string]string
	movimientos       map[string][]appMovements.Movement
	aportaciones      map[string][]appContrib.Contribution
	presupuestos      map[string]map[string]*appBudget.Set
	metas             map[string][]appDashboard.GoalRow
	fallo             error // dependencia no disponible: se traduce al centinela de cada servicio
	falloCrudo        error // error sin clasificar: el transporte no debe filtrar su texto
	falloEscritura    error
	lecturas          int
	intentosEscritura int
	escrituras        int
}

func nuevoFinLedger() *finLedger {
	return &finLedger{
		zonas:        map[string]string{},
		movimientos:  map[string][]appMovements.Movement{},
		aportaciones: map[string][]appContrib.Contribution{},
		presupuestos: map[string]map[string]*appBudget.Set{},
		metas:        map[string][]appDashboard.GoalRow{},
	}
}

func (l *finLedger) sembrarMovimiento(userID string, m appMovements.Movement) {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.movimientos[userID] = append(l.movimientos[userID], m)
}

func (l *finLedger) sembrarAportacion(userID string, c appContrib.Contribution) {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.aportaciones[userID] = append(l.aportaciones[userID], c)
}

func (l *finLedger) sembrarPresupuesto(userID, period string, version int64, items []appBudget.Budget) {
	l.mu.Lock()
	defer l.mu.Unlock()
	if l.presupuestos[userID] == nil {
		l.presupuestos[userID] = map[string]*appBudget.Set{}
	}
	l.presupuestos[userID][period] = &appBudget.Set{
		Period: period, Currency: "MXN", Version: version,
		Items: append([]appBudget.Budget(nil), items...), UpdatedAt: finAhora,
	}
}

func (l *finLedger) sembrarMeta(userID string, fila appDashboard.GoalRow) {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.metas[userID] = append(l.metas[userID], fila)
}

func (l *finLedger) leerPrevision(userID, period string) (*appBudget.Set, bool) {
	l.mu.Lock()
	defer l.mu.Unlock()
	set, ok := l.presupuestos[userID][period]
	if !ok {
		return nil, false
	}
	return copiarPrevision(*set), true
}

func (l *finLedger) contarEscrituras() (intentos, aplicadas int) {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.intentosEscritura, l.escrituras
}

func (l *finLedger) contarLecturas() int {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.lecturas
}

func copiarPrevision(s appBudget.Set) *appBudget.Set {
	copia := s
	copia.Items = append([]appBudget.Budget(nil), s.Items...)
	return &copia
}

func (l *finLedger) lectura() error {
	l.lecturas++
	if l.falloCrudo != nil {
		return l.falloCrudo
	}
	return l.fallo
}

func (l *finLedger) LoadTimezone(_ context.Context, userID string) (string, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.lecturas++
	if zona := strings.TrimSpace(l.zonas[userID]); zona != "" {
		return zona, nil
	}
	return "UTC", nil
}

// finUsageStore adapta el libro a `budgetusage.Store`. El adaptador real traduce el error de
// `BudgetSetStore.LoadSet` al centinela de budgetusage; el doble hace lo mismo para que el
// handler reciba el error que espera.
type finUsageStore struct{ libro *finLedger }

func (u finUsageStore) LoadTimezone(ctx context.Context, userID string) (string, error) {
	return u.libro.LoadTimezone(ctx, userID)
}

func (u finUsageStore) LoadSet(ctx context.Context, userID, period string) (*appBudget.Set, error) {
	set, err := u.libro.LoadSet(ctx, userID, period)
	switch {
	case err == nil:
		return set, nil
	case errors.Is(err, appBudget.ErrUnavailable):
		return nil, appUsage.ErrUnavailable
	case errors.Is(err, appBudget.ErrInconsistent):
		return nil, appUsage.ErrInconsistent
	default:
		return nil, err
	}
}

func (u finUsageStore) AggregateExpenses(ctx context.Context, userID string, from, to time.Time) (map[string]int64, error) {
	return u.libro.AggregateExpenses(ctx, userID, from, to)
}

func finSumar(a, b int64) (int64, bool) {
	if b > 0 && a > math.MaxInt64-b {
		return 0, false
	}
	if b < 0 && a < math.MinInt64-b {
		return 0, false
	}
	return a + b, true
}

// AggregateMovements reproduce la regla de E026: el movimiento `saving` vinculado a una
// aportación no se suma por separado.
func (l *finLedger) AggregateMovements(_ context.Context, userID string, from, to time.Time) (appSummary.MovementTotals, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	if err := l.lectura(); err != nil {
		if l.fallo != nil {
			return appSummary.MovementTotals{}, appSummary.ErrUnavailable
		}
		return appSummary.MovementTotals{}, err
	}
	var total appSummary.MovementTotals
	for _, m := range l.movimientos[userID] {
		if m.OccurredAt.Before(from) || !m.OccurredAt.Before(to) {
			continue
		}
		if m.AmountCents < 0 {
			return appSummary.MovementTotals{}, appSummary.ErrInconsistent
		}
		switch m.Type {
		case appMovements.TypeIncome:
			suma, ok := finSumar(total.IncomeCents, m.AmountCents)
			if !ok {
				return appSummary.MovementTotals{}, appSummary.ErrOverflow
			}
			total.IncomeCents = suma
		case appMovements.TypeExpense:
			suma, ok := finSumar(total.ExpensesCents, m.AmountCents)
			if !ok {
				return appSummary.MovementTotals{}, appSummary.ErrOverflow
			}
			total.ExpensesCents = suma
		case appMovements.TypeSaving:
			if strings.TrimSpace(m.ContributionID) != "" {
				continue
			}
			suma, ok := finSumar(total.IndependentSavingsCents, m.AmountCents)
			if !ok {
				return appSummary.MovementTotals{}, appSummary.ErrOverflow
			}
			total.IndependentSavingsCents = suma
		default:
			return appSummary.MovementTotals{}, appSummary.ErrInconsistent
		}
	}
	return total, nil
}

func (l *finLedger) AggregateContributions(_ context.Context, userID string, from, to time.Time) (appSummary.ContributionTotals, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	if err := l.lectura(); err != nil {
		if l.fallo != nil {
			return appSummary.ContributionTotals{}, appSummary.ErrUnavailable
		}
		return appSummary.ContributionTotals{}, err
	}
	var total appSummary.ContributionTotals
	for _, c := range l.aportaciones[userID] {
		if c.OccurredAt.Before(from) || !c.OccurredAt.Before(to) {
			continue
		}
		if c.AmountCents < 0 {
			return appSummary.ContributionTotals{}, appSummary.ErrInconsistent
		}
		switch c.Status {
		case appContrib.StatusActive:
			suma, ok := finSumar(total.ActiveSavingsCents, c.AmountCents)
			if !ok {
				return appSummary.ContributionTotals{}, appSummary.ErrOverflow
			}
			total.ActiveSavingsCents = suma
		case appContrib.StatusReversed:
			// Una aportación revertida no cuenta como ahorro activo.
		default:
			return appSummary.ContributionTotals{}, appSummary.ErrInconsistent
		}
	}
	return total, nil
}

func (l *finLedger) LoadSet(_ context.Context, userID, period string) (*appBudget.Set, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	if err := l.lectura(); err != nil {
		if l.fallo != nil {
			return nil, appBudget.ErrUnavailable
		}
		return nil, err
	}
	set, ok := l.presupuestos[userID][period]
	if !ok {
		return nil, nil
	}
	return copiarPrevision(*set), nil
}

func (l *finLedger) ListAllSets(_ context.Context, userID string) ([]appBudget.Set, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	if err := l.lectura(); err != nil {
		if l.fallo != nil {
			return nil, appBudget.ErrUnavailable
		}
		return nil, err
	}
	salida := make([]appBudget.Set, 0, len(l.presupuestos[userID]))
	for _, set := range l.presupuestos[userID] {
		salida = append(salida, *copiarPrevision(*set))
	}
	sort.Slice(salida, func(i, j int) bool { return salida[i].Period < salida[j].Period })
	return salida, nil
}

func (l *finLedger) ReplaceSet(_ context.Context, userID string, set *appBudget.Set, expectedVersion int64) error {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.intentosEscritura++
	if l.falloEscritura != nil {
		if errors.Is(l.falloEscritura, appBudget.ErrUnavailable) {
			return appBudget.ErrUnavailable
		}
		return l.falloEscritura
	}
	if l.fallo != nil {
		return appBudget.ErrUnavailable
	}
	if set == nil {
		return appBudget.ErrUnavailable
	}
	if l.presupuestos[userID] == nil {
		l.presupuestos[userID] = map[string]*appBudget.Set{}
	}
	actual, existe := l.presupuestos[userID][set.Period]
	if expectedVersion == 0 {
		if existe {
			return appBudget.ErrVersionConflict
		}
	} else if !existe || actual.Version != expectedVersion {
		return appBudget.ErrVersionConflict
	}
	l.presupuestos[userID][set.Period] = copiarPrevision(*set)
	l.escrituras++
	return nil
}

func (l *finLedger) AggregateExpenses(_ context.Context, userID string, from, to time.Time) (map[string]int64, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	if err := l.lectura(); err != nil {
		if l.fallo != nil {
			return nil, appUsage.ErrUnavailable
		}
		return nil, err
	}
	gastos := map[string]int64{}
	for _, m := range l.movimientos[userID] {
		if m.Type != appMovements.TypeExpense {
			continue
		}
		if m.OccurredAt.Before(from) || !m.OccurredAt.Before(to) {
			continue
		}
		if m.AmountCents < 0 || strings.TrimSpace(m.CategoryID) == "" {
			return nil, appUsage.ErrInconsistent
		}
		suma, ok := appUsage.SumarCentavos(gastos[m.CategoryID], m.AmountCents)
		if !ok {
			return nil, appUsage.ErrOverflow
		}
		gastos[m.CategoryID] = suma
	}
	return gastos, nil
}

func (l *finLedger) ListActiveGoals(_ context.Context, userID string, limit int) ([]appDashboard.GoalRow, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	if err := l.lectura(); err != nil {
		if l.fallo != nil {
			return nil, appDashboard.ErrUnavailable
		}
		return nil, err
	}
	salida := make([]appDashboard.GoalRow, 0, len(l.metas[userID]))
	for _, fila := range l.metas[userID] {
		if fila.Status != "active" {
			continue
		}
		salida = append(salida, fila)
	}
	sort.Slice(salida, func(i, j int) bool { return salida[i].ID < salida[j].ID })
	if limit > 0 && len(salida) > limit {
		salida = salida[:limit]
	}
	return salida, nil
}

func (l *finLedger) ListLatestMovements(_ context.Context, userID string, limit int) ([]appMovements.Movement, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	if err := l.lectura(); err != nil {
		if l.fallo != nil {
			return nil, appDashboard.ErrUnavailable
		}
		return nil, err
	}
	salida := make([]appMovements.Movement, 0, len(l.movimientos[userID]))
	for _, m := range l.movimientos[userID] {
		if m.Deleted {
			continue
		}
		salida = append(salida, m)
	}
	sort.Slice(salida, func(i, j int) bool {
		if !salida[i].OccurredAt.Equal(salida[j].OccurredAt) {
			return salida[i].OccurredAt.After(salida[j].OccurredAt)
		}
		return salida[i].ID > salida[j].ID
	})
	if limit > 0 && len(salida) > limit {
		salida = salida[:limit]
	}
	return salida, nil
}

// ---------------------------------------------------------------------------------------------
// Composición de handlers reales
// ---------------------------------------------------------------------------------------------

type finEntorno struct {
	libro     *finLedger
	sesiones  *e004Sesiones
	tokens    *e004Tokens
	logs      *bytes.Buffer
	resumen   *internalhttp.FinancialSummaryHandler
	presupGet *internalhttp.BudgetsListHandler
	presupPut *internalhttp.BudgetsReplaceHandler
	uso       *internalhttp.BudgetUsageHandler
	tablero   *internalhttp.DashboardHandler
}

func nuevoFinEntorno(t *testing.T) *finEntorno {
	t.Helper()
	libro := nuevoFinLedger()
	libro.zonas[e004HTTPUsuario] = "UTC"
	libro.zonas[e004HTTPOtroUser] = "UTC"
	reloj := func() time.Time { return finAhora }
	resumenSvc := appSummary.NewService(libro).WithClock(reloj)
	presupuestoSvc := appBudget.NewService(libro).
		WithCursorKey([]byte(finClaveCursor)).
		WithClock(reloj)
	usoSvc := appUsage.NewService(finUsageStore{libro: libro}).WithClock(reloj)
	tableroSvc := appDashboard.NewService(resumenSvc, libro)
	tokens := e004TokensValidos()
	sesiones := newE004Sesiones()
	buffer := &bytes.Buffer{}
	logger := slog.New(slog.NewJSONHandler(buffer, nil))
	return &finEntorno{
		libro:     libro,
		sesiones:  sesiones,
		tokens:    tokens,
		logs:      buffer,
		resumen:   internalhttp.NewFinancialSummaryHandler(resumenSvc, tokens, sesiones, nil, logger),
		presupGet: internalhttp.NewBudgetsListHandler(presupuestoSvc, tokens, sesiones, nil, logger),
		presupPut: internalhttp.NewBudgetsReplaceHandler(presupuestoSvc, tokens, sesiones, nil, logger),
		uso:       internalhttp.NewBudgetUsageHandler(usoSvc, tokens, sesiones, nil, logger),
		tablero:   internalhttp.NewDashboardHandler(tableroSvc, tokens, sesiones, nil, logger),
	}
}

func finEjecutar(t *testing.T, h http.Handler, metodo, ruta, token, cuerpo string, extras map[string]string) *httptest.ResponseRecorder {
	t.Helper()
	req := e004Peticion(metodo, ruta, token, cuerpo)
	for nombre, valor := range extras {
		req.Header.Set(nombre, valor)
	}
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	return rec
}

func finExigirEstado(t *testing.T, rec *httptest.ResponseRecorder, esperado int) {
	t.Helper()
	if rec.Code != esperado {
		t.Fatalf("esperado %d, obtenido %d: %s", esperado, rec.Code, rec.Body.String())
	}
}

func finDecodificar[T any](t *testing.T, rec *httptest.ResponseRecorder) T {
	t.Helper()
	var salida T
	if err := json.Unmarshal(rec.Body.Bytes(), &salida); err != nil {
		t.Fatalf("respuesta no es JSON: %v (%q)", err, rec.Body.String())
	}
	return salida
}

type finResumenWire struct {
	Period   string `json:"period"`
	Currency string `json:"currency"`
	Income   string `json:"income"`
	Expenses string `json:"expenses"`
	Savings  string `json:"savings"`
	Net      string `json:"net"`
	AsOf     string `json:"asOf"`
}

type finPresupuestoItem struct {
	CategoryID  string `json:"categoryId"`
	Period      string `json:"period"`
	LimitAmount string `json:"limitAmount"`
	Currency    string `json:"currency"`
	Version     int64  `json:"version"`
}

type finPresupuestoPagina struct {
	Items      []finPresupuestoItem `json:"items"`
	NextCursor string               `json:"nextCursor"`
}

type finUsoItem struct {
	CategoryID  string `json:"categoryId"`
	Period      string `json:"period"`
	UsedAmount  string `json:"usedAmount"`
	LimitAmount string `json:"limitAmount"`
	Currency    string `json:"currency"`
}

type finUsoPagina struct {
	Items []finUsoItem `json:"items"`
}

type finMetaItem struct {
	ID           string `json:"id"`
	Name         string `json:"name"`
	TargetAmount string `json:"targetAmount"`
	SavedAmount  string `json:"savedAmount"`
	OpeningSaved string `json:"openingSaved"`
	Status       string `json:"status"`
}

type finMovimientoItem struct {
	ID         string `json:"id"`
	Type       string `json:"type"`
	Amount     string `json:"amount"`
	CategoryID string `json:"categoryId"`
}

type finTableroWire struct {
	Period          string              `json:"period"`
	Summary         finResumenWire      `json:"summary"`
	Goals           []finMetaItem       `json:"goals"`
	LatestMovements []finMovimientoItem `json:"latestMovements"`
	AsOf            string              `json:"asOf"`
}

func finExigirImportesString(t *testing.T, cuerpo []byte, campos ...string) {
	t.Helper()
	var crudo map[string]any
	if err := json.Unmarshal(cuerpo, &crudo); err != nil {
		t.Fatalf("respuesta no es JSON: %v", err)
	}
	for _, campo := range campos {
		valor, existe := crudo[campo]
		if !existe {
			t.Fatalf("falta el campo monetario %q: %s", campo, string(cuerpo))
		}
		if _, ok := valor.(string); !ok {
			t.Fatalf("el campo monetario %q debe ser string decimal, obtenido %T", campo, valor)
		}
	}
}

func finExigirSinFugas(t *testing.T, cuerpo []byte) {
	t.Helper()
	texto := string(cuerpo)
	for _, prohibido := range []string{
		"userId", "userID", "email", "password", "Password",
		"accessToken", "refreshToken", "tokenType", "idempotencyKey",
	} {
		if strings.Contains(texto, prohibido) {
			t.Fatalf("la respuesta no debe exponer %q: %s", prohibido, texto)
		}
	}
}

// sembrarDosTitulares siembra datos claramente distinguibles para A y B.
func sembrarDosTitulares(libro *finLedger) {
	// Titular A.
	libro.sembrarMovimiento(e004HTTPUsuario, appMovements.Movement{
		ID: "mov-a-income", Type: appMovements.TypeIncome, AmountCents: 100000,
		Currency: "MXN", CategoryID: "ingreso", OccurredAt: time.Date(2026, 11, 3, 10, 0, 0, 0, time.UTC), Version: 1,
	})
	libro.sembrarMovimiento(e004HTTPUsuario, appMovements.Movement{
		ID: "mov-a-expense", Type: appMovements.TypeExpense, AmountCents: 20000,
		Currency: "MXN", CategoryID: "comida", OccurredAt: time.Date(2026, 11, 4, 10, 0, 0, 0, time.UTC), Version: 1,
	})
	libro.sembrarMovimiento(e004HTTPUsuario, appMovements.Movement{
		ID: "mov-a-saving", Type: appMovements.TypeSaving, AmountCents: 5000,
		Currency: "MXN", CategoryID: "ahorro", OccurredAt: time.Date(2026, 11, 5, 10, 0, 0, 0, time.UTC), Version: 1,
	})
	// Movimiento vinculado a una aportación: no se suma por separado.
	libro.sembrarMovimiento(e004HTTPUsuario, appMovements.Movement{
		ID: "mov-a-linked", Type: appMovements.TypeSaving, AmountCents: 3000,
		Currency: "MXN", CategoryID: "ahorro", ContributionID: "contrib-a-1",
		OccurredAt: time.Date(2026, 11, 6, 10, 0, 0, 0, time.UTC), Version: 1,
	})
	libro.sembrarAportacion(e004HTTPUsuario, appContrib.Contribution{
		ID: "contrib-a-1", UserID: e004HTTPUsuario, AmountCents: 3000, Currency: "MXN",
		Status: appContrib.StatusActive, OccurredAt: time.Date(2026, 11, 6, 10, 0, 0, 0, time.UTC), Version: 1,
	})
	libro.sembrarPresupuesto(e004HTTPUsuario, finPeriodo, 1, []appBudget.Budget{
		{CategoryID: "comida", LimitAmountCents: 50000},
		{CategoryID: "ocio", LimitAmountCents: 10000},
	})
	libro.sembrarMeta(e004HTTPUsuario, appDashboard.GoalRow{
		ID: "meta-a", Name: "Viaje-Alfa", TargetCents: 100000, SavedCents: 3000,
		OpeningCents: 0, Currency: "MXN", TargetDate: "2026-12-31", Status: "active", Version: 1,
	})

	// Titular B: importes y categorías que no se repiten.
	libro.sembrarMovimiento(e004HTTPOtroUser, appMovements.Movement{
		ID: "mov-b-income", Type: appMovements.TypeIncome, AmountCents: 999900,
		Currency: "MXN", CategoryID: "ingreso", OccurredAt: time.Date(2026, 11, 7, 10, 0, 0, 0, time.UTC), Version: 1,
	})
	libro.sembrarMovimiento(e004HTTPOtroUser, appMovements.Movement{
		ID: "mov-b-expense", Type: appMovements.TypeExpense, AmountCents: 1100,
		Currency: "MXN", CategoryID: "transporte", OccurredAt: time.Date(2026, 11, 8, 10, 0, 0, 0, time.UTC), Version: 1,
	})
	libro.sembrarPresupuesto(e004HTTPOtroUser, finPeriodo, 1, []appBudget.Budget{
		{CategoryID: "transporte", LimitAmountCents: 10000},
	})
	libro.sembrarMeta(e004HTTPOtroUser, appDashboard.GoalRow{
		ID: "meta-b", Name: "Bici-Beta", TargetCents: 50000, SavedCents: 1000,
		OpeningCents: 0, Currency: "MXN", TargetDate: "2027-01-31", Status: "active", Version: 1,
	})
}

// ---------------------------------------------------------------------------------------------
// BOLA/IDOR sobre agregados y presupuestos
// ---------------------------------------------------------------------------------------------

func TestFintechBOLAAislamientoEntreTitulares(t *testing.T) {
	entorno := nuevoFinEntorno(t)
	sembrarDosTitulares(entorno.libro)

	// E026: cada titular ve solo sus importes.
	recA := finEjecutar(t, entorno.resumen, http.MethodGet, "/api/v1/financial-summary?period="+finPeriodo, "jwt-valido", "", nil)
	finExigirEstado(t, recA, http.StatusOK)
	resumenA := finDecodificar[finResumenWire](t, recA)
	if resumenA.Income != "1000.00" || resumenA.Expenses != "200.00" || resumenA.Savings != "80.00" || resumenA.Net != "720.00" {
		t.Fatalf("E026 de A inesperado: %+v", resumenA)
	}
	finExigirImportesString(t, recA.Body.Bytes(), "income", "expenses", "savings", "net")
	finExigirSinFugas(t, recA.Body.Bytes())
	if strings.Contains(recA.Body.String(), "9999") || strings.Contains(recA.Body.String(), "transporte") {
		t.Fatalf("E026 de A filtró datos de B: %s", recA.Body.String())
	}

	recB := finEjecutar(t, entorno.resumen, http.MethodGet, "/api/v1/financial-summary?period="+finPeriodo, "jwt-sujeto-ajeno", "", nil)
	finExigirEstado(t, recB, http.StatusOK)
	resumenB := finDecodificar[finResumenWire](t, recB)
	if resumenB.Income != "9999.00" || resumenB.Expenses != "11.00" || resumenB.Savings != "0.00" || resumenB.Net != "9988.00" {
		t.Fatalf("E026 de B inesperado: %+v", resumenB)
	}

	// Un parámetro no declarado no cambia el titular: el sujeto sale del JWT.
	recParam := finEjecutar(t, entorno.resumen, http.MethodGet,
		"/api/v1/financial-summary?period="+finPeriodo+"&userId="+e004HTTPOtroUser, "jwt-valido", "", nil)
	finExigirEstado(t, recParam, http.StatusOK)
	resumenParam := finDecodificar[finResumenWire](t, recParam)
	if resumenParam.Income != "1000.00" {
		t.Fatalf("un query param no puede cambiar el titular: %+v", resumenParam)
	}

	// E048: presupuestos propios y ETag propio.
	recListaA := finEjecutar(t, entorno.presupGet, http.MethodGet, "/api/v1/budgets?period="+finPeriodo, "jwt-valido", "", nil)
	finExigirEstado(t, recListaA, http.StatusOK)
	listaA := finDecodificar[finPresupuestoPagina](t, recListaA)
	if len(listaA.Items) != 2 || listaA.Items[0].CategoryID != "comida" || listaA.Items[1].CategoryID != "ocio" {
		t.Fatalf("E048 de A inesperado: %+v", listaA.Items)
	}
	if recListaA.Header().Get("ETag") != `"b2026-11-1"` {
		t.Fatalf("ETag de A inesperado: %q", recListaA.Header().Get("ETag"))
	}
	if strings.Contains(recListaA.Body.String(), "transporte") {
		t.Fatalf("E048 de A filtro la categoría de B: %s", recListaA.Body.String())
	}

	recListaB := finEjecutar(t, entorno.presupGet, http.MethodGet, "/api/v1/budgets?period="+finPeriodo, "jwt-sujeto-ajeno", "", nil)
	finExigirEstado(t, recListaB, http.StatusOK)
	listaB := finDecodificar[finPresupuestoPagina](t, recListaB)
	if len(listaB.Items) != 1 || listaB.Items[0].CategoryID != "transporte" || listaB.Items[0].LimitAmount != "100.00" {
		t.Fatalf("E048 de B inesperado: %+v", listaB.Items)
	}

	// E050: el uso usa los egresos y los límites del propio titular.
	recUsoA := finEjecutar(t, entorno.uso, http.MethodGet, "/api/v1/budgets/usage?period="+finPeriodo, "jwt-valido", "", nil)
	finExigirEstado(t, recUsoA, http.StatusOK)
	usoA := finDecodificar[finUsoPagina](t, recUsoA)
	if len(usoA.Items) != 2 || usoA.Items[0].CategoryID != "comida" || usoA.Items[0].UsedAmount != "200.00" || usoA.Items[0].LimitAmount != "500.00" {
		t.Fatalf("E050 de A inesperado: %+v", usoA.Items)
	}
	if usoA.Items[1].CategoryID != "ocio" || usoA.Items[1].UsedAmount != "0.00" {
		t.Fatalf("E050 de A no debe mezclar gastos de B: %+v", usoA.Items)
	}

	recUsoB := finEjecutar(t, entorno.uso, http.MethodGet, "/api/v1/budgets/usage?period="+finPeriodo, "jwt-sujeto-ajeno", "", nil)
	finExigirEstado(t, recUsoB, http.StatusOK)
	usoB := finDecodificar[finUsoPagina](t, recUsoB)
	if len(usoB.Items) != 1 || usoB.Items[0].CategoryID != "transporte" || usoB.Items[0].UsedAmount != "11.00" || usoB.Items[0].LimitAmount != "100.00" {
		t.Fatalf("E050 de B inesperado: %+v", usoB.Items)
	}

	// E051: metas y movimientos del propio titular; el resumen coincide con E026.
	recTabA := finEjecutar(t, entorno.tablero, http.MethodGet, "/api/v1/dashboard?period="+finPeriodo, "jwt-valido", "", nil)
	finExigirEstado(t, recTabA, http.StatusOK)
	tabA := finDecodificar[finTableroWire](t, recTabA)
	if tabA.Summary.Income != "1000.00" || tabA.Summary.Net != "720.00" {
		t.Fatalf("E051 de A no coincide con E026: %+v", tabA.Summary)
	}
	if len(tabA.Goals) != 1 || tabA.Goals[0].ID != "meta-a" || tabA.Goals[0].Name != "Viaje-Alfa" {
		t.Fatalf("E051 de A filtro metas de B: %+v", tabA.Goals)
	}
	if len(tabA.LatestMovements) != 4 {
		t.Fatalf("E051 de A debe ver sus 4 movimientos, obtuvo %d", len(tabA.LatestMovements))
	}
	for _, movimiento := range tabA.LatestMovements {
		if !strings.HasPrefix(movimiento.ID, "mov-a-") {
			t.Fatalf("E051 de A devolvió un movimiento ajeno: %+v", movimiento)
		}
	}
	finExigirSinFugas(t, recTabA.Body.Bytes())

	recTabB := finEjecutar(t, entorno.tablero, http.MethodGet, "/api/v1/dashboard?period="+finPeriodo, "jwt-sujeto-ajeno", "", nil)
	finExigirEstado(t, recTabB, http.StatusOK)
	tabB := finDecodificar[finTableroWire](t, recTabB)
	if len(tabB.Goals) != 1 || tabB.Goals[0].ID != "meta-b" || tabB.Goals[0].Name != "Bici-Beta" {
		t.Fatalf("E051 de B inesperado: %+v", tabB.Goals)
	}
	if strings.Contains(recTabB.Body.String(), "meta-a") || strings.Contains(recTabB.Body.String(), "Viaje-Alfa") {
		t.Fatalf("E051 de B filtro metas de A: %s", recTabB.Body.String())
	}
}

func TestFintechCursorNoTransferibleEntreTitulares(t *testing.T) {
	entorno := nuevoFinEntorno(t)
	sembrarDosTitulares(entorno.libro)

	primera := finEjecutar(t, entorno.presupGet, http.MethodGet, "/api/v1/budgets?period="+finPeriodo+"&limit=1", "jwt-valido", "", nil)
	finExigirEstado(t, primera, http.StatusOK)
	pagina := finDecodificar[finPresupuestoPagina](t, primera)
	if pagina.NextCursor == "" || len(pagina.Items) != 1 {
		t.Fatalf("se esperaba cursor de A: %+v", pagina)
	}

	// El cursor está firmado con el titular: B no puede reutilizarlo.
	ajeno := finEjecutar(t, entorno.presupGet, http.MethodGet,
		"/api/v1/budgets?period="+finPeriodo+"&limit=1&cursor="+pagina.NextCursor, "jwt-sujeto-ajeno", "", nil)
	finExigirEstado(t, ajeno, http.StatusBadRequest)
	if !strings.Contains(ajeno.Body.String(), "INVALID_REQUEST") {
		t.Fatalf("el rechazo del cursor ajeno debe ser INVALID_REQUEST: %s", ajeno.Body.String())
	}

	// El cursor está ligado a los filtros: otro limit no es válido.
	otroLimite := finEjecutar(t, entorno.presupGet, http.MethodGet,
		"/api/v1/budgets?period="+finPeriodo+"&limit=2&cursor="+pagina.NextCursor, "jwt-valido", "", nil)
	finExigirEstado(t, otroLimite, http.StatusBadRequest)

	// El propio titular continúa sin duplicados.
	segunda := finEjecutar(t, entorno.presupGet, http.MethodGet,
		"/api/v1/budgets?period="+finPeriodo+"&limit=1&cursor="+pagina.NextCursor, "jwt-valido", "", nil)
	finExigirEstado(t, segunda, http.StatusOK)
	continuacion := finDecodificar[finPresupuestoPagina](t, segunda)
	if len(continuacion.Items) != 1 || continuacion.Items[0].CategoryID == pagina.Items[0].CategoryID {
		t.Fatalf("la segunda página de A es inválida: %+v", continuacion.Items)
	}
}

func TestFintechE049EscrituraAisladaPorTitular(t *testing.T) {
	entorno := nuevoFinEntorno(t)
	sembrarDosTitulares(entorno.libro)

	cuerpoA := `{"period":"` + finPeriodo + `","currency":"MXN","budgets":[{"categoryId":"comida","limitAmount":"750.00"}]}`
	recA := finEjecutar(t, entorno.presupPut, http.MethodPut, "/api/v1/budgets", "jwt-valido", cuerpoA,
		map[string]string{"If-Match": `"b2026-11-1"`})
	finExigirEstado(t, recA, http.StatusOK)
	if recA.Header().Get("ETag") != `"b2026-11-2"` {
		t.Fatalf("ETag de A tras reemplazo: %q", recA.Header().Get("ETag"))
	}

	// B conserva su versión y sus categorías: la escritura de A no lo alcanza.
	recListaB := finEjecutar(t, entorno.presupGet, http.MethodGet, "/api/v1/budgets?period="+finPeriodo, "jwt-sujeto-ajeno", "", nil)
	finExigirEstado(t, recListaB, http.StatusOK)
	if recListaB.Header().Get("ETag") != `"b2026-11-1"` {
		t.Fatalf("la escritura de A alteró el ETag de B: %q", recListaB.Header().Get("ETag"))
	}
	listaB := finDecodificar[finPresupuestoPagina](t, recListaB)
	if len(listaB.Items) != 1 || listaB.Items[0].CategoryID != "transporte" {
		t.Fatalf("la escritura de A alteró el conjunto de B: %+v", listaB.Items)
	}

	// B no puede usar el ETag de A para escribir su conjunto (412).
	recBCruzado := finEjecutar(t, entorno.presupPut, http.MethodPut, "/api/v1/budgets", "jwt-sujeto-ajeno", cuerpoA,
		map[string]string{"If-Match": `"b2026-11-2"`})
	finExigirEstado(t, recBCruzado, http.StatusPreconditionFailed)

	// B escribe su propio conjunto con su ETag vigente.
	cuerpoB := `{"period":"` + finPeriodo + `","currency":"MXN","budgets":[{"categoryId":"transporte","limitAmount":"120.00"}]}`
	recB := finEjecutar(t, entorno.presupPut, http.MethodPut, "/api/v1/budgets", "jwt-sujeto-ajeno", cuerpoB,
		map[string]string{"If-Match": `"b2026-11-1"`})
	finExigirEstado(t, recB, http.StatusOK)

	// A sigue intacto tras la escritura de B.
	conjuntoA, ok := entorno.libro.leerPrevision(e004HTTPUsuario, finPeriodo)
	if !ok || conjuntoA.Version != 2 || len(conjuntoA.Items) != 1 || conjuntoA.Items[0].CategoryID != "comida" || conjuntoA.Items[0].LimitAmountCents != 75000 {
		t.Fatalf("conjunto de A alterado por B: %+v", conjuntoA)
	}
	conjuntoB, ok := entorno.libro.leerPrevision(e004HTTPOtroUser, finPeriodo)
	if !ok || conjuntoB.Version != 2 || conjuntoB.Items[0].LimitAmountCents != 12000 {
		t.Fatalf("conjunto de B inesperado: %+v", conjuntoB)
	}

	// Campo no declarado (mass assignment a otro titular): 400 y sin escritura.
	intentosAntes, aplicadasAntes := entorno.libro.contarEscrituras()
	masivo := `{"period":"` + finPeriodo + `","currency":"MXN","userId":"` + e004HTTPOtroUser + `","budgets":[{"categoryId":"comida","limitAmount":"1.00"}]}`
	recMasivo := finEjecutar(t, entorno.presupPut, http.MethodPut, "/api/v1/budgets", "jwt-valido", masivo,
		map[string]string{"If-Match": `"b2026-11-2"`})
	finExigirEstado(t, recMasivo, http.StatusBadRequest)
	intentosDespues, aplicadasDespues := entorno.libro.contarEscrituras()
	if intentosDespues != intentosAntes || aplicadasDespues != aplicadasAntes {
		t.Fatalf("una petición inválida no puede escribir: intentos %d->%d, aplicadas %d->%d",
			intentosAntes, intentosDespues, aplicadasAntes, aplicadasDespues)
	}
}

// ---------------------------------------------------------------------------------------------
// E005: no enumeración de cuentas
// ---------------------------------------------------------------------------------------------

type finResetStore struct {
	admitidos []ports.ResetAdmission
}

func (s *finResetStore) Admitir(_ context.Context, adm ports.ResetAdmission) error {
	s.admitidos = append(s.admitidos, adm)
	return nil
}

func (s *finResetStore) Pendientes(context.Context, time.Time, int) ([]ports.ResetTrabajo, error) {
	return nil, nil
}

func (s *finResetStore) Reclamar(context.Context, string, string, time.Time, time.Duration) (int, bool, error) {
	return 0, false, nil
}

func (s *finResetStore) MarcarEnviado(context.Context, ports.ResetTrabajo, string, time.Time) error {
	return nil
}

func (s *finResetStore) Reintentar(context.Context, ports.ResetTrabajo, int, time.Time, time.Time, bool) error {
	return nil
}

var finUUIDv4 = regexp.MustCompile(`^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$`)

func finPeticionE005(cuerpo string) *http.Request {
	req := httptest.NewRequest(http.MethodPost, "/api/v1/auth/password/forgot", strings.NewReader(cuerpo))
	req.Header.Set("Content-Type", "application/json")
	// Peer privado (ALB) con cadena visor público + salto visto por el ALB.
	req.RemoteAddr = "10.0.0.5:43210"
	req.Header.Set("X-Forwarded-For", "203.0.113.7, 10.0.0.5")
	return req
}

func TestFintechE005SinEnumeracionDeCuentas(t *testing.T) {
	store := &finResetStore{}
	buffer := &bytes.Buffer{}
	logger := slog.New(slog.NewJSONHandler(buffer, nil))
	servicio := appIdentity.NewPasswordResetService(store, e005Correo{}, e005Sellador{}, e005Limitador{}, logger)
	buscar := func(_ context.Context, email string) (string, bool, error) {
		if email == "existe@example.invalid" {
			return e004HTTPUsuario, true, nil
		}
		return "", false, nil
	}
	handler := internalhttp.NewPasswordForgotHandler(servicio, buscar, logger)

	ejecutar := func(correo string) (*httptest.ResponseRecorder, map[string]any) {
		t.Helper()
		rec := httptest.NewRecorder()
		handler.ServeHTTP(rec, finPeticionE005(`{"email":"`+correo+`"}`))
		finExigirEstado(t, rec, http.StatusAccepted)
		var cuerpo map[string]any
		if err := json.Unmarshal(rec.Body.Bytes(), &cuerpo); err != nil {
			t.Fatalf("202 no es JSON: %v", err)
		}
		return rec, cuerpo
	}

	recExiste, cuerpoExiste := ejecutar("existe@example.invalid")
	recNoExiste, cuerpoNoExiste := ejecutar("nadie@example.invalid")

	// Mismo estado, mismo esquema exacto y mismas cabeceras.
	for _, caso := range []struct {
		nombre string
		rec    *httptest.ResponseRecorder
		cuerpo map[string]any
	}{
		{"cuenta existente", recExiste, cuerpoExiste},
		{"cuenta inexistente", recNoExiste, cuerpoNoExiste},
	} {
		if len(caso.cuerpo) != 2 {
			t.Fatalf("%s: el 202 debe tener exactamente status y requestId, obtenido %v", caso.nombre, caso.cuerpo)
		}
		if caso.cuerpo["status"] != "accepted" {
			t.Fatalf("%s: status inesperado %v", caso.nombre, caso.cuerpo["status"])
		}
		requestID, ok := caso.cuerpo["requestId"].(string)
		if !ok || !finUUIDv4.MatchString(requestID) {
			t.Fatalf("%s: requestId no es UUID v4: %v", caso.nombre, caso.cuerpo["requestId"])
		}
		if caso.rec.Header().Get("Cache-Control") != "no-store" {
			t.Fatalf("%s: Cache-Control inesperado %q", caso.nombre, caso.rec.Header().Get("Cache-Control"))
		}
		if caso.rec.Header().Get("Content-Type") != "application/json" {
			t.Fatalf("%s: Content-Type inesperado %q", caso.nombre, caso.rec.Header().Get("Content-Type"))
		}
	}

	if len(store.admitidos) != 2 {
		t.Fatalf("se esperaban 2 admisiones, obtenidas %d", len(store.admitidos))
	}
	conCuenta, sinCuenta := store.admitidos[0], store.admitidos[1]
	if conCuenta.UserID != e004HTTPUsuario || conCuenta.Destino != "existe@example.invalid" || len(conCuenta.TokenSello) == 0 {
		t.Fatalf("admisión con cuenta inesperada: user=%q destino=%q sello=%d", conCuenta.UserID, conCuenta.Destino, len(conCuenta.TokenSello))
	}
	if sinCuenta.UserID != "" || sinCuenta.Destino != "" || len(sinCuenta.TokenSello) != 0 {
		t.Fatalf("una cuenta inexistente no debe generar destino ni sello: %+v", sinCuenta)
	}
	for _, adm := range store.admitidos {
		if len(adm.TokenHash) != 64 || len(adm.OutboxID) != 16 || adm.ExpiraEn.IsZero() {
			t.Fatalf("admisión incompleta: %+v", adm)
		}
	}

	// Ni las respuestas ni los logs revelan el correo consultado.
	for _, cuerpo := range []string{recExiste.Body.String(), recNoExiste.Body.String()} {
		if strings.Contains(cuerpo, "example.invalid") {
			t.Fatalf("la respuesta revela el correo: %s", cuerpo)
		}
	}
	if strings.Contains(buffer.String(), "example.invalid") {
		t.Fatalf("los logs revelan el correo: %s", buffer.String())
	}
}

func TestFintechE005FalloDeDependenciaNoEnumera(t *testing.T) {
	store := &finResetStore{}
	servicio := appIdentity.NewPasswordResetService(store, e005Correo{}, e005Sellador{}, e005Limitador{err: errors.New("redis caido")}, nil)
	handler := internalhttp.NewPasswordForgotHandler(servicio, nil, nil)

	rec := httptest.NewRecorder()
	handler.ServeHTTP(rec, finPeticionE005(`{"email":"existe@example.invalid"}`))
	finExigirEstado(t, rec, http.StatusServiceUnavailable)
	if !strings.Contains(rec.Body.String(), "DEPENDENCY_UNAVAILABLE") {
		t.Fatalf("se esperaba DEPENDENCY_UNAVAILABLE: %s", rec.Body.String())
	}
	if len(store.admitidos) != 0 {
		t.Fatal("con Redis caído no se puede admitir trabajo")
	}
}

// ---------------------------------------------------------------------------------------------
// Sesiones revocadas y fallo del autorizador
// ---------------------------------------------------------------------------------------------

func TestFintechSesionRevocadaYAutorizadorCaido(t *testing.T) {
	handlers := []struct {
		nombre string
		metodo string
		ruta   string
		cuerpo string
		extra  map[string]string
	}{
		{"E026", http.MethodGet, "/api/v1/financial-summary?period=" + finPeriodo, "", nil},
		{"E048", http.MethodGet, "/api/v1/budgets?period=" + finPeriodo, "", nil},
		{"E049", http.MethodPut, "/api/v1/budgets", `{"period":"` + finPeriodo + `","currency":"MXN","budgets":[]}`, map[string]string{"If-Match": `"b2026-11-1"`}},
		{"E050", http.MethodGet, "/api/v1/budgets/usage?period=" + finPeriodo, "", nil},
		{"E051", http.MethodGet, "/api/v1/dashboard?period=" + finPeriodo, "", nil},
	}

	for _, caso := range handlers {
		t.Run(caso.nombre+"_sesion_revocada", func(t *testing.T) {
			entornoRevocado := nuevoFinEntorno(t)
			sembrarDosTitulares(entornoRevocado.libro)
			entornoRevocado.sesiones.revocar(e004HTTPSesion)
			h := finHandlerConSesiones(t, entornoRevocado, caso.nombre)
			lecturasAntes := entornoRevocado.libro.contarLecturas()

			rec := finEjecutar(t, h, caso.metodo, caso.ruta, "jwt-valido", caso.cuerpo, caso.extra)
			finExigirEstado(t, rec, http.StatusUnauthorized)
			if lecturas := entornoRevocado.libro.contarLecturas(); lecturas != lecturasAntes {
				t.Fatalf("una sesión revocada no debe alcanzar el almacén: %d lecturas", lecturas-lecturasAntes)
			}
		})

		t.Run(caso.nombre+"_autorizador_caido", func(t *testing.T) {
			entornoCaido := nuevoFinEntorno(t)
			entornoCaido.sesiones.fallo = errors.New("dynamodb de sesiones no disponible")
			h := finHandlerConSesiones(t, entornoCaido, caso.nombre)
			lecturasAntes := entornoCaido.libro.contarLecturas()

			rec := finEjecutar(t, h, caso.metodo, caso.ruta, "jwt-valido", caso.cuerpo, caso.extra)
			finExigirEstado(t, rec, http.StatusServiceUnavailable)
			if !strings.Contains(rec.Body.String(), "DEPENDENCY_UNAVAILABLE") {
				t.Fatalf("se esperaba DEPENDENCY_UNAVAILABLE: %s", rec.Body.String())
			}
			if lecturas := entornoCaido.libro.contarLecturas(); lecturas != lecturasAntes {
				t.Fatalf("un autorizador caído no debe alcanzar el almacén: %d lecturas", lecturas-lecturasAntes)
			}
		})
	}
}

// finHandlerConSesiones reconstruye el handler indicado con el autorizador del entorno.
func finHandlerConSesiones(t *testing.T, entorno *finEntorno, nombre string) http.Handler {
	t.Helper()
	reloj := func() time.Time { return finAhora }
	switch nombre {
	case "E026":
		servicio := appSummary.NewService(entorno.libro).WithClock(reloj)
		return internalhttp.NewFinancialSummaryHandler(servicio, entorno.tokens, entorno.sesiones, nil, silencioso())
	case "E048":
		servicio := appBudget.NewService(entorno.libro).WithCursorKey([]byte(finClaveCursor)).WithClock(reloj)
		return internalhttp.NewBudgetsListHandler(servicio, entorno.tokens, entorno.sesiones, nil, silencioso())
	case "E049":
		servicio := appBudget.NewService(entorno.libro).WithCursorKey([]byte(finClaveCursor)).WithClock(reloj)
		return internalhttp.NewBudgetsReplaceHandler(servicio, entorno.tokens, entorno.sesiones, nil, silencioso())
	case "E050":
		servicio := appUsage.NewService(finUsageStore{libro: entorno.libro}).WithClock(reloj)
		return internalhttp.NewBudgetUsageHandler(servicio, entorno.tokens, entorno.sesiones, nil, silencioso())
	case "E051":
		resumen := appSummary.NewService(entorno.libro).WithClock(reloj)
		servicio := appDashboard.NewService(resumen, entorno.libro)
		return internalhttp.NewDashboardHandler(servicio, entorno.tokens, entorno.sesiones, nil, silencioso())
	default:
		t.Fatalf("handler desconocido: %s", nombre)
		return nil
	}
}

// ---------------------------------------------------------------------------------------------
// Dependencia caída: 503 fail-closed y cero escrituras
// ---------------------------------------------------------------------------------------------

func TestFintechDependenciaCaidaFallaCerrada(t *testing.T) {
	casos := []struct {
		nombre string
		metodo string
		ruta   string
		cuerpo string
		extra  map[string]string
	}{
		{"E026", http.MethodGet, "/api/v1/financial-summary?period=" + finPeriodo, "", nil},
		{"E048", http.MethodGet, "/api/v1/budgets?period=" + finPeriodo, "", nil},
		{"E049", http.MethodPut, "/api/v1/budgets", `{"period":"` + finPeriodo + `","currency":"MXN","budgets":[{"categoryId":"comida","limitAmount":"1.00"}]}`, map[string]string{"If-Match": `"b2026-11-1"`}},
		{"E050", http.MethodGet, "/api/v1/budgets/usage?period=" + finPeriodo, "", nil},
		{"E051", http.MethodGet, "/api/v1/dashboard?period=" + finPeriodo, "", nil},
	}

	for _, caso := range casos {
		t.Run(caso.nombre, func(t *testing.T) {
			entorno := nuevoFinEntorno(t)
			sembrarDosTitulares(entorno.libro)
			entorno.libro.fallo = errors.New("dynamodb no disponible")
			h := finHandlerConSesiones(t, entorno, caso.nombre)

			rec := finEjecutar(t, h, caso.metodo, caso.ruta, "jwt-valido", caso.cuerpo, caso.extra)
			finExigirEstado(t, rec, http.StatusServiceUnavailable)
			if !strings.Contains(rec.Body.String(), "DEPENDENCY_UNAVAILABLE") {
				t.Fatalf("se esperaba DEPENDENCY_UNAVAILABLE: %s", rec.Body.String())
			}
			// La respuesta de error no puede filtrar el texto de la dependencia.
			if strings.Contains(rec.Body.String(), "dynamodb no disponible") {
				t.Fatalf("la respuesta filtra el error interno: %s", rec.Body.String())
			}
			intentos, aplicadas := entorno.libro.contarEscrituras()
			if aplicadas != 0 {
				t.Fatalf("una dependencia caída no puede escribir: %d aplicadas", aplicadas)
			}
			if caso.nombre == "E049" && intentos != 0 {
				t.Fatalf("E049 no debe intentar escribir si la lectura falla: %d intentos", intentos)
			}
		})
	}
}

func TestFintechE049FalloDeEscrituraFallaCerrada(t *testing.T) {
	entorno := nuevoFinEntorno(t)
	sembrarDosTitulares(entorno.libro)
	entorno.libro.falloEscritura = appBudget.ErrUnavailable

	cuerpo := `{"period":"` + finPeriodo + `","currency":"MXN","budgets":[{"categoryId":"comida","limitAmount":"1.00"}]}`
	rec := finEjecutar(t, entorno.presupPut, http.MethodPut, "/api/v1/budgets", "jwt-valido", cuerpo,
		map[string]string{"If-Match": `"b2026-11-1"`})
	finExigirEstado(t, rec, http.StatusServiceUnavailable)

	intentos, aplicadas := entorno.libro.contarEscrituras()
	if intentos != 1 || aplicadas != 0 {
		t.Fatalf("E049 debe fallar cerrado: intentos=%d aplicadas=%d", intentos, aplicadas)
	}
	conjunto, _ := entorno.libro.leerPrevision(e004HTTPUsuario, finPeriodo)
	if conjunto.Version != 1 || len(conjunto.Items) != 2 {
		t.Fatalf("el conjunto no puede cambiar tras un fallo: %+v", conjunto)
	}
}

// ---------------------------------------------------------------------------------------------
// Precisión monetaria y cálculo exacto de E026
// ---------------------------------------------------------------------------------------------

func TestFintechE026CalculoExactoYCentavosInt64(t *testing.T) {
	casos := []struct {
		nombre     string
		movs       []appMovements.Movement
		aportacion []appContrib.Contribution
		income     string
		expenses   string
		savings    string
		net        string
	}{
		{
			nombre: "sin_datos",
			income: "0.00", expenses: "0.00", savings: "0.00", net: "0.00",
		},
		{
			nombre: "un_centavo_de_ingreso",
			movs: []appMovements.Movement{
				{ID: "m1", Type: appMovements.TypeIncome, AmountCents: 1, OccurredAt: time.Date(2026, 11, 3, 10, 0, 0, 0, time.UTC)},
			},
			income: "0.01", expenses: "0.00", savings: "0.00", net: "0.01",
		},
		{
			nombre: "noventa_y_nueve_centavos_de_gasto",
			movs: []appMovements.Movement{
				{ID: "m1", Type: appMovements.TypeExpense, AmountCents: 99, CategoryID: "comida", OccurredAt: time.Date(2026, 11, 3, 10, 0, 0, 0, time.UTC)},
			},
			income: "0.00", expenses: "0.99", savings: "0.00", net: "-0.99",
		},
		{
			nombre: "ahorro_independiente_mas_aportacion_activa",
			movs: []appMovements.Movement{
				{ID: "m1", Type: appMovements.TypeSaving, AmountCents: 5000, CategoryID: "ahorro", OccurredAt: time.Date(2026, 11, 3, 10, 0, 0, 0, time.UTC)},
				// Vinculado a la aportación: no se suma otra vez.
				{ID: "m2", Type: appMovements.TypeSaving, AmountCents: 3000, CategoryID: "ahorro", ContributionID: "c1", OccurredAt: time.Date(2026, 11, 4, 10, 0, 0, 0, time.UTC)},
			},
			aportacion: []appContrib.Contribution{
				{ID: "c1", AmountCents: 3000, Status: appContrib.StatusActive, OccurredAt: time.Date(2026, 11, 4, 10, 0, 0, 0, time.UTC)},
			},
			income: "0.00", expenses: "0.00", savings: "80.00", net: "-80.00",
		},
		{
			nombre: "suma_grande_exacta",
			movs: []appMovements.Movement{
				{ID: "m1", Type: appMovements.TypeIncome, AmountCents: 123456789, OccurredAt: time.Date(2026, 11, 3, 10, 0, 0, 0, time.UTC)},
				{ID: "m2", Type: appMovements.TypeExpense, AmountCents: 3456789, CategoryID: "comida", OccurredAt: time.Date(2026, 11, 4, 10, 0, 0, 0, time.UTC)},
			},
			income: "1234567.89", expenses: "34567.89", savings: "0.00", net: "1200000.00",
		},
		{
			nombre: "maximo_int64_sin_desbordar",
			movs: []appMovements.Movement{
				{ID: "m1", Type: appMovements.TypeIncome, AmountCents: math.MaxInt64, OccurredAt: time.Date(2026, 11, 3, 10, 0, 0, 0, time.UTC)},
			},
			income: "92233720368547758.07", expenses: "0.00", savings: "0.00", net: "92233720368547758.07",
		},
	}

	for _, caso := range casos {
		t.Run(caso.nombre, func(t *testing.T) {
			entorno := nuevoFinEntorno(t)
			for _, m := range caso.movs {
				entorno.libro.sembrarMovimiento(e004HTTPUsuario, m)
			}
			for _, c := range caso.aportacion {
				entorno.libro.sembrarAportacion(e004HTTPUsuario, c)
			}
			rec := finEjecutar(t, entorno.resumen, http.MethodGet, "/api/v1/financial-summary?period="+finPeriodo, "jwt-valido", "", nil)
			finExigirEstado(t, rec, http.StatusOK)
			resumen := finDecodificar[finResumenWire](t, rec)
			if resumen.Income != caso.income || resumen.Expenses != caso.expenses ||
				resumen.Savings != caso.savings || resumen.Net != caso.net {
				t.Fatalf("esperado income=%s expenses=%s savings=%s net=%s, obtenido %+v",
					caso.income, caso.expenses, caso.savings, caso.net, resumen)
			}
			finExigirImportesString(t, rec.Body.Bytes(), "income", "expenses", "savings", "net")
		})
	}
}

func TestFintechE026DesbordamientoNoDevuelveCifrasFalsas(t *testing.T) {
	entorno := nuevoFinEntorno(t)
	entorno.libro.sembrarMovimiento(e004HTTPUsuario, appMovements.Movement{
		ID: "m1", Type: appMovements.TypeIncome, AmountCents: math.MaxInt64, OccurredAt: time.Date(2026, 11, 3, 10, 0, 0, 0, time.UTC),
	})
	entorno.libro.sembrarMovimiento(e004HTTPUsuario, appMovements.Movement{
		ID: "m2", Type: appMovements.TypeIncome, AmountCents: 1, OccurredAt: time.Date(2026, 11, 4, 10, 0, 0, 0, time.UTC),
	})

	rec := finEjecutar(t, entorno.resumen, http.MethodGet, "/api/v1/financial-summary?period="+finPeriodo, "jwt-valido", "", nil)
	finExigirEstado(t, rec, http.StatusInternalServerError)
	if !strings.Contains(rec.Body.String(), "INTERNAL_ERROR") {
		t.Fatalf("se esperaba INTERNAL_ERROR: %s", rec.Body.String())
	}
}

func TestFintechE050DesbordamientoNoInventaUso(t *testing.T) {
	entorno := nuevoFinEntorno(t)
	entorno.libro.sembrarPresupuesto(e004HTTPUsuario, finPeriodo, 1, []appBudget.Budget{{CategoryID: "comida", LimitAmountCents: 50000}})
	for i, id := range []string{"m1", "m2"} {
		entorno.libro.sembrarMovimiento(e004HTTPUsuario, appMovements.Movement{
			ID: id, Type: appMovements.TypeExpense, AmountCents: math.MaxInt64, CategoryID: "comida",
			OccurredAt: time.Date(2026, 11, 3+i, 10, 0, 0, 0, time.UTC),
		})
	}
	rec := finEjecutar(t, entorno.uso, http.MethodGet, "/api/v1/budgets/usage?period="+finPeriodo, "jwt-valido", "", nil)
	finExigirEstado(t, rec, http.StatusServiceUnavailable)
	if !strings.Contains(rec.Body.String(), "DEPENDENCY_UNAVAILABLE") {
		t.Fatalf("se esperaba DEPENDENCY_UNAVAILABLE: %s", rec.Body.String())
	}
}

func TestFintechE049ImportesExactosYFloatProhibido(t *testing.T) {
	casos := []struct {
		nombre  string
		cuerpo  string
		estado  int
		almacen int64 // centavos esperados si la escritura procede
	}{
		{
			nombre:  "centavo_exacto",
			cuerpo:  `{"period":"` + finPeriodo + `","currency":"MXN","budgets":[{"categoryId":"comida","limitAmount":"0.01"}]}`,
			estado:  http.StatusOK,
			almacen: 1,
		},
		{
			nombre: "numero_json_prohibido",
			cuerpo: `{"period":"` + finPeriodo + `","currency":"MXN","budgets":[{"categoryId":"comida","limitAmount":1000.0}]}`,
			estado: http.StatusBadRequest,
		},
		{
			nombre: "notacion_cientifica",
			cuerpo: `{"period":"` + finPeriodo + `","currency":"MXN","budgets":[{"categoryId":"comida","limitAmount":"1e3"}]}`,
			estado: http.StatusBadRequest,
		},
		{
			nombre: "un_solo_decimal",
			cuerpo: `{"period":"` + finPeriodo + `","currency":"MXN","budgets":[{"categoryId":"comida","limitAmount":"10.0"}]}`,
			estado: http.StatusBadRequest,
		},
		{
			nombre: "tres_decimales",
			cuerpo: `{"period":"` + finPeriodo + `","currency":"MXN","budgets":[{"categoryId":"comida","limitAmount":"10.001"}]}`,
			estado: http.StatusBadRequest,
		},
		{
			nombre: "negativo",
			cuerpo: `{"period":"` + finPeriodo + `","currency":"MXN","budgets":[{"categoryId":"comida","limitAmount":"-10.00"}]}`,
			estado: http.StatusUnprocessableEntity,
		},
		{
			nombre: "categoria_duplicada",
			cuerpo: `{"period":"` + finPeriodo + `","currency":"MXN","budgets":[{"categoryId":"comida","limitAmount":"1.00"},{"categoryId":"comida","limitAmount":"2.00"}]}`,
			estado: http.StatusUnprocessableEntity,
		},
	}

	for _, caso := range casos {
		t.Run(caso.nombre, func(t *testing.T) {
			entorno := nuevoFinEntorno(t)
			rec := finEjecutar(t, entorno.presupPut, http.MethodPut, "/api/v1/budgets", "jwt-valido", caso.cuerpo,
				map[string]string{"If-Match": `"b2026-11-0"`})
			finExigirEstado(t, rec, caso.estado)
			conjunto, existe := entorno.libro.leerPrevision(e004HTTPUsuario, finPeriodo)
			if caso.estado != http.StatusOK {
				if existe {
					t.Fatalf("una petición rechazada no puede persistir: %+v", conjunto)
				}
				return
			}
			if !existe || len(conjunto.Items) != 1 || conjunto.Items[0].LimitAmountCents != caso.almacen {
				t.Fatalf("importe persistido inesperado: %+v", conjunto)
			}
			respuesta := finDecodificar[finPresupuestoPagina](t, rec)
			if respuesta.Items[0].LimitAmount != "0.01" {
				t.Fatalf("importe de respuesta inesperado: %q", respuesta.Items[0].LimitAmount)
			}
		})
	}
}

// ---------------------------------------------------------------------------------------------
// Doble contabilización, concurrencia y fugas
// ---------------------------------------------------------------------------------------------

func TestFintechE050IgnoraAhorroYAportaciones(t *testing.T) {
	entorno := nuevoFinEntorno(t)
	entorno.libro.sembrarPresupuesto(e004HTTPUsuario, finPeriodo, 1, []appBudget.Budget{{CategoryID: "ahorro", LimitAmountCents: 10000}})
	entorno.libro.sembrarMovimiento(e004HTTPUsuario, appMovements.Movement{
		ID: "m1", Type: appMovements.TypeSaving, AmountCents: 5000, CategoryID: "ahorro",
		OccurredAt: time.Date(2026, 11, 3, 10, 0, 0, 0, time.UTC),
	})
	entorno.libro.sembrarMovimiento(e004HTTPUsuario, appMovements.Movement{
		ID: "m2", Type: appMovements.TypeIncome, AmountCents: 9000, CategoryID: "ahorro",
		OccurredAt: time.Date(2026, 11, 4, 10, 0, 0, 0, time.UTC),
	})

	rec := finEjecutar(t, entorno.uso, http.MethodGet, "/api/v1/budgets/usage?period="+finPeriodo, "jwt-valido", "", nil)
	finExigirEstado(t, rec, http.StatusOK)
	uso := finDecodificar[finUsoPagina](t, rec)
	if len(uso.Items) != 1 || uso.Items[0].UsedAmount != "0.00" || uso.Items[0].LimitAmount != "100.00" {
		t.Fatalf("E050 solo consume egresos reales: %+v", uso.Items)
	}
}

func TestFintechE049ConcurrenciaSoloUnaEscritura(t *testing.T) {
	entorno := nuevoFinEntorno(t)
	const intentos = 8
	codigos := make([]int, intentos)
	var wg sync.WaitGroup
	categorias := []string{"catA", "catB", "catC", "catD", "catE", "catF", "catG", "catH"}

	for i := 0; i < intentos; i++ {
		wg.Add(1)
		go func(indice int) {
			defer wg.Done()
			cuerpo := `{"period":"` + finPeriodoFuturo + `","currency":"MXN","budgets":[{"categoryId":"` +
				categorias[indice] + `","limitAmount":"1.00"}]}`
			req := httptest.NewRequest(http.MethodPut, "/api/v1/budgets", strings.NewReader(cuerpo))
			req.Header.Set("Content-Type", "application/json")
			req.Header.Set("Authorization", "Bearer jwt-valido")
			req.Header.Set("If-Match", `"b2026-12-0"`)
			rec := httptest.NewRecorder()
			entorno.presupPut.ServeHTTP(rec, req)
			codigos[indice] = rec.Code
		}(i)
	}
	wg.Wait()

	exitos, conflictos := 0, 0
	for _, codigo := range codigos {
		switch codigo {
		case http.StatusOK:
			exitos++
		case http.StatusPreconditionFailed:
			conflictos++
		default:
			t.Fatalf("código inesperado en la carrera de E049: %d", codigo)
		}
	}
	if exitos != 1 || conflictos != intentos-1 {
		t.Fatalf("CAS debe permitir una sola escritura: exitos=%d conflictos=%d", exitos, conflictos)
	}
	conjunto, existe := entorno.libro.leerPrevision(e004HTTPUsuario, finPeriodoFuturo)
	if !existe || conjunto.Version != 1 || len(conjunto.Items) != 1 {
		t.Fatalf("estado final inesperado tras la carrera: %+v", conjunto)
	}
	if _, aplicadas := entorno.libro.contarEscrituras(); aplicadas != 1 {
		t.Fatalf("solo una escritura puede aplicarse: %d", aplicadas)
	}
}

func TestFintechErroresNoFiltranInternosNiDatosSensibles(t *testing.T) {
	const marcadorSecreto = "password=Filtrada#2026 email=cuenta@example.invalid"

	// E005: un fallo del buscador de cuentas no puede devolver ni registrar el texto crudo.
	store := &finResetStore{}
	bufferE005 := &bytes.Buffer{}
	handlerE005 := internalhttp.NewPasswordForgotHandler(
		appIdentity.NewPasswordResetService(store, e005Correo{}, e005Sellador{}, e005Limitador{}, nil),
		func(context.Context, string) (string, bool, error) {
			return "", false, errors.New(marcadorSecreto)
		},
		slog.New(slog.NewJSONHandler(bufferE005, nil)),
	)
	recE005 := httptest.NewRecorder()
	handlerE005.ServeHTTP(recE005, finPeticionE005(`{"email":"cuenta@example.invalid"}`))
	finExigirEstado(t, recE005, http.StatusInternalServerError)
	if strings.Contains(recE005.Body.String(), "Filtrada") || strings.Contains(recE005.Body.String(), "example.invalid") {
		t.Fatalf("E005 filtra el error interno: %s", recE005.Body.String())
	}
	if strings.Contains(bufferE005.String(), "Filtrada") || strings.Contains(bufferE005.String(), "example.invalid") {
		t.Fatalf("E005 registra datos sensibles: %s", bufferE005.String())
	}

	// E026/E050: un error crudo del almacén nunca se filtra. E026 normaliza el error a
	// DEPENDENCY_UNAVAILABLE; E050 lo clasifica como INTERNAL_ERROR. En ambos casos la
	// respuesta es un envelope sin texto de la dependencia y con traceId.
	for _, caso := range []struct {
		nombre string
		ruta   string
		estado int
		codigo string
	}{
		{"E026", "/api/v1/financial-summary?period=" + finPeriodo, http.StatusServiceUnavailable, "DEPENDENCY_UNAVAILABLE"},
		{"E050", "/api/v1/budgets/usage?period=" + finPeriodo, http.StatusInternalServerError, "INTERNAL_ERROR"},
	} {
		t.Run(caso.nombre, func(t *testing.T) {
			entorno := nuevoFinEntorno(t)
			sembrarDosTitulares(entorno.libro)
			entorno.libro.falloCrudo = errors.New(marcadorSecreto)
			var h http.Handler = entorno.resumen
			if caso.nombre == "E050" {
				h = entorno.uso
			}
			rec := finEjecutar(t, h, http.MethodGet, caso.ruta, "jwt-valido", "", nil)
			finExigirEstado(t, rec, caso.estado)
			if !strings.Contains(rec.Body.String(), caso.codigo) {
				t.Fatalf("%s: se esperaba %s: %s", caso.nombre, caso.codigo, rec.Body.String())
			}
			if strings.Contains(rec.Body.String(), "Filtrada") || strings.Contains(rec.Body.String(), "example.invalid") {
				t.Fatalf("%s filtra el error interno: %s", caso.nombre, rec.Body.String())
			}
			if strings.Contains(entorno.logs.String(), "Filtrada") || strings.Contains(entorno.logs.String(), "example.invalid") {
				t.Fatalf("%s registra datos sensibles: %s", caso.nombre, entorno.logs.String())
			}
			if !strings.Contains(rec.Body.String(), "\"traceId\"") {
				t.Fatalf("%s debe devolver traceId en el error: %s", caso.nombre, rec.Body.String())
			}
		})
	}
}
