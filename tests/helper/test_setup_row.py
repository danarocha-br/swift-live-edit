"""The row `start` and `rebuild` print: the launch step returns the app's record, and the objects in it stay out."""
import json
import unittest
from pathlib import Path

from tests.helper import support  # noqa: F401
from helper import datacheck, setup


class LaunchRow(unittest.TestCase):
    def test_the_launch_step_prints_no_python_object(self):
        watch = datacheck.Watch(pid=7, real_prefix=None, private_db="/copy/a.sqlite", private_prefix="/copy/",
                                log=Path("/copy/lsof.jsonl"), app_name="StandIn")
        rec = {"pid": 7, "watch": watch, "process": object(), "appName": "StandIn", "data": {"mode": "copy"}}
        run = setup.Run("relaunch", say=lambda line: None)
        self.assertIs(run.step("launch", lambda: rec), rec)  # the caller still gets the watch
        row = json.loads(json.dumps(run.row(True)))  # no `default=str`: every value is plain JSON
        step = row["steps"][0]
        self.assertEqual((step["pid"], step["appName"], step["data"]), (7, "StandIn", {"mode": "copy"}))
        self.assertNotIn("watch", step)


if __name__ == "__main__":
    unittest.main()
