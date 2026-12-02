package main

// Reproducción de los hallazgos abiertos del Frente A (H09). Cada subprueba afirma la expectativa
// CORRECTA (la que debe cumplir el sistema) y por tanto FALLA mientras el hallazgo siga abierto:
// no se relaja ninguna expectativa. Por eso solo se ejecuta bajo petición explícita:
//
//	NEXUM_SEGURIDAD_HALLAZGOS=1 go test -count=1 -run TestHallazgosAbiertosReproduccion ./cmd/server/
//
// Sin la variable no se ejecuta ni cuenta como evidencia (NOT_RUN). Cuando se corrija el código,
// estas subpruebas pasan y deben fusionarse con la suite ordinaria quitando la guarda y la
// exclusión correspondiente de `hallazgosAbiertos` / E005 en entradas_test.go.

import (
	"net/http"
	"os"
	"strings"
	"testing"
)

func TestHallazgosAbiertosReproduccion(t *testing.T) {
	if os.Getenv("NEXUM_SEGURIDAD_HALLAZGOS") != "1" {
		t.Skip("NOT_RUN: reproducción de hallazgos abiertos; exige NEXUM_SEGURIDAD_HALLAZGOS=1")
	}
	e := nuevoEntornoSeguridad(t)
	tokenA := e.tokenDe(t, titularA)
	porID := map[string]opSeg{}
	for _, o := range cargarOperacionesSeg(t) {
		porID[o.ID] = o
	}

	t.Run("H-01/E005_exige_content_type_json", func(t *testing.T) {
		o := porID["E005"]
		p := peticionBase(o, "", "")
		p.ctype = "text/plain"
		rec := e.enviarSeguro(t, p)
		if rec.Code != http.StatusBadRequest {
			t.Fatalf("E005 procesó una solicitud text/plain (esperado 400): %d %s", rec.Code, rec.Body.String())
		}
	})

	t.Run("H-02/E049_rechaza_cuerpo_sin_budgets", func(t *testing.T) {
		o := porID["E049"]
		p := peticionBase(o, tokenA, "")
		p.cuerpo = strings.Replace(p.cuerpo, `,"budgets":[{"categoryId":"comida","limitAmount":"500.00"}]`, "", 1)
		rec := e.enviarSeguro(t, p)
		if rec.Code != http.StatusBadRequest && rec.Code != http.StatusUnprocessableEntity {
			t.Fatalf("E049 aceptó un cuerpo sin `budgets` requerido (equivale a lista vacía): %d %s", rec.Code, rec.Body.String())
		}
	})
}
