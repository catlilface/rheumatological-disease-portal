package content

import (
	"context"
	"errors"

	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
	commands "portal/bff/internal/gen/contentcommandsv1"
	api "portal/bff/internal/gen/contentgrpcv1"
	"portal/bff/internal/models"
	"portal/bff/internal/service"
)

func (c *Client) CommunityRead(ctx context.Context, l *service.Login, action, id string, w models.Window) (any, error) {
	req := &api.CommunityQuery{Action: action, Id: id, Limit: uint32(w.Limit), Offset: int64(w.Offset)}
	if l != nil {
		ctx, req.Context = private(ctx, l)
	}
	result, err := c.rpc.ReadCommunity(ctx, req)
	if status.Code(err) == codes.PermissionDenied {
		return nil, models.Fail(models.Forbidden, "MODERATOR_REQUIRED")
	}
	if err != nil {
		return nil, readError(err)
	}
	data := result.AsMap()
	if _, page := data["offset"]; page {
		data["offset"] = w.Offset
	}
	return data, nil
}

func (c *Client) CommunitySend(ctx context.Context, l *service.Login, key, action, id string, x models.CommunityInput) (service.OperationKey, error) {
	if c.Commands == nil {
		return service.OperationKey{}, unavailable()
	}
	if action == "flagContent" {
		id = x.Target.ID
	}
	m := &commands.CommunityMutation{Action: action, TargetId: id, TargetKind: x.Target.Kind, Title: x.Title, Body: x.Body, Reason: x.Reason, Decision: x.Action, ExpectedVersion: uint64(x.Version), ParentTopicId: x.ParentTopicID}
	check := func() error {
		if l.PublicationRestriction.Active && (action == "submitTopic" || action == "submitPost") {
			return models.Fail(models.Forbidden, "PUBLICATION_BANNED")
		}
		return nil
	}
	receipt, err := c.Commands.SubmitChecked(ctx, Actor{l.Actor.ID, l.SessionID}, key, "community", &commands.ContentCommand{Payload: &commands.ContentCommand_Community{Community: m}}, check)
	if errors.Is(err, ErrUnavailable) {
		err = unavailable()
	}
	return service.OperationKey{Actor: l.Actor.ID, Owner: "community", ID: receipt.OperationID}, err
}
