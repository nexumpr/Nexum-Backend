package application_test

import (
	"context"
	"encoding/json"
	"errors"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/nexumpr/Nexum-Backend/internal/application/pushdevices"
)

// Pruebas de pushdevices.hashPayload v1 (colision demostrada) y v2 (prefijo de longitud).
// Todas usan FAKES en memoria (no DynamoDB real) y datos sinteticos.

type pushFakeStore struct {
	mu   sync.Mutex
	idem map[string]*pushdevices.IdempotencyRecord
	devs int
}

func newPushFakeStore() *pushFakeStore {
	return &pushFakeStore{idem: map[string]*pushdevices.IdempotencyRecord{}}
}

func (s *pushFakeStore) LoadIdempotency(_ context.Context, u, k string, _ time.Time) (*pushdevices.IdempotencyRecord, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.idem[u+"|"+k], nil
}
func (s *pushFakeStore) FindActiveByLabel(context.Context, string, string, string) (*pushdevices.Device, error) {
	return nil, nil
}

// Register imita la condicion attribute_not_exists de la transaccion real.
func (s *pushFakeStore) Register(_ context.Context, w pushdevices.RegisterWrite) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	if _, ok := s.idem[w.UserID+"|"+w.IdempotencyKey]; ok {
		return pushdevices.ErrIdempotencyCondition
	}
	s.idem[w.UserID+"|"+w.IdempotencyKey] = &pushdevices.IdempotencyRecord{
		DeviceID: w.Device.ID, PayloadHash: w.PayloadHash, PayloadHashV2: w.PayloadHashV2,
		ResponseJSON: w.ResponseJSON, ExpiresAt: w.Now.Add(w.TTL).Unix(),
	}
	s.devs++
	return nil
}
func (s *pushFakeStore) GetDevice(context.Context, string, string) (*pushdevices.Device, error) {
	return nil, nil
}
func (s *pushFakeStore) Revoke(context.Context, string, string, time.Time) (bool, error) {
	return false, nil
}

type pushFakeSealer struct{}

func (pushFakeSealer) Sellar(token, _ string) ([]byte, error) { return []byte("sealed:" + token), nil }

const (
	pushUserA = "11111111-2222-4333-8444-555555555555"
	pushUserB = "99999999-2222-4333-8444-555555555555"
	pushKey   = "clave-sintetica-push-0001"
)

func pushSvc(store *pushFakeStore) *pushdevices.Service {
	ahora := time.Date(2026, 11, 22, 12, 0, 0, 0, time.UTC)
	return pushdevices.NewService(store, pushFakeSealer{}).WithClock(func() time.Time { return ahora })
}

func pushCmd(user, key, token, label string) pushdevices.RegisterCommand {
	return pushdevices.RegisterCommand{UserID: user, IdempotencyKey: key, Provider: pushdevices.ProviderFCM, Token: token, DeviceLabel: label}
}

// v1 conserva la colision (por eso se mantiene para compatibilidad) y v2 no colisiona.
func TestPushDevicesHashV1ColisionConservadaYV2NoColisiona(t *testing.T) {
	a1 := pushdevices.HashPayloadV1("fcm", "token-sintetico|x", "y")
	b1 := pushdevices.HashPayloadV1("fcm", "token-sintetico", "x|y")
	if a1 != b1 {
		t.Fatal("v1 debe seguir reproduciendo la colision historica (compatibilidad v0.23.0)")
	}
	a2 := pushdevices.HashPayloadV2("fcm", "token-sintetico|x", "y")
	b2 := pushdevices.HashPayloadV2("fcm", "token-sintetico", "x|y")
	if a2 == b2 {
		t.Fatal("v2 no debe colisionar")
	}
	if !strings.HasPrefix(a2, "v2:") || len(a2) != 3+64 {
		t.Fatalf("formato v2 inesperado: %q", a2)
	}
	if a2 != pushdevices.HashPayloadV2("fcm", "token-sintetico|x", "y") {
		t.Fatal("v2 no es determinista")
	}
	// Longitud en bytes UTF-8: multibyte no desplaza fronteras.
	if pushdevices.HashPayloadV2("fcm", "tokén-sintetico", "a") == pushdevices.HashPayloadV2("fcm", "token-sintetico", "éa") {
		t.Fatal("v2 colisiona con unicode")
	}
}

func TestPushDevicesV2MismaClaveColisionV1Da409(t *testing.T) {
	store := newPushFakeStore()
	svc := pushSvc(store)
	if _, err := svc.Register(context.Background(), pushCmd(pushUserA, pushKey, "token-sintetico|x", "y")); err != nil {
		t.Fatalf("A valida: %v", err)
	}
	_, err := svc.Register(context.Background(), pushCmd(pushUserA, pushKey, "token-sintetico", "x|y"))
	if !errors.Is(err, pushdevices.ErrConflict) {
		t.Fatalf("se esperaba 409 (ErrConflict), got %v", err)
	}
	if store.devs != 1 {
		t.Fatalf("dispositivos=%d", store.devs)
	}
	rec := store.idem[pushUserA+"|"+pushKey]
	if rec.PayloadHash == "" || !strings.HasPrefix(rec.PayloadHashV2, "v2:") {
		t.Fatal("escritura dual: deben existir v1 y v2")
	}
}

func TestPushDevicesV2ReintentoIdenticoReplayYAislamientoTitular(t *testing.T) {
	store := newPushFakeStore()
	svc := pushSvc(store)
	r1, err := svc.Register(context.Background(), pushCmd(pushUserA, pushKey, "token-sintetico|x", "y"))
	if err != nil {
		t.Fatal(err)
	}
	r2, err := svc.Register(context.Background(), pushCmd(pushUserA, pushKey, "token-sintetico|x", "y"))
	if err != nil || !r2.Replayed || string(r2.ResponseJSON) != string(r1.ResponseJSON) {
		t.Fatalf("replay esperado: %v %+v", err, r2)
	}
	// Misma clave, otro titular: sin replay ni conflicto, registro independiente.
	r3, err := svc.Register(context.Background(), pushCmd(pushUserB, pushKey, "otro-token-sintetico", "z"))
	if err != nil || r3.Replayed {
		t.Fatalf("aislamiento entre titulares roto: %v %+v", err, r3)
	}
	if store.devs != 2 {
		t.Fatalf("dispositivos=%d", store.devs)
	}
}

func TestPushDevicesV2ConcurrenciaMismaClave(t *testing.T) {
	store := newPushFakeStore()
	svc := pushSvc(store)
	var wg sync.WaitGroup
	var mu sync.Mutex
	var conflictos, exitos int
	for i := 0; i < 16; i++ {
		wg.Add(1)
		go func(i int) {
			defer wg.Done()
			token, label := "token-sintetico|x", "y"
			if i%2 == 1 {
				token, label = "token-sintetico", "x|y" // payload distinto, misma colision v1
			}
			_, err := svc.Register(context.Background(), pushCmd(pushUserA, pushKey, token, label))
			mu.Lock()
			defer mu.Unlock()
			switch {
			case err == nil:
				exitos++
			case errors.Is(err, pushdevices.ErrConflict):
				conflictos++
			default:
				t.Errorf("error inesperado: %v", err)
			}
		}(i)
	}
	wg.Wait()
	if store.devs != 1 || exitos+conflictos != 16 || conflictos < 1 {
		t.Fatalf("devs=%d exitos=%d conflictos=%d", store.devs, exitos, conflictos)
	}
}

// Simula v0.23.0: solo compara v1.
func legacyV1Matches(rec *pushdevices.IdempotencyRecord, token, label string) bool {
	return strings.EqualFold(rec.PayloadHash, pushdevices.HashPayloadV1("fcm", token, label))
}

func TestPushDevicesConvivenciaV023CandidatoV1YV2(t *testing.T) {
	store := newPushFakeStore()
	svc := pushSvc(store)
	if _, err := svc.Register(context.Background(), pushCmd(pushUserA, pushKey, "token-sintetico-real", "movil")); err != nil {
		t.Fatal(err)
	}
	// Rollback: v0.23.0 lee el registro nuevo con su unico criterio (v1) sin falso 409.
	rec := store.idem[pushUserA+"|"+pushKey]
	if !legacyV1Matches(rec, "token-sintetico-real", "movil") {
		t.Fatal("v0.23.0 daria falso 409 sobre registro escrito por el candidato")
	}
	// Registro escrito por v0.23.0 (solo v1): el candidato lo reconoce como replay.
	legacyResp, _ := json.Marshal(pushdevices.WireDevice{ID: "dev-1", Provider: "fcm", DeviceLabel: "movil", RegisteredAt: "2026-11-22T12:00:00Z"})
	store.idem[pushUserB+"|"+pushKey] = &pushdevices.IdempotencyRecord{
		DeviceID: "dev-1", PayloadHash: pushdevices.HashPayloadV1("fcm", "token-sintetico-real", "movil"),
		ResponseJSON: legacyResp, ExpiresAt: time.Date(2026, 11, 23, 12, 0, 0, 0, time.UTC).Unix(),
	}
	res, err := svc.Register(context.Background(), pushCmd(pushUserB, pushKey, "token-sintetico-real", "movil"))
	if err != nil || !res.Replayed || res.Device.ID != "dev-1" {
		t.Fatalf("replay de registro historico v1: %v %+v", err, res)
	}
	// Otro payload contra registro v1: 409.
	if _, err := svc.Register(context.Background(), pushCmd(pushUserB, pushKey, "token-sintetico-otro", "movil")); !errors.Is(err, pushdevices.ErrConflict) {
		t.Fatalf("esperado 409, got %v", err)
	}
}

func TestPushDevicesRegistroHistoricoV1ColisionVerificadaContraEtiquetaAlmacenada(t *testing.T) {
	store := newPushFakeStore()
	svc := pushSvc(store)
	resp, _ := json.Marshal(pushdevices.WireDevice{ID: "dev-2", Provider: "fcm", DeviceLabel: "y", RegisteredAt: "2026-11-22T12:00:00Z"})
	mk := func() *pushdevices.IdempotencyRecord {
		return &pushdevices.IdempotencyRecord{
			DeviceID: "dev-2", PayloadHash: pushdevices.HashPayloadV1("fcm", "token-sintetico|x", "y"),
			ResponseJSON: resp, ExpiresAt: time.Date(2026, 11, 23, 12, 0, 0, 0, time.UTC).Unix(),
		}
	}
	store.idem[pushUserA+"|"+pushKey] = mk()
	// Colision v1 contra registro historico: la etiqueta almacenada la delata -> 409.
	if _, err := svc.Register(context.Background(), pushCmd(pushUserA, pushKey, "token-sintetico", "x|y")); !errors.Is(err, pushdevices.ErrConflict) {
		t.Fatalf("esperado 409, got %v", err)
	}
	// Reintento legitimo de un registro historico valido: sigue siendo replay.
	store.idem[pushUserA+"|"+pushKey] = mk()
	res, err := svc.Register(context.Background(), pushCmd(pushUserA, pushKey, "token-sintetico|x", "y"))
	if err != nil || !res.Replayed {
		t.Fatalf("replay legitimo historico esperado: %v", err)
	}
	// Respuesta historica ilegible o incompleta: no se puede comprobar el payload -> 409 (falla
	// cerrado), tanto para la colision como para el reintento (limitacion aceptada y documentada).
	for _, cuerpo := range []string{"no-json", "{}", `{"foo":1}`, `{"id":"dev-2"`, ""} {
		rec := mk()
		rec.ResponseJSON = []byte(cuerpo)
		for _, cmd := range []pushdevices.RegisterCommand{
			pushCmd(pushUserA, pushKey, "token-sintetico", "x|y"),
			pushCmd(pushUserA, pushKey, "token-sintetico|x", "y"),
		} {
			store.idem[pushUserA+"|"+pushKey] = rec
			if _, err := svc.Register(context.Background(), cmd); !errors.Is(err, pushdevices.ErrConflict) {
				t.Fatalf("cuerpo %q: esperado 409, got %v", cuerpo, err)
			}
		}
	}
}
