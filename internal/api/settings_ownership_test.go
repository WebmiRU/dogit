package api

import (
	"encoding/json"
	"testing"

	"github.com/ewolf/dogit/internal/models"
)

func TestSettingsOwnScalarIsNotInferredFromEquality(t *testing.T) {
	s := &Server{}
	specs := []models.SettingSpec{
		{Key: "address", Type: "registry", Inheritable: true},
		{Key: "other", Type: "string", Inheritable: true},
	}
	value := json.RawMessage(`"registry.example.com"`)
	parent := map[string]json.RawMessage{
		"address": value, "other": json.RawMessage(`"parent"`),
	}
	local := []models.IntegrationSetting{{Key: "address", Value: value}}
	view := s.ownSettingsAt(parent, parent, local, specs)
	if string(view["address"]) != string(value) {
		t.Fatalf("explicit equal override disappeared: %v", view)
	}
	if _, found := view["other"]; found {
		t.Fatal("an inherited scalar was copied into the own view")
	}
	view = s.ownSettingsAt(parent, parent, nil, specs)
	if _, found := view["address"]; found {
		t.Fatal("a reset scalar is still reported as locally owned")
	}
}
