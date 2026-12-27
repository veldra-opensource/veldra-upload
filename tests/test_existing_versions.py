import unittest
from unittest.mock import patch

import veldra_upload as core


class ContentRequestsTests(unittest.TestCase):
    @patch.object(core, "api_get_json")
    def test_requests_are_optional_sorted_and_anonymous(self, request):
        config = core.Config(token="test")
        for error in (SystemExit("403"), SystemExit("404"), OSError("network")):
            request.side_effect = error
            self.assertEqual(core.open_content_requests(config), [])
        request.side_effect = None
        request.return_value = {"requests": []}
        self.assertEqual(core.open_content_requests(config), [])
        request.return_value = {"requests": [
            {"id": 1, "title": "A", "bounty": 1, "votes": 8},
            {"id": 2, "title": "B", "bounty": 2, "votes": 1, "requester": "private"},
            {"id": 3, "title": "C", "bounty": 2, "votes": 2},
        ]}
        rows = core.open_content_requests(config)
        self.assertEqual([entry["id"] for entry in rows], [3, 2, 1])
        self.assertNotIn("requester", rows[1])
        request.assert_called_with(config, "/api/v1/demandes")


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

    def test_place_ignores_video_codec_and_dynamic_range(self):
        version = {"title": "Film", "status": "pending", "attributes": {
            **self.attributes, "codec-video": ["hevc"], "dynamique": ["hdr"]}}
        prepared = {**self.attributes, "codec-video": ["avc"], "dynamique": ["sdr"]}
        self.assertTrue(core.matching_version(prepared, version, "movie", "Film"))
        self.assertFalse(core.matching_version(prepared, {**version, "status": "removed"}, "movie", "Film"))
        self.assertFalse(core.matching_version({**prepared, "resolution": []}, version, "movie", "Film"))

    def test_multi_overlaps_only_known_languages(self):
        version = {"title": "Film.MULTi.VFF", "status": "active", "attributes": {
            **self.attributes, "langue-audio": ["multi"]}}
        self.assertTrue(core.matching_version({**self.attributes, "langue-audio": ["vff"]}, version, "movie", "Film"))
        self.assertFalse(core.matching_version({**self.attributes, "langue-audio": ["vfq"]}, version, "movie", "Film"))
        self.assertTrue(core.matching_version({**self.attributes, "langue-audio": ["multi"]},
            {**version, "title": "Film.VFF", "attributes": {**self.attributes, "langue-audio": ["vff"]}},
            "movie", "Film.MULTi.TRUEFRENCH"))
