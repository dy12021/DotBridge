"""Isolated checks of fresh public installation defaults."""
import json,tempfile,unittest
from pathlib import Path
from bridge import load_config,Bridge

class PublicSetupTest(unittest.TestCase):
    def test_example_is_disabled_and_no_user_scope(self):
        config=load_config("config.example.json")
        for key in ("qq_enabled","android_enabled","android_control","owner_files_enabled","allow_local_approval_broker"):
            self.assertIs(config[key],False)
        b=Bridge(config,":memory:")
        try:
            self.assertFalse(b.qq)
            self.assertFalse(b.reader.enabled())
            self.assertFalse(b.reader.waking())
            self.assertIsNone(b.owner_files)
        finally: b.db.close()
    def test_omitted_features_disabled(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"config.json"; p.write_text("{}", encoding="utf-8")
            config=load_config(p)
            self.assertFalse(config["qq_enabled"])
            self.assertFalse(config["android_enabled"])
            self.assertFalse(config["allow_local_approval_broker"])
    def test_enabled_qq_requires_local_adapter_directory(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"config.json"; p.write_text(json.dumps({"qq_enabled":True}), encoding="utf-8")
            with self.assertRaises(ValueError): load_config(p)
