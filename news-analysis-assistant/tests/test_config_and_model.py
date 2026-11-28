"""Tests for YAML model-routing configuration and ModelUnavailableError."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from news_analysis.core.config import load_model_config
from news_analysis.core.exceptions import ModelUnavailableError
from news_analysis.core.model_client import build_model_client

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class TestConfigAndModelClient(unittest.TestCase):
    def test_loads_default_models_yaml(self) -> None:
        config = load_model_config(PROJECT_ROOT / "config" / "models.yaml")
        self.assertEqual(config.provider, "groq")
        self.assertEqual(config.model, "Qwen3.8-27B")
        self.assertEqual(config.config_path, PROJECT_ROOT / "config" / "models.yaml")

    def test_loads_alternate_config_without_hardcoding(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = Path(tmpdir) / "models.yaml"
            cfg_path.write_text('provider: custom-provider\nmodel: "Alt Model 2"\n', encoding="utf-8")

            config = load_model_config(cfg_path)
            self.assertEqual(config.provider, "custom-provider")
            self.assertEqual(config.model, "Alt Model 2")

    def test_rejects_missing_required_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = Path(tmpdir) / "models.yaml"
            cfg_path.write_text("provider: antigravity\n", encoding="utf-8")

            with self.assertRaises(ValueError):
                load_model_config(cfg_path)

    def test_default_model_client_raises_model_unavailable_error(self) -> None:
        config = load_model_config(PROJECT_ROOT / "config" / "models.yaml")
        client = build_model_client(config)

        with self.assertRaises(ModelUnavailableError) as ctx:
            client.generate(prompt="Summarize this article.")

        message = str(ctx.exception)
        self.assertIn("GROQ_API_KEY", message)
        self.assertIn("Qwen3.8-27B", message)


if __name__ == "__main__":
    unittest.main()
