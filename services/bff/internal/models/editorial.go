package models

type ContentBody struct {
	Kind            string   `json:"kind"`
	Slug            string   `json:"slug"`
	EditorialCode   string   `json:"editorial_code"`
	SourceVersion   string   `json:"source_version"`
	Section         string   `json:"section"`
	DiseaseTag      string   `json:"disease_tag"`
	Title           string   `json:"title"`
	Summary         string   `json:"summary"`
	BodyMarkdown    string   `json:"body_markdown"`
	Sources         []Source `json:"sources"`
	TemplateVersion string   `json:"template_version"`
}

// ContentRevisionBody represents unknown preserved provenance explicitly.
// ContentBody remains the strict authoring shape used for new commands.
type ContentRevisionBody struct {
	Kind            string   `json:"kind"`
	Slug            string   `json:"slug"`
	EditorialCode   string   `json:"editorial_code"`
	SourceVersion   *string  `json:"source_version"`
	Section         string   `json:"section"`
	DiseaseTag      string   `json:"disease_tag"`
	Title           string   `json:"title"`
	Summary         string   `json:"summary"`
	BodyMarkdown    string   `json:"body_markdown"`
	Sources         []Source `json:"sources"`
	TemplateVersion string   `json:"template_version"`
}

type ReviewQueueItem struct {
	ID     string `json:"material_id"`
	Title  string `json:"title"`
	Status string `json:"status"`
}

type AuthorContentFilter struct {
	EditorialOnly bool
	Status        *string
}

type MaterialRevision struct {
	MaterialID      string              `json:"material_id"`
	Version         int                 `json:"version"`
	Status          string              `json:"status"`
	Content         ContentRevisionBody `json:"content"`
	AuthorID        string              `json:"author_id"`
	Reviewer        *MaterialReviewer   `json:"reviewer"`
	ReviewedAt      string              `json:"reviewed_at,omitempty"`
	PublishedAt     string              `json:"published_at,omitempty"`
	UpdatedAt       string              `json:"updated_at"`
	RejectionReason string              `json:"rejection_reason,omitempty"`
}
type MaterialReviewer struct {
	SubjectID   string `json:"subject_id"`
	DisplayName string `json:"display_name"`
}
