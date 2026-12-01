package application_test

import (
	"testing"

	appMovements "github.com/nexumpr/Nexum-Backend/internal/application/movements"
)

// Semantica de IdempotencyMatches: la comparacion por cuerpo almacenado (registros v1) debe
// conservar la semantica del payload normalizado. Se simula el ciclo real: el servidor normaliza,
// persiste MarshalMovement y, en el reintento, vuelve a normalizar y compara.

// escrituraNormalizada reproduce lo que hace Service.Create: normaliza y arma el movimiento.
func escrituraNormalizada(t *testing.T, c appMovements.CreateCommand, conV2 bool) (appMovements.CreateWrite, string) {
	t.Helper()
	n, err := appMovements.NormalizeCreate(c, movAhora)
	if err != nil {
		t.Fatalf("normalizacion: %v", err)
	}
	ocurrido, ok := appMovements.ParseStoredOccurredAt(n.OccurredAt)
	if !ok {
		t.Fatal("occurredAt")
	}
	mov := appMovements.Movement{
		ID: movID, Type: n.Type, AmountCents: appMovements.AmountCents(n.Amount), Currency: n.Currency,
		CategoryID: n.CategoryID, Description: n.Description, OccurredAt: ocurrido, Version: 1,
	}
	cuerpo, err := appMovements.MarshalMovement(mov)
	if err != nil {
		t.Fatal(err)
	}
	w := appMovements.CreateWrite{Movement: mov, PayloadHash: appMovements.PayloadHash(n), ResponseBody: cuerpo}
	if conV2 {
		w.PayloadHashV2 = appMovements.PayloadHashV2(n)
	}
	return w, string(cuerpo)
}

func cmdSem(mut func(*appMovements.CreateCommand)) appMovements.CreateCommand {
	c := movComandoValido()
	if mut != nil {
		mut(&c)
	}
	return c
}

// Reintentos legitimos: el original y el reintento difieren solo en la forma cruda pero
// normalizan igual. Ni la ruta v2 ni la ruta legada (v1 + cuerpo) pueden dar falso 409.
func TestIdempotencyMatchesReintentosLegitimosSinFalso409(t *testing.T) {
	casos := map[string][2]appMovements.CreateCommand{
		"importe con espacios": {cmdSem(nil), cmdSem(func(c *appMovements.CreateCommand) { c.Amount = " 1000.00 " })},
		"divisa minuscula":     {cmdSem(nil), cmdSem(func(c *appMovements.CreateCommand) { c.Currency = " mxn " })},
		"descripcion con trim": {cmdSem(nil), cmdSem(func(c *appMovements.CreateCommand) {
			c.Description = "  " + c.Description + "\t "
		})},
		"occurredAt con offset": {
			cmdSem(func(c *appMovements.CreateCommand) { c.OccurredAt = "2026-11-05T17:00:00Z" }),
			cmdSem(func(c *appMovements.CreateCommand) { c.OccurredAt = "2026-11-05T11:00:00-06:00" }),
		},
		"occurredAt submilisegundo truncado": {
			cmdSem(func(c *appMovements.CreateCommand) { c.OccurredAt = "2026-11-05T17:00:00.123Z" }),
			cmdSem(func(c *appMovements.CreateCommand) { c.OccurredAt = "2026-11-05T17:00:00.123999Z" }),
		},
		"descripcion con html, separadores y emoji": {
			cmdSem(func(c *appMovements.CreateCommand) { c.Description = "a<b>&c   \U0001F600 \"q\" \\ /" }),
			cmdSem(func(c *appMovements.CreateCommand) { c.Description = " a<b>&c   \U0001F600 \"q\" \\ / " }),
		},
		"descripcion con pipe y NFD identica": {
			cmdSem(func(c *appMovements.CreateCommand) { c.Description = "café|x" }),
			cmdSem(func(c *appMovements.CreateCommand) { c.Description = "café|x" }),
		},
	}
	for nombre, par := range casos {
		original, cuerpo := escrituraNormalizada(t, par[0], true)
		reintento, _ := escrituraNormalizada(t, par[1], true)
		if !appMovements.IdempotencyMatches(original.PayloadHash, original.PayloadHashV2, cuerpo, reintento) {
			t.Errorf("%s: falso 409 en registro v2", nombre)
		}
		// Registro legado: sin v2 almacenado y con el cuerpo original.
		if !appMovements.IdempotencyMatches(original.PayloadHash, "", cuerpo, reintento) {
			t.Errorf("%s: falso 409 en registro legado v1+cuerpo", nombre)
		}
	}
}

// Payloads realmente distintos: v2 y la ruta legada deben dar 409, incluso cuando v1 colisiona.
func TestIdempotencyMatchesPayloadsDistintosDan409(t *testing.T) {
	distintos := map[string][2]appMovements.CreateCommand{
		"colision v1 categoria|descripcion": {
			cmdSem(func(c *appMovements.CreateCommand) { c.CategoryID, c.Description = "a|b", "c" }),
			cmdSem(func(c *appMovements.CreateCommand) { c.CategoryID, c.Description = "a", "b|c" }),
		},
		"importe": {cmdSem(nil), cmdSem(func(c *appMovements.CreateCommand) { c.Amount = "1000.01" })},
		"tipo":    {cmdSem(nil), cmdSem(func(c *appMovements.CreateCommand) { c.Type = "income" })},
		"instante": {cmdSem(nil), cmdSem(func(c *appMovements.CreateCommand) {
			c.OccurredAt = "2026-11-05T17:00:00.001Z"
		})},
		"mayusculas de la descripcion": {cmdSem(nil), cmdSem(func(c *appMovements.CreateCommand) {
			c.Description = "EJEMPLO DE CONCEPTO"
		})},
		"unicode NFC vs NFD": {
			cmdSem(func(c *appMovements.CreateCommand) { c.Description = "café" }),
			cmdSem(func(c *appMovements.CreateCommand) { c.Description = "café" }),
		},
	}
	for nombre, par := range distintos {
		original, cuerpo := escrituraNormalizada(t, par[0], true)
		reintento, _ := escrituraNormalizada(t, par[1], true)
		if appMovements.IdempotencyMatches(original.PayloadHash, original.PayloadHashV2, cuerpo, reintento) {
			t.Errorf("%s: v2 debio dar 409", nombre)
		}
		if appMovements.IdempotencyMatches(original.PayloadHash, "", cuerpo, reintento) {
			t.Errorf("%s: la ruta legada con cuerpo interpretable debio dar 409", nombre)
		}
	}
}

// Registros historicos v1 con cuerpo ausente/ilegible/incompleto. Se FIJA el comportamiento
// actual (no se afirma que sea el deseable):
//   - cuerpo vacio, no JSON, JSON sin id o JSON no-objeto -> NO coincide (falla cerrado: no se
//     puede comprobar la equivalencia, el llamador responde 409; nunca replay ni 500);
//   - JSON con id pero con campos faltantes -> NO coincide (falso 409 en reintento legitimo,
//     falla cerrada: nunca replay de otra operacion).
func TestIdempotencyMatchesRegistroLegadoCuerpoDegradado(t *testing.T) {
	colisionA := cmdSem(func(c *appMovements.CreateCommand) { c.CategoryID, c.Description = "a|b", "c" })
	colisionB := cmdSem(func(c *appMovements.CreateCommand) { c.CategoryID, c.Description = "a", "b|c" })
	almacenado, _ := escrituraNormalizada(t, colisionA, false)
	entrante, _ := escrituraNormalizada(t, colisionB, true)
	legitimo, _ := escrituraNormalizada(t, colisionA, true)
	if almacenado.PayloadHash != entrante.PayloadHash {
		t.Fatal("precondicion: v1 debe colisionar")
	}

	casos := []struct {
		nombre           string
		cuerpo           string
		colisionCoincide bool // la colision v1 es aceptada (debe ser false)
		legitimoCoincide bool
	}{
		{"cuerpo vacio", "", false, false},
		{"no es json", "no-es-json", false, false},
		{"json truncado", `{"id":"018f90ef","type":"expense","amou`, false, false},
		{"json sin id", `{"type":"expense","amount":"1000.00"}`, false, false},
		{"json no objeto", `"texto"`, false, false},
		{"objeto vacio", `{}`, false, false},
		{"foo", `{"foo":1}`, false, false},
		{"id sin campos (incompleto)", `{"id":"018f90ef-08e5-7a68-b09f-000000000001"}`, false, false},
	}
	for _, c := range casos {
		if got := appMovements.IdempotencyMatches(almacenado.PayloadHash, "", c.cuerpo, entrante); got != c.colisionCoincide {
			t.Errorf("%s: colision v1 coincide=%v, esperado %v", c.nombre, got, c.colisionCoincide)
		}
		if got := appMovements.IdempotencyMatches(almacenado.PayloadHash, "", c.cuerpo, legitimo); got != c.legitimoCoincide {
			t.Errorf("%s: reintento legitimo coincide=%v, esperado %v", c.nombre, got, c.legitimoCoincide)
		}
	}

	// v1 distinto nunca coincide, con cualquier cuerpo.
	otro, _ := escrituraNormalizada(t, cmdSem(func(c *appMovements.CreateCommand) { c.Amount = "5.00" }), true)
	if appMovements.IdempotencyMatches(almacenado.PayloadHash, "", "", otro) {
		t.Error("v1 distinto no debe coincidir")
	}
}

// Un escritor sin v2 (p. ej. runtime antiguo o candidato degradado) contra un registro con v2:
// se cae a v1 + cuerpo; v2 almacenado distinto del entrante con v1 igual -> 409.
func TestIdempotencyMatchesV2AutoritativoYEscritorSinV2(t *testing.T) {
	a := cmdSem(func(c *appMovements.CreateCommand) { c.CategoryID, c.Description = "a|b", "c" })
	b := cmdSem(func(c *appMovements.CreateCommand) { c.CategoryID, c.Description = "a", "b|c" })
	wa, cuerpoA := escrituraNormalizada(t, a, true)
	wb, _ := escrituraNormalizada(t, b, true)
	if appMovements.IdempotencyMatches(wa.PayloadHash, wa.PayloadHashV2, cuerpoA, wb) {
		t.Fatal("v2 autoritativo: colision v1 con v2 distinto debe ser 409")
	}
	wbSinV2 := wb
	wbSinV2.PayloadHashV2 = ""
	if appMovements.IdempotencyMatches(wa.PayloadHash, wa.PayloadHashV2, cuerpoA, wbSinV2) {
		t.Fatal("escritor sin v2 contra registro con cuerpo interpretable: debe detectar la colision por cuerpo")
	}
	waSinV2 := wa
	waSinV2.PayloadHashV2 = ""
	if !appMovements.IdempotencyMatches(wa.PayloadHash, wa.PayloadHashV2, cuerpoA, waSinV2) {
		t.Fatal("escritor sin v2 con el mismo payload debe reproducir")
	}
}

// Caso latente: una descripcion con bytes UTF-8 invalidos no es rechazada por
// NormalizeDescription. json.Marshal la reemplaza por U+FFFD en el cuerpo persistido, de modo que
// la ruta LEGADA compararia la cadena cruda con la reescrita y daria falso 409. En produccion el
// decodificador JSON del handler ya sustituye los bytes invalidos por U+FFFD antes del servicio,
// por lo que no es alcanzable por HTTP; se fija para que un cambio de decodificador lo revele.
// La ruta v2 (registros nuevos) no depende del cuerpo y no se ve afectada.
func TestIdempotencyMatchesDescripcionUTF8InvalidaSoloServicioDirecto(t *testing.T) {
	c := cmdSem(func(c *appMovements.CreateCommand) { c.Description = "bad\xffbyte" })
	original, cuerpo := escrituraNormalizada(t, c, true)
	reintento, _ := escrituraNormalizada(t, c, true)
	if !appMovements.IdempotencyMatches(original.PayloadHash, original.PayloadHashV2, cuerpo, reintento) {
		t.Fatal("registro v2: el reintento identico debe reproducir")
	}
	if appMovements.IdempotencyMatches(original.PayloadHash, "", cuerpo, reintento) {
		t.Fatal("comportamiento fijado cambio: la ruta legada ya no produce falso 409 con UTF-8 invalido; actualizar la nota")
	}
}
