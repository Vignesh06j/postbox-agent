"""Provider selection must respect local preference and the cloud access switch."""

import os
import unittest
from unittest.mock import patch

import httpx
from langchain_groq import ChatGroq
from langchain_ollama import ChatOllama

from src.agent import create_model


class ModelAccessTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"GROQ_API_KEY": "test-key"}, clear=True)
        dotenv = patch("src.agent.load_dotenv")
        self.addCleanup(env.stop)
        self.addCleanup(dotenv.stop)
        env.start()
        dotenv.start()
        self.probe = self.enterContext(patch("src.agent.httpx.post"))

    def test_installed_ollama_is_preferred_with_a_groq_key(self):
        self.probe.return_value = httpx.Response(200, json={"model_info": {}}, request=httpx.Request("POST", "http://localhost"))
        model = create_model(output_tokens=1800, context_tokens=8192)
        self.assertIsInstance(model, ChatOllama)
        self.assertEqual((model.num_predict, model.num_ctx), (1800, 8192))

    def test_missing_ollama_model_uses_default_groq(self):
        self.probe.return_value = httpx.Response(404)
        model = create_model()
        self.assertIsInstance(model, ChatGroq)
        self.assertEqual(model.model_name, "openai/gpt-oss-20b")

    def test_cloud_switch_blocks_fallback_even_with_key(self):
        self.probe.side_effect = httpx.ConnectError("offline")
        with patch.dict(os.environ, {"POSTBOX_ALLOW_GROQ_FALLBACK": "false"}):
            with self.assertRaisesRegex(RuntimeError, "Ollama model is unavailable"):
                create_model()
