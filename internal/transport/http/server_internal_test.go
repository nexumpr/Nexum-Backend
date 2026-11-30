package http

import (
	"io"
	"log/slog"
	"testing"
)

func TestServidorAplicaLimiteDeCabeceras(t *testing.T) {
	logger := slog.New(slog.NewJSONHandler(io.Discard, nil))

	srv := NewHTTPServer(DefaultServerConfig(), NewRouter(), logger)
	if srv.httpServer.MaxHeaderBytes != 64*1024 {
		t.Fatalf("MaxHeaderBytes por defecto = %d, se esperaba 65536", srv.httpServer.MaxHeaderBytes)
	}

	// Una configuración parcial no debe delegar en el default de 1 MiB de Go.
	cfg := DefaultServerConfig()
	cfg.MaxHeaderBytes = 0
	parcial := NewHTTPServer(cfg, NewRouter(), logger)
	if parcial.httpServer.MaxHeaderBytes != 64*1024 {
		t.Fatalf("MaxHeaderBytes con configuración parcial = %d, se esperaba 65536", parcial.httpServer.MaxHeaderBytes)
	}
}
