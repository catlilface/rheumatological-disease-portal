package models

import (
	"crypto/sha256"
	"encoding/binary"
	"github.com/google/uuid"
	"time"
)

// A revision covers [From, Until); closing it never rewrites past slots.
type courseRevision struct {
	Medication, Timezone   string
	Regimen                Regimen
	From, Until, Activated time.Time
	Notify                 bool
}

// UUIDv8: the instant permits bounded lookup; the remaining bits bind the slot
// to the medication. Neither this identifier nor a timestamp grants access.
func slotID(m string, t time.Time) string {
	hash := sha256.Sum256([]byte(m + "/" + t.UTC().Format(time.RFC3339)))
	var id uuid.UUID
	copy(id[:], hash[:])
	binary.BigEndian.PutUint32(id[:4], uint32(t.UTC().Truncate(24*time.Hour).Unix()/86400))
	id[6] = id[6]&15 | 128
	id[8] = id[8]&63 | 128
	return id.String()
}
func (c Cabinet) hasMark(m string) bool {
	for _, d := range c.slots {
		if d.Medication == m {
			return true
		}
	}
	return false
}
func (c Cabinet) lookupSlot(key string) (slot Dose, created time.Time, found bool) {
	id, err := uuid.Parse(key)
	if err != nil {
		return
	}
	day := time.Unix(int64(int32(binary.BigEndian.Uint32(id[:4])))*86400, 0).UTC()
	c.eachDose(day, day.AddDate(0, 0, 1), "", false, func(d Dose, at time.Time) {
		if d.ID == key {
			slot, created, found = d, at, true
		}
	})
	return
}
func notice(d Dose, created time.Time) Notification {
	return Notification{ID: d.ID, Channel: reminderChannel, Text: reminderText, Created: created.UTC(), Dose: d.ID}
}

func (c Cabinet) eachDose(from, to time.Time, med string, onlyNotices bool, visit func(Dose, time.Time)) {
	for _, r := range c.courses {
		if (onlyNotices && !r.Notify) || (med != "" && r.Medication != med) {
			continue
		}
		tz, err := time.LoadLocation(r.Timezone)
		if err != nil {
			continue
		}
		low, high := from, to
		if low.Before(r.From) {
			low = r.From
		}
		if !r.Until.IsZero() && high.After(r.Until) {
			high = r.Until
		}
		if !low.Before(high) {
			continue
		}
		day := max(low.In(tz).Format(time.DateOnly), r.Regimen.Starts)
		activationDay := r.Activated.In(tz).Format(time.DateOnly)
		if onlyNotices {
			day = max(day, activationDay)
		}
		last := high.In(tz).Format(time.DateOnly)
		if r.Regimen.Ends != "" {
			last = min(last, r.Regimen.Ends)
		}
		date, err := time.Parse(time.DateOnly, day)
		if err != nil {
			continue
		}
		for day <= last {
			for _, local := range r.Regimen.Times {
				wall := day + " " + local
				t, err := time.ParseInLocation(doseDateTimeLayout, wall, tz)
				if err != nil || t.Format(doseDateTimeLayout) != wall || t.Before(low) || !t.Before(high) {
					continue
				}
				var created time.Time
				if r.Notify && day >= activationDay {
					created = t
					if created.Before(r.Activated) {
						created = r.Activated
					}
				}
				visit(Dose{ID: slotID(r.Medication, t), Medication: r.Medication, Scheduled: t.UTC(), Status: scheduledDose}, created)
			}
			date = date.AddDate(0, 0, 1)
			if date.Year() > 9999 {
				break
			}
			day = date.Format(time.DateOnly)
		}
	}
}
