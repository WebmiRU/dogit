package store

import (
	"encoding/json"
	"testing"

	"github.com/ewolf/dogit/internal/models"
)

// This test has no database dependency. Every consumer of SettingsFor uses
// the same scope application function.
func TestScopeOverrideInheritance(t *testing.T) {
	specs := []models.SettingSpec{
		{Key: "mode", Type: "enum"},
		{Key: "address", Type: "string", ScopeOverride: &models.SettingCondition{
			Key: "mode", In: []string{"own"},
		}},
		{Key: "other", Type: "string"},
	}
	level := func(mode, address *string) map[string]json.RawMessage {
		out := map[string]json.RawMessage{}
		if mode != nil {
			out["mode"], _ = json.Marshal(*mode)
		}
		if address != nil {
			out["address"], _ = json.Marshal(*address)
		}
		return out
	}
	ptr := func(s string) *string { return &s }
	own, inherit, a, b, c, empty := ptr("own"), ptr("group"), ptr("A"), ptr("B"), ptr("C"), ptr("")
	tests := []struct {
		name string
		instance, group, project map[string]json.RawMessage
		want, origin string
	}{
		{"all inherit", level(own,a), level(inherit,nil), level(inherit,nil), "A", ScopeInstance},
		{"group overrides", level(own,a), level(own,b), level(inherit,nil), "B", ScopeGroup},
		{"project overrides", level(own,a), level(own,b), level(own,c), "C", ScopeProject},
		{"stale group and project", level(own,a), level(inherit,b), level(inherit,c), "A", ScopeInstance},
		{"equal explicit address", level(own,a), level(own,a), nil, "A", ScopeGroup},
		{"implicit inheritance", level(own,a), nil, nil, "A", ScopeInstance},
		{"own missing", level(own,a), level(own,nil), nil, "", ScopeGroup},
		{"own empty", level(own,a), level(own,b), level(own,empty), "", ScopeProject},
		{"inherit without parent", nil, level(inherit,b), nil, "", ""},
		{"old address without selector", level(nil,a), nil, level(nil,c), "C", ScopeProject},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			out := map[string]json.RawMessage{"other": json.RawMessage(`"unchanged"`)}
			origins := map[string]string{"other": ScopeInstance}
			applySettingsScope(out, origins, tc.instance, ScopeInstance, specs)
			applySettingsScope(out, origins, tc.group, ScopeGroup, specs)
			applySettingsScope(out, origins, tc.project, ScopeProject, specs)
			var got string
			if raw := out["address"]; raw != nil {
				if err := json.Unmarshal(raw, &got); err != nil {
					t.Fatal(err)
				}
			}
			if got != tc.want || origins["address"] != tc.origin {
				t.Fatalf("address = %q from %q, want %q from %q", got, origins["address"], tc.want, tc.origin)
			}
			if string(out["other"]) != `"unchanged"` || origins["other"] != ScopeInstance {
				t.Fatal("overriding the address changed an unrelated setting")
			}
		})
	}
}

func TestEqualScalarOverrideSurvivesParentChange(t *testing.T) {
	specs := []models.SettingSpec{{Key:"value", Type:"string"}}
	for _, parent := range []string{"same","changed"} {
		out := map[string]json.RawMessage{}
		origins := map[string]string{}
		raw, _ := json.Marshal(parent)
		applySettingsScope(out, origins, map[string]json.RawMessage{"value":raw}, ScopeInstance, specs)
		applySettingsScope(out, origins, map[string]json.RawMessage{"value":json.RawMessage(`"same"`)}, ScopeProject, specs)
		if string(out["value"]) != `"same"` || origins["value"] != ScopeProject {
			t.Fatal("explicit project choice did not survive parent change")
		}
	}
}
