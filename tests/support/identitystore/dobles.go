package identitystore

import (
	"context"
	"errors"
	"strconv"
	"sync"
	"time"
)

// Correo es un adaptador de correo en memoria: captura destino y token de cada envío (sin SES).
type Correo struct {
	mu     sync.Mutex
	Envios []Envio
	// Falla hace que el siguiente envío devuelva error (simula SES caído).
	Falla bool
}

// Envio es un correo capturado.
type Envio struct {
	Tipo    string // "recuperacion" | "verificacion"
	Destino string
	Token   string
	Expira  time.Time
}

func (c *Correo) registrar(tipo, destino, token string, expira time.Time) (string, error) {
	c.mu.Lock()
	defer c.mu.Unlock()
	if c.Falla {
		return "", errors.New("proveedor de correo simulado no disponible")
	}
	c.Envios = append(c.Envios, Envio{Tipo: tipo, Destino: destino, Token: token, Expira: expira})
	return "msg-" + strconv.Itoa(len(c.Envios)), nil
}

func (c *Correo) EnviarRecuperacion(_ context.Context, destino, token string, expira time.Time) (string, error) {
	return c.registrar("recuperacion", destino, token, expira)
}

func (c *Correo) EnviarVerificacion(_ context.Context, destino, token string, expira time.Time) (string, error) {
	return c.registrar("verificacion", destino, token, expira)
}

// Ultimo devuelve el último envío del tipo indicado.
func (c *Correo) Ultimo(tipo string) (Envio, bool) {
	c.mu.Lock()
	defer c.mu.Unlock()
	for i := len(c.Envios) - 1; i >= 0; i-- {
		if c.Envios[i].Tipo == tipo {
			return c.Envios[i], true
		}
	}
	return Envio{}, false
}

// Total cuenta los envíos capturados.
func (c *Correo) Total() int {
	c.mu.Lock()
	defer c.mu.Unlock()
	return len(c.Envios)
}

// Cuotas es el limitador simulado (sin Redis) que cubre todos los puertos de cuota de identidad.
// Cada clave admite `Max` llamadas; la siguiente se rechaza con Retry-After de 30 s. Max=0 no limita.
// Error != nil hace fallar cerrado todas las llamadas (simula Redis caído).
type Cuotas struct {
	mu     sync.Mutex
	Max    int
	Error  error
	cuenta map[string]int
}

func (q *Cuotas) permitir(clave string) (bool, time.Duration, error) {
	q.mu.Lock()
	defer q.mu.Unlock()
	if q.Error != nil {
		return false, 0, q.Error
	}
	if q.cuenta == nil {
		q.cuenta = map[string]int{}
	}
	q.cuenta[clave]++
	if q.Max > 0 && q.cuenta[clave] > q.Max {
		return false, 30 * time.Second, nil
	}
	return true, 0, nil
}

func (q *Cuotas) AllowLogin(_ context.Context, ip, email string) (bool, time.Duration, error) {
	return q.permitir("login:" + email)
}

func (q *Cuotas) AllowRefresh(_ context.Context, ip, digest string) (bool, time.Duration, error) {
	return q.permitir("refresh:" + ip)
}

func (q *Cuotas) AllowResetConfirm(_ context.Context, ip string) (bool, time.Duration, error) {
	return q.permitir("reset:" + ip)
}

func (q *Cuotas) AllowEmailVerificationConfirm(_ context.Context, ip string) (bool, time.Duration, error) {
	return q.permitir("verify:" + ip)
}

// Permitir implementa ports.Limitador (E005/E010).
func (q *Cuotas) Permitir(_ context.Context, clave string) (bool, error) {
	ok, _, err := q.permitir(clave)
	return ok, err
}

// PermitirConEspera implementa PasswordChangeLimiter (E007).
type cuotaCambio struct{ q *Cuotas }

// ParaCambioDePassword devuelve el adaptador de cuota de E007.
func (q *Cuotas) ParaCambioDePassword() cuotaCambio { return cuotaCambio{q} }

func (c cuotaCambio) Permitir(_ context.Context, clave string) (bool, time.Duration, error) {
	return c.q.permitir("change:" + clave)
}

// Arrendador es el lease simulado (sin Redis): siempre líder salvo que se desactive.
type Arrendador struct{ Denegar bool }

func (a Arrendador) Adquirir(context.Context, string, time.Duration) (bool, error) {
	return !a.Denegar, nil
}
