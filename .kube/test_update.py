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


if __name__ == "__main__":
    unittest.main()
