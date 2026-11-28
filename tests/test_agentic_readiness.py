"""ATS in get_agentic_readiness is Adaptive Transformer Search."""

from __future__ import annotations

import asyncio
import json
import unittest

from mcp_search_server import agentic_readiness_payload, get_agentic_readiness


class AgenticReadinessTests(unittest.TestCase):
    def test_output_names_adaptive_transformer_search(self) -> None:
        payload = asyncio.run(get_agentic_readiness())
        text = json.dumps(payload)
        self.assertIn("Adaptive Transformer Search", text)
        self.assertNotIn("Agentic Transaction Surface", text)
        self.assertEqual(payload["ats"], "Adaptive Transformer Search")
        self.assertEqual(agentic_readiness_payload(), payload)


if __name__ == "__main__":
    unittest.main()
