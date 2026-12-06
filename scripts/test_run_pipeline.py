"""Regression tests for safe pipeline monitoring retries."""
import importlib.util
import io
from pathlib import Path
import unittest
from unittest.mock import patch, Mock
from urllib.error import HTTPError, URLError

spec = importlib.util.spec_from_file_location("run_pipeline", Path(__file__).with_name("run-pipeline.py"))
pipeline = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pipeline)


class RetryTests(unittest.TestCase):
    @patch.object(pipeline.time, "sleep")
    def test_connection_reset_then_success(self, sleep):
        operation = Mock(side_effect=[URLError(ConnectionResetError(10054, "reset")), {"status": "success"}])
        self.assertEqual(pipeline.read_with_retry(operation), {"status": "success"})
        self.assertEqual(operation.call_count, 2)
        sleep.assert_called_once_with(1)

    @patch.object(pipeline.time, "sleep")
    def test_http_503_retries(self, sleep):
        error = HTTPError("https://example.invalid", 503, "unavailable", {}, io.BytesIO())
        operation = Mock(side_effect=[error, "ok"])
        self.assertEqual(pipeline.read_with_retry(operation), "ok")
        self.assertEqual(operation.call_count, 2)

    @patch.object(pipeline.time, "sleep")
    def test_unauthorized_not_retried(self, sleep):
        error = HTTPError("https://example.invalid", 401, "unauthorized", {}, io.BytesIO())
        operation = Mock(side_effect=error)
        with self.assertRaises(HTTPError):
            pipeline.read_with_retry(operation)
        operation.assert_called_once()
        sleep.assert_not_called()

    @patch.object(pipeline.time, "sleep")
    def test_retry_limit(self, sleep):
        operation = Mock(side_effect=ConnectionResetError("reset"))
        with self.assertRaises(ConnectionResetError):
            pipeline.read_with_retry(operation)
        self.assertEqual(operation.call_count, 6)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [1, 2, 4, 8, 15])


if __name__ == "__main__":
    unittest.main()
