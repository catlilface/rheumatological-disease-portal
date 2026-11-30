package app

import (
	"errors"
	"github.com/twmb/franz-go/pkg/kgo"
	"portal/bff/cmd/config"
	"portal/bff/internal/repo/archive"
	"portal/bff/internal/repo/content"
	"strings"
)

func startContentCommands(cfg config.ContentCommands, journal *archive.Store) (*content.Sender, func(), error) {
	if journal == nil {
		return nil, nil, errors.New("Content sender requires persistent archive")
	}
	producer, err := kgo.NewClient(kgo.SeedBrokers(strings.Split(cfg.Brokers, ",")...), kgo.AllowAutoTopicCreation())
	if err != nil {
		return nil, nil, errors.New("Content broker configuration is invalid")
	}
	sender, err := content.NewSender(journal, producer, cfg.Topic)
	if err != nil {
		producer.Close()
		return nil, nil, err
	}
	return sender, producer.Close, nil
}
