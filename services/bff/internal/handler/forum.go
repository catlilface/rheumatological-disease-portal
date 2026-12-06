package handler

import (
	"context"
	"portal/bff/internal/models"
	"portal/bff/internal/service"
)

type CommunityPort interface {
	CommunityRead(context.Context, *service.Login, string, string, models.Window) (any, error)
	CommunitySend(context.Context, *service.Login, string, string, string, models.CommunityInput) (service.OperationKey, error)
}

func (a *API) RemoteCommunity(port CommunityPort) {
	a.community = port
	for _, route := range []struct {
		id, path string
		level    access
		write    bool
	}{
		{opListTopics, "", optionalSession, false}, {opGetTopic, "topic_id", optionalSession, false}, {opListPosts, "topic_id", optionalSession, false},
		{opListModerationCases, "", moderator, false}, {"submitTopic", "", registered, true}, {"submitPost", "topic_id", registered, true},
		{opFlagContent, "", registered, true}, {opModerateContent, "case_id", moderator, true},
		{"deleteTopic", "topic_id", moderator, true}, {"deletePost", "post_id", moderator, true},
	} {
		a.on(route.id, route.level, bind(func(c *call, x models.CommunityInput) (any, error) {
			c.header.Set("Cache-Control", "no-store")
			if route.level == moderator && (len(c.login.Roles) != 1 || c.login.Roles[0] != "admin") {
				return nil, models.Fail(models.Forbidden, "MODERATOR_REQUIRED")
			}
			if port == nil {
				return nil, contentUnavailable()
			}
			if route.write {
				if route.id == "deletePost" {
					x.ParentTopicID = c.id("topic_id")
				}
				return c.receipt(port.CommunitySend(c.ctx, c.login, c.id(idempotencyHeader), route.id, c.id(route.path), x))
			}
			return port.CommunityRead(c.ctx, c.login, route.id, c.id(route.path), c.window)
		}))
	}
}

func (a *API) Community(f *service.Community) {
	for _, id := range []string{"deleteTopic", "deletePost"} {
		command(a, id, moderator, service.OwnerCommunity, func(c *call, x struct{ Reason string }) ([]models.Resource, error) {
			return f.Delete(c.actor, c.id("topic_id"), c.id("post_id"))
		})
	}
	a.on(opListTopics, public, func(c *call) (any, error) { return f.Topics(c.window), nil })
	a.on(opGetTopic, public, func(c *call) (any, error) { return f.Topic(c.id("topic_id")) })
	a.on(opListPosts, public, func(c *call) (any, error) { return f.Posts(c.id("topic_id"), c.window) })
	a.on(opListModerationCases, moderator, func(c *call) (any, error) { return f.Cases(c.actor, c.window) })
	for _, id := range []string{"submitTopic", "submitPost"} {
		command(a, id, registered, service.OwnerCommunity, func(c *call, x struct{ Title, Body string }) ([]models.Resource, error) {
			return f.Submit(c.actor, c.id("topic_id"), x.Title, x.Body)
		})
	}
	command(a, opFlagContent, registered, service.OwnerCommunity, func(c *call, x struct {
		Target models.Target
		Reason string
	}) ([]models.Resource, error) {
		return f.Flag(c.actor, x.Target, x.Reason)
	})
	command(a, opModerateContent, moderator, service.OwnerCommunity, func(c *call, x models.Decision) ([]models.Resource, error) {
		return f.Decide(c.actor, c.id("case_id"), x)
	})
}
