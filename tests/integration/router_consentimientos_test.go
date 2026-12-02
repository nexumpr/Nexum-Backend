package integration_test

// Integración HTTP nivel 1 de E016/E017 (consentimientos) sobre el Router real, servicios reales y
// un almacén con estado compartido (lo escrito por E017 es lo que lista E016, por titular). Sin
// DynamoDB. El historial es de sólo adición: cada decisión conserva su registro.

import (
	"context"
	"net/http"
	"net/url"
	"sort"
	"sync"
	"testing"
	"time"

	appPrivacy "github.com/nexumpr/Nexum-Backend/internal/application/privacy"
	nexumhttp "github.com/nexumpr/Nexum-Backend/internal/transport/http"
)

type consentimientosStore struct {
	mu    sync.Mutex
	datos map[string][]appPrivacy.ConsentRecord
}

func (s *consentimientosStore) AppendConsent(_ context.Context, d appPrivacy.ConsentDecision) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	for _, r := range s.datos[d.UserID] {
		if r.ID == d.ID {
			return appPrivacy.ErrConsentConflict
		}
	}
	s.datos[d.UserID] = append(s.datos[d.UserID], appPrivacy.ConsentRecord{
		SortKey: "CONSENT#" + d.RecordedAt.UTC().Format("2006-01-02T15:04:05.000000000Z") + "#" + d.ID,
		ID:      d.ID, NoticeVersion: d.NoticeVersion, Purpose: d.Purpose, Granted: d.Granted, RecordedAt: d.RecordedAt,
	})
	return nil
}

func (s *consentimientosStore) ListUserConsents(_ context.Context, u, startSK string, limit int) ([]appPrivacy.ConsentRecord, string, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	var candidatos []appPrivacy.ConsentRecord
	for _, r := range s.datos[u] {
		if startSK == "" || r.SortKey > startSK {
			candidatos = append(candidatos, r)
		}
	}
	sort.Slice(candidatos, func(i, j int) bool { return candidatos[i].SortKey < candidatos[j].SortKey })
	if len(candidatos) > limit {
		return candidatos[:limit], candidatos[limit-1].SortKey, nil
	}
	return candidatos, "", nil
}

func TestRouterConsentimientosE016E017(t *testing.T) {
	e := nuevoEntornoHTTP(t)
	almacen := &consentimientosStore{datos: map[string][]appPrivacy.ConsentRecord{}}
	reloj := liAhora
	var mu sync.Mutex
	escritura := appPrivacy.NewConsentsWriteService(almacen).WithClock(func() time.Time {
		mu.Lock()
		defer mu.Unlock()
		reloj = reloj.Add(time.Second) // cada decisión tiene un instante distinto y ordenable
		return reloj
	})
	lectura := appPrivacy.NewConsentsService(almacen, []byte(liClaveCursor)).WithClock(func() time.Time { return liAhora })
	e.router.HandleFunc(http.MethodGet, "/users/me/consents", nexumhttp.NewConsentsHandler(lectura, e.tokens, e.sesiones, nil, e.logger).ServeHTTP)
	e.router.HandleFunc(http.MethodPost, "/users/me/consents", nexumhttp.NewConsentsWriteHandler(escritura, e.tokens, e.sesiones, nil, e.logger).ServeHTTP)
	a, b := e.tokenA(), e.tokenB()
	cuerpo := func(proposito string, concedido bool) string {
		c := "false"
		if concedido {
			c = "true"
		}
		return `{"noticeVersion":"2026-11-v3","purpose":"` + proposito + `","granted":` + c + `}`
	}
	e.exigirSinCredencial(t, "GET", "/users/me/consents", "")
	e.exigirSinCredencial(t, "POST", "/users/me/consents", cuerpo("analytics", true))

	t.Run("E016_sin_historial_lista_vacia", func(t *testing.T) {
		r := e.llamar("GET", "/users/me/consents", a, "", nil)
		r.exigirCodigo(t, 200)
		if n := len(r.objeto(t)["items"].([]any)); n != 0 {
			t.Fatalf("sin decisiones: %d", n)
		}
	})
	t.Run("E017_registro_validacion_y_denegacion_explicita", func(t *testing.T) {
		e.llamar("POST", "/users/me/consents", a, `{"noticeVersion":"2026-11-v3","purpose":"analytics"}`, nil).exigirCodigo(t, 422)
		e.llamar("POST", "/users/me/consents", a, cuerpo("marketing", true), nil).exigirCodigo(t, 422)
		e.llamar("POST", "/users/me/consents", a, `{"noticeVersion":"","purpose":"analytics","granted":true}`, nil).exigirCodigo(t, 422)
		e.llamar("POST", "/users/me/consents", a, `{"noticeVersion":"2026-11-v3","purpose":"analytics","granted":"si"}`, nil).exigirCodigo(t, 400)
		if len(almacen.datos[tokUsuarioA]) != 0 {
			t.Fatal("las solicitudes rechazadas no escriben")
		}
		r := e.llamar("POST", "/users/me/consents", a, cuerpo("analytics", false), nil)
		r.exigirCodigo(t, 201)
		o := r.objeto(t)
		exigirClaves(t, "E017", o, "id", "noticeVersion", "purpose", "granted", "recordedAt")
		if o["granted"] != false || o["purpose"] != "analytics" || o["noticeVersion"] != "2026-11-v3" {
			t.Fatalf("la denegación explícita debe conservarse: %v", o)
		}
		e.llamar("POST", "/users/me/consents", a, cuerpo("analytics", true), nil).exigirCodigo(t, 201)
		e.llamar("POST", "/users/me/consents", a, cuerpo("notifications", true), nil).exigirCodigo(t, 201)
		if len(almacen.datos[tokUsuarioA]) != 3 {
			t.Fatalf("el historial es de sólo adición: %d", len(almacen.datos[tokUsuarioA]))
		}
	})
	t.Run("E016_historial_paginado_aislado_y_coherente_con_E017", func(t *testing.T) {
		e.llamar("POST", "/users/me/consents", b, cuerpo("privacyNotice", true), nil).exigirCodigo(t, 201)
		p1 := e.llamar("GET", "/users/me/consents?limit=2", a, "", nil)
		p1.exigirCodigo(t, 200)
		o1 := p1.objeto(t)
		cursor, _ := o1["nextCursor"].(string)
		if len(o1["items"].([]any)) != 2 || cursor == "" {
			t.Fatalf("página 1: %v", o1)
		}
		o2 := e.llamar("GET", "/users/me/consents?limit=2&cursor="+url.QueryEscape(cursor), a, "", nil).objeto(t)
		vistos := map[string]bool{}
		for _, it := range append(o1["items"].([]any), o2["items"].([]any)...) {
			m := it.(map[string]any)
			exigirClaves(t, "E016.item", m, "id", "noticeVersion", "purpose", "granted", "recordedAt")
			if vistos[m["id"].(string)] {
				t.Fatalf("duplicado: %v", m["id"])
			}
			vistos[m["id"].(string)] = true
			if m["purpose"] == "privacyNotice" {
				t.Fatal("el historial de B no puede aparecer en el de A")
			}
		}
		if len(vistos) != 3 {
			t.Fatalf("A tiene 3 decisiones: %d", len(vistos))
		}
		e.llamar("GET", "/users/me/consents?limit=2&cursor="+url.QueryEscape(cursor), b, "", nil).exigirError(t, 400, "INVALID_REQUEST")
		e.llamar("GET", "/users/me/consents?limit=3&cursor="+url.QueryEscape(cursor), a, "", nil).exigirError(t, 400, "INVALID_REQUEST")
		e.llamar("GET", "/users/me/consents?limit=0", a, "", nil).exigirCodigo(t, 400)
		e.llamar("GET", "/users/me/consents?limit=101", a, "", nil).exigirCodigo(t, 400)
		if n := len(e.llamar("GET", "/users/me/consents", b, "", nil).objeto(t)["items"].([]any)); n != 1 {
			t.Fatalf("B ve sólo la suya: %d", n)
		}
	})
}
