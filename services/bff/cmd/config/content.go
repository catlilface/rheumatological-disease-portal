package config

import (
	"errors"
	"portal/bff/pkg/delivery"
	"strconv"
	"strings"
)

type ContentCommands struct {
	Enabled                        bool
	Brokers, Topic, CommandKeyFile string
}

func contentCommandSettings(source map[string]string) (ContentCommands, error) {
	cfg := ContentCommands{Brokers: "kafka:19092", Topic: "dev.content.commands.v1", CommandKeyFile: "/run/command-auth/key"}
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
	if value, ok := source["BFF_CONTENT_COMMAND_KEY_FILE"]; ok {
		cfg.CommandKeyFile = value
	}
	if strings.TrimSpace(cfg.Brokers) == "" || !delivery.ValidTopic(cfg.Topic) || strings.TrimSpace(cfg.CommandKeyFile) == "" {
		return cfg, errors.New("invalid Content command configuration")
	}
	return cfg, nil
}
