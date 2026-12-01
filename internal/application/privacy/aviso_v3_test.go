package privacy

import (
	"crypto/sha256"
	_ "embed"
	"encoding/hex"
	"strings"
	"testing"
	"time"
)

// avisoV3 es el aviso 2026-11-v3. Su activación en el runtime requiere la
// autorización humana del contenido y de su SHA-256; la fecha efectiva se
// fija en el bundle RFC-004 (E015_EFFECTIVE_AT) y no en el código.
//
//go:embed aviso_2026_11_v3.txt
var avisoV3 []byte

const (
	bytesAvisoV3        = 15251
	shaAvisoV3          = "1d246b1c3855c4f34b5ec430b93474b039f7cbec2c64264db61fc6de57d11538"
	versionAvisoV3      = "2026-11-v3"
	effectiveAtV3       = "2026-12-02T00:00:00Z"
	versionAvisoVigente = "2026-11-v3"
)

func TestAvisoV3Integridad(t *testing.T) {
	if len(avisoV3) != bytesAvisoV3 {
		t.Fatalf("tamaño esperado %d, obtenido %d", bytesAvisoV3, len(avisoV3))
	}
	suma := sha256.Sum256(avisoV3)
	if hex.EncodeToString(suma[:]) != shaAvisoV3 {
		t.Fatalf("SHA-256 esperado %s, obtenido %x", shaAvisoV3, suma)
	}
}

func TestAvisoV3VersionYSecciones(t *testing.T) {
	texto := string(avisoV3)
	if !strings.Contains(texto, "Versión: "+versionAvisoV3) {
		t.Fatalf("el aviso no declara la versión %s", versionAvisoV3)
	}
	secciones := []string{
		"1. Responsable del tratamiento",
		"2. Naturaleza del servicio",
		"3. Datos personales que trata Nexum",
		"4. Funciones cubiertas por este aviso",
		"5. Finalidades del tratamiento",
		"6. Consentimiento y versiones",
		"7. Infraestructura y encargados del tratamiento",
		"8. Seguridad",
		"9. Conservación",
		"10. Eliminación de la cuenta y de los datos",
		"11. Derechos de los titulares",
		"12. Permisos del dispositivo",
		"13. Límites y advertencias",
		"14. Ausencia de publicidad y venta de datos",
		"15. Versión y cambios",
		"16. Menores de edad",
		"17. Contacto",
	}
	for _, seccion := range secciones {
		if !strings.Contains(texto, seccion) {
			t.Fatalf("falta la sección obligatoria: %s", seccion)
		}
	}
}

func TestAvisoV3ContenidoObligatorio(t *testing.T) {
	texto := string(avisoV3)
	obligatorios := []string{
		// FCM: mecanismo y red afirmados; entrega E2E no verificada.
		"Firebase Cloud Messaging (Google) para entregar",
		"token de mensajería cifrado en reposo",
		"salida de red configurada",
		"entrega efectiva se verifica en la operación",
		"puede desactivar las notificaciones",
		"no puede recuperarse ni borrarse de forma remota",
		// Retención verificada o sustentada.
		"PITR) durante 35 días",
		"CloudWatch se conservan 7 días",
		"vencimiento lógico de 90 días",
		// E014: la eliminación no se declara sin verificación.
		"estado PURGED",
		"identificador interno de la cuenta",
		"identificador de la solicitud",
		"no deja datos localizables en la partición",
		"queda en reintento y no se declara eliminada",
		// Consentimiento: no se presume una base que el backend no registra.
		"no registra hoy un consentimiento separado",
		"no se presumirá por silencio",
		"versión, finalidad, decisión y fecha UTC",
	}
	for _, fragmento := range obligatorios {
		if !strings.Contains(texto, fragmento) {
			t.Fatalf("falta el contenido obligatorio: %q", fragmento)
		}
	}
}

func TestAvisoV3EsElContenidoVigente(t *testing.T) {
	if VersionAviso != versionAvisoV3 {
		t.Fatalf("VersionAviso es %q; se esperaba %q", VersionAviso, versionAvisoV3)
	}
	if Contenido() != string(avisoV3) {
		t.Fatal("el contenido servido no es byte a byte el aviso v3 autorizado")
	}
	suma := sha256.Sum256([]byte(Contenido()))
	if hex.EncodeToString(suma[:]) != shaAvisoV3 {
		t.Fatalf("el SHA-256 servido difiere del autorizado: %x", suma)
	}
}

func TestAvisoV3FechaEfectivaPropuesta(t *testing.T) {
	fecha, err := ParseEffectiveAt(effectiveAtV3)
	if err != nil {
		t.Fatalf("fecha efectiva propuesta rechazada: %v", err)
	}
	if fecha.UTC().Format(time.RFC3339) != effectiveAtV3 {
		t.Fatalf("fecha efectiva no normalizada: %s", fecha.UTC().Format(time.RFC3339))
	}
}
