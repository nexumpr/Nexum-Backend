package integration_test

// Integración HTTP de E059/E060 (dispositivos push) sobre el Router real, servicio real y el
// sellador AES-GCM REAL (internal/adapters/crypto, nivel 2) con una clave generada en la prueba.
// El almacén es un doble con estado (idempotencia por titular, huella del token, baja lógica);
// NO es DynamoDB y NO se contacta a FCM: el token jamás sale de la prueba ni se imprime.

import (
	"context"
	"crypto/rand"
	"encoding/base64"
	"net/http"
	"strings"
	"sync"
	"testing"
	"time"

	cryptoAdapter "github.com/nexumpr/Nexum-Backend/internal/adapters/crypto"
	appPush "github.com/nexumpr/Nexum-Backend/internal/application/pushdevices"
	nexumhttp "github.com/nexumpr/Nexum-Backend/internal/transport/http"
)

type dispositivosStore struct {
	mu          sync.Mutex
	dispositivo map[string]map[string]*appPush.Device
	idem        map[string]appPush.IdempotencyRecord
}

func (s *dispositivosStore) LoadIdempotency(_ context.Context, u, k string, now time.Time) (*appPush.IdempotencyRecord, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	r, ok := s.idem[u+"|"+k]
	if !ok || (r.ExpiresAt != 0 && r.ExpiresAt < now.Unix()) {
		return nil, nil
	}
	return &r, nil
}

func (s *dispositivosStore) FindActiveByLabel(_ context.Context, u, provider, label string) (*appPush.Device, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	for _, d := range s.dispositivo[u] {
		if d.Active && d.Provider == provider && d.DeviceLabel == label {
			c := *d
			return &c, nil
		}
	}
	return nil, nil
}

func (s *dispositivosStore) Register(_ context.Context, w appPush.RegisterWrite) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	k := w.UserID + "|" + w.IdempotencyKey
	if _, ok := s.idem[k]; ok {
		return appPush.ErrIdempotencyCondition
	}
	if s.dispositivo[w.UserID] == nil {
		s.dispositivo[w.UserID] = map[string]*appPush.Device{}
	}
	d := w.Device
	s.dispositivo[w.UserID][d.ID] = &d
	s.idem[k] = appPush.IdempotencyRecord{
		DeviceID: d.ID, PayloadHash: w.PayloadHash, PayloadHashV2: w.PayloadHashV2,
		ResponseJSON: w.ResponseJSON, ExpiresAt: w.Now.Add(w.TTL).Unix(),
	}
	return nil
}

func (s *dispositivosStore) GetDevice(_ context.Context, u, id string) (*appPush.Device, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	d, ok := s.dispositivo[u][id]
	if !ok {
		return nil, nil
	}
	c := *d
	return &c, nil
}

func (s *dispositivosStore) Revoke(_ context.Context, u, id string, _ time.Time) (bool, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	d, ok := s.dispositivo[u][id]
	if !ok || !d.Active {
		return false, nil
	}
	d.Active = false
	return true, nil
}

func TestRouterDispositivosPushE059E060(t *testing.T) {
	e := nuevoEntornoHTTP(t)
	clave := make([]byte, 32)
	if _, err := rand.Read(clave); err != nil {
		t.Fatal(err)
	}
	sellador, err := cryptoAdapter.NuevoSealer(base64.StdEncoding.EncodeToString(clave))
	if err != nil {
		t.Fatal(err)
	}
	almacen := &dispositivosStore{dispositivo: map[string]map[string]*appPush.Device{}, idem: map[string]appPush.IdempotencyRecord{}}
	servicio := appPush.NewService(almacen, sellador).WithClock(func() time.Time { return liAhora })
	e.router.HandleFunc(http.MethodPost, "/devices/push-tokens", nexumhttp.NewPushDevicesHandler(servicio, e.tokens, e.sesiones, nil, e.logger).ServeHTTP)
	e.router.HandleFunc(http.MethodDelete, "/devices/push-tokens/{deviceRegistrationId}", nexumhttp.NewPushDeviceDeleteHandler(servicio, e.tokens, e.sesiones, nil, e.logger).ServeHTTP)
	a, b := e.tokenA(), e.tokenB()
	tokenFCM := strings.Repeat("t", 80) // sintético; no es un token real
	cuerpo := func(token, etiqueta string) string {
		return `{"provider":"fcm","token":"` + token + `","deviceLabel":"` + etiqueta + `"}`
	}
	e.exigirSinCredencial(t, "POST", "/devices/push-tokens", cuerpo(tokenFCM, "Pixel"))
	e.exigirSinCredencial(t, "DELETE", "/devices/push-tokens/x", "")

	var id string
	t.Run("E059_registro_validacion_cifrado_y_replay", func(t *testing.T) {
		e.llamar("POST", "/devices/push-tokens", a, cuerpo(tokenFCM, "Pixel"), nil).exigirError(t, 400, "INVALID_REQUEST")
		e.llamar("POST", "/devices/push-tokens", a, `{"provider":"apns","token":"`+tokenFCM+`","deviceLabel":"X"}`, idem("idem-push-0000000000001")).exigirCodigo(t, 400)
		e.llamar("POST", "/devices/push-tokens", a, cuerpo("corto", "Pixel"), idem("idem-push-0000000000001")).exigirCodigo(t, 400)
		if len(almacen.dispositivo[tokUsuarioA]) != 0 {
			t.Fatal("los rechazos no escriben")
		}
		r := e.llamar("POST", "/devices/push-tokens", a, cuerpo(tokenFCM, "Pixel"), idem("idem-push-0000000000001"))
		r.exigirCodigo(t, 201)
		o := r.objeto(t)
		exigirClaves(t, "E059", o, "id", "provider", "deviceLabel", "registeredAt")
		id = cadena(t, "E059", o, "id")
		if strings.Contains(r.Body.String(), tokenFCM) {
			t.Fatal("la respuesta no debe contener el token")
		}
		guardado := almacen.dispositivo[tokUsuarioA][id]
		if guardado == nil || strings.Contains(string(guardado.TokenCipher), tokenFCM) {
			t.Fatal("el token debe persistirse sólo cifrado")
		}
		claro, err := sellador.Abrir(guardado.TokenCipher, tokUsuarioA+"|"+id)
		if err != nil || claro != tokenFCM {
			t.Fatalf("el token cifrado debe ser recuperable con el AAD del titular: %v", err)
		}
		if _, err := sellador.Abrir(guardado.TokenCipher, tokUsuarioB+"|"+id); err == nil {
			t.Fatal("el sobre no debe abrirse con el AAD de otro titular")
		}
		rp := e.llamar("POST", "/devices/push-tokens", a, cuerpo(tokenFCM, "Pixel"), idem("idem-push-0000000000001"))
		rp.exigirCodigo(t, 201)
		if rp.Body.String() != r.Body.String() || len(almacen.dispositivo[tokUsuarioA]) != 1 {
			t.Fatal("el replay repite la respuesta sin crear otro dispositivo")
		}
		e.llamar("POST", "/devices/push-tokens", a, cuerpo(strings.Repeat("u", 80), "Pixel"), idem("idem-push-0000000000001")).exigirError(t, 409, "CONFLICT")
	})
	t.Run("E059_mismo_dispositivo_rota_token_conservando_id", func(t *testing.T) {
		r := e.llamar("POST", "/devices/push-tokens", a, cuerpo(strings.Repeat("v", 80), "Pixel"), idem("idem-push-0000000000002"))
		r.exigirCodigo(t, 201)
		if cadena(t, "E059", r.objeto(t), "id") != id {
			t.Fatal("la misma etiqueta activa reutiliza el identificador del dispositivo")
		}
	})
	t.Run("E060_baja_aislamiento_e_idempotencia", func(t *testing.T) {
		e.llamar("DELETE", "/devices/push-tokens/"+id, b, "", nil).exigirError(t, 404, "NOT_FOUND")
		if !almacen.dispositivo[tokUsuarioA][id].Active {
			t.Fatal("B no puede dar de baja el dispositivo de A")
		}
		r := e.llamar("DELETE", "/devices/push-tokens/"+id, a, "", nil)
		r.exigirCodigo(t, 204)
		if r.Body.Len() != 0 || almacen.dispositivo[tokUsuarioA][id].Active {
			t.Fatal("204 sin cuerpo y dispositivo inactivo")
		}
		e.llamar("DELETE", "/devices/push-tokens/"+id, a, "", nil).exigirCodigo(t, 204)
		e.llamar("DELETE", "/devices/push-tokens/018f90ef-08e5-7a68-b09a-ffffffffffff", a, "", nil).exigirError(t, 404, "NOT_FOUND")
	})
}
