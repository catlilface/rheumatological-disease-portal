package config

import (
	"errors"
	"net/url"
	"os"
	"strings"
)

type Settings struct {
	Listen, Database, IAM, IAMName, Screening, ScreeningName, TLSDir string
	Filer                                                            *url.URL
}

func Load() (Settings, error) {
	return load("files", "DOCUMENTS_DATABASE_URL")
}
func Reporting() (Settings, error) { return load("reporting", "REPORTING_DATABASE_URL") }
func load(owner, env string) (Settings, error) {
	c := Settings{
		Listen: ":50051", IAM: "iam:50051", IAMName: "iam", Screening: "screening:50051",
		ScreeningName: "screening", TLSDir: "/run/documents-tls",
		Database: os.Getenv(env),
	}
	for key, target := range map[string]*string{
		"DOCUMENTS_LISTEN": &c.Listen, "DOCUMENTS_IAM_ADDR": &c.IAM, "DOCUMENTS_IAM_TLS_NAME": &c.IAMName,
		"DOCUMENTS_SCREENING_ADDR": &c.Screening, "DOCUMENTS_SCREENING_TLS_NAME": &c.ScreeningName,
		"DOCUMENTS_TLS_DIR": &c.TLSDir,
	} {
		if v := os.Getenv(key); v != "" {
			*target = v
		}
	}
	if c.Database == "" {
		password, err := os.ReadFile("/run/secrets/db-password")
		if err != nil || strings.TrimSpace(string(password)) == "" {
			return c, errors.New("Documents database password unavailable")
		}
		dsn := url.URL{Scheme: "postgres", Host: "postgres:5432", Path: "/mis_" + owner,
			User: url.UserPassword("mis_"+owner+"_app", strings.TrimSpace(string(password))), RawQuery: "sslmode=disable"}
		c.Database = dsn.String()
	}
	filer := os.Getenv("DOCUMENTS_FILER_URL")
	if filer == "" {
		filer = "http://seaweedfs:8888"
	}
	u, err := url.Parse(filer)
	if err != nil || u.Host == "" || (u.Scheme != "https" && u.Scheme != "http") ||
		u.User != nil || u.RawQuery != "" || u.Fragment != "" {
		return c, errors.New("invalid DOCUMENTS_FILER_URL")
	}
	c.Filer = u
	return c, nil
}
