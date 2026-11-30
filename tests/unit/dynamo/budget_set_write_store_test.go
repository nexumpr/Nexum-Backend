package dynamo_test

// Pruebas del adaptador REAL de escritura de presupuestos (E049): `BudgetSetStore.ReplaceSet`.
//
// El cliente del SDK es un doble con estado que solo acepta las dos condiciones que emite el
// adaptador (`attribute_not_exists(PK)` y `#version = :expected`) y evalúa el CAS como DynamoDB.
// Una expresión distinta hace fallar la prueba: si el adaptador cambia su condición, la suite
// lo detecta en lugar de aceptarla en silencio.
//
// Qué acredita: aislamiento por titular en la PK (`USER#<sub>`), CAS real por versión, mapeo de
// `ConditionalCheckFailedException` a `ErrVersionConflict`, fallo cerrado ante error del SDK y
// concurrencia con un único ganador.
//
// Qué NO acredita: persistencia real ni AWS. La verificación cloud sigue siendo NOT_RUN.

import (
	"context"
	"errors"
	"fmt"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/aws/aws-sdk-go-v2/aws"
	"github.com/aws/aws-sdk-go-v2/service/dynamodb"
	"github.com/aws/aws-sdk-go-v2/service/dynamodb/types"

	dynamoAdapter "github.com/nexumpr/Nexum-Backend/internal/adapters/dynamo"
	appBudget "github.com/nexumpr/Nexum-Backend/internal/application/budgetset"
)

const (
	e049Tabla   = "NEXUM_CORE_TEST"
	e049Usuario = "11111111-2222-4333-8444-555555555555"
	e049Otro    = "99999999-8888-4777-8666-555555555555"
	e049Periodo = "2026-11"
)

var e049Ahora = time.Date(2026, 11, 19, 12, 0, 0, 0, time.UTC)

// putFakePresupuestos implementa GetItem, Query y PutItem sobre una tabla en memoria.
type putFakePresupuestos struct {
	mu          sync.Mutex
	items       map[string]map[string]types.AttributeValue
	condiciones []string
	fallo       error
}

func nuevoPutFakePresupuestos() *putFakePresupuestos {
	return &putFakePresupuestos{items: map[string]map[string]types.AttributeValue{}}
}

func clavePutFake(pk, sk string) string { return pk + "\x00" + sk }

func (f *putFakePresupuestos) GetItem(_ context.Context, in *dynamodb.GetItemInput, _ ...func(*dynamodb.Options)) (*dynamodb.GetItemOutput, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	pk := in.Key["PK"].(*types.AttributeValueMemberS).Value
	sk := in.Key["SK"].(*types.AttributeValueMemberS).Value
	item, ok := f.items[clavePutFake(pk, sk)]
	if !ok {
		return &dynamodb.GetItemOutput{}, nil
	}
	return &dynamodb.GetItemOutput{Item: copiarItem(item)}, nil
}

func (f *putFakePresupuestos) Query(context.Context, *dynamodb.QueryInput, ...func(*dynamodb.Options)) (*dynamodb.QueryOutput, error) {
	// ReplaceSet no pagina; esta operación no se usa en esta suite.
	return &dynamodb.QueryOutput{}, nil
}

func (f *putFakePresupuestos) PutItem(_ context.Context, in *dynamodb.PutItemInput, _ ...func(*dynamodb.Options)) (*dynamodb.PutItemOutput, error) {
	f.mu.Lock()
	defer f.mu.Unlock()

	f.condiciones = append(f.condiciones, aws.ToString(in.ConditionExpression))
	if f.fallo != nil {
		return nil, f.fallo
	}

	pkAttr, okPK := in.Item["PK"].(*types.AttributeValueMemberS)
	skAttr, okSK := in.Item["SK"].(*types.AttributeValueMemberS)
	if !okPK || !okSK {
		return nil, fmt.Errorf("item sin PK/SK string")
	}
	if !strings.HasPrefix(pkAttr.Value, "USER#") {
		return nil, fmt.Errorf("PK no aislada por usuario: %q", pkAttr.Value)
	}
	if !strings.HasPrefix(skAttr.Value, "BUDGETSET#") {
		return nil, fmt.Errorf("SK inesperada: %q", skAttr.Value)
	}
	clave := clavePutFake(pkAttr.Value, skAttr.Value)
	actual, existe := f.items[clave]

	switch aws.ToString(in.ConditionExpression) {
	case "attribute_not_exists(PK)":
		if existe {
			return nil, &types.ConditionalCheckFailedException{}
		}
	case "#version = :expected":
		if !existe {
			return nil, &types.ConditionalCheckFailedException{}
		}
		if in.ExpressionAttributeNames["#version"] != "version" {
			return nil, fmt.Errorf("nombre de atributo inesperado: %v", in.ExpressionAttributeNames)
		}
		esperado, ok := in.ExpressionAttributeValues[":expected"].(*types.AttributeValueMemberN)
		if !ok {
			return nil, fmt.Errorf("versión esperada no numérica")
		}
		actualVersion, ok := actual["version"].(*types.AttributeValueMemberN)
		if !ok || actualVersion.Value != esperado.Value {
			return nil, &types.ConditionalCheckFailedException{}
		}
	default:
		return nil, fmt.Errorf("condición no soportada: %q", aws.ToString(in.ConditionExpression))
	}

	f.items[clave] = copiarItem(in.Item)
	return &dynamodb.PutItemOutput{}, nil
}

func (f *putFakePresupuestos) item(userID, period string) (map[string]types.AttributeValue, bool) {
	f.mu.Lock()
	defer f.mu.Unlock()
	item, ok := f.items[clavePutFake("USER#"+userID, "BUDGETSET#"+period)]
	if !ok {
		return nil, false
	}
	return copiarItem(item), true
}

func (f *putFakePresupuestos) contarCondiciones() []string {
	f.mu.Lock()
	defer f.mu.Unlock()
	return append([]string(nil), f.condiciones...)
}

func e049Conjunto(version int64, items ...appBudget.Budget) *appBudget.Set {
	return &appBudget.Set{
		Period: e049Periodo, Currency: "MXN", Version: version,
		Items: items, UpdatedAt: e049Ahora,
	}
}

func e049AtributoNumero(t *testing.T, item map[string]types.AttributeValue, nombre string) int64 {
	t.Helper()
	attr, ok := item[nombre].(*types.AttributeValueMemberN)
	if !ok {
		t.Fatalf("%s debe ser numérico: %T", nombre, item[nombre])
	}
	var valor int64
	if _, err := fmt.Sscanf(attr.Value, "%d", &valor); err != nil {
		t.Fatalf("%s no es entero: %q", nombre, attr.Value)
	}
	return valor
}

func e049AtributoTexto(t *testing.T, item map[string]types.AttributeValue, nombre string) string {
	t.Helper()
	attr, ok := item[nombre].(*types.AttributeValueMemberS)
	if !ok {
		t.Fatalf("%s debe ser string: %T", nombre, item[nombre])
	}
	return attr.Value
}

func TestE049ReplaceSetCondicionDeVersionYCAS(t *testing.T) {
	fake := nuevoPutFakePresupuestos()
	store := dynamoAdapter.NewBudgetSetStore(fake, e049Tabla)
	ctx := context.Background()

	primera := e049Conjunto(1, appBudget.Budget{CategoryID: "comida", LimitAmountCents: 100000})
	if err := store.ReplaceSet(ctx, e049Usuario, primera, 0); err != nil {
		t.Fatalf("creación con expected=0: %v", err)
	}

	item, ok := fake.item(e049Usuario, e049Periodo)
	if !ok {
		t.Fatal("el ítem no se persistió")
	}
	if pk := e049AtributoTexto(t, item, "PK"); pk != "USER#"+e049Usuario {
		t.Fatalf("PK no aislada por titular: %q", pk)
	}
	if sk := e049AtributoTexto(t, item, "SK"); sk != "BUDGETSET#"+e049Periodo {
		t.Fatalf("SK inesperada: %q", sk)
	}
	if version := e049AtributoNumero(t, item, "version"); version != 1 {
		t.Fatalf("versión persistida inesperada: %d", version)
	}
	if entidad := e049AtributoTexto(t, item, "entityType"); entidad != "BUDGET_SET" {
		t.Fatalf("entityType inesperado: %q", entidad)
	}
	condiciones := fake.contarCondiciones()
	if len(condiciones) != 1 || condiciones[0] != "attribute_not_exists(PK)" {
		t.Fatalf("condición de creación inesperada: %v", condiciones)
	}

	// Repetir expected=0 sobre un ítem existente debe ser conflicto y no sobrescribir.
	repetida := e049Conjunto(1, appBudget.Budget{CategoryID: "comida", LimitAmountCents: 1})
	if err := store.ReplaceSet(ctx, e049Usuario, repetida, 0); !errors.Is(err, appBudget.ErrVersionConflict) {
		t.Fatalf("expected=0 con ítem existente debe ser ErrVersionConflict, obtenido %v", err)
	}
	sinCambio, _ := fake.item(e049Usuario, e049Periodo)
	if e049AtributoNumero(t, sinCambio, "version") != 1 {
		t.Fatal("un conflicto no puede sobrescribir el ítem")
	}
	condiciones = fake.contarCondiciones()
	if condiciones[len(condiciones)-1] != "attribute_not_exists(PK)" {
		t.Fatalf("la condición de creación cambió: %v", condiciones)
	}

	// Actualización CAS con la versión vigente.
	segunda := e049Conjunto(2, appBudget.Budget{CategoryID: "comida", LimitAmountCents: 200000})
	if err := store.ReplaceSet(ctx, e049Usuario, segunda, 1); err != nil {
		t.Fatalf("actualización con expected=1: %v", err)
	}
	condiciones = fake.contarCondiciones()
	if condiciones[len(condiciones)-1] != "#version = :expected" {
		t.Fatalf("la condición de actualización debe ser CAS por versión: %v", condiciones)
	}
	cargado, err := store.LoadSet(ctx, e049Usuario, e049Periodo)
	if err != nil || cargado == nil || cargado.Version != 2 || len(cargado.Items) != 1 || cargado.Items[0].LimitAmountCents != 200000 {
		t.Fatalf("LoadSet tras CAS inesperado: %+v / %v", cargado, err)
	}

	// Una versión esperada obsoleta no puede aplicar.
	if err := store.ReplaceSet(ctx, e049Usuario, e049Conjunto(3), 1); !errors.Is(err, appBudget.ErrVersionConflict) {
		t.Fatalf("expected=1 con versión 2 debe ser ErrVersionConflict, obtenido %v", err)
	}
	final, _ := fake.item(e049Usuario, e049Periodo)
	if e049AtributoNumero(t, final, "version") != 2 {
		t.Fatalf("un conflicto no puede cambiar la versión: %d", e049AtributoNumero(t, final, "version"))
	}
}

func TestE049ReplaceSetAislamientoPorTitular(t *testing.T) {
	fake := nuevoPutFakePresupuestos()
	store := dynamoAdapter.NewBudgetSetStore(fake, e049Tabla)
	ctx := context.Background()

	if err := store.ReplaceSet(ctx, e049Usuario, e049Conjunto(1,
		appBudget.Budget{CategoryID: "comida", LimitAmountCents: 50000}), 0); err != nil {
		t.Fatalf("conjunto de A: %v", err)
	}
	// Mismo periodo, otro titular: no colisiona porque la PK incluye el sub.
	if err := store.ReplaceSet(ctx, e049Otro, e049Conjunto(1,
		appBudget.Budget{CategoryID: "transporte", LimitAmountCents: 10000}), 0); err != nil {
		t.Fatalf("conjunto de B: %v", err)
	}
	// B actualiza su conjunto; A no cambia.
	if err := store.ReplaceSet(ctx, e049Otro, e049Conjunto(2,
		appBudget.Budget{CategoryID: "transporte", LimitAmountCents: 12000}), 1); err != nil {
		t.Fatalf("actualización de B: %v", err)
	}

	deA, err := store.LoadSet(ctx, e049Usuario, e049Periodo)
	if err != nil || deA == nil || deA.Version != 1 || len(deA.Items) != 1 ||
		deA.Items[0].CategoryID != "comida" || deA.Items[0].LimitAmountCents != 50000 {
		t.Fatalf("conjunto de A alterado por B: %+v / %v", deA, err)
	}
	deB, err := store.LoadSet(ctx, e049Otro, e049Periodo)
	if err != nil || deB == nil || deB.Version != 2 || len(deB.Items) != 1 ||
		deB.Items[0].CategoryID != "transporte" || deB.Items[0].LimitAmountCents != 12000 {
		t.Fatalf("conjunto de B inesperado: %+v / %v", deB, err)
	}

	// A no puede consumir la versión de B: el CAS es por ítem del titular.
	if err := store.ReplaceSet(ctx, e049Usuario, e049Conjunto(3,
		appBudget.Budget{CategoryID: "comida", LimitAmountCents: 1}), 2); !errors.Is(err, appBudget.ErrVersionConflict) {
		t.Fatalf("A con la versión de B debe ser conflicto, obtenido %v", err)
	}
}

func TestE049ReplaceSetFallaCerrada(t *testing.T) {
	ctx := context.Background()

	if err := (&dynamoAdapter.BudgetSetStore{}).ReplaceSet(ctx, e049Usuario, e049Conjunto(1), 0); !errors.Is(err, appBudget.ErrUnavailable) {
		t.Fatalf("store vacío debe ser ErrUnavailable, obtenido %v", err)
	}
	fake := nuevoPutFakePresupuestos()
	vacio := dynamoAdapter.NewBudgetSetStore(fake, "")
	if err := vacio.ReplaceSet(ctx, e049Usuario, e049Conjunto(1), 0); !errors.Is(err, appBudget.ErrUnavailable) {
		t.Fatalf("tabla vacía debe ser ErrUnavailable, obtenido %v", err)
	}

	store := dynamoAdapter.NewBudgetSetStore(fake, e049Tabla)
	if err := store.ReplaceSet(ctx, e049Usuario, nil, 0); !errors.Is(err, appBudget.ErrUnavailable) {
		t.Fatalf("conjunto nil debe ser ErrUnavailable, obtenido %v", err)
	}

	fake.fallo = errors.New("dynamodb no disponible")
	if err := store.ReplaceSet(ctx, e049Usuario, e049Conjunto(1), 0); !errors.Is(err, appBudget.ErrUnavailable) {
		t.Fatalf("error del SDK debe ser ErrUnavailable, obtenido %v", err)
	}
	if _, ok := fake.item(e049Usuario, e049Periodo); ok {
		t.Fatal("un fallo del SDK no puede persistir nada")
	}
}

func TestE049ReplaceSetConcurrenciaUnGanador(t *testing.T) {
	fake := nuevoPutFakePresupuestos()
	store := dynamoAdapter.NewBudgetSetStore(fake, e049Tabla)
	ctx := context.Background()
	const intentos = 12

	var wg sync.WaitGroup
	var mu sync.Mutex
	exitos, conflictos, otros := 0, 0, 0
	for i := 0; i < intentos; i++ {
		wg.Add(1)
		go func(indice int) {
			defer wg.Done()
			set := e049Conjunto(1, appBudget.Budget{
				CategoryID: fmt.Sprintf("cat%02d", indice), LimitAmountCents: int64(indice + 1),
			})
			err := store.ReplaceSet(ctx, e049Usuario, set, 0)
			mu.Lock()
			defer mu.Unlock()
			switch {
			case err == nil:
				exitos++
			case errors.Is(err, appBudget.ErrVersionConflict):
				conflictos++
			default:
				otros++
			}
		}(i)
	}
	wg.Wait()

	if exitos != 1 || conflictos != intentos-1 || otros != 0 {
		t.Fatalf("CAS concurrente: esperado 1/%d/0, obtenido %d/%d/%d", intentos-1, exitos, conflictos, otros)
	}
	cargado, err := store.LoadSet(ctx, e049Usuario, e049Periodo)
	if err != nil || cargado == nil || cargado.Version != 1 || len(cargado.Items) != 1 {
		t.Fatalf("estado final tras la carrera: %+v / %v", cargado, err)
	}
}
