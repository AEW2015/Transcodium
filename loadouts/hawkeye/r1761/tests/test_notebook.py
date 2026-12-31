from pathlib import Path
import json
import unittest
from unittest.mock import patch

import hawkeye as hk
from hawkeye import notebook


class Notebook(unittest.TestCase):
    def test_defaults_are_passive(self):
        for paired in (False, True):
            with self.subTest(paired=paired), patch.object(hk, "paired", return_value=paired):
                self.check_defaults(paired)

    def check_defaults(self, paired):
        path = Path(__file__).resolve().parents[1]/"examples/HawkEye.ipynb"
        doc = json.loads(path.read_bytes())
        self.assertEqual(len(doc["cells"]), len(set(cell["id"] for cell in doc["cells"])))
        scope = {}
        clip = hk.Clip("camera.mov","camera",135,29.97,4.5045,1,False)
        with patch.object(hk,"check",return_value=clip) as check, \
             patch.object(hk,"load") as load, patch.object(hk,"encode") as encode, \
             patch.object(hk,"status",return_value=hk.Status("ready","Ready",remaining=18000)) as status, \
             patch("builtins.print"):
            for cell in doc["cells"]:
                if cell["cell_type"] == "code":
                    self.assertEqual(cell["outputs"],[])
                    exec(compile("".join(cell["source"]),cell["id"],"exec"),scope)
            check.assert_called_once_with("camera")
            if paired:
                status.assert_called_once_with()
            else:
                status.assert_not_called()
            load.assert_not_called()
            encode.assert_not_called()

    def test_progress(self):
        event = hk.Progress("encode", 9, 36, 4, 3.25, 2.25, 12)
        html = notebook.render(event)
        self.assertIn("25.00%",html)
        self.assertIn("9 / 36 frames",html)
        self.assertIn("12s of encoding",html)
        self.assertIn("host CPU-s",html)
        self.assertNotIn("utilization",html)
