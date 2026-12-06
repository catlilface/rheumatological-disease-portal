package models

import (
	"cmp"
	"maps"
	"regexp"
	"slices"
	"strings"
	"time"
)

const unrecognizedClinicalValue = "unrecognized"

// Keys are the complete vocabulary. Match whole fields, never a substring,
// and emit only canonical values, not even the matched input spelling.
var clinicalDiagnoses = map[string]string{
	"rheumatoid arthritis": "rheumatoid arthritis", "ревматоидный артрит": "rheumatoid arthritis", "ra": "rheumatoid arthritis", "ра": "rheumatoid arthritis",
	"psoriatic arthritis": "psoriatic arthritis", "псориатический артрит": "psoriatic arthritis", "psa": "psoriatic arthritis", "пса": "psoriatic arthritis",
	"systemic lupus erythematosus": "systemic lupus erythematosus", "системная красная волчанка": "systemic lupus erythematosus", "sle": "systemic lupus erythematosus", "скв": "systemic lupus erythematosus",
	"ankylosing spondylitis": "ankylosing spondylitis", "анкилозирующий спондилит": "ankylosing spondylitis", "болезнь бехтерева": "ankylosing spondylitis",
	"osteoarthritis": "osteoarthritis", "остеоартрит": "osteoarthritis", "остеоартроз": "osteoarthritis", "oa": "osteoarthritis", "оа": "osteoarthritis",
	"gout": "gout", "подагра": "gout",
}
var clinicalMedicines = map[string]string{
	"methotrexate": "methotrexate", "метотрексат": "methotrexate", "mtx": "methotrexate", "мтх": "methotrexate", "мт": "methotrexate",
	"hydroxychloroquine": "hydroxychloroquine", "гидроксихлорохин": "hydroxychloroquine", "hcq": "hydroxychloroquine",
	"sulfasalazine": "sulfasalazine", "сульфасалазин": "sulfasalazine", "ssz": "sulfasalazine",
	"leflunomide": "leflunomide", "лефлуномид": "leflunomide", "lef": "leflunomide",
	"prednisolone": "prednisolone", "преднизолон": "prednisolone", "prednisone": "prednisone", "преднизон": "prednisone",
	"adalimumab": "adalimumab", "адалимумаб": "adalimumab", "ibuprofen": "ibuprofen", "ибупрофен": "ibuprofen",
}

func clinicalLabel(input string, vocabulary map[string]string) string {
	if value, ok := vocabulary[strings.ToLower(strings.TrimSpace(input))]; ok {
		return value
	}
	return unrecognizedClinicalValue
}

// Single quantity only: no ranges, frequency, prescriptions or comments.
var clinicalQuantity = regexp.MustCompile(`^([1-9][0-9]{0,3}|0)([.,][0-9]{1,3})? *(mg|мг|g|г|mcg|мкг|ml|мл)$`)
var clinicalUnits = map[string]string{"mg": "mg", "мг": "mg", "g": "g", "г": "g", "mcg": "mcg", "мкг": "mcg", "ml": "mL", "мл": "mL"}

func clinicalDose(text string) string {
	m := clinicalQuantity.FindStringSubmatch(strings.ToLower(strings.TrimSpace(text)))
	if m == nil {
		return unrecognizedClinicalValue
	}
	return m[1] + strings.ReplaceAll(m[2], ",", ".") + " " + clinicalUnits[m[3]]
}
func canonicalTime(layout, value string) bool {
	t, e := time.Parse(layout, value)
	return e == nil && t.Format(layout) == value
}

// AIClinicalFacts is a private, allowlisted projection; never serialize whole
// persisted records here. Medication references are local to this projection.
func (c Cabinet) AIClinicalFacts() map[string]any {
	meds, doses, diary := []map[string]any{}, []map[string]any{}, []map[string]any{}
	refs := map[string]int{}
	for i, key := range slices.Sorted(maps.Keys(c.meds)) {
		r := c.meds[key].Regimen
		refs[key] = i + 1
		times := []string{}
		for _, s := range r.Times {
			if canonicalTime("15:04", s) {
				times = append(times, s)
			}
		}
		row := map[string]any{"medication_ref": i + 1, "name": clinicalLabel(r.Name, clinicalMedicines), "dose": clinicalDose(r.Dose), "local_times": times}
		if canonicalTime(time.DateOnly, r.Starts) {
			row["starts_on"] = r.Starts
		}
		if canonicalTime(time.DateOnly, r.Ends) {
			row["ends_on"] = r.Ends
		}
		meds = append(meds, row)
	}
	for _, d := range slices.SortedFunc(maps.Values(c.slots), func(a, b Dose) int { return cmp.Or(a.Scheduled.Compare(b.Scheduled), cmp.Compare(a.ID, b.ID)) }) {
		if d.Marked == nil || (d.Status != "taken" && d.Status != "missed") {
			continue
		}
		row := map[string]any{"scheduled_at": d.Scheduled.UTC(), "marked_at": d.Marked.UTC(), "status": d.Status}
		if ref, ok := refs[d.Medication]; ok {
			row["medication_ref"] = ref
		}
		doses = append(doses, row)
	}
	for _, entry := range slices.SortedFunc(maps.Values(c.diary), func(a, b DiaryEntry) int {
		return cmp.Or(cmp.Compare(a.Data.Date, b.Data.Date), cmp.Compare(a.ID, b.ID))
	}) {
		d := entry.Data
		if !canonicalTime(time.DateOnly, d.Date) {
			continue
		}
		row := map[string]any{"entry_date": d.Date, "flare": d.Flare}
		// In particular, cabinet intake has no upper limit on joint counts.
		// Don't pass through a phone/identifier entered in a numeric field.
		for _, metric := range []struct {
			key        string
			value, max int
		}{
			{"pain_vas", d.Pain, 10}, {"stiffness_minutes", d.Stiffness, 1440},
			{"swollen_joint_count", d.Swollen, 360}, {"tender_joint_count", d.Tender, 360}, {"fatigue", d.Fatigue, 10},
		} {
			if metric.value >= 0 && metric.value <= metric.max {
				row[metric.key] = metric.value
			}
		}
		diary = append(diary, row)
	}
	facts := map[string]any{"medications": meds, "recorded_doses": doses, "diary": diary}
	if c.diagnosis != nil && strings.TrimSpace(*c.diagnosis) != "" {
		facts["diagnosis"] = clinicalLabel(*c.diagnosis, clinicalDiagnoses)
	}
	return facts
}
