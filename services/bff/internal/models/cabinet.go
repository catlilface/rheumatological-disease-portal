package models

import (
	"cmp"
	"slices"
	"time"
	_ "time/tzdata"
	"unicode/utf8"
)

const (
	scheduledDose      = "scheduled"
	reminderChannel    = "in_app"
	reminderText       = "Запланирован приём препарата"
	doseDateTimeLayout = time.DateOnly + " " + "15:04"
)

type ReminderSettings struct {
	Enabled  bool     `json:"enabled"`
	Timezone string   `json:"timezone"`
	Channels []string `json:"channels"`
}

func (x ReminderSettings) Validate() error {
	seen := map[string]bool{}
	for _, ch := range x.Channels {
		if (ch != "in_app" && ch != "push" && ch != "email") || seen[ch] {
			return Fail(Invalid, "VALIDATION_ERROR")
		}
		seen[ch] = true
	}
	if _, err := time.LoadLocation(x.Timezone); err != nil || x.Timezone == "" || x.Timezone == "Local" || x.Enabled && len(x.Channels) == 0 {
		return Fail(Invalid, "VALIDATION_ERROR")
	}
	return nil
}

type Regimen struct {
	Name   string   `json:"name"`
	Dose   string   `json:"dose_text"`
	Times  []string `json:"local_times"`
	Starts string   `json:"starts_on"`
	Ends   string   `json:"ends_on,omitempty"`
}

func (x Regimen) Validate() error {
	if x.Name == "" || x.Dose == "" || utf8.RuneCountInString(x.Name) > 200 || utf8.RuneCountInString(x.Dose) > 200 || len(x.Times) == 0 || len(x.Times) > 24*60 {
		return Fail(Invalid, "VALIDATION_ERROR")
	}
	seen := map[string]bool{}
	for _, local := range x.Times {
		t, e := time.Parse("15:04", local)
		if e != nil || t.Format("15:04") != local || seen[local] {
			return Fail(Invalid, "VALIDATION_ERROR")
		}
		seen[local] = true
	}
	if _, err := time.Parse(time.DateOnly, x.Starts); err != nil {
		return Fail(Invalid, "VALIDATION_ERROR")
	}
	if x.Ends != "" {
		if _, err := time.Parse(time.DateOnly, x.Ends); err != nil {
			return Fail(Invalid, "VALIDATION_ERROR")
		}
	}
	if x.Ends != "" && x.Ends < x.Starts {
		return Fail(Invalid, "VALIDATION_ERROR")
	}
	return nil
}

type Medication struct {
	ID      string  `json:"medication_id"`
	Regimen Regimen `json:"regimen"`
}

type Dose struct {
	ID         string     `json:"dose_id"`
	Medication string     `json:"medication_id"`
	Scheduled  time.Time  `json:"scheduled_at"`
	Status     string     `json:"status"`
	Marked     *time.Time `json:"marked_at,omitempty"`
	Note       *string    `json:"note,omitempty"`
}

type Intake struct {
	Status string  `json:"status"`
	Note   *string `json:"note,omitempty"`
}

func (x Intake) Validate() error {
	if (x.Status != "taken" && x.Status != "missed") || (x.Note != nil && utf8.RuneCountInString(*x.Note) > 500) {
		return Fail(Invalid, "VALIDATION_ERROR")
	}
	return nil
}

type Notification struct {
	ID      string    `json:"notification_id"`
	Channel string    `json:"channel"`
	Text    string    `json:"text"`
	Created time.Time `json:"created_at"`
	Read    bool      `json:"read"`
	Dose    string    `json:"dose_id"`
}

type DiaryData struct {
	Date      string  `json:"entry_date"`
	Pain      int     `json:"pain_vas"`
	Stiffness int     `json:"stiffness_minutes"`
	Swollen   int     `json:"swollen_joint_count"`
	Tender    int     `json:"tender_joint_count"`
	Fatigue   int     `json:"fatigue"`
	Flare     bool    `json:"flare"`
	Notes     *string `json:"notes,omitempty"`
}

func (x DiaryData) Validate() error {
	_, e := time.Parse(time.DateOnly, x.Date)
	if e != nil || x.Pain < 0 || x.Pain > 10 || x.Fatigue < 0 || x.Fatigue > 10 || x.Stiffness < 0 || x.Stiffness > 1440 || x.Tender < 0 || x.Swollen < 0 || (x.Notes != nil && utf8.RuneCountInString(*x.Notes) > 2000) {
		return Fail(Invalid, "VALIDATION_ERROR")
	}
	return nil
}

type DiaryEntry struct {
	ID   string    `json:"entry_id"`
	Data DiaryData `json:"data"`
}

type OnboardingInput struct {
	Name      string           `json:"name,omitempty"`
	Diagnosis *string          `json:"diagnosis"`
	Meds      []Regimen        `json:"medications"`
	Reminders ReminderSettings `json:"reminders"`
}

func (x OnboardingInput) Validate() error {
	for _, r := range x.Meds {
		if err := r.Validate(); err != nil {
			return err
		}
	}
	return x.Reminders.Validate()
}

type Onboarding struct {
	FirstName   string           `json:"first_name,omitempty"`
	LastName    string           `json:"last_name,omitempty"`
	Email       string           `json:"email,omitempty"`
	SNILS       *string          `json:"snils"`
	Name        string           `json:"name,omitempty"`
	Completed   bool             `json:"completed"`
	Diagnosis   *string          `json:"diagnosis"`
	Medications []Medication     `json:"medications"`
	Reminders   ReminderSettings `json:"reminders"`
}

type Cabinet struct {
	name      string
	completed bool
	diagnosis *string
	reminders ReminderSettings
	meds      map[string]Medication
	diary     map[string]DiaryEntry
	slots     map[string]Dose
	notices   map[string]Notification
	courses   []courseRevision
	snils     *string
	firstName string
	lastName  string
	email     string
}

func NewCabinet() *Cabinet {
	return &Cabinet{
		reminders: ReminderSettings{Timezone: time.UTC.String(), Channels: []string{}},
		meds:      make(map[string]Medication),
		diary:     make(map[string]DiaryEntry),
		slots:     make(map[string]Dose),
		notices:   make(map[string]Notification),
	}
}

func (c Cabinet) location() *time.Location {
	tz, _ := time.LoadLocation(c.reminders.Timezone)
	return tz
}

func (c Cabinet) Reminders() ReminderSettings { return c.reminders }
func (c *Cabinet) SetReminders(x ReminderSettings) error {
	return c.SetRemindersAt(x, time.Now())
}
func (c *Cabinet) SetRemindersAt(x ReminderSettings, now time.Time) error {
	if err := x.Validate(); err != nil {
		return err
	}
	if c.reminders.Timezone == x.Timezone && c.reminders.Enabled == x.Enabled && slices.Equal(c.reminders.Channels, x.Channels) {
		return nil
	}
	for i := range c.courses {
		prev := &c.courses[i]
		if prev.Until.IsZero() {
			prev.Until = now
			c.startRevision(c.meds[prev.Medication], now, now, x)
		}
	}
	c.reminders = x
	return nil
}

func (c Cabinet) medications() []Medication {
	rows := []Medication{}
	for _, v := range c.meds {
		rows = append(rows, v)
	}
	return rows
}

func (c Cabinet) Onboarding() Onboarding {
	rows := c.medications()
	slices.SortFunc(rows, func(a, b Medication) int { return cmp.Compare(a.ID, b.ID) })
	return Onboarding{FirstName: c.firstName, LastName: c.lastName, Email: c.email, SNILS: c.snils, Name: c.name, Completed: c.completed, Diagnosis: c.diagnosis, Medications: rows, Reminders: c.reminders}
}

func (c *Cabinet) Finish(x OnboardingInput, now time.Time, id func() string) ([]Resource, error) {
	if c.completed {
		return nil, Fail(Conflict, "ONBOARDING_COMPLETED")
	}
	if err := x.Validate(); err != nil {
		return nil, err
	}
	if err := c.SetRemindersAt(x.Reminders, now); err != nil {
		return nil, err
	}
	if c.firstName == "" && c.lastName == "" && x.Name != "" {
		c.name = x.Name
	}
	c.completed, c.diagnosis = true, x.Diagnosis
	var refs []Resource
	for _, r := range x.Meds {
		refs = append(refs, c.add(r, now, id))
	}
	return refs, nil
}

func (c *Cabinet) add(r Regimen, now time.Time, id func() string) Resource {
	m := Medication{id(), r}
	c.meds[m.ID] = m
	start, _ := time.ParseInLocation(time.DateOnly, r.Starts, c.location())
	c.startRevision(m, start, now, c.reminders)
	return Ref("medication", m.ID)
}

func (c *Cabinet) startRevision(m Medication, from, activated time.Time, settings ReminderSettings) {
	c.courses = append(c.courses, courseRevision{Medication: m.ID, Regimen: m.Regimen, From: from, Activated: activated, Timezone: settings.Timezone, Notify: settings.Enabled && slices.Contains(settings.Channels, reminderChannel)})
}

func (c *Cabinet) removeFuture(m string, now time.Time) {
	for i := range c.courses {
		rev := &c.courses[i]
		if rev.Medication == m && rev.Until.IsZero() {
			rev.Until = now
		}
	}
}

func (c *Cabinet) SaveMedication(key string, r Regimen, now time.Time, id func() string) ([]Resource, error) {
	if err := r.Validate(); err != nil {
		return nil, err
	}
	if key == "" {
		return []Resource{c.add(r, now, id)}, nil
	}
	if _, ok := c.meds[key]; !ok {
		return nil, NotFound()
	}
	c.removeFuture(key, now)
	m := Medication{key, r}
	c.meds[key] = m
	c.startRevision(m, now, now, c.reminders)
	return []Resource{Ref("medication", key)}, nil
}

func (c *Cabinet) StopMedication(key string, now time.Time) error {
	m, ok := c.meds[key]
	if !ok {
		return NotFound()
	}
	c.removeFuture(key, now)
	if m.Regimen.Starts <= now.In(c.location()).Format(time.DateOnly) || slices.ContainsFunc(c.courses, func(r courseRevision) bool {
		return r.Medication == key && r.Regimen.Starts <= r.Until.In(c.location()).Format(time.DateOnly)
	}) || c.hasMark(key) {
		today := now.In(c.location()).Format(time.DateOnly)
		if m.Regimen.Ends != "" {
			today = min(today, m.Regimen.Ends)
		}
		m.Regimen.Ends = max(m.Regimen.Starts, today)
		c.meds[key] = m
		return nil
	}
	delete(c.meds, key)
	return nil
}

func (c Cabinet) Medications(w Window) Page[Medication] {
	rows := c.medications()
	slices.SortFunc(rows, func(a, b Medication) int {
		return cmp.Or(cmp.Compare(a.Regimen.Name, b.Regimen.Name), cmp.Compare(a.ID, b.ID))
	})
	return Paginate(rows, w)
}

type Period struct{ From, To string }

func (p Period) Valid() bool { return p.From == "" || p.To == "" || p.To >= p.From }
func (p Period) Contains(day string) bool {
	return (p.From == "" || day >= p.From) && (p.To == "" || day <= p.To)
}

func (c Cabinet) Doses(p Period, status, med string, w Window, now time.Time) (Page[Dose], error) {
	if !p.Valid() || (p.From == "") != (p.To == "") {
		return Page[Dose]{}, Fail(Invalid, "INVALID_DATE_RANGE")
	}
	tz := c.location()
	if p.From == "" {
		p.From = now.In(tz).Format(time.DateOnly)
		p.To = p.From
	}
	from, e := time.ParseInLocation(time.DateOnly, p.From, tz)
	to, e2 := time.ParseInLocation(time.DateOnly, p.To, tz)
	if e != nil || e2 != nil || to.After(from.AddDate(1, 0, 0)) {
		return Page[Dose]{}, Fail(Invalid, "INVALID_DATE_RANGE")
	}
	var rows []Dose
	if status == "" || status == scheduledDose {
		c.eachDose(from, to.AddDate(0, 0, 1), med, false, func(d Dose, _ time.Time) {
			if _, marked := c.slots[d.ID]; !marked {
				rows = append(rows, d)
			}
		})
	}
	for _, d := range c.slots {
		if (med == "" || d.Medication == med) && (status == "" || d.Status == status) && p.Contains(d.Scheduled.In(tz).Format(time.DateOnly)) {
			rows = append(rows, d)
		}
	}
	slices.SortFunc(rows, func(a, b Dose) int { return cmp.Or(b.Scheduled.Compare(a.Scheduled), cmp.Compare(a.ID, b.ID)) })
	return Paginate(rows, w), nil
}

func (c *Cabinet) Mark(key string, x Intake, now time.Time) ([]Resource, error) {
	if err := x.Validate(); err != nil {
		return nil, err
	}
	d, ok := c.slots[key]
	if !ok {
		d, _, ok = c.lookupSlot(key)
	}
	if !ok {
		return nil, NotFound()
	}
	if _, saved := c.notices[key]; !saved && d.Marked == nil && !now.Before(d.Scheduled) {
		if _, created, ok := c.lookupSlot(key); ok && !created.IsZero() {
			c.notices[key] = notice(d, created)
		}
	}
	d.Status, d.Note, d.Marked = x.Status, x.Note, &now
	c.slots[key] = d
	return []Resource{Ref("dose", key)}, nil
}

func (c Cabinet) NoticesAt(unread bool, w Window, now time.Time) Page[Notification] {
	var rows []Notification
	c.eachDose(time.Time{}, now.Add(time.Nanosecond), "", true, func(d Dose, created time.Time) {
		_, marked := c.slots[d.ID]
		_, saved := c.notices[d.ID]
		if !created.IsZero() && !created.After(now) && !marked && !saved {
			rows = append(rows, notice(d, created))
		}
	})
	for _, n := range c.notices {
		if !unread || !n.Read {
			rows = append(rows, n)
		}
	}
	slices.SortFunc(rows, func(a, b Notification) int { return cmp.Or(b.Created.Compare(a.Created), cmp.Compare(b.ID, a.ID)) })
	return Paginate(rows, w)
}

func (c *Cabinet) ReadAt(key string, now time.Time) ([]Resource, error) {
	n, ok := c.notices[key]
	if !ok {
		d, created, found := c.lookupSlot(key)
		_, marked := c.slots[key]
		if found && !created.IsZero() && !marked && !created.After(now) {
			n = notice(d, created)
			ok = true
		}
	}
	if !ok {
		return nil, NotFound()
	}
	n.Read = true
	c.notices[key] = n
	return []Resource{Ref("notification", key)}, nil
}

func (c Cabinet) Entry(id string) (DiaryEntry, error) {
	e, ok := c.diary[id]
	if !ok {
		return e, NotFound()
	}
	return e, nil
}

func (c *Cabinet) SaveEntry(key string, x DiaryData, id func() string) ([]Resource, error) {
	if err := x.Validate(); err != nil {
		return nil, err
	}
	if key == "" {
		key = id()
	} else if _, err := c.Entry(key); err != nil {
		return nil, err
	}
	c.diary[key] = DiaryEntry{key, x}
	return []Resource{Ref("diary_entry", key)}, nil
}

func (c *Cabinet) DeleteEntry(key string) error {
	if _, err := c.Entry(key); err != nil {
		return err
	}
	delete(c.diary, key)
	return nil
}

func (c Cabinet) Entries(p Period, w Window) (Page[DiaryEntry], error) {
	if !p.Valid() {
		return Page[DiaryEntry]{}, Fail(Invalid, "INVALID_DATE_RANGE")
	}
	var rows []DiaryEntry
	for _, e := range c.diary {
		if p.Contains(e.Data.Date) {
			rows = append(rows, e)
		}
	}
	slices.SortFunc(rows, func(a, b DiaryEntry) int {
		return cmp.Or(cmp.Compare(b.Data.Date, a.Data.Date), cmp.Compare(b.ID, a.ID))
	})
	return Paginate(rows, w), nil
}
