package privacy

import (
	"crypto/sha256"
	_ "embed"
	"encoding/hex"
	"errors"
	"strings"
	"testing"
	"time"
)

// shaAvisoVigente es el SHA-256 del aviso vigente (2026-11-v3) autorizado por el Gate.
const (
	shaAvisoVigente   = "1d246b1c3855c4f34b5ec430b93474b039f7cbec2c64264db61fc6de57d11538"
	bytesAvisoVigente = 15251
	// El aviso 2026-11-v2 queda como histórico inmutable (consentimientos ya aceptados lo citan).
	shaAvisoV2Historico   = "68f1052a4bcab70a6d8803552dccc67d8b5a23c5b383b5480a83f31e408505c9"
	bytesAvisoV2Historico = 6761
)

//go:embed aviso_2026_11_v2.txt
var avisoV2Historico []byte

func TestAvisoContenidoSHA(t *testing.T) {
	suma := sha256.Sum256([]byte(Contenido()))
	obtenido := hex.EncodeToString(suma[:])
	if obtenido != shaAvisoVigente {
		t.Fatalf("SHA-256 del aviso no coincide: %s", obtenido)
	}
	if len([]byte(Contenido())) != bytesAvisoVigente {
		t.Fatalf("bytes del aviso inesperados: %d", len([]byte(Contenido())))
	}
}

func TestAvisoVigenteEsV3(t *testing.T) {
	if VersionAviso != "2026-11-v3" {
		t.Fatalf("la versión vigente es %q; se esperaba 2026-11-v3", VersionAviso)
	}
	if !strings.Contains(Contenido(), "Versión: "+VersionAviso) {
		t.Fatal("el contenido vigente no declara su propia versión")
	}
}

func TestAvisoV2HistoricoInmutable(t *testing.T) {
	suma := sha256.Sum256(avisoV2Historico)
	if hex.EncodeToString(suma[:]) != shaAvisoV2Historico || len(avisoV2Historico) != bytesAvisoV2Historico {
		t.Fatalf("el aviso v2 histórico cambió: %x (%d bytes)", suma, len(avisoV2Historico))
	}
}

func TestParseEffectiveAt(t *testing.T) {
	fecha, err := ParseEffectiveAt("2026-11-18T00:00:00Z")
	if err != nil || fecha.IsZero() {
		t.Fatalf("fecha valida rechazada: %v %v", fecha, err)
	}
	for _, invalida := range []string{"", "2026-11-18", "ayer", "2026-11-17T23:59:59Z"} {
		if _, err := ParseEffectiveAt(invalida); !errors.Is(err, ErrFechaEfectivaNoAprobada) {
			t.Fatalf("fecha %q debia rechazarse, obtuvo %v", invalida, err)
		}
	}
}

func TestProveedorDesdeEntorno(t *testing.T) {
	getenv := func(clave string) string {
		if clave == EffectiveAtEnvVar {
			return "2026-11-19T12:00:00-06:00"
		}
		return ""
	}
	p, err := ProveedorDesdeEntorno(getenv)
	if err != nil {
		t.Fatalf("configuracion valida rechazada: %v", err)
	}
	if p.EffectiveAt.UTC().Format(time.RFC3339) != "2026-11-19T18:00:00Z" {
		t.Fatalf("fecha no normalizada a UTC: %s", p.EffectiveAt)
	}

	if _, err := ProveedorDesdeEntorno(func(string) string { return "" }); !errors.Is(err, ErrFechaEfectivaNoAprobada) {
		t.Fatalf("sin variable debe fallar cerrado, obtuvo %v", err)
	}
	if _, err := ProveedorDesdeEntorno(func(string) string { return "invalida" }); !errors.Is(err, ErrFechaEfectivaNoAprobada) {
		t.Fatalf("variable invalida debe fallar cerrado, obtuvo %v", err)
	}
}

func TestAvisoVigenteConFecha(t *testing.T) {
	fecha := time.Date(2026, 11, 18, 0, 0, 0, 0, time.UTC)
	aviso, err := AvisoVigente(fecha)
	if err != nil {
		t.Fatalf("con fecha valida no debe fallar: %v", err)
	}
	if aviso.Version != "2026-11-v3" || aviso.EffectiveAt.IsZero() {
		t.Fatalf("cabecera inesperada: %+v", aviso)
	}
	if !strings.HasPrefix(aviso.URL, "https://") || !strings.Contains(aviso.URL, "/api/v1/privacy/notices/current") {
		t.Fatalf("url inesperada: %s", aviso.URL)
	}
	if !aviso.RequiresAcceptance {
		t.Fatal("requiresAcceptance debe ser true")
	}
	if strings.TrimSpace(aviso.Content) == "" || strings.Contains(aviso.Content, "example.invalid") {
		t.Fatal("el contenido no puede estar vacío ni usar example.invalid")
	}
	if len([]byte(aviso.Content)) != bytesAvisoVigente {
		t.Fatalf("bytes del contenido inesperados: %d", len([]byte(aviso.Content)))
	}
	if strings.Contains(aviso.Text, "aún no están disponibles") {
		t.Fatal("el resumen no debe declarar no disponibles funciones ya desplegadas")
	}
}

func TestAvisoVigenteSinFechaFallaCerrado(t *testing.T) {
	if _, err := AvisoVigente(time.Time{}); !errors.Is(err, ErrFechaEfectivaNoAprobada) {
		t.Fatalf("sin fecha debe fallar cerrado, obtuvo %v", err)
	}
}
