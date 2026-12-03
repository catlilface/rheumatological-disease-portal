package main

import (
	"context"
	"log"
	"os"
	"os/signal"
	"portal/bff/internal/repo/cabinet"
	"syscall"
)

func main() {
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer cancel()
	if cabinet.Serve(ctx) != nil {
		log.Print("cabinet owner stopped: dependency or transport unavailable")
		os.Exit(1)
	}
}
