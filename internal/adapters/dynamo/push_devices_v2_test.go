package dynamo

import (
	"context"
	"strings"
	"testing"
	"time"

	"github.com/aws/aws-sdk-go-v2/service/dynamodb"
	"github.com/aws/aws-sdk-go-v2/service/dynamodb/types"
)

// Pruebas con doble en memoria del cliente: no se atribuyen a DynamoDB real.

func TestE059EscrituraDualPersisteV1YV2EnElMismoPut(t *testing.T) {
	cliente := &e059FakeClient{}
	escritura := escrituraE059("")
	escritura.PayloadHashV2 = "v2:" + strings.Repeat("d", 64)
	if err := NewPushDevicesStore(cliente, "nexum-table").Register(context.Background(), escritura); err != nil {
		t.Fatalf("registro: %v", err)
	}
	if cliente.ultimaTransac == nil || len(cliente.ultimaTransac.TransactItems) != 2 {
		t.Fatalf("transaccion unica con dos Put esperada: %+v", cliente.ultimaTransac)
	}
	idem := cliente.ultimaTransac.TransactItems[1].Put
	if got := stringAttribute(idem.Item["payloadHash"]); got != strings.Repeat("a", 64) {
		t.Fatalf("v1 debe conservarse para v0.23.0: %q", got)
	}
	if got := stringAttribute(idem.Item["payloadHashV2"]); got != "v2:"+strings.Repeat("d", 64) {
		t.Fatalf("v2 debe persistirse en el mismo Put: %q", got)
	}
	if expires, ok := attributeInt(idem.Item["expiresAt"]); !ok || expires != e059AdaptadorAhora.Add(24*time.Hour).Unix() {
		t.Fatalf("TTL existente intacto esperado: %d %v", expires, ok)
	}
}

func TestE059SinV2NoEscribeAtributoNuevo(t *testing.T) {
	cliente := &e059FakeClient{}
	if err := NewPushDevicesStore(cliente, "nexum-table").Register(context.Background(), escrituraE059("")); err != nil {
		t.Fatalf("registro: %v", err)
	}
	idem := cliente.ultimaTransac.TransactItems[1].Put
	if _, existe := idem.Item["payloadHashV2"]; existe {
		t.Fatal("sin v2 no debe escribirse el atributo")
	}
}

func TestE059LoadIdempotencyLeeV2YToleraHistoricoSinV2(t *testing.T) {
	ahora := e059AdaptadorAhora
	base := func() map[string]types.AttributeValue {
		return map[string]types.AttributeValue{
			"entityType":   stringAttr(pushIdemEntityType),
			"deviceId":     stringAttr("dev-1"),
			"payloadHash":  stringAttr(strings.Repeat("a", 64)),
			"responseJSON": stringAttr(`{"id":"dev-1"}`),
			"expiresAt":    numberAttr(ahora.Add(time.Hour).Unix()),
		}
	}
	conV2 := base()
	conV2["payloadHashV2"] = stringAttr("v2:" + strings.Repeat("e", 64))
	cliente := &e059FakeClient{getSalida: &dynamodb.GetItemOutput{Item: conV2}}
	reg, err := NewPushDevicesStore(cliente, "nexum-table").LoadIdempotency(context.Background(), "user-a", "clave-idempotencia-0001", ahora)
	if err != nil || reg == nil || reg.PayloadHashV2 != "v2:"+strings.Repeat("e", 64) || reg.PayloadHash != strings.Repeat("a", 64) {
		t.Fatalf("lectura de v1 y v2: %+v %v", reg, err)
	}
	cliente = &e059FakeClient{getSalida: &dynamodb.GetItemOutput{Item: base()}}
	reg, err = NewPushDevicesStore(cliente, "nexum-table").LoadIdempotency(context.Background(), "user-a", "clave-idempotencia-0001", ahora)
	if err != nil || reg == nil || reg.PayloadHashV2 != "" {
		t.Fatalf("registro historico sin v2 debe leerse con v2 vacio: %+v %v", reg, err)
	}
}
