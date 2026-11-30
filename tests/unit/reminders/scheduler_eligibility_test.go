package reminders_test

// Elegibilidad del scheduler de recordatorios (H09-F / Q17).
//
// La prueba fija el reloj y usa dobles propios (no los de `internal/application/reminders`)
// para aislar la regla que decide si una ocurrencia se encola:
//
//   - una ocurrencia vencida y con el lease libre produce EXACTAMENTE un `Encolar`, y el
//     `EventID` es el determinista `reminder:<id>:<dueAt RFC3339Nano>`;
//   - una ocurrencia que no cumple la elegibilidad (dueAt futuro o lease vigente) no
//     produce ningún `Encolar` ni cierra la ocurrencia.
//
// No hay AWS, DynamoDB ni Redis: el puerto `ScheduleStore` se sustituye por un doble con
// estado y el productor por un registro de solicitudes.

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/nexumpr/Nexum-Backend/internal/application/pushoutbox"
	"github.com/nexumpr/Nexum-Backend/internal/application/reminders"
)

var (
	relojFijo = time.Date(2026, 11, 30, 12, 0, 10, 0, time.UTC)
	vencida   = time.Date(2026, 11, 30, 12, 0, 5, 123456789, time.UTC)
)

// ocurrenciaBase construye una ocurrencia vencida de disparo único.
func ocurrenciaBase() reminders.Ocurrencia {
	return reminders.Ocurrencia{
		SK:         "DUE#2026-11-30T12:00:05.123456789Z#rem-1",
		UserID:     "user-1",
		ReminderID: "rem-1",
		Titulo:     "Pagar la renta",
		DueAt:      vencida,
		Timezone:   "America/Mexico_City",
	}
}

// almacenElegibilidad implementa reminders.ScheduleStore con estado en memoria. `Due`
// aplica las dos condiciones de elegibilidad del almacén real: la ocurrencia ya venció y
// su lease venció (o nunca se reclamó).
type almacenElegibilidad struct {
	ocurrencias []reminders.Ocurrencia
	completadas []string
	avanzadas   int
	liberadas   int
}

func (a *almacenElegibilidad) elegible(oc reminders.Ocurrencia, ahora time.Time) bool {
	return !oc.DueAt.After(ahora) && oc.Disponible(ahora)
}

func (a *almacenElegibilidad) Due(_ context.Context, ahora time.Time, limite int) ([]reminders.Ocurrencia, error) {
	salida := make([]reminders.Ocurrencia, 0, len(a.ocurrencias))
	for _, oc := range a.ocurrencias {
		if !a.elegible(oc, ahora) {
			continue
		}
		salida = append(salida, oc)
		if limite > 0 && len(salida) == limite {
			break
		}
	}
	return salida, nil
}

func (a *almacenElegibilidad) Claim(_ context.Context, oc reminders.Ocurrencia, ahora time.Time, lease time.Duration) (*reminders.Lease, error) {
	if !a.elegible(oc, ahora) {
		return nil, reminders.ErrLeasePerdido
	}
	return &reminders.Lease{
		Ocurrencia: oc,
		Owner:      "nodo-prueba",
		Fence:      oc.Fence + 1,
		Version:    oc.Version + 1,
		Attempts:   oc.Attempts + 1,
		LeaseUntil: ahora.Add(lease),
	}, nil
}

func (a *almacenElegibilidad) Advance(context.Context, reminders.Lease, time.Time, time.Time) error {
	a.avanzadas++
	return nil
}

func (a *almacenElegibilidad) Complete(_ context.Context, lease reminders.Lease, _ time.Time) error {
	a.completadas = append(a.completadas, lease.Ocurrencia.ReminderID)
	return nil
}

func (a *almacenElegibilidad) Release(context.Context, reminders.Lease, string, time.Time, time.Time) error {
	a.liberadas++
	return nil
}

// productorElegibilidad registra cada solicitud encolada.
type productorElegibilidad struct {
	solicitudes []pushoutbox.Solicitud
	creado      bool
	err         error
}

func (p *productorElegibilidad) Encolar(_ context.Context, solicitud pushoutbox.Solicitud) (string, bool, error) {
	p.solicitudes = append(p.solicitudes, solicitud)
	if p.err != nil {
		return "", false, p.err
	}
	return "outbox-1", p.creado, nil
}

func nuevoSchedulerDePrueba(almacen *almacenElegibilidad, productor *productorElegibilidad) *reminders.Scheduler {
	return reminders.NewScheduler(almacen, productor, reminders.Opciones{
		Intervalo: time.Minute,
		Lease:     30 * time.Second,
		Lote:      10,
		Ahora:     func() time.Time { return relojFijo },
	})
}

func TestSchedulerElegibilidadEncola(t *testing.T) {
	t.Run("vencida y disponible encola una sola vez con el eventID determinista", func(t *testing.T) {
		oc := ocurrenciaBase()
		almacen := &almacenElegibilidad{ocurrencias: []reminders.Ocurrencia{oc}}
		productor := &productorElegibilidad{creado: true}

		resultado := nuevoSchedulerDePrueba(almacen, productor).Ciclo(context.Background())

		if len(productor.solicitudes) != 1 {
			t.Fatalf("se esperaba exactamente 1 Encolar, hubo %d", len(productor.solicitudes))
		}
		solicitud := productor.solicitudes[0]
		esperado := "reminder:rem-1:" + vencida.Format(time.RFC3339Nano)
		if solicitud.EventID != esperado {
			t.Fatalf("EventID=%q, se esperaba %q", solicitud.EventID, esperado)
		}
		if !solicitud.OcurridoEn.Equal(vencida) {
			t.Fatalf("OcurridoEn=%s, se esperaba la ocurrencia %s", solicitud.OcurridoEn, vencida)
		}
		if solicitud.UserID != oc.UserID || solicitud.Type != reminders.TipoNotificacionRecordatorio {
			t.Fatalf("solicitud incoherente: userID=%q type=%q", solicitud.UserID, solicitud.Type)
		}
		if resultado.Encoladas != 1 || resultado.Completadas != 1 {
			t.Fatalf("resultado inesperado: encoladas=%d completadas=%d", resultado.Encoladas, resultado.Completadas)
		}
		if len(almacen.completadas) != 1 || almacen.completadas[0] != oc.ReminderID {
			t.Fatalf("la ocurrencia de disparo único no se completó: %v", almacen.completadas)
		}
	})

	t.Run("no elegible no encola", func(t *testing.T) {
		vencidaConLease := ocurrenciaBase()
		vencidaConLease.LeaseUntil = relojFijo.Add(time.Minute)
		futura := ocurrenciaBase()
		futura.ReminderID = "rem-2"
		futura.SK = "DUE#2026-11-30T12:00:30Z#rem-2"
		futura.DueAt = relojFijo.Add(20 * time.Second)

		almacen := &almacenElegibilidad{ocurrencias: []reminders.Ocurrencia{vencidaConLease, futura}}
		productor := &productorElegibilidad{creado: true}

		resultado := nuevoSchedulerDePrueba(almacen, productor).Ciclo(context.Background())

		if len(productor.solicitudes) != 0 {
			t.Fatalf("no debía encolarse ninguna ocurrencia, hubo %d: %+v", len(productor.solicitudes), productor.solicitudes)
		}
		if resultado.Encoladas != 0 || resultado.Completadas != 0 || len(almacen.completadas) != 0 {
			t.Fatalf("efectos inesperados: resultado=%+v completadas=%v", resultado, almacen.completadas)
		}
	})

	t.Run("replay del mismo eventID no duplica el cierre", func(t *testing.T) {
		almacen := &almacenElegibilidad{ocurrencias: []reminders.Ocurrencia{ocurrenciaBase()}}
		productor := &productorElegibilidad{creado: false}

		resultado := nuevoSchedulerDePrueba(almacen, productor).Ciclo(context.Background())

		if len(productor.solicitudes) != 1 {
			t.Fatalf("se esperaba 1 Encolar (idempotente por eventID), hubo %d", len(productor.solicitudes))
		}
		if resultado.Replays != 1 || resultado.Encoladas != 0 || resultado.Completadas != 1 {
			t.Fatalf("resultado inesperado en replay: %+v", resultado)
		}
	})

	t.Run("productor caído libera la ocurrencia sin completarla", func(t *testing.T) {
		almacen := &almacenElegibilidad{ocurrencias: []reminders.Ocurrencia{ocurrenciaBase()}}
		productor := &productorElegibilidad{creado: true, err: errors.New("outbox no disponible")}

		resultado := nuevoSchedulerDePrueba(almacen, productor).Ciclo(context.Background())

		if len(productor.solicitudes) != 1 {
			t.Fatalf("se esperaba 1 intento de Encolar, hubo %d", len(productor.solicitudes))
		}
		if almacen.liberadas != 1 || resultado.Liberadas != 1 {
			t.Fatalf("el trabajo debía liberarse para reintento: liberadas=%d resultado=%+v", almacen.liberadas, resultado)
		}
		if len(almacen.completadas) != 0 {
			t.Fatalf("un fallo del productor no puede completar la ocurrencia: %v", almacen.completadas)
		}
	})
}
