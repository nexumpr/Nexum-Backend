package privacy

import (
	"crypto/sha256"
	_ "embed"
	"encoding/hex"
	"errors"
	"strings"
	"time"
)

// aviso_2026_11_v3.txt es el contenido íntegro del aviso vigente. El SHA-256 se
// verifica en las pruebas y debe coincidir con el valor del Gate y de la
// autorización humana. aviso_2026_11_v2.txt se conserva como histórico inmutable.
//
//go:embed aviso_2026_11_v3.txt
var contenidoAviso string

// contenidoAvisoV2 es el aviso 2026-11-v2. Solo se embebe para conocer su SHA-256
// y registrar la evidencia de consentimientos históricos; ya no es el vigente.
//
//go:embed aviso_2026_11_v2.txt
var contenidoAvisoV2 string

const (
	// VersionAviso es el identificador contractual de la versión.
	VersionAviso = "2026-11-v3"

	// URLAnuncio es la URL pública de este endpoint. Mientras la página externa
	// del equipo de privacidad no tenga contenido consistente, se usa la API para
	// no dirigir al usuario a información contradictoria. El handler no consulta
	// la página externa en cada petición.
	URLAnuncio = "https://d2lpmqy5w6x9es.cloudfront.net/api/v1/privacy/notices/current"

	// EffectiveAtEnvVar es la variable de entorno inmutable del release. Se
	// configura en el bundle RFC-004 durante la promoción; no requiere cambiar
	// código ni HEAD después de aprobar los merges.
	EffectiveAtEnvVar = "E015_EFFECTIVE_AT"

	// EffectiveAtMinimo impide fechas históricas anteriores a la primera
	// publicación autorizada. No se usa para calcular la fecha.
	EffectiveAtMinimo = "2026-11-18T00:00:00Z"

	// TextoResumen es el resumen legible que acompaña al contenido íntegro.
	TextoResumen = "Nexum trata tu nombre, correo y contraseña (hash Argon2id) para autenticarte; " +
		"los datos financieros que declaras (ingreso base, movimientos, pagos recurrentes, metas, " +
		"aportaciones y presupuestos) para prestarte las funciones que solicitas y calcular totales y " +
		"resúmenes; y datos técnicos de sesión para proteger tu cuenta. La infraestructura es AWS " +
		"us-east-2; las notificaciones push usan Firebase Cloud Messaging (Google) solo si las " +
		"habilitas; no vendemos tus datos ni los cedemos a redes publicitarias. El aviso íntegro, con " +
		"finalidades, derechos, conservación, eliminación de cuenta y versiones, está en el campo " +
		"content y en la URL de este endpoint."
)

// ErrFechaEfectivaNoAprobada indica que falta una fecha de publicación válida.
// No se inventa ni se calcula con time.Now(): la release no se promueve sin la
// configuración del bundle.
var ErrFechaEfectivaNoAprobada = errors.New("fecha efectiva del aviso no configurada")

// ParseEffectiveAt valida RFC3339, normaliza a UTC y rechaza fechas anteriores
// a la primera publicación autorizada. La fecha puede ser futura; no se
// retrotrae.
func ParseEffectiveAt(raw string) (time.Time, error) {
	limpio := strings.TrimSpace(raw)
	if limpio == "" {
		return time.Time{}, ErrFechaEfectivaNoAprobada
	}
	fecha, err := time.Parse(time.RFC3339, limpio)
	if err != nil {
		return time.Time{}, ErrFechaEfectivaNoAprobada
	}
	fecha = fecha.UTC()
	minimo, _ := time.Parse(time.RFC3339, EffectiveAtMinimo)
	if fecha.Before(minimo) {
		return time.Time{}, ErrFechaEfectivaNoAprobada
	}
	return fecha, nil
}

// Proveedor es el aviso de una versión con su fecha efectiva inmutable.
type Proveedor struct {
	EffectiveAt time.Time
}

// ProveedorDesdeEntorno lee la fecha una sola vez del entorno del release. Es
// el mecanismo que usa cmd/server; no consulta la fecha por petición.
func ProveedorDesdeEntorno(getenv func(string) string) (Proveedor, error) {
	if getenv == nil {
		return Proveedor{}, ErrFechaEfectivaNoAprobada
	}
	fecha, err := ParseEffectiveAt(getenv(EffectiveAtEnvVar))
	if err != nil {
		return Proveedor{}, err
	}
	return Proveedor{EffectiveAt: fecha}, nil
}

// Notice es el aviso vigente servido por la API.
type Notice struct {
	Version            string
	EffectiveAt        time.Time
	Text               string
	URL                string
	Content            string
	RequiresAcceptance bool
}

// AvisoVigente construye el aviso con la fecha ya validada del release.
func AvisoVigente(effectiveAt time.Time) (Notice, error) {
	if effectiveAt.IsZero() {
		return Notice{}, ErrFechaEfectivaNoAprobada
	}
	return Notice{
		Version:            VersionAviso,
		EffectiveAt:        effectiveAt.UTC(),
		Text:               TextoResumen,
		URL:                URLAnuncio,
		Content:            contenidoAviso,
		RequiresAcceptance: true,
	}, nil
}

// Current implementa el puerto que consume el handler HTTP.
func (p Proveedor) Current() (Notice, error) { return AvisoVigente(p.EffectiveAt) }

// Contenido expone el texto íntegro para pruebas de hash.
func Contenido() string { return contenidoAviso }

const (
	// VersionAvisoV2 es la versión previa, todavía aceptable por clientes que no se actualizaron.
	VersionAvisoV2 = "2026-11-v2"

	// ScopeCuentaIngresoBase es el alcance que realmente cubre el texto de v2: cuenta e
	// ingreso base (v2 §2.1/§2.2 excluye movimientos, presupuestos, metas y demás datos).
	ScopeCuentaIngresoBase = "account,base-income"

	// ScopeCuentaDatosFinancieros es el alcance de v3, cuya sección 3.2 declara los datos
	// financieros y cuya sección 6 describe el consentimiento expreso sobre ellos.
	ScopeCuentaDatosFinancieros = "account,financial-data"
)

// VersionPublicada describe una versión del aviso conocida por el servidor. Sus campos son
// internos: sirven para validar y para dejar evidencia; no se exponen en la API.
type VersionPublicada struct {
	Version string
	SHA256  string
	Scope   string
}

func sha256Hex(texto string) string {
	suma := sha256.Sum256([]byte(texto))
	return hex.EncodeToString(suma[:])
}

// VersionesPublicadas devuelve el conjunto cerrado de versiones que el servidor acepta
// (comparación exacta, sensible a mayúsculas y sin recortes): v2 y v3.
func VersionesPublicadas() []VersionPublicada {
	return []VersionPublicada{
		{Version: VersionAvisoV2, SHA256: sha256Hex(contenidoAvisoV2), Scope: ScopeCuentaIngresoBase},
		{Version: VersionAviso, SHA256: sha256Hex(contenidoAviso), Scope: ScopeCuentaDatosFinancieros},
	}
}

// BuscarVersionPublicada resuelve una versión por coincidencia exacta.
func BuscarVersionPublicada(version string) (VersionPublicada, bool) {
	for _, v := range VersionesPublicadas() {
		if v.Version == version {
			return v, true
		}
	}
	return VersionPublicada{}, false
}

// AliasLegado es la versión abreviada histórica («2026-11», ejemplo del contrato OpenAPI/E001)
// que se admite de forma transitoria. Se conserva tal como se recibe y NO se vincula a ningún
// texto: no tiene SHA-256 ni alcance verificados.
const AliasLegado = "2026-11"

// AtributoAliasLegado es el valor interno de `noticeAlias` que deja constancia de que la
// versión registrada no está ligada a un texto verificado.
const AtributoAliasLegado = "legacy"

// VersionAdmitida indica si el servidor admite la versión (publicada o alias legado exacto).
func VersionAdmitida(version string) bool {
	if version == AliasLegado {
		return true
	}
	_, ok := BuscarVersionPublicada(version)
	return ok
}
