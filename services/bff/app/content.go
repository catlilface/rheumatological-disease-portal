package app

import (
	"errors"
	"strings"

	"github.com/twmb/franz-go/pkg/kgo"

	"portal/bff/cmd/config"
	"portal/bff/internal/repo/archive"
	"portal/bff/internal/repo/content"
)

func startContentCommands(cfg config.ContentCommands, journal *archive.Store) (*content.Sender, func(), error) {
	if journal == nil {
		return nil, nil, errors.New("Content sender requires persistent archive")
	}
	commandKey, err := content.ReadCommandKey(cfg.CommandKeyFile)
	if err != nil {
		return nil, nil, err
	}
	producer, err := kgo.NewClient(kgo.SeedBrokers(strings.Split(cfg.Brokers, ",")...), kgo.AllowAutoTopicCreation(),
		kgo.ProducerBatchMaxBytes(content.CommandBatchMaxBytes))
	if err != nil {
		return nil, nil, errors.New("Content broker configuration is invalid")
	}
	sender, err := content.NewSender(journal, producer, cfg.Topic, commandKey)
	if err != nil {
		producer.Close()
		return nil, nil, err
	}
	return sender, producer.Close, nil
}
