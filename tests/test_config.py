from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from config import Settings


class ConfigTests(unittest.TestCase):
    def test_timeframes_and_chart_timeframe_are_independent(self):
        env = {
            "TIMEFRAMES": "M1,M5,M15,M30,H1,H4",
            "TIMEFRAME": "M15",
            "MT5_LOGIN": "123",
            "MT5_PASSWORD": "secret",
            "MT5_SERVER": "FxPro-MT5 Demo",
        }
        with patch.dict(os.environ, env, clear=False):
            settings = Settings.from_env()
        self.assertEqual(
            settings.active_timeframes(),
            ("M1", "M5", "M15", "M30", "H1", "H4"),
        )
        self.assertEqual(settings.timeframe, "M15")

    def test_auto_trend_never_points_at_the_same_frame(self):
        settings = Settings(
            timeframes=("M1", "M5", "M15", "M30", "H1", "H4", "D1"),
            trend_timeframe="auto",
        )
        for frame in settings.active_timeframes():
            self.assertNotEqual(settings.trend_timeframe_for(frame), frame)

    def test_timeframe_list_rejects_unknown_labels(self):
        settings = Settings(timeframes=("M1", "M7"))
        with self.assertRaises(ValueError):
            settings.validate(require_credentials=False)


if __name__ == "__main__":
    unittest.main()
