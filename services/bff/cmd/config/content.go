package config

import (
	"errors"
	"portal/bff/pkg/delivery"
	"strconv"
	"strings"
)

type ContentCommands struct {
	Enabled        bool
	Brokers, Topic string
}

func contentCommandSettings(source map[string]string) (ContentCommands, error) {
	cfg := ContentCommands{Brokers: "kafka:19092", Topic: "dev.content.commands.v1"}
	if value, ok := source["BFF_CONTENT_COMMANDS_ENABLED"]; ok {
		var err error
		cfg.Enabled, err = strconv.ParseBool(value)
		if err != nil {
			return cfg, errors.New("invalid BFF_CONTENT_COMMANDS_ENABLED")
		}
	}
	if value, ok := source["BFF_CONTENT_BROKERS"]; ok {
		cfg.Brokers = value
	}
	if value, ok := source["BFF_CONTENT_COMMAND_TOPIC"]; ok {
		cfg.Topic = value
	}
	if strings.TrimSpace(cfg.Brokers) == "" || !delivery.ValidTopic(cfg.Topic) {
		return cfg, errors.New("invalid Content command configuration")
	}
	return cfg, nil
}
