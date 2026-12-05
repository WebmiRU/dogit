package api

import (
	"encoding/json"
	"strings"
	"testing"
)

func identityRow(t *testing.T, name, namespace, contextName, server string) map[string]json.RawMessage {
	t.Helper()
	document := "apiVersion: v1\nkind: Config\ncurrent-context: " + contextName + "\n" +
		"clusters:\n- name: selected\n  cluster:\n    server: " + server + "\n" +
		"contexts:\n- name: " + contextName + "\n  context:\n    cluster: selected\n"
	values := map[string]any{
		"name": name, "default_namespace": namespace, "kubeconfig": document, "context": "",
	}
	row := map[string]json.RawMessage{}
	for key, value := range values {
		raw, err := json.Marshal(value)
		if err != nil {
			t.Fatalf("marshal %s: %v", key, err)
		}
		row[key] = raw
	}
	return row
}

func TestPhysicalDeployIdentityJoinsAliasesForTheSameKubernetesNamespace(t *testing.T) {
	rows := []map[string]json.RawMessage{
		identityRow(t, "production", "web", "context-a", "https://KUBE.example.test:443/"),
		identityRow(t, "prod-alias", "web", "context-b", "https://kube.example.test"),
		identityRow(t, "prod-other-namespace", "jobs", "context-c", "https://kube.example.test:6443"),
	}
	first, err := physicalDeployIdentity(rows, "production", "web", "http://deploy.test")
	if err != nil {
		t.Fatalf("resolve first destination: %v", err)
	}
	alias, err := physicalDeployIdentity(rows, "prod-alias", "web", "http://deploy.test")
	if err != nil {
		t.Fatalf("resolve alias destination: %v", err)
	}
	otherNamespace, err := physicalDeployIdentity(rows, "prod-other-namespace", "jobs", "http://deploy.test")
	if err != nil {
		t.Fatalf("resolve another namespace: %v", err)
	}
	if first != alias {
		t.Errorf("aliases to the same API server and namespace got different locks: %q != %q", first, alias)
	}
	if first == otherNamespace {
		t.Errorf("different namespaces on one API server got the same lock: %q", first)
	}
}

func TestPhysicalDeployIdentityRefusesMissingOrUnparseableKubeconfig(t *testing.T) {
	for _, tc := range []struct {
		name string
		row  map[string]json.RawMessage
	}{
		{name: "missing"},
		{name: "bad YAML", row: map[string]json.RawMessage{
			"name": json.RawMessage(`"prod"`), "kubeconfig": json.RawMessage(`"not: [valid"`),
		}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			_, err := physicalDeployIdentity([]map[string]json.RawMessage{tc.row}, "prod", "web", "http://deploy.test")
			if err == nil {
				t.Fatal("a destination without a resolvable API server received a lock identity")
			}
		})
	}
}

func TestPhysicalDeployIdentityUsesTheModuleForInClusterRows(t *testing.T) {
	// A row with in_cluster set has no kubeconfig to read, and must not be
	// refused: the module's own endpoint is the address of a pod in that
	// cluster, so it stands in for the API server. Two namespaces still have
	// to take two locks.
	row := func(namespace string) map[string]json.RawMessage {
		return map[string]json.RawMessage{
			"name":              json.RawMessage(`"k3s"`),
			"in_cluster":        json.RawMessage(`true`),
			"default_namespace": json.RawMessage(`"` + namespace + `"`),
		}
	}
	web, err := physicalDeployIdentity([]map[string]json.RawMessage{row("web")}, "k3s", "web", "http://deploy.test")
	if err != nil {
		t.Fatalf("resolve an in-cluster row: %v", err)
	}
	jobs, err := physicalDeployIdentity([]map[string]json.RawMessage{row("jobs")}, "k3s", "jobs", "http://deploy.test")
	if err != nil {
		t.Fatalf("resolve an in-cluster row in another namespace: %v", err)
	}
	if web == jobs {
		t.Errorf("in-cluster rows in two namespaces shared one lock: %q", web)
	}
	if !strings.HasPrefix(web, "k8s:") {
		t.Errorf("an in-cluster identity is not a k8s identity: %q", web)
	}
}

func TestPhysicalDeployIdentitiesIncludesEveryFanOutNamespace(t *testing.T) {
	rows := []map[string]json.RawMessage{
		identityRow(t, "fanout", "web", "web-context", "https://web-kube.example.test:6443"),
		identityRow(t, "fanout", "jobs", "jobs-context", "https://jobs-kube.example.test:6443"),
		identityRow(t, "fanout", "web", "web-context-copy", "https://web-kube.example.test:6443/"),
	}
	identities, namespaces, err := physicalDeployIdentities(rows, "fanout", "http://deploy.test")
	if err != nil {
		t.Fatalf("resolve fan-out targets: %v", err)
	}
	if len(identities) != 2 {
		t.Errorf("got %d physical locks, want 2 unique server/namespace pairs: %v", len(identities), identities)
	}
	if len(namespaces) != 2 || namespaces[0] != "jobs" || namespaces[1] != "web" {
		t.Errorf("got namespaces %v, want sorted [jobs web]", namespaces)
	}
}
