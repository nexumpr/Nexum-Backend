package integration_test

// Integración HTTP de E020 (GET /users/me/export) sobre el Router real y el servicio de exportación
// REAL. La `Fuente` compone, en un solo punto, los MISMOS almacenes con estado de las pruebas de
// E012-E069 (libroMayor, perfilesStore, consentimientosStore, onboardingStore, preferenciasStore,
// notifPreferenciasStore, recordatoriosStore, notificacionesStore, dispositivosStore): los
// movimientos, la aportación y el presupuesto se crean por los endpoints reales (E028, E044, E049);
// el resto de colecciones se siembra directamente en su doble. No es DynamoDB.

import (
	"context"
	"crypto/rand"
	"encoding/base64"
	"fmt"
	"net/http"
	"sort"
	"strings"
	"testing"
	"time"

	cryptoAdapter "github.com/nexumpr/Nexum-Backend/internal/adapters/crypto"
	appExport "github.com/nexumpr/Nexum-Backend/internal/application/export"
	appGoals "github.com/nexumpr/Nexum-Backend/internal/application/goals"
	appIdentity "github.com/nexumpr/Nexum-Backend/internal/application/identity"
	appMovements "github.com/nexumpr/Nexum-Backend/internal/application/movements"
	appNotifPrefs "github.com/nexumpr/Nexum-Backend/internal/application/notificationprefs"
	appNotif "github.com/nexumpr/Nexum-Backend/internal/application/notifications"
	appOnboarding "github.com/nexumpr/Nexum-Backend/internal/application/onboarding"
	appPrefs "github.com/nexumpr/Nexum-Backend/internal/application/preferences"
	appPrivacy "github.com/nexumpr/Nexum-Backend/internal/application/privacy"
	appProfile "github.com/nexumpr/Nexum-Backend/internal/application/profile"
	appPush "github.com/nexumpr/Nexum-Backend/internal/application/pushdevices"
	appRecurring "github.com/nexumpr/Nexum-Backend/internal/application/recurring"
	appReminders "github.com/nexumpr/Nexum-Backend/internal/application/reminders"
	domainDynamo "github.com/nexumpr/Nexum-Backend/internal/domain/dynamo"
	domainGoal "github.com/nexumpr/Nexum-Backend/internal/domain/goal"
	domainIdentity "github.com/nexumpr/Nexum-Backend/internal/domain/identity"
	"github.com/nexumpr/Nexum-Backend/internal/domain/money"
	nexumhttp "github.com/nexumpr/Nexum-Backend/internal/transport/http"
)

// fuenteExportacion implementa export.Fuente leyendo los dobles con estado de esta suite.
type fuenteExportacion struct {
	libro    *libroMayor
	perfiles *perfilesStore
	consent  *consentimientosStore
	onboard  *onboardingStore
	prefs    *preferenciasStore
	notifPre *notifPreferenciasStore
	record   *recordatoriosStore
	notifs   *notificacionesStore
	disp     *dispositivosStore
}

type fila[T any] struct {
	sk string
	v  T
}

// pagina aplica la semántica del puerto: orden ascendente por SK desde `after` (exclusivo), hasta
// `limit` filas, y la SK desde la que continuar (vacía si la colección quedó agotada).
func pagina[T any](filas []fila[T], prefijo, after string, limit int) ([]T, string) {
	sort.Slice(filas, func(i, j int) bool { return filas[i].sk < filas[j].sk })
	var out []T
	ultimo := ""
	restantes := false
	for _, f := range filas {
		if after != "" && strings.HasPrefix(after, prefijo) && f.sk <= after {
			continue
		}
		if len(out) == limit {
			restantes = true
			break
		}
		out = append(out, f.v)
		ultimo = f.sk
	}
	if !restantes {
		return out, ""
	}
	return out, ultimo
}

func (f fuenteExportacion) Movimientos(_ context.Context, u, after string, limit int) ([]appMovements.Movement, string, error) {
	f.libro.mu.Lock()
	defer f.libro.mu.Unlock()
	var filas []fila[appMovements.Movement]
	for _, m := range f.libro.movimientos[u] {
		if !m.Deleted {
			filas = append(filas, fila[appMovements.Movement]{domainDynamo.PrefixMovement + m.ID, m})
		}
	}
	o, n := pagina(filas, domainDynamo.PrefixMovement, after, limit)
	return o, n, nil
}

func (f fuenteExportacion) Aportaciones(_ context.Context, u, after string, limit int) ([]appExport.ContributionRow, string, error) {
	f.libro.mu.Lock()
	defer f.libro.mu.Unlock()
	var filas []fila[appExport.ContributionRow]
	for _, c := range f.libro.aportaciones[u] {
		fila1 := appExport.ContributionRow{ID: c.ID, AmountCents: c.AmountCents, Currency: c.Currency, OccurredAt: c.OccurredAt, Status: c.Status, Version: c.Version}
		for _, a := range c.Allocations {
			fila1.Allocations = append(fila1.Allocations, appExport.AllocationRow{GoalID: a.GoalID, AmountCents: a.AmountCents})
		}
		filas = append(filas, fila[appExport.ContributionRow]{appExport.PrefijoAportacion + c.ID, fila1})
	}
	o, n := pagina(filas, appExport.PrefijoAportacion, after, limit)
	return o, n, nil
}

func (f fuenteExportacion) Recurrentes(_ context.Context, u, after string, limit int) ([]appRecurring.Payment, string, error) {
	f.libro.mu.Lock()
	defer f.libro.mu.Unlock()
	var filas []fila[appRecurring.Payment]
	for _, r := range f.libro.reglas[u] {
		filas = append(filas, fila[appRecurring.Payment]{domainDynamo.PrefixRecurring + r.ID, *r})
	}
	o, n := pagina(filas, domainDynamo.PrefixRecurring, after, limit)
	return o, n, nil
}

func (f fuenteExportacion) Metas(_ context.Context, u, after string, limit int) ([]appGoals.GoalRow, string, error) {
	f.libro.mu.Lock()
	defer f.libro.mu.Unlock()
	var filas []fila[appGoals.GoalRow]
	for _, m := range f.libro.metas[u] {
		if m.Deleted {
			continue
		}
		fecha, err := time.Parse("2006-01-02", m.TargetDate)
		if err != nil {
			return nil, "", err
		}
		sk := domainDynamo.PrefixGoal + m.ID
		filas = append(filas, fila[appGoals.GoalRow]{sk, appGoals.GoalRow{SortKey: sk, Goal: domainGoal.Goal{
			ID: m.ID, UserID: u, Name: m.Name, TargetAmount: money.MustNew(m.TargetCents, "MXN"),
			SavedAmount: money.MustNew(m.SavedCents, "MXN"), OpeningSaved: money.MustNew(m.OpeningCents, "MXN"),
			TargetDate: fecha, Status: domainGoal.Status(m.Status), Version: m.Version, CreatedAt: liAhora, UpdatedAt: liAhora,
		}}})
	}
	o, n := pagina(filas, domainDynamo.PrefixGoal, after, limit)
	return o, n, nil
}

func (f fuenteExportacion) Presupuestos(_ context.Context, u, after string, limit int) ([]appExport.BudgetRow, string, error) {
	f.libro.mu.Lock()
	defer f.libro.mu.Unlock()
	var filas []fila[appExport.BudgetRow]
	for periodo, conjunto := range f.libro.presupuestos[u] {
		for _, it := range conjunto.Items {
			filas = append(filas, fila[appExport.BudgetRow]{appExport.PrefijoPresupuesto + periodo + "#" + it.CategoryID, appExport.BudgetRow{
				CategoryID: it.CategoryID, Period: periodo, LimitAmountCents: it.LimitAmountCents, Currency: conjunto.Currency, Version: conjunto.Version}})
		}
	}
	o, n := pagina(filas, appExport.PrefijoPresupuesto, after, limit)
	return o, n, nil
}

func (f fuenteExportacion) Notificaciones(_ context.Context, u, after string, limit int) ([]appExport.NotificationRow, string, error) {
	f.notifs.mu.Lock()
	defer f.notifs.mu.Unlock()
	var filas []fila[appExport.NotificationRow]
	for _, n := range f.notifs.datos[u] {
		filas = append(filas, fila[appExport.NotificationRow]{appExport.PrefijoNotificacion + skNotif(n), appExport.NotificationRow{
			ID: n.ID, Title: n.Title, Message: n.Message, IsRead: n.IsRead, CreatedAt: n.CreatedAt}})
	}
	o, s := pagina(filas, appExport.PrefijoNotificacion, after, limit)
	return o, s, nil
}

func (f fuenteExportacion) Recordatorios(_ context.Context, u, after string, limit int) ([]appExport.ReminderRow, string, error) {
	f.record.mu.Lock()
	defer f.record.mu.Unlock()
	var filas []fila[appExport.ReminderRow]
	for _, r := range f.record.datos[u] {
		if r.Deleted {
			continue
		}
		var freq *string
		if r.Frequency != nil {
			v := string(*r.Frequency)
			freq = &v
		}
		filas = append(filas, fila[appExport.ReminderRow]{appExport.PrefijoRecordatorio + r.ID, appExport.ReminderRow{
			ID: r.ID, Title: r.Title, DueAt: r.DueAt, Timezone: r.Timezone, Frequency: freq, Active: r.Active, CreatedAt: liAhora, UpdatedAt: liAhora}})
	}
	o, n := pagina(filas, appExport.PrefijoRecordatorio, after, limit)
	return o, n, nil
}

func (f fuenteExportacion) Dispositivos(_ context.Context, u, after string, limit int) ([]appExport.PushDeviceRow, string, error) {
	f.disp.mu.Lock()
	defer f.disp.mu.Unlock()
	var filas []fila[appExport.PushDeviceRow]
	for _, d := range f.disp.dispositivo[u] {
		// Sólo se proyectan los cinco campos del contrato: el sobre del token nunca sale del almacén.
		filas = append(filas, fila[appExport.PushDeviceRow]{appExport.PrefijoDispositivo + d.ID, appExport.PushDeviceRow{
			ID: d.ID, Provider: d.Provider, DeviceLabel: d.DeviceLabel, RegisteredAt: d.RegisteredAt, Active: d.Active}})
	}
	o, n := pagina(filas, appExport.PrefijoDispositivo, after, limit)
	return o, n, nil
}

func (f fuenteExportacion) Perfil(ctx context.Context, u string) (*appProfile.Profile, error) {
	r, err := f.perfiles.LoadProfile(ctx, u)
	if err != nil || r == nil {
		return nil, err
	}
	return &appProfile.Profile{ID: r.UserID, Email: r.Email, DisplayName: r.DisplayName, EmailVerified: r.EmailVerified, CreatedAt: r.CreatedAt, Version: r.Version}, nil
}

func (f fuenteExportacion) Ingreso(ctx context.Context, u string) (*appIdentity.IncomeSnapshot, error) {
	return f.perfiles.LoadIncome(ctx, u)
}

func (f fuenteExportacion) Consentimientos(_ context.Context, u string) ([]appPrivacy.ConsentRecord, error) {
	f.consent.mu.Lock()
	defer f.consent.mu.Unlock()
	return append([]appPrivacy.ConsentRecord(nil), f.consent.datos[u]...), nil
}

func (f fuenteExportacion) Onboarding(ctx context.Context, u string) (*appOnboarding.State, error) {
	estado, err := appOnboarding.NewService(f.onboard).WithClock(func() time.Time { return liAhora }).Get(ctx, u)
	if err != nil {
		if err == appOnboarding.ErrNotFound {
			return nil, nil
		}
		return nil, err
	}
	return estado, nil
}

func (f fuenteExportacion) Preferencias(ctx context.Context, u string) (*appPrefs.Preferences, error) {
	return f.prefs.LoadPreferences(ctx, u)
}

func (f fuenteExportacion) PreferenciasNotificacion(ctx context.Context, u string) (*appExport.NotificationPreferencesRow, error) {
	p, err := f.notifPre.Load(ctx, u)
	if err != nil || p == nil {
		return nil, err
	}
	fila1 := &appExport.NotificationPreferencesRow{
		PushEnabled: p.PushEnabled, EmailEnabled: p.EmailEnabled, ReminderEnabled: p.ReminderEnabled, BudgetAlerts: p.BudgetAlerts,
		GoalUpdates: p.GoalUpdates, RecurringReminders: p.RecurringReminders, StreakReminders: p.StreakReminders, TimeZone: p.TimeZone, Version: p.Version,
	}
	if p.QuietHours != nil {
		fila1.QuietHours = &appExport.QuietHoursRow{Enabled: p.QuietHours.Enabled, Start: p.QuietHours.Start, End: p.QuietHours.End}
	}
	return fila1, nil
}

func TestRouterExportacionE020(t *testing.T) {
	libro := libroConMetas(t)
	e := entornoMovimientos(t, libro)
	clave := make([]byte, 32)
	if _, err := rand.Read(clave); err != nil {
		t.Fatal(err)
	}
	sellador, err := cryptoAdapter.NuevoSealer(base64.StdEncoding.EncodeToString(clave))
	if err != nil {
		t.Fatal(err)
	}
	fu := fuenteExportacion{
		libro: libro,
		perfiles: &perfilesStore{perfil: map[string]*appProfile.Record{
			tokUsuarioA: {UserID: tokUsuarioA, Email: "ana@example.test", DisplayName: "Ana", EmailVerified: true, CreatedAt: liAhora, HasCreatedAt: true, Version: 1, HasVersion: true},
			tokUsuarioB: {UserID: tokUsuarioB, Email: "beto@example.test", DisplayName: "Beto", CreatedAt: liAhora, HasCreatedAt: true, Version: 1, HasVersion: true},
		}, ingreso: map[string]*appIdentity.IncomeSnapshot{tokUsuarioA: {AmountCents: 1850050, Frequency: domainIdentity.FrequencyMonthly, Version: 2}}},
		consent:  &consentimientosStore{datos: map[string][]appPrivacy.ConsentRecord{}},
		onboard:  &onboardingStore{datos: map[string]*appOnboarding.Record{}},
		prefs:    &preferenciasStore{datos: map[string]appPrefs.Preferences{tokUsuarioA: {Locale: "es-MX", Timezone: "America/Mexico_City", Version: 2, HasVersion: true}}},
		notifPre: &notifPreferenciasStore{datos: map[string]appNotifPrefs.Preferences{tokUsuarioA: {PushEnabled: true, ReminderEnabled: true, BudgetAlerts: true, Version: 3, QuietHours: &appNotifPrefs.QuietHours{Enabled: true, Start: "22:00", End: "07:00"}, TimeZone: "America/Mexico_City"}}},
		record:   &recordatoriosStore{datos: map[string]map[string]*appReminders.Reminder{}, idem: map[string]appReminders.IdempotencyRecord{}},
		notifs:   nuevoNotificacionesStore(),
		disp:     &dispositivosStore{dispositivo: map[string]map[string]*appPush.Device{}, idem: map[string]appPush.IdempotencyRecord{}},
	}
	// Singletons y colecciones sembrados directamente en su doble.
	fu.consent.datos[tokUsuarioA] = []appPrivacy.ConsentRecord{
		{SortKey: "CONSENT#1", ID: "c-1", NoticeVersion: "2026-11-v3", Purpose: "analytics", Granted: true, RecordedAt: liAhora},
		{SortKey: "CONSENT#2", ID: "c-2", NoticeVersion: "2026-11-v3", Purpose: "marketing", Granted: false, RecordedAt: liAhora},
	}
	fu.onboard.datos[tokUsuarioA] = &appOnboarding.Record{CompletedSteps: []string{"profile", "income"}, Version: 2, HasVersion: true, Configured: true}
	libro.sembrarRegla(tokUsuarioA, appRecurring.Payment{ID: "018f90ef-08e5-7a68-b09f-0000000000c1", Name: "Renta", AmountCents: 800000, Currency: "MXN", Frequency: domainIdentity.FrequencyMonthly, NextDueDate: liDia(25), Active: true, Version: 1, Type: "expense", StartDate: liDia(1)})
	libro.sembrarRegla(tokUsuarioA, appRecurring.Payment{ID: "018f90ef-08e5-7a68-b09f-0000000000c2", Name: "Gimnasio", AmountCents: 59900, Currency: "MXN", Frequency: domainIdentity.FrequencyMonthly, NextDueDate: liDia(28), Active: true, Version: 1, Type: "expense", StartDate: liDia(1)})
	for i := 0; i < 2; i++ {
		fu.notifs.sembrar(tokUsuarioA, appNotif.Notification{ID: fmt.Sprintf("018f90ef-08e5-7a68-b098-%012d", i), Title: fmt.Sprintf("Aviso %d", i), Message: "mensaje", Type: appNotif.TypeBudget, CreatedAt: liAhora.Add(-time.Duration(i) * time.Hour)})
		fu.record.datos[tokUsuarioA] = map[string]*appReminders.Reminder{}
	}
	for i := 0; i < 2; i++ {
		id := fmt.Sprintf("018f90ef-08e5-7a68-b0a1-%012d", i)
		fu.record.datos[tokUsuarioA][id] = &appReminders.Reminder{ID: id, Title: fmt.Sprintf("Recordatorio %d", i), DueAt: liAhora.Add(24 * time.Hour), Timezone: "America/Mexico_City", Active: true, Version: 1}
	}
	cifrado, err := sellador.Sellar(strings.Repeat("t", 80), tokUsuarioA+"|dispositivo-1")
	if err != nil {
		t.Fatal(err)
	}
	fu.disp.dispositivo[tokUsuarioA] = map[string]*appPush.Device{"dispositivo-1": {ID: "dispositivo-1", Provider: "fcm", DeviceLabel: "Pixel", RegisteredAt: liAhora, Active: true, TokenCipher: cifrado, TokenFingerprint: "huella-interna"}}
	// Datos de otro titular: jamás deben aparecer en la exportación de A.
	libro.sembrarMovimiento(tokUsuarioB, appMovements.Movement{ID: "018f90ef-08e5-7a68-b09f-0000000000b9", Type: appMovements.TypeExpense, AmountCents: 777, Currency: "MXN", CategoryID: "otros", OccurredAt: liDia(5), Version: 1})

	servicio := appExport.NewService(fu).WithCursorSecret([]byte(liClaveCursor)).WithClock(func() time.Time { return liAhora })
	e.router.HandleFunc(http.MethodGet, "/users/me/export", nexumhttp.NewExportHandler(servicio, e.tokens, e.sesiones, nil, e.logger).ServeHTTP)
	a, b := e.tokenA(), e.tokenB()
	e.exigirSinCredencial(t, "GET", "/users/me/export", "")

	// Un movimiento, una aportación y un presupuesto nacen por los endpoints reales.
	e.llamar("POST", "/movements", a, cuerpoMov("expense", "250.75", "comida", "cena", "2026-11-12T10:00:00Z"), idem("idem-export-mov-0001")).exigirCodigo(t, 201)
	e.llamar("POST", "/goal-contributions", a, cuerpoAportacion("200.00", [2]string{liMetaA, "200.00"}), idem("idem-export-apo-0001")).exigirCodigo(t, 201)
	e.llamar("PUT", "/budgets", a, `{"period":"2026-11","currency":"MXN","budgets":[{"categoryId":"comida","limitAmount":"1000.00"},{"categoryId":"transporte","limitAmount":"500.00"}]}`, map[string]string{"If-Match": `"b2026-11-0"`}).exigirCodigo(t, 200)

	// Esperado por colección: 4 movimientos (2 sembrados + E028 + el ahorro ligado que crea E044) + 1 aportación + 2 recurrentes + 2 metas
	// + 2 presupuestos + 2 notificaciones + 2 recordatorios + 1 dispositivo = 16 filas paginadas.
	esperado := map[string]int{"movements": 4, "contributions": 1, "recurringPayments": 2, "goals": 2, "budgets": 2, "notifications": 2, "reminders": 2, "pushDevices": 1}

	t.Run("E020_recorre_las_8_colecciones_con_singletons_en_cada_pagina", func(t *testing.T) {
		contados := map[string]int{}
		ids := map[string]bool{}
		cursor := ""
		paginas := 0
		for {
			ruta := "/users/me/export?limit=4"
			if cursor != "" {
				ruta += "&cursor=" + cursor
			}
			r := e.llamar("GET", ruta, a, "", nil)
			r.exigirCodigo(t, 200)
			if r.Header().Get("Cache-Control") != "private, no-store" {
				t.Fatalf("Cache-Control: %q", r.Header().Get("Cache-Control"))
			}
			o := r.objeto(t)
			claves := []string{"profile", "exportedAt", "movements", "contributions", "recurringPayments", "goals", "budgets", "consents", "income", "onboarding", "preferences", "notifications", "reminders", "pushDevices", "notificationPreferences"}
			if _, hay := o["nextCursor"]; hay {
				claves = append(claves, "nextCursor")
			}
			exigirClaves(t, "E020", o, claves...)
			paginas++
			total := 0
			for col := range esperado {
				items := o[col].([]any)
				total += len(items)
				for _, it := range items {
					m := it.(map[string]any)
					clave := col + "/" + fmt.Sprint(m["id"], m["categoryId"], m["period"])
					if ids[clave] {
						t.Fatalf("duplicado entre páginas: %s", clave)
					}
					ids[clave] = true
					contados[col]++
				}
			}
			if total > 4 {
				t.Fatalf("la página excede el límite: %d", total)
			}
			// Los singletons completos viajan en cada página.
			if len(o["consents"].([]any)) != 2 || o["income"] == nil || o["onboarding"] == nil || o["preferences"] == nil || o["notificationPreferences"] == nil {
				t.Fatalf("los singletons deben viajar completos en cada página: %v", o)
			}
			c, _ := o["nextCursor"].(string)
			if c == "" {
				break
			}
			cursor = c
			if paginas > 10 {
				t.Fatal("la paginación no termina")
			}
		}
		for col, n := range esperado {
			if contados[col] != n {
				t.Fatalf("colección %s: %d filas, esperadas %d (%v)", col, contados[col], n, contados)
			}
		}
		if paginas != 4 {
			t.Fatalf("16 filas con limit=4 deben ocupar 4 páginas: %d", paginas)
		}
	})
	t.Run("E020_contenido_exacto_decimales_y_sin_campos_internos", func(t *testing.T) {
		r := e.llamar("GET", "/users/me/export?limit=100", a, "", nil)
		r.exigirCodigo(t, 200)
		cuerpo := r.Body.String()
		for _, prohibido := range []string{"tokenCipher", "tokenFingerprint", "huella-interna", "passwordHash", "sessionEpoch", strings.Repeat("t", 20), "ana@example.test\"," + "\"passwordHash"} {
			if strings.Contains(cuerpo, prohibido) {
				t.Fatalf("la exportación no debe contener %q", prohibido)
			}
		}
		if strings.Contains(cuerpo, "0000000000b9") || strings.Contains(cuerpo, "7.77") || strings.Contains(cuerpo, "Bici") || strings.Contains(cuerpo, "9999.00") || strings.Contains(cuerpo, "Beto") {
			t.Fatal("la exportación de A no contiene datos de B")
		}
		o := r.objeto(t)
		if o["nextCursor"] != nil {
			t.Fatal("con limit=100 todo cabe en una página")
		}
		p := o["profile"].(map[string]any)
		exigirClaves(t, "E020.profile", p, "id", "email", "displayName", "emailVerified", "createdAt", "version")
		if len(p) != 6 || p["displayName"] != "Ana" {
			t.Fatalf("perfil con exactamente 6 campos: %v", p)
		}
		inc := o["income"].(map[string]any)
		exigirWire(t, "E020.income.amount", inc["amount"].(string), "18500.50")
		if inc["frequency"] != "monthly" || inc["version"].(float64) != 2 {
			t.Fatalf("ingreso inesperado: %v", inc)
		}
		sumaGastos := 0
		for _, it := range o["movements"].([]any) {
			m := it.(map[string]any)
			if m["description"] == "cena" {
				exigirWire(t, "E020.movement.amount", m["amount"].(string), "250.75")
				sumaGastos++
			}
		}
		if sumaGastos != 1 {
			t.Fatal("el movimiento creado por E028 debe aparecer una sola vez con su importe exacto")
		}
		ap := o["contributions"].([]any)[0].(map[string]any)
		exigirWire(t, "E020.contribution.amount", ap["amount"].(string), "200.00")
		if ap["status"] != "active" || ap["allocations"].([]any)[0].(map[string]any)["goalId"] != liMetaA {
			t.Fatalf("aportación inesperada: %v", ap)
		}
		for _, it := range o["goals"].([]any) {
			m := it.(map[string]any)
			if m["id"] == liMetaA {
				exigirWire(t, "E020.goal.saved", m["savedAmount"].(string), "200.00") // el efecto de E044 está en la exportación
			}
		}
		dev := o["pushDevices"].([]any)[0].(map[string]any)
		if len(dev) != 5 || dev["deviceLabel"] != "Pixel" {
			t.Fatalf("dispositivo con 5 campos y sin token: %v", dev)
		}
	})
	t.Run("E020_validacion_de_cursor_limite_y_aislamiento", func(t *testing.T) {
		e.llamar("GET", "/users/me/export?limit=0", a, "", nil).exigirError(t, 400, "INVALID_REQUEST")
		e.llamar("GET", "/users/me/export?limit=101", a, "", nil).exigirError(t, 400, "INVALID_REQUEST")
		e.llamar("GET", "/users/me/export?limit=abc", a, "", nil).exigirCodigo(t, 400)
		e.llamar("GET", "/users/me/export?cursor=corto", a, "", nil).exigirCodigo(t, 400)
		e.llamar("GET", "/users/me/export?cursor="+strings.Repeat("A", 40), a, "", nil).exigirError(t, 400, "INVALID_REQUEST")
		c, _ := e.llamar("GET", "/users/me/export?limit=2", a, "", nil).objeto(t)["nextCursor"].(string)
		if c == "" {
			t.Fatal("limit=2 debe dejar cursor")
		}
		e.llamar("GET", "/users/me/export?limit=2&cursor="+c, b, "", nil).exigirError(t, 400, "INVALID_REQUEST") // cursor de otro titular
		ob := e.llamar("GET", "/users/me/export?limit=100", b, "", nil)
		ob.exigirCodigo(t, 200)
		o := ob.objeto(t)
		if o["profile"].(map[string]any)["id"] != tokUsuarioB || len(o["movements"].([]any)) != 2 || len(o["goals"].([]any)) != 1 || o["income"] != nil || o["onboarding"] != nil {
			t.Fatalf("B sólo exporta lo suyo y los singletons ausentes salen nulos: %v", o)
		}
		delete(fu.perfiles.perfil, tokUsuarioB)
		e.llamar("GET", "/users/me/export", b, "", nil).exigirCodigo(t, 404)
	})
}
