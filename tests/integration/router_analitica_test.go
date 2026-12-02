package integration_test

// Integración HTTP nivel 1 de E052-E056 (analítica) sobre el Router real, el servicio de analítica
// real (con el modelo K-Means embebido, `ml.Load`) y el MISMO libroMayor/almacén de movimientos de
// E027-E031: un movimiento creado por E028 o eliminado por E031 cambia lo que ven las analíticas;
// la racha (E056) lee las aportaciones reales creadas por E044. Sin DynamoDB.

import (
	"context"
	"fmt"
	"net/http"
	"testing"
	"time"

	appAnalytics "github.com/nexumpr/Nexum-Backend/internal/application/analytics"
	nexumhttp "github.com/nexumpr/Nexum-Backend/internal/transport/http"
)

// zonaDelLibro implementa analytics.TimezoneSource con la zona del libro.
type zonaDelLibro struct{ libro *libroMayor }

func (z zonaDelLibro) LoadTimezone(context.Context, string) (string, error) { return z.libro.zona, nil }

func entornoAnalitica(t *testing.T, libro *libroMayor) *entornoHTTP {
	t.Helper()
	e := entornoMovimientos(t, libro)
	fuente := &movimientosHTTP{libro: libro, idem: map[string]registroAltaMov{}}
	servicio := appAnalytics.NewService(fuente).WithClock(func() time.Time { return liAhora })
	racha := appAnalytics.NewService(nil).WithClock(func() time.Time { return liAhora }).
		WithSavings(aportacionesDelLibro{libro}, zonaDelLibro{libro})
	r, tk, se, lg := e.router, e.tokens, e.sesiones, e.logger
	r.HandleFunc(http.MethodGet, "/analytics/insights", nexumhttp.NewAnalyticsInsightsHandler(servicio, tk, se, nil, lg).ServeHTTP)
	r.HandleFunc(http.MethodGet, "/analytics/categories", nexumhttp.NewAnalyticsCategoriesHandler(servicio, tk, se, nil, lg).ServeHTTP)
	r.HandleFunc(http.MethodGet, "/analytics/spending-patterns", nexumhttp.NewAnalyticsPatternsHandler(servicio, tk, se, nil, lg).ServeHTTP)
	r.HandleFunc(http.MethodGet, "/analytics/recommendations", nexumhttp.NewAnalyticsRecommendationsHandler(servicio, tk, se, nil, lg).ServeHTTP)
	r.HandleFunc(http.MethodGet, "/analytics/savings-streak", nexumhttp.NewAnalyticsSavingsHandler(racha, tk, se, nil, lg).ServeHTTP)
	return e
}

func TestRouterAnaliticaE052aE056(t *testing.T) {
	libro := nuevoLibroMayor("UTC")
	e := entornoAnalitica(t, libro)
	a, b := e.tokenA(), e.tokenB()
	for _, ruta := range []string{"/analytics/insights", "/analytics/categories", "/analytics/spending-patterns", "/analytics/recommendations", "/analytics/savings-streak"} {
		e.exigirSinCredencial(t, "GET", ruta, "")
	}
	alta := func(clave, tipo, importe, categoria, momento string) string {
		r := e.llamar("POST", "/movements", a, cuerpoMov(tipo, importe, categoria, "mov "+clave, momento), idem("idem-analitica-"+clave))
		r.exigirCodigo(t, 201)
		return cadena(t, "E028", r.objeto(t), "id")
	}

	t.Run("sin_datos_respuestas_vacias_honestas", func(t *testing.T) {
		if n := len(e.llamar("GET", "/analytics/categories?period=2026-11", a, "", nil).objeto(t)["items"].([]any)); n != 0 {
			t.Fatalf("E053 sin gastos: %d", n)
		}
		ins := e.llamar("GET", "/analytics/insights?period=2026-11", a, "", nil).objeto(t)
		if ins["enoughData"] != false || ins["minimumSamples"].(float64) != 12 || len(ins["items"].([]any)) != 0 {
			t.Fatalf("E052 no inventa insights sin muestras: %v", ins)
		}
		rec := e.llamar("GET", "/analytics/recommendations?period=2026-11", a, "", nil).objeto(t)
		if rec["hasEnoughData"] != false || len(rec["items"].([]any)) != 0 {
			t.Fatalf("E055 no inventa recomendaciones sin historial: %v", rec)
		}
		if n := len(e.llamar("GET", "/analytics/spending-patterns?period=2026-11", a, "", nil).objeto(t)["items"].([]any)); n != 0 {
			t.Fatalf("E054 sin gastos: %d", n)
		}
		rc := e.llamar("GET", "/analytics/savings-streak", a, "", nil).objeto(t)
		exigirClaves(t, "E056", rc, "days", "timezone", "asOfDate")
		if rc["days"].(float64) != 0 || rc["timezone"] != "UTC" || rc["asOfDate"] != "2026-11-19" {
			t.Fatalf("E056 sin aportaciones: %v", rc)
		}
	})
	t.Run("E053_reparto_exacto_100_por_ciento_con_decimal", func(t *testing.T) {
		alta("c1", "expense", "600.00", "comida", "2026-11-02T10:00:00Z")
		alta("c2", "expense", "300.00", "transporte", "2026-11-03T10:00:00Z")
		alta("c3", "expense", "100.00", "otros", "2026-11-04T10:00:00Z")
		alta("c4", "income", "9000.00", "ingreso", "2026-11-05T10:00:00Z") // el ingreso no es gasto
		r := e.llamar("GET", "/analytics/categories?period=2026-11", a, "", nil)
		r.exigirCodigo(t, 200)
		porc := map[string]float64{}
		importe := map[string]string{}
		suma := 0.0
		for _, it := range r.objeto(t)["items"].([]any) {
			m := it.(map[string]any)
			exigirClaves(t, "E053.item", m, "categoryId", "period", "amount", "currency", "percentage")
			porc[m["categoryId"].(string)] = m["percentage"].(float64)
			importe[m["categoryId"].(string)] = m["amount"].(string)
			suma += m["percentage"].(float64)
		}
		if porc["comida"] != 60 || porc["transporte"] != 30 || porc["otros"] != 10 || suma != 100 || len(porc) != 3 {
			t.Fatalf("reparto inesperado: %v", porc)
		}
		exigirWire(t, "E053.comida.amount", importe["comida"], "600.00")
		e.llamar("GET", "/analytics/categories?period=2026-13", a, "", nil).exigirCodigo(t, 400)
		if n := len(e.llamar("GET", "/analytics/categories?period=2026-11", b, "", nil).objeto(t)["items"].([]any)); n != 0 {
			t.Fatalf("B no ve gastos de A: %d", n)
		}
	})
	t.Run("E031_elimina_y_E053_deja_de_contar", func(t *testing.T) {
		id := alta("c5", "expense", "100.00", "ocio", "2026-11-06T10:00:00Z")
		before := e.llamar("GET", "/analytics/categories?period=2026-11", a, "", nil).objeto(t)["items"].([]any)
		if len(before) != 4 {
			t.Fatalf("con ocio hay 4 categorías: %d", len(before))
		}
		e.llamar("DELETE", "/movements/"+id, a, "", nil).exigirCodigo(t, 204)
		if after := e.llamar("GET", "/analytics/categories?period=2026-11", a, "", nil).objeto(t)["items"].([]any); len(after) != 3 {
			t.Fatalf("el eliminado no cuenta: %d", len(after))
		}
	})
	t.Run("E052_E054_E055_con_historial_suficiente", func(t *testing.T) {
		for i := 0; i < 14; i++ {
			alta(fmt.Sprintf("m%02d", i), "expense", "50.00", "comida", fmt.Sprintf("2026-11-%02dT12:00:00Z", 7+i%12))
		}
		ins := e.llamar("GET", "/analytics/insights?period=2026-11", a, "", nil)
		ins.exigirCodigo(t, 200)
		oi := ins.objeto(t)
		if oi["enoughData"] != true || len(oi["items"].([]any)) == 0 {
			t.Fatalf("con ≥12 movimientos debe haber insights: %v", oi)
		}
		for _, it := range oi["items"].([]any) {
			exigirClaves(t, "E052.item", it.(map[string]any), "id", "title", "explanation", "period", "evidenceCount", "modelVersion")
		}
		pat := e.llamar("GET", "/analytics/spending-patterns?period=2026-11", a, "", nil).objeto(t)["items"].([]any)
		if len(pat) == 0 {
			t.Fatal("E054: la categoría comida con gastos en varias fechas debe formar un patrón")
		}
		p0 := pat[0].(map[string]any)
		exigirClaves(t, "E054.item", p0, "categoryId", "description", "sampleSize", "period")
		if p0["categoryId"] != "comida" || p0["sampleSize"].(float64) < 3 {
			t.Fatalf("patrón inesperado: %v", p0)
		}
		r1 := e.llamar("GET", "/analytics/recommendations?period=2026-11", a, "", nil)
		r1.exigirCodigo(t, 200)
		r2 := e.llamar("GET", "/analytics/recommendations?period=2026-11", a, "", nil)
		if r1.Body.String() != r2.Body.String() {
			t.Fatal("E055 debe ser determinista para los mismos datos")
		}
		or := r1.objeto(t)
		if or["hasEnoughData"] != true {
			t.Fatalf("E055 con historial debe declarar datos suficientes: %v", or)
		}
		for _, it := range or["items"].([]any) {
			exigirClaves(t, "E055.item", it.(map[string]any), "id", "title", "reason", "disclaimer", "modelVersion")
		}
		// Aislamiento: B sigue sin datos.
		if ob := e.llamar("GET", "/analytics/insights?period=2026-11", b, "", nil).objeto(t); ob["enoughData"] != false {
			t.Fatalf("B no debe heredar el historial de A: %v", ob)
		}
	})
	t.Run("E056_racha_con_aportaciones_reales_E044", func(t *testing.T) {
		libro.sembrarMeta(liUsuario, metaLibro{ID: liMetaA, Name: "Viaje", TargetCents: 1000000, Currency: "MXN", TargetDate: "2027-12-31", Status: "active", Version: 1})
		for i, dia := range []string{"2026-11-19", "2026-11-18", "2026-11-17", "2026-11-14"} {
			cuerpo := `{"amount":"10.00","currency":"MXN","occurredAt":"` + dia + `T09:00:00Z","allocations":[{"goalId":"` + liMetaA + `","amount":"10.00"}]}`
			e.llamar("POST", "/goal-contributions", a, cuerpo, idem(fmt.Sprintf("idem-racha-0000000%d", i))).exigirCodigo(t, 201)
		}
		r := e.llamar("GET", "/analytics/savings-streak", a, "", nil).objeto(t)
		if r["days"].(float64) != 3 || r["asOfDate"] != "2026-11-19" {
			t.Fatalf("racha esperada de 3 días consecutivos hasta hoy: %v", r)
		}
		if rb := e.llamar("GET", "/analytics/savings-streak", b, "", nil).objeto(t); rb["days"].(float64) != 0 {
			t.Fatalf("B no hereda la racha: %v", rb)
		}
		// Revertir la aportación de hoy rompe la racha.
		lista := e.llamar("GET", "/goal-contributions?limit=100", a, "", nil).objeto(t)["items"].([]any)
		for _, it := range lista {
			m := it.(map[string]any)
			if m["occurredAt"].(string)[:10] == "2026-11-19" {
				e.llamar("POST", "/goal-contributions/"+m["id"].(string)+"/reverse", a, `{"reason":"prueba"}`, idem("idem-racha-reversion-01")).exigirCodigo(t, 200)
			}
		}
		if r := e.llamar("GET", "/analytics/savings-streak", a, "", nil).objeto(t); r["days"].(float64) != 0 {
			t.Fatalf("sin aportación vigente hoy la racha es 0: %v", r)
		}
	})
}
