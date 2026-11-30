package domain_test

// Pruebas anadidas por la mutacion real (Q3). Cierran dos supervivientes que
// revelaron lagunas: la normalizacion a mayusculas y el rechazo de caracteres
// fuera del rango A-Z en el codigo de divisa.

import (
	"errors"
	"testing"

	"github.com/nexumpr/Nexum-Backend/internal/domain/money"
)

func TestNewNormalizaLaDivisaAMayusculas(t *testing.T) {
	m, err := money.New(1500, "mxn")
	if err != nil {
		t.Fatalf("New con minusculas no debe fallar: %v", err)
	}
	if got := m.Currency(); got != "MXN" {
		t.Fatalf("Currency()=%q; se esperaba MXN (mutante M4 superviviente)", got)
	}
}

func TestNewRechazaDivisaConCaracteresFueraDeAZ(t *testing.T) {
	for _, invalida := range []string{"M1N", "MN_", "M N", "MXÑ"} {
		if _, err := money.New(100, invalida); !errors.Is(err, money.ErrInvalidCurrency) {
			t.Fatalf("New(%q) debe devolver ErrInvalidCurrency; obtuvo %v (mutante M3)", invalida, err)
		}
	}
}
