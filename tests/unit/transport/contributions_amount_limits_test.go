package transport_test

// Limites monetarios de E044 (H09-F / Q17).
//
// El contrato publica `amount` como cadena decimal con patron `^(0|[1-9][0-9]{0,11})\.[0-9]{2}$`.
// Esta tabla comprueba, a traves del handler REAL y de la cadena Bearer + sesion real, que cada
// forma fuera de patron se rechaza con el codigo HTTP que declara el contrato (400 para forma
// invalida, 422 para valor fuera de rango) y que el almacen no recibe NINGUNA escritura.
//
// No duplica las pruebas de E044 existentes: aquellas cubren 201, replay, conflicto y
// capacidad; esta cubre exclusivamente los bordes del importe.

import (
	"fmt"
	"net/http"
	"net/http/httptest"
	"testing"

	internalhttp "github.com/nexumpr/Nexum-Backend/internal/transport/http"
)

func TestE044LimitesMonetariosRechazanSinEscribir(t *testing.T) {
	casos := []struct {
		nombre   string
		amount   string
		esperado int
		codigo   string
	}{
		{"negativo", "-10.00", http.StatusBadRequest, "INVALID_REQUEST"},
		{"cero", "0.00", http.StatusUnprocessableEntity, "BUSINESS_RULE_VIOLATION"},
		{"mas_de_12_digitos_enteros", "1234567890123.00", http.StatusBadRequest, "INVALID_REQUEST"},
		{"notacion_cientifica", "1e3", http.StatusBadRequest, "INVALID_REQUEST"},
		{"tres_decimales", "10.000", http.StatusBadRequest, "INVALID_REQUEST"},
	}

	for _, caso := range casos {
		caso := caso
		t.Run(caso.nombre, func(t *testing.T) {
			store := nuevoStoreAportacionesHTTP()
			h := internalhttp.NewContributionCreateHandler(
				servicioAportacionesHTTP(store), e004TokensValidos(), newE004Sesiones(), nil, silencioso())

			cuerpo := fmt.Sprintf(
				`{"amount":%q,"currency":"MXN","occurredAt":"2026-11-19T10:00:00Z","allocations":[{"goalId":%q,"amount":%q}]}`,
				caso.amount, e04xHTTPMeta, caso.amount)

			rec := httptest.NewRecorder()
			h.ServeHTTP(rec, peticionAportaciones(http.MethodPost, "/api/v1/goal-contributions", "jwt-valido", cuerpo, e04xHTTPClave))

			if rec.Code != caso.esperado {
				t.Fatalf("amount=%q: esperado %d, obtenido %d: %s", caso.amount, caso.esperado, rec.Code, rec.Body.String())
			}
			if codigo := codigoDeError(t, rec); codigo != caso.codigo {
				t.Fatalf("amount=%q: codigo esperado %s, obtenido %s", caso.amount, caso.codigo, codigo)
			}
			if escrito := store.escrituras(); escrito != 0 {
				t.Fatalf("amount=%q no debe escribir: escrituras=%d", caso.amount, escrito)
			}
		})
	}
}
