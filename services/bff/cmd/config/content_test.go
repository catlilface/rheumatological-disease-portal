package config

import "testing"

func TestContentCommandConfiguration(t *testing.T) {
	for _, source := range []map[string]string{
		{"BFF_CONTENT_COMMANDS_ENABLED": "wrong"},
		{"BFF_CONTENT_COMMANDS_ENABLED": "true", "BFF_CONTENT_COMMAND_TOPIC": "invalid topic"},
		{"BFF_CONTENT_COMMANDS_ENABLED": "true", "BFF_CONTENT_BROKERS": ""},
		{"BFF_CONTENT_COMMANDS_ENABLED": "true", "BFF_CONTENT_COMMAND_KEY_FILE": ""},
	} {
		if _, err := contentCommandSettings(source); err == nil {
			t.Fatal("invalid Content settings accepted")
		}
	}
	cfg, err := contentCommandSettings(map[string]string{"BFF_CONTENT_COMMANDS_ENABLED": "true"})
	if err != nil || !cfg.Enabled || cfg.Topic != "dev.content.commands.v1" || cfg.Brokers != "kafka:19092" || cfg.CommandKeyFile != "/run/command-auth/key" {
		t.Fatal(cfg, err)
	}
}
