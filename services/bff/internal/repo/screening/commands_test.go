package screening

import (
	"encoding/hex"
	"github.com/twmb/franz-go/pkg/kgo"
	pb "portal/bff/internal/gen/screeningv1"
	"testing"
)

func TestScreeningSignatureVector(t *testing.T) {
	key := make([]byte, 32)
	for i := range key {
		key[i] = byte(i)
	}
	r := &kgo.Record{Topic: topic, Key: []byte("screening_session:test"), Value: []byte("payload")}
	if got := hex.EncodeToString(signature(key, r, []byte("header"))); got != "d631bcee6a23692e22fa539c3b0324a40dfe4fc31430807d46fbbb87bbf1f159" {
		t.Fatal("signature vector mismatch")
	}
}
func TestAnswerPreservesEditedRevisionAndFalseValue(t *testing.T) {
	cmd, v, e := payload("saveAnswer", "session", []byte(`{"expected_session_version":9,"question_code":"q","value":false}`))
	if e != nil {
		t.Fatal(e)
	}
	a := cmd.GetSaveAnswer()
	if _, ok := a.Answer.Value.(*pb.ScreeningAnswer_BooleanValue); !ok || a.Answer.GetBooleanValue() || a.Answer.QuestionCode != "q" || a.ExpectedSessionVersion != 9 || v != 9 || a.SessionId != "session" {
		t.Fatal("answer not preserved")
	}
}
