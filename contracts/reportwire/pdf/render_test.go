package pdf

import (
	"bytes"
	"testing"
)

func TestReplayedSnapshot(t *testing.T) {
	lines := []string{"Результат", "synthetic (test) запись"}
	first, e := Render(lines)
	if e != nil {
		t.Fatal(e)
	}
	for range 3 {
		next, e := Render(lines)
		if e != nil || !bytes.Equal(first, next) {
			t.Fatal("same snapshot must produce identical artifact bytes", e)
		}
	}
}
