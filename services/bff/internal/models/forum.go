package models

import (
	"slices"
	"time"
)

const (
	targetTopic    = "topic"
	targetPost     = "post"
	caseSubmission = "submission"
	caseComplaint  = "complaint"
)

type Message struct {
	TopicID  string    `json:"topic_id"`
	PostID   string    `json:"post_id,omitempty"`
	Title    string    `json:"title,omitempty"`
	Body     string    `json:"body"`
	Alias    string    `json:"author_alias"`
	Created  time.Time `json:"created_at"`
	authorID string
}

type Target struct {
	Kind string `json:"kind"`
	ID   string `json:"id"`
}

func (m Message) Target() Target {
	if m.PostID != "" {
		return Target{Kind: targetPost, ID: m.PostID}
	}
	return Target{Kind: targetTopic, ID: m.TopicID}
}

type Case struct {
	ID       string `json:"case_id"`
	Target   Target `json:"target"`
	Kind     string `json:"kind"`
	Body     string `json:"body"`
	Title    string `json:"title,omitempty"`
	Reason   string `json:"reason,omitempty"`
	Version  int    `json:"version"`
	AuthorID string `json:"author_id"`
	item     Message
}

type Decision struct {
	Action  string `json:"action"`
	Reason  string `json:"reason"`
	Version int    `json:"expected_version"`
}

// Publication order is distinct from submission order.
type Forum struct {
	topics, posts []Message
	cases         []Case
	messages      map[string]Message
	hidden        map[string]bool
}

type CommunityInput struct {
	Title, Body   string
	ParentTopicID string
	Target        Target
	Decision
}

func (f Forum) Topics(w Window) Page[Message] {
	rows := make([]Message, 0, len(f.topics))
	for _, m := range f.topics {
		if !f.hidden[m.TopicID] {
			rows = append(rows, m)
		}
	}
	slices.Reverse(rows)
	return Paginate(rows, w)
}

func (f Forum) Topic(id string) (Message, error) {
	for _, m := range f.topics {
		if m.TopicID == id && !f.hidden[id] {
			return m, nil
		}
	}
	return Message{}, NotFound()
}

func (f Forum) Posts(id string, w Window) (Page[Message], error) {
	if _, err := f.Topic(id); err != nil {
		return Page[Message]{}, err
	}
	var rows []Message
	for _, m := range f.posts {
		if m.TopicID == id && !f.hidden[m.PostID] {
			rows = append(rows, m)
		}
	}
	return Paginate(rows, w), nil
}

func (f Forum) Cases(w Window) Page[Case] { return Paginate(f.cases, w) }
func (f *Forum) open(m Message, id, reason string) []Resource {
	kind := caseSubmission
	if reason != "" {
		kind = caseComplaint
	}
	c := Case{
		ID:       id,
		Target:   m.Target(),
		Kind:     kind,
		Body:     m.Body,
		Title:    m.Title,
		Reason:   reason,
		Version:  initialVersion,
		AuthorID: m.authorID,
		item:     m,
	}
	f.cases = append(f.cases, c)
	return []Resource{Ref(c.Target.Kind, c.Target.ID), Ref("case", id, c.Version)}
}

func (f *Forum) Submit(author, topic, title, body string, now time.Time, id func() string) ([]Resource, error) {
	if f.messages == nil {
		f.messages = make(map[string]Message)
		f.hidden = make(map[string]bool)
	}
	m := Message{Title: title, Body: body, Alias: "Участник", Created: now, authorID: author}
	if topic != "" {
		if _, err := f.Topic(topic); err != nil {
			return nil, err
		}
		m.PostID = id()
		m.TopicID = topic
		f.messages[m.PostID] = m
		f.posts = append(f.posts, m)
		return []Resource{Ref(targetPost, m.PostID)}, nil
	} else {
		m.TopicID = id()
		f.messages[m.TopicID] = m
	}
	return f.open(m, id(), ""), nil
}

func (f *Forum) Flag(target Target, reason, id string) ([]Resource, error) {
	if target.Kind == targetTopic {
		m, err := f.Topic(target.ID)
		if err != nil {
			return nil, err
		}
		return f.open(m, id, reason), nil
	}
	for _, m := range f.posts {
		if m.PostID == target.ID && !f.hidden[m.PostID] {
			if _, err := f.Topic(m.TopicID); err != nil {
				return nil, err
			}
			return f.open(m, id, reason), nil
		}
	}
	return nil, NotFound()
}

func (f *Forum) Decide(id string, x Decision) ([]Resource, error) {
	i := slices.IndexFunc(f.cases, func(c Case) bool { return c.ID == id })
	if i < 0 {
		return nil, NotFound()
	}
	c := f.cases[i]
	if c.Version != x.Version {
		return nil, Fail(Conflict, "CASE_VERSION_CONFLICT")
	}
	table := &f.topics
	if c.Target.Kind == targetPost {
		table = &f.posts
	}
	switch {
	case c.Kind == caseSubmission && x.Action == "approve":
		if f.hidden[c.Target.ID] {
			return nil, NotFound()
		}
		if c.Target.Kind == targetPost {
			if _, err := f.Topic(c.item.TopicID); err != nil {
				return nil, err
			}
		}
		*table = append(*table, c.item)
	case c.Kind == caseComplaint && x.Action == "hide":
		f.hidden[c.Target.ID] = true
	case c.Kind == caseSubmission && x.Action == "reject", c.Kind == caseComplaint && x.Action == "dismiss":
	default:
		return nil, Fail(Conflict, "INVALID_MODERATION_ACTION")
	}
	f.cases = slices.Delete(f.cases, i, i+1)
	return []Resource{Ref(c.Target.Kind, c.Target.ID)}, nil
}

func (f *Forum) Delete(topic, post string) ([]Resource, error) {
	id := topic
	if post != "" {
		id = post
	}
	m, ok := f.messages[id]
	if !ok || (post != "" && (m.PostID == "" || m.TopicID != topic)) || (post == "" && m.PostID != "") {
		return nil, NotFound()
	}
	f.hidden[id] = true
	return []Resource{Ref(m.Target().Kind, id)}, nil
}
