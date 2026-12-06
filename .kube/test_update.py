"""Regression tests for the deployment layout used by the Dogit test cluster."""
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("dogit_update", Path(__file__).with_name("update.py"))
update = importlib.util.module_from_spec(spec)
spec.loader.exec_module(update)


def deployment(name, *containers):
    return {"metadata": {"name": name}, "spec": {"replicas": 1,
            "template": {"spec": {"containers": list(containers)}}}}


class DiscoveryTests(unittest.TestCase):
    def test_separately_packaged_registry_modules(self):
        items = [
            deployment("dogit-app", {"name": "app", "image": "dogit-local/app:old"}),
            deployment("dogit-web", {"name": "web", "image": "dogit-local/web:old"}),
            deployment("dogit-module-registry",
                       {"name": "registry", "image": "registry:2"},
                       {"name": "module", "image": "yudole/dogit-module-registry:fixes2"}),
            deployment("dogit-module-registry-composer",
                       {"name": "module", "image": "yudole/dogit-module-registry-composer:fixes2"}),
            deployment("demo", {"name": "web", "image": "docker.code47.ru/demo:old"}),
        ]
        _, _, _, targets = update.discover(items)
        self.assertEqual(targets["dogit-module-registry"], {"module": "app"})
        self.assertEqual(targets["dogit-module-registry-composer"], {"module": "app"})
        self.assertNotIn("demo", targets)
        for name in ("module-registry", "module-registry-composer"):
            self.assertEqual(update.module_alias("dogit-" + name,
                             {"name": "module", "image": "docker.io/dogit-local/app:test"}),
                             name)

    def test_unknown_registry_layout_is_not_silently_skipped(self):
        items = [
            deployment("dogit-app", {"name": "app", "image": "app:old"}),
            deployment("dogit-web", {"name": "web", "image": "web:old"}),
            deployment("dogit-module-registry", {"name": "registry", "image": "registry:2"}),
        ]
        with self.assertRaisesRegex(ValueError, "not recognized"):
            update.discover(items)


class RegistryLaunchTests(unittest.TestCase):
    def test_preserve_registration_wrapper(self):
        script = 'export DOGIT_MODULE_TOKEN="$(cat /state/.registration-token)"\nexec /module-registry'
        old = {"name": "module", "image": "yudole/dogit-module-registry:fixes2",
               "command": ["/bin/sh", "-ec"], "args": [script]}
        patch = update.module_launch_patch(old, "module-registry")
        self.assertEqual(patch["command"], ["/bin/sh", "-ec"])
        self.assertEqual(patch["args"], [script.replace("exec /module-registry", "exec /usr/local/bin/module-registry")])

        current = deployment("dogit-module-registry",
                             {**old, "image": "dogit-local/app:new",
                              "command": ["/usr/local/bin/module-registry"]})
        current["metadata"]["uid"] = "deployment-id"
        historical = deployment("old", old)
        historical["metadata"]["ownerReferences"] = [
            {"uid": "deployment-id", "kind": "Deployment", "controller": True}]
        historical["metadata"]["annotations"] = {"deployment.kubernetes.io/revision": "3"}
        self.assertEqual(update.registry_launch_recovery(current, [historical]),
                         {"name": "module", **patch})
        historical["metadata"]["ownerReferences"][0]["uid"] = "unrelated"
        self.assertIsNone(update.registry_launch_recovery(current, [historical]))

    def test_direct_command_preserves_flags(self):
        self.assertEqual(update.module_launch_patch({"command": ["/module-registry"], "args": ["--listen", ":8091"]},
                                                   "module-registry"),
                         {"command": ["/usr/local/bin/module-registry"], "args": ["--listen", ":8091"]})

    def test_normalize_is_idempotent_for_both_registry_modules(self):
        for binary in ("module-registry", "module-registry-composer"):
            for prefix in ("", "/", "/app/", "/usr/local/bin/",
                           "/usr/local/bin/usr/local/bin/usr/local/bin/"):
                with self.subTest(binary=binary, prefix=prefix):
                    script = ('export DOGIT_MODULE_TOKEN="$(cat /state/.registration-token)"\n'
                              'exec ' + prefix + binary + ' --listen :8091')
                    old = {"name": "module", "image": "dogit-local/app:new",
                           "command": ["/bin/sh", "-ec"], "args": [script]}
                    expected = script.replace("exec " + prefix + binary,
                                              "exec /usr/local/bin/" + binary)
                    patch = update.module_launch_patch(old, binary)
                    self.assertEqual(patch["args"], [expected])
                    for _ in range(5):
                        self.assertEqual(update.module_launch_patch({**old, **patch}, binary), patch)
                    current = deployment("dogit-" + binary, old)
                    recovery = update.registry_launch_recovery(current, [])
                    self.assertEqual(recovery, None if script == expected else {"name": "module", **patch})
                    current = deployment("dogit-" + binary, {**old, **patch})
                    self.assertIsNone(update.registry_launch_recovery(current, []))

    def test_preserve_other_binary_and_paths(self):
        script = 'exec /usr/local/bin/module-registry --config /data/module-registry --other module-registry-composer'
        patch = update.module_launch_patch({"command": ["/bin/sh", "-ec"], "args": [script]},
                                           "module-registry")
        self.assertEqual(patch["args"], [script])


if __name__ == "__main__":
    unittest.main()
