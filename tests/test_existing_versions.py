import unittest
from unittest.mock import patch

import veldra_upload as core


class ExistingVersionsTests(unittest.TestCase):
    def setUp(self):
        self.config = core.Config(token="test")
        self.attributes = {name: ["value"] for name in core.VERSION_GROUPS}

    @patch.object(core, "api_get_json")
    def test_request_uses_existing_authenticated_client(self, request):
        request.return_value = {"versions": [{"title": "Test"}]}
        self.assertEqual(core.existing_versions(self.config, 42, "tv"), [{"title": "Test"}])
        request.assert_called_once_with(self.config, "/api/v1/torrents/existants?tmdb_id=42&tmdb_type=tv")

    @patch.object(core, "api_get_json")
    def test_failure_is_distinct_from_empty_result(self, request):
        request.side_effect = [SystemExit("403"), OSError("network"), SystemExit("503"), None]
        request.return_value = {"versions": []}
        for _ in range(3):
            self.assertIsNone(core.existing_versions(self.config, 42, "movie"))
        request.side_effect = None
        self.assertEqual(core.existing_versions(self.config, 42, "movie"), [])

    def test_comparison_requires_matching_attributes_and_series_scope(self):
        version = {"title": "Serie.S02.1080p", "attributes": self.attributes}
        self.assertTrue(core.matching_version(self.attributes, version, "tv", "Serie.S02.1080p"))
        self.assertFalse(core.matching_version(self.attributes, version, "tv", "Serie.S01.1080p"))
        self.assertFalse(core.matching_version(self.attributes, version, "tv", "Serie.S02E01.1080p"))
        self.assertFalse(core.matching_version(self.attributes, version, "tv", "Serie.1080p"))
        self.assertTrue(core.matching_version(self.attributes, version, "movie", "Film.1080p"))
        self.assertFalse(core.matching_version({**self.attributes, "source": ["other"]}, version, "movie", "Film.1080p"))
