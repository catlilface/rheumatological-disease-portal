package app

import (
	"net/http"
	"os"
	"path/filepath"
	"time"

	"github.com/google/uuid"
	"google.golang.org/grpc"

	"portal/bff/cmd/config"
	ai "portal/bff/internal/gen/aiv1"
	"portal/bff/internal/handler"
	"portal/bff/internal/models"
	"portal/bff/internal/repo"
	"portal/bff/internal/repo/archive"
	cabinetremote "portal/bff/internal/repo/cabinet"
	contentrpc "portal/bff/internal/repo/content"
	"portal/bff/internal/repo/fixtures"
	"portal/bff/internal/repo/reports"
	screeningrpc "portal/bff/internal/repo/screening"
	"portal/bff/internal/service"
	"portal/bff/pkg/credentials"
)

type dependencies struct {
	aiConn          *grpc.ClientConn
	reportDocs      *reports.Client
	auth            handler.Identity
	archive         *archive.Store
	delivery        *deliveryRuntime
	contentCommands *contentrpc.Sender
	cabinet         *cabinetremote.Client
	contentReads    *contentrpc.Client
	screeningOwner  *screeningrpc.Client
	demo            bool
}

func newRuntime() service.Runtime {
	return service.Runtime{
		Now:   func() time.Time { return time.Now().UTC() },
		ID:    func() string { return uuid.Must(uuid.NewV7()).String() },
		Token: credentials.NewToken,
	}
}

func build(root string, cfg config.Settings, deps dependencies) (http.Handler, error) {
	catalog, err := fixtures.Load()
	if err != nil {
		return nil, err
	}
	runtime := newRuntime()
	commands := service.Commands{
		Runtime:    runtime,
		Operations: repo.New[service.OperationKey, models.Operation](),
		Receipts:   repo.New[service.IntentKey, service.Receipt](),
	}
	if deps.archive != nil {
		commands.Journal = deps.archive
	}
	api, err := handler.New(cfg, os.DirFS(filepath.Join(root, config.ContractDir)), &repo.Transactions{}, deps.auth, commands, deps.demo)
	if err != nil {
		return nil, err
	}
	content := service.Content{Library: catalog}
	source, err := content.Article(cfg.Demo.ExplanationSource)
	if err != nil {
		return nil, err
	}
	results := repo.New[service.OwnedResult, models.Result]()
	screening := service.Screening{
		Runtime:           runtime,
		Definition:        catalog.Survey,
		ExplanationSource: service.SourceRef{Slug: source.Slug, Version: source.Version},
		Sessions:          repo.New[service.OwnedID, *models.Session](),
		Results:           results,
		Explanations:      repo.New[service.OwnedResult, service.Explanation](),
	}
	var cabinets service.Cabinets
	if deps.demo {
		cabinets = service.Cabinets{Runtime: runtime, Records: repo.New[string, *models.Cabinet]()}
		if deps.archive != nil {
			screening.Archive = deps.archive
			cabinets.Archive = deps.archive
		}
	}
	if deps.demo {
		api.Screening(screening)
	} else {
		api.RemoteScreening(deps.screeningOwner)
	}
	api.SurveyPublication(deps.screeningOwner)
	api.Explanations(screening)
	var chat ai.AiServiceClient
	if deps.aiConn != nil {
		chat = ai.NewAiServiceClient(deps.aiConn)
	}
	if deps.demo {
		api.ResultChat(chat, demoChatSources(screening, cabinets, results))
	} else {
		api.ResultChat(chat, remoteChatSources(deps.screeningOwner, deps.cabinet))
	}
	api.AISettings(chat)
	if deps.demo {
		api.Community(service.NewCommunity(runtime))
		api.Content(content)
		api.Editorial(nil)
	} else if deps.contentReads != nil {
		deps.contentReads.Commands = deps.contentCommands
		api.RemoteCommunity(deps.contentReads)
		api.RemoteContent(deps.contentReads)
		api.Editorial(deps.contentReads)
	} else {
		api.RemoteCommunity(nil)
		api.RemoteContent(nil)
		api.Editorial(nil)
	}
	if deps.demo {
		api.Cabinet(cabinets)
	} else {
		api.RemoteCabinet(deps.cabinet)
	}
	reportService := service.Reports{
		Runtime:  runtime,
		Results:  screening,
		Cabinets: cabinets,
		ShareTTL: cfg.Demo.ReportShareTTL,
	}
	if deps.demo {
		reportService.Records = repo.New[service.OwnedID, models.Report]()
		reportService.Shares = repo.New[service.ShareKey, *models.Grant]()
		reportService.Tokens = repo.New[string, *models.Grant]()
		api.Reports(reportService)
	} else {
		api.ReportDocuments(deps.reportDocs)
	}
	if delivery := deps.delivery; delivery != nil {
		api.Delivery(delivery.DeliveryDemo, delivery.Transport, delivery.counters)
	}
	return api, api.Ready()
}
