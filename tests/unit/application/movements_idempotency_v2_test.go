package application_test

import (
	"context"
	"strings"
	"testing"

	appMovements "github.com/nexumpr/Nexum-Backend/internal/application/movements"
)

// Pruebas de PayloadHash v1 (legado) frente a v2 (con prefijos de longitud).

func movCmdColision(categoria, descripcion string) appMovements.CreateCommand {
	c := movComandoValido()
	c.CategoryID = categoria
	c.Description = descripcion
	return c
}

// TestPayloadHashV1ColisionDemostrada reproduce la colision de v1: ("a|b","c") y ("a","b|c")
// son entradas validas distintas con el MISMO hash v1. Esta prueba documenta el defecto
// historico y debe mantenerse: v1 sigue existiendo para compatibilidad de lectura.
func TestPayloadHashV1ColisionDemostrada(t *testing.T) {
	a := movCmdColision("a|b", "c")
	b := movCmdColision("a", "b|c")
	for _, c := range []appMovements.CreateCommand{a, b} {
		if _, err := appMovements.NormalizeCreate(c, movAhora); err != nil {
			t.Fatalf("la entrada de colision debe ser valida para el contrato: %v", err)
		}
	}
	if appMovements.PayloadHash(a) != appMovements.PayloadHash(b) {
		t.Fatal("v1 deberia colisionar (defecto historico que justifica v2)")
	}
}

func TestPayloadHashV2SinColision(t *testing.T) {
	pares := [][2]appMovements.CreateCommand{
		{movCmdColision("a|b", "c"), movCmdColision("a", "b|c")},
		{movCmdColision("a;b", "c"), movCmdColision("a", "b;c")},
		{movCmdColision("1:a", "c"), movCmdColision("1", "a:c")},
		{movCmdColision("x", ""), movCmdColision("", "x")},
		{movCmdColision("café", "c"), movCmdColision("café", "c")}, // NFC vs NFD
		{movCmdColision("a", "b"), movCmdColision("ab", "")},
	}
	for i, p := range pares {
		if appMovements.PayloadHashV2(p[0]) == appMovements.PayloadHashV2(p[1]) {
			t.Fatalf("par %d: v2 no debe colisionar", i)
		}
	}
}

func TestPayloadHashV2DeterministaVersionadoYSensiblePorCampo(t *testing.T) {
	base := movComandoValido()
	n, err := appMovements.NormalizeCreate(base, movAhora)
	if err != nil {
		t.Fatal(err)
	}
	h := appMovements.PayloadHashV2(n)
	if h != appMovements.PayloadHashV2(n) {
		t.Fatal("v2 debe ser determinista")
	}
	if !strings.HasPrefix(h, appMovements.PayloadHashV2Prefix) || len(h) != len(appMovements.PayloadHashV2Prefix)+64 {
		t.Fatalf("formato v2 inesperado: %q", h)
	}
	otraClave := n
	otraClave.IdempotencyKey = "otra-clave-sintetica-de-prueba-0002"
	if appMovements.PayloadHashV2(otraClave) != h {
		t.Fatal("v2 no debe depender de la Idempotency-Key")
	}
	mutaciones := map[string]func(*appMovements.CreateCommand){
		"type":        func(c *appMovements.CreateCommand) { c.Type = "income" },
		"amount":      func(c *appMovements.CreateCommand) { c.Amount = "1000.01" },
		"currency":    func(c *appMovements.CreateCommand) { c.Currency = "USD" },
		"categoryId":  func(c *appMovements.CreateCommand) { c.CategoryID = "other" },
		"description": func(c *appMovements.CreateCommand) { c.Description = "otro" },
		"occurredAt":  func(c *appMovements.CreateCommand) { c.OccurredAt = "2026-11-05T17:00:00.001Z" },
	}
	for campo, mut := range mutaciones {
		c := n
		mut(&c)
		if appMovements.PayloadHashV2(c) == h {
			t.Fatalf("un cambio en %s debe cambiar v2", campo)
		}
	}
}

// TestServicioEscribeV1YV2 comprueba la estrategia de convivencia: el servicio entrega ambos
// hashes al almacen (v1 para v0.23.0, v2 para el candidato).
func TestServicioEscribeV1YV2(t *testing.T) {
	store := &movStore{}
	if _, err := movServicio(store).Create(context.Background(), movUsuario, movComandoValido()); err != nil {
		t.Fatal(err)
	}
	store.mu.Lock()
	defer store.mu.Unlock()
	w := store.creates[0]
	if w.PayloadHash == "" || !strings.HasPrefix(w.PayloadHashV2, "v2:") || strings.HasPrefix(w.PayloadHash, "v2:") {
		t.Fatalf("hashes inesperados v1=%q v2=%q", w.PayloadHash, w.PayloadHashV2)
	}
}
