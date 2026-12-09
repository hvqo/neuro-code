"""Contract synchronization tests for contracts/server-schemas.json."""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

from neuro_code.interfaces.server.schemas import (
    API_VERSION,
    export_contract_models,
    export_contract_unions,
)

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
_CONTRACT_PATH = _PROJECT_ROOT / "contracts" / "server-schemas.json"
_EXPORT_SCRIPT = _PROJECT_ROOT / "scripts" / "export_server_contracts.py"


class ServerContractsTests(unittest.TestCase):
    def test_committed_server_schemas_json_is_valid_and_in_sync(self) -> None:
        self.assertTrue(
            _CONTRACT_PATH.is_file(),
            f"missing {_CONTRACT_PATH}; run scripts/export_server_contracts.py",
        )
        raw = _CONTRACT_PATH.read_text(encoding="utf-8")
        document = json.loads(raw)

        self.assertEqual(document["api_version"], API_VERSION)
        self.assertEqual(document["title"], "NeuroCodeDesktopServerContracts")
        self.assertIn("$defs", document)

        models = export_contract_models()
        unions = export_contract_unions()
        self.assertEqual(set(document["exported_models"]), set(models))
        self.assertEqual(set(document["exported_unions"]), set(unions))
        for name in (*models, *unions):
            self.assertIn(name, document["$defs"])
            self.assertIn(name, document["properties"])

        completed = subprocess.run(
            [sys.executable, str(_EXPORT_SCRIPT), "--check"],
            cwd=_PROJECT_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            completed.returncode,
            0,
            msg=f"contract check failed:\nstdout={completed.stdout}\nstderr={completed.stderr}",
        )


if __name__ == "__main__":
    unittest.main()
