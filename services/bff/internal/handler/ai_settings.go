package handler

import (
	"encoding/json"

	"github.com/google/uuid"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/metadata"
	"google.golang.org/grpc/status"
	"google.golang.org/protobuf/encoding/protojson"
	ai "portal/bff/internal/gen/aiv1"
	common "portal/bff/internal/gen/commonv1"
	"portal/bff/internal/models"
)

// The HTTP schema admits only writable settings and an optional key. The key
// lives on the update request, never on the settings returned to the browser.
type settingsUpdate struct {
	*ai.AISettings
	APIKey *string `json:"api_key"`
}

func (a *API) AISettings(client ai.AiServiceClient) {
	invoke := func(c *call, update *settingsUpdate) (any, error) {
		if client == nil {
			return nil, models.Fail(models.Unavailable, "AI_UNAVAILABLE")
		}
		id, err := uuid.NewV7()
		if err != nil {
			return nil, err
		}
		identity := &common.RequestContext{RequestId: id.String(), Actor: &common.ActorContext{SubjectId: c.actor.ID, SessionId: c.login.SessionID}}
		ctx := metadata.AppendToOutgoingContext(c.ctx, "authorization", "Bearer "+c.login.Access)
		var result *ai.AISettings
		if update == nil {
			result, err = client.GetAISettings(ctx, &ai.GetAISettingsRequest{Context: identity})
		} else {
			result, err = client.UpdateAISettings(ctx, &ai.UpdateAISettingsRequest{Context: identity, Settings: update.AISettings, ApiKey: update.APIKey})
		}
		if err != nil {
			// Do not log or forward RPC details: validation failures may contain input.
			switch status.Code(err) {
			case codes.InvalidArgument, codes.FailedPrecondition:
				return nil, invalid("body")
			case codes.PermissionDenied:
				return nil, models.Fail(models.Forbidden, "ADMIN_REQUIRED")
			case codes.Unauthenticated:
				return nil, models.Fail(models.Unauthenticated, "SESSION_REQUIRED")
			default:
				return nil, models.Fail(models.Unavailable, "AI_UNAVAILABLE")
			}
		}
		b, err := (protojson.MarshalOptions{UseProtoNames: true, EmitUnpopulated: true}).Marshal(result)
		return json.RawMessage(b), err
	}
	a.on("getAISettings", administrator, func(c *call) (any, error) { return invoke(c, nil) })
	a.on("updateAISettings", administrator, bind(func(c *call, u settingsUpdate) (any, error) { return invoke(c, &u) }))
}
