package main

import (
	"context"
	"log"
	"os"
	"os/signal"
	"syscall"

	"portal/documents/app"
	"portal/documents/cmd/config"
)

func main() {
	cfg, err := config.Load()
	if err != nil {
		log.Fatal(err)
	}
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	if len(os.Args) == 2 && os.Args[1] == "externalize-preview" {
		err = app.Externalize(ctx, cfg)
	} else if len(os.Args) == 1 {
		err = app.Run(ctx, cfg)
	} else {
		log.Fatal("unknown Documents command")
	}
	if err != nil {
		log.Fatal(err)
	}
}
