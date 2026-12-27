#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests de la version 2.0 : interface « bureau ».

* connexion automatique (PKCE, lecture du code dans l'adresse) ;
* adaptation au système (emplacements, clients torrent, explorateur) ;
* pont Python de l'interface (analyse, correction, publication refusée hors
  connexion), sans fenêtre : ignorés si PySide6 n'est pas installé.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
import veldra_upload as core
from unittest.mock import patch
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import veldra_applogin as applogin  # noqa: E402
import veldra_create as create  # noqa: E402
import veldra_system as system  # noqa: E402

try:
    from PySide6.QtCore import QCoreApplication, QObject

    HAVE_QT = True
except ImportError:  # pragma: no cover - dépend de l'installation
    HAVE_QT = False


@unittest.skipUnless(HAVE_QT, "PySide6 non installé")
class SafeCloseTests(unittest.TestCase):
    def test_close_waits_for_active_creation(self):
        from veldra_desktop import DesktopWindow, QTimer
        backend = SimpleNamespace(creating=True, publishing=False, scanning=False, tool_busy="create")
        window = SimpleNamespace(backend=backend, close=Mock(), _finish_close=Mock())
        with patch.object(QTimer, "singleShot") as timer:
            DesktopWindow._finish_close(window)
            timer.assert_called_once_with(150, window._finish_close)
            window.close.assert_not_called()
        backend.creating = False
        backend.tool_busy = ""
        DesktopWindow._finish_close(window)
        window.close.assert_called_once()


class AppLoginTests(unittest.TestCase):
    def test_challenge_matches_site(self) -> None:
        # Même valeur que tests/Unit/AppAuthorizationTest.php côté site.
        verifier = "veldra-upload-test-verifier-0123456789-abcdefghijklmnop"
        self.assertEqual(applogin.challenge_for(verifier), "_ij6Y1a9i69xiCHUP2SgRB6qWO4q0qY8bTB0kGMh3zA")

    def test_new_pkce_is_rfc_compliant(self) -> None:
        pkce = applogin.new_pkce()
        self.assertTrue(43 <= len(pkce.verifier) <= 128)
        self.assertRegex(pkce.verifier, r"^[A-Za-z0-9_-]+$")
        digest = base64.urlsafe_b64encode(hashlib.sha256(pkce.verifier.encode()).digest()).rstrip(b"=").decode()
        self.assertEqual(pkce.challenge, digest)
        self.assertEqual(len(pkce.challenge), 43)
        self.assertNotEqual(pkce.verifier, applogin.new_pkce().verifier)

    def test_authorize_url(self) -> None:
        pkce = applogin.Pkce("v" * 50, "c" * 43)
        self.assertEqual(
            applogin.authorize_url("https://veldra.cc/", pkce),
            "https://veldra.cc/application/veldra-upload/autoriser/" + "c" * 43,
        )

    def test_callback_code_only_on_the_site_page(self) -> None:
        site = "https://veldra.cc"
        code = "veldra-app:" + "a" * 43
        self.assertEqual(applogin.callback_code(site, f"{site}/application/autorisee?code={code}"), code)
        # Autre hôte, autre schéma, autre chemin, code étranger : refusés.
        self.assertIsNone(applogin.callback_code(site, f"https://evil.example/application/autorisee?code={code}"))
        self.assertIsNone(applogin.callback_code(site, f"http://veldra.cc/application/autorisee?code={code}"))
        self.assertIsNone(applogin.callback_code(site, f"{site}/autre?code={code}"))
        self.assertIsNone(applogin.callback_code(site, f"{site}/application/autorisee?code=abc"))
        self.assertIsNone(applogin.callback_code(site, f"{site}/application/autorisee"))

    def test_denied_page(self) -> None:
        self.assertTrue(applogin.is_denied_page("https://veldra.cc", "https://veldra.cc/application/refusee"))
        self.assertFalse(applogin.is_denied_page("https://veldra.cc", "https://veldra.cc/"))

    def test_exchange_sends_verifier_and_reads_token(self) -> None:
        seen = {}

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, _n):
                return json.dumps({"token": "atlas_x", "username": "Demo", "scopes": ["upload"]}).encode()

        def fake_urlopen(request, timeout):
            seen["url"] = request.full_url
            seen["body"] = request.data.decode()
            return Response()

        with patch("urllib.request.urlopen", fake_urlopen):
            token, username = applogin.exchange("https://veldra.cc", "veldra-app:abc", "secret-verifier", "PC Linux")
        self.assertEqual((token, username), ("atlas_x", "Demo"))
        self.assertEqual(seen["url"], "https://veldra.cc/api/v1/application/jeton")
        self.assertIn("code_verifier=secret-verifier", seen["body"])
        self.assertIn("device=PC+Linux", seen["body"])


class SiteSessionTests(unittest.TestCase):
    def _http_error(self, code: int, body: dict):
        import io
        import urllib.error

        return urllib.error.HTTPError("https://veldra.cc/x", code, "refus", {}, io.BytesIO(json.dumps(body).encode()))

    def test_code_requested_with_bearer_token(self) -> None:
        seen = {}

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, _n):
                return json.dumps({"code": "veldra-site:abc", "path": "/application/ouvrir-session"}).encode()

        def fake_urlopen(request, timeout):
            seen["url"] = request.full_url
            seen["auth"] = request.get_header("Authorization")
            return Response()

        with patch("urllib.request.urlopen", fake_urlopen):
            self.assertEqual(applogin.site_session_code("https://veldra.cc", "atlas_x"), "veldra-site:abc")
        self.assertEqual(seen["url"], "https://veldra.cc/api/v1/application/session-site")
        self.assertEqual(seen["auth"], "Bearer atlas_x")
        self.assertNotIn("atlas_x", seen["url"])

    def test_missing_scope_is_reported(self) -> None:
        error = self._http_error(403, {"error": "portee_insuffisante", "message": "Autorisez-le."})
        with patch("urllib.request.urlopen", side_effect=error):
            with self.assertRaises(applogin.ScopeMissing):
                applogin.site_session_code("https://veldra.cc", "atlas_x")

    def test_old_site_is_not_an_error_of_scope(self) -> None:
        with patch("urllib.request.urlopen", side_effect=self._http_error(404, {})):
            with self.assertRaises(applogin.AppLoginError) as raised:
                applogin.site_session_code("https://veldra.cc", "atlas_x")
        self.assertNotIsInstance(raised.exception, applogin.ScopeMissing)


class SystemTests(unittest.TestCase):
    def test_device_label_is_vague(self) -> None:
        self.assertRegex(system.device_label(), r"^PC (Windows|Linux|macOS|\w+)$")

    def test_places_start_with_home(self) -> None:
        places = system.places()
        self.assertEqual(places[0].kind, "home")
        self.assertEqual(places[0].path, str(Path.home()))

    def test_list_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Film").mkdir()
            (root / "a.torrent").write_bytes(b"d4:infod4:name1:aee")
            (root / "b.mkv").write_bytes(b"x" * 10)
            (root / ".cache").mkdir()
            listing = system.list_directory(tmp)
            names = [e["name"] for e in listing["entries"]]
            self.assertEqual(names, ["Film", "a.torrent", "b.mkv"])  # dossiers d'abord, cachés exclus
            self.assertEqual(listing["torrents"], 1)
            self.assertEqual([e["kind"] for e in listing["entries"]], ["folder", "torrent", "video"])
            self.assertEqual(listing["crumbs"][-1]["path"], str(root.resolve()))
            self.assertIn(".cache", [e["name"] for e in system.list_directory(tmp, show_hidden=True)["entries"]])
            self.assertTrue(system.list_directory(str(root / "absent"))["error"])

    def test_qbittorrent_linux_config(self) -> None:
        if system.is_windows():
            self.skipTest("configuration Linux")
        with tempfile.TemporaryDirectory() as tmp:
            conf = Path(tmp) / "qBittorrent"
            conf.mkdir()
            data = Path(tmp) / "Telechargements"
            data.mkdir()
            (conf / "qBittorrent.conf").write_text(
                f"[BitTorrent]\nSession\\DefaultSavePath={data}\n\n[Preferences]\nWebUI\\Enabled=true\nWebUI\\Port=8081\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp}):
                client = system._qbittorrent()
            self.assertIsNotNone(client)
            self.assertEqual(client.download_dir, str(data))
            self.assertEqual(client.webui, "http://127.0.0.1:8081")

    def test_transmission_config(self) -> None:
        if system.is_windows():
            self.skipTest("configuration Linux")
        with tempfile.TemporaryDirectory() as tmp:
            conf = Path(tmp) / "transmission"
            conf.mkdir()
            (conf / "settings.json").write_text(json.dumps({"download-dir": "/srv/films"}), encoding="utf-8")
            with patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp}):
                client = system._transmission()
            self.assertEqual(client.download_dir, "/srv/films")


class _FakeWindow(QObject if HAVE_QT else object):  # type: ignore[misc]
    self_test = True
    ui_ready = False
    site_base = "https://veldra.cc"


@unittest.skipUnless(HAVE_QT, "PySide6 absent : interface bureau non testée")
class BackendTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QCoreApplication.instance() or QCoreApplication([])
        cls.tmp = tempfile.TemporaryDirectory()
        cls.env = patch.dict(os.environ, {"XDG_CONFIG_HOME": cls.tmp.name, "APPDATA": cls.tmp.name})
        cls.env.start()
        import veldra_desktop

        cls.desktop = veldra_desktop
        root = Path(cls.tmp.name)
        cls.torrents = root / "torrents"
        cls.torrents.mkdir()
        content = root / "Les.Gardiens.du.Phare.2023.MULTi.1080p.WEB.x264-VLD"
        content.mkdir()
        (content / "film.mkv").write_bytes(os.urandom(300_000))
        create.create_torrent(content, cls.torrents, "", private=True)
        (cls.torrents / "casse.torrent").write_bytes(b"pas un torrent")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.env.stop()
        cls.tmp.cleanup()

    def make_backend(self):
        backend = self.desktop.Backend(_FakeWindow())
        backend.timer.stop()
        events: list[dict] = []
        backend.event.connect(lambda text: events.append(json.loads(text)))
        return backend, events

    def pump_until(self, backend, events, kind: str, timeout: float = 20.0) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            backend._pump()
            for event in events:
                if event["type"] == kind:
                    return event
            time.sleep(0.05)
        self.fail(f"événement {kind} non reçu")

    def test_initial_state(self) -> None:
        backend, _ = self.make_backend()
        state = json.loads(backend.initialState())
        self.assertIn(state["system"], ("Linux", "Windows", "macOS", sys.platform))
        self.assertTrue(state["places"])
        self.assertIn("rapide", state["seed_modes"])
        self.assertFalse(state["has_saved_token"])
        self.assertEqual(state["tmdb_mode"], "site")

    def test_guided_mode_is_the_default_and_survives_the_choice(self) -> None:
        """Le guide s'adresse à celui qui ouvre l'application sans savoir par
        où commencer ; l'habitué le désactive une fois, pas à chaque ouverture."""
        backend, _ = self.make_backend()
        self.assertEqual(json.loads(backend.initialState())["ui_mode"], "guide")

        backend.setPref("ui_mode", json.dumps("expert"))
        self.assertEqual(json.loads(backend.initialState())["ui_mode"], "expert")

        backend.setPref("ui_mode", json.dumps("n'importe quoi"))
        self.assertEqual(
            json.loads(backend.initialState())["ui_mode"],
            "guide",
            "une valeur inconnue doit ramener au guide, jamais à un écran vide",
        )

    def test_guided_remote_creation_analyzes_only_the_created_torrent(self) -> None:
        backend, events = self.make_backend()
        name = next(p.name for p in self.torrents.glob("*.torrent") if p.name != "casse.torrent")
        output = "sftp:/torrents"
        parent = "sftp:/films"
        backend.creating = True
        backend.tool_busy = "create"
        backend.seedbox = Mock()

        def stage_torrents(folder, destination, recursive, limit, cancel, *, names):
            self.assertEqual((folder, recursive, limit, names), ("/torrents", False, 0, {name}))
            staged = destination / name
            staged.write_bytes((self.torrents / name).read_bytes())
            return [staged]

        backend.seedbox.stage_torrents.side_effect = stage_torrents
        with patch.object(backend, "save_prefs"), patch.object(self.desktop.outils, "resolve_client_folder", return_value=""):
            for successes in (0, 1):
                events.clear()
                if successes:
                    backend.config._upload_successes = successes
                backend._handle("remote_create_done", (
                    [name], [], output, parent, False, {"seed_mode": "off", "tmdb_mode": "off"},
                ))
                done = self.pump_until(backend, events, "scan_done")
                self.assertEqual((done["total"], done["done"], done["invalid"]), (1, 1, 0))
        self.assertEqual((done["total"], done["done"], done["invalid"]), (1, 1, 0))
        self.assertTrue(next(e for e in events if e["type"] == "create_done")["auto_scan"])
        self.assertEqual(next(e for e in events if e["type"] == "scan_started")["data_dir"], parent)
        self.assertEqual(backend.seedbox.stage_torrents.call_count, 2)
        backend.seedbox.save_torrent.assert_not_called()
        backend._clear_stage()

    def test_guided_publishes_selection_with_tmdb_and_without_report(self) -> None:
        backend, events = self.make_backend()
        folder = Path(self.tmp.name) / "guided-test"
        folder.mkdir(exist_ok=True)
        backend.state_path = folder / "state.json"
        path = next(p for p in self.torrents.glob("*.torrent") if p.name != "casse.torrent")
        for item_id in (1, 2):
            backend.items[item_id] = core.PreviewItem(
                path, meta=core.read_torrent(path), category_id=1, category_slug="films", title="Film original",
                extra={"tmdb_id": "42", "tmdb_type": "movie", "tmdb_lookup": True},
            )
        backend.items[3] = core.PreviewItem(folder / "vide.torrent", error="Le fichier .torrent est vide.")
        backend.order = [1, 2, 3]
        backend.connected = True
        backend.config.require_seed_verification = False
        backend.config.seeders_check_after_upload = False

        calls = []
        urls = []

        def fake_request(method, url, token, timeout, *, body=None, content_type=None):
            if method == "GET":
                return 403, b"{}"
            calls.append(body)
            urls.append(url)
            if len(calls) == 1:
                return 409, json.dumps({"message": core.REQUEST_CLOSED}).encode()
            return 201, json.dumps({
                "id": 21, "status": "pending", "tmdb": {"status": "applied", "title": "Le film"},
            }).encode()

        with patch.object(self.desktop, "base_dir", return_value=folder), patch.object(core, "_request", fake_request):
            self.assertIn("sélection", backend.publishGuided('{"3":"Torrent vide"}'))
            self.assertEqual(backend.publishGuided('{"1":{"title":"Titre validé","request_id":5}}'), "")
            closed = self.pump_until(backend, events, "publish_done")
            self.assertEqual(closed["closed_requests"][0]["id"], 1)
            self.assertEqual(closed["submitted_ids"], [])
            events.clear()
            self.assertEqual(backend.retryPublicationRequest(1, 0), "")
            done = self.pump_until(backend, events, "publish_done")
        self.assertEqual(done["submitted_ids"], [1])
        self.assertFalse(backend.tool_busy)
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(url.endswith("/api/v1/torrents/en-attente") for url in urls))
        self.assertIn(b'name="request_id"\r\n\r\n5', calls[0])
        self.assertNotIn(b'name="request_id"', calls[1])
        for field, value in (("tmdb_id", "42"), ("tmdb_lookup", "1"), ("title", "Titre validé")):
            self.assertIn(f'name="{field}"\r\n\r\n{value}'.encode(), calls[1])
        self.assertNotIn(b'name="nfo"', calls[1])
        self.assertIn("Le film", Path(done["report"]).read_text(encoding="utf-8-sig"))
        self.assertEqual(backend.items[2].title, "Film original")

    def test_legacy_open_published_ignores_refused_existing_id(self):
        import veldra_upload_gui as legacy

        item = SimpleNamespace(meta=SimpleNamespace(info_hash="fixture"))
        window = SimpleNamespace(connected=True, state_path=Path("state.json"),
                                 tree=SimpleNamespace(selection=lambda: ["row"]),
                                 item_by_iid={"row": item})
        for status in ("version_existante", "duplicate"):
            with self.subTest(status=status), patch.object(core, "load_state", return_value={
                "uploads": {"fixture": {"id": 71, "status": status}},
            }), patch.object(legacy.messagebox, "showinfo"), patch.object(legacy.webbrowser, "open") as open_page:
                legacy.UploadPreviewApp.open_published_torrent(window)
                open_page.assert_not_called()

    def test_refused_existing_ids_never_count_as_published(self):
        import csv
        from dataclasses import replace

        backend, events = self.make_backend()
        folder = Path(self.tmp.name) / "refused-existing"
        folder.mkdir(exist_ok=True)
        backend.state_path = folder / "state.json"
        backend.scan_options["guided"] = True
        backend.connected = True
        backend.config.require_seed_verification = False
        backend.config.seeders_check_after_upload = True
        backend.config.delay_seconds = 0

        path = next(p for p in self.torrents.glob("*.torrent") if p.name != "casse.torrent")
        meta = core.read_torrent(path)
        for i in (1, 2, 3, 4):
            backend.items[i] = core.PreviewItem(
                path, meta=replace(meta, info_hash=f"{i:040x}"),
                category_id=1, category_slug="films", title="Film",
            )
        backend.order = [1, 2, 3, 4]
        responses = [
            (409, {"error": "version_existante", "existing": {"id": 71, "title": "Version existante"}}),
            (409, {"error": "torrent_en_double", "existing": {"id": 72, "title": "Autre compte", "is_own": False}}),
            (201, {"id": 73, "status": "active"}),
            (409, {"error": "torrent_en_double", "existing": {"id": 74, "title": "Mon film", "is_own": True}}),
        ]
        posts = [(status, json.dumps(body).encode()) for status, body in responses]
        with patch.object(self.desktop, "base_dir", return_value=folder), patch.object(
            core, "_request", side_effect=posts
        ), patch.object(core, "check_account_seed_batch", return_value=[]) as check:
            self.assertEqual(backend.publishGuided('{"1":"Film","2":"Film","3":"Film","4":"Film"}'), "")
            done = self.pump_until(backend, events, "publish_done")
            check.assert_called_once_with(backend.config, [73])
        self.assertEqual(done["submitted_ids"], [3])
        self.assertIn("en ligne : 1", done["summary"])
        self.assertIn("refusés (place prise) : 1", done["summary"])
        self.assertIn("doublons : 1", done["summary"])
        self.assertIn("doublons de ce compte : 1", done["summary"])
        self.assertEqual(done["own_duplicates"], ["Doublon de ce compte : fiche n° 74 · Mon film"])
        statuses = {e["row"]["id"]: e["row"]["status"] for e in events if e["type"] == "row_updated"}
        self.assertEqual(statuses, {1: "refused", 2: "failed", 3: "sent", 4: "own_duplicate"})
        history = [e for e in events if e["type"] == "status"][-1]
        self.assertEqual(history["already"], [1, 2, 3, 4])
        self.assertEqual(history["already_published"], [3, 4])
        with Path(done["report"]).open(encoding="utf-8-sig", newline="") as handle:
            report = list(csv.DictReader(handle))
        self.assertEqual([row["id"] for row in report], ["71", "72", "73", "74"])

    def test_guided_tmdb_search_returns_selectable_movie_ids(self) -> None:
        backend, events = self.make_backend()
        backend.items[1] = core.PreviewItem(Path("film.torrent"), category_slug="films")
        backend.connected = True
        backend.config.token = "test-token"
        with patch.object(core, "api_get_json", return_value={"results": [
            {"id": 42, "title": "Le film", "year": 2023},
        ]}) as request:
            backend.searchGuideTmdb(10, 1, "Le film")
            event = self.pump_until(backend, events, "content_result")
        self.assertEqual(event["request_id"], 10)
        self.assertEqual(event["data"]["results"], [{"id": 42, "title": "Le film", "year": 2023}])
        self.assertEqual(request.call_args.args[0].token, "test-token")
        self.assertEqual(request.call_args.args[1], "/api/v1/tmdb/recherche?q=Le+film&tmdb_type=movie")

    def test_guided_seedbox_batch_uses_each_payload_and_parent(self) -> None:
        backend, _ = self.make_backend()
        backend.seedbox = Mock()
        backend.seedbox.list_directory.return_value = {"entries": [
            {"name": "Film.mkv", "dir": False},
            {"name": "Serie.S01", "dir": True},
            {"name": "Livre.epub", "dir": False},
            {"name": "Film.mkv.nfo", "dir": False},
            {"name": "vide.torrent", "dir": False},
        ]}
        backend.seedbox.create_torrent.side_effect = lambda path, *_: path + ".torrent"
        options = {"tmdb_mode": "site"}
        backend._remote_batch_create_worker("/volume1/lot", "/volume1/torrents", "announce", options)
        self.assertEqual(
            [(call.args[0], call.args[3]) for call in backend.seedbox.create_torrent.call_args_list],
            [("/volume1/lot/Film.mkv", False), ("/volume1/lot/Serie.S01", True), ("/volume1/lot/Livre.epub", False)],
        )
        self.assertEqual(backend.queue.get_nowait(), ("remote_create_done", (
            ["Film.mkv.torrent", "Serie.S01.torrent", "Livre.epub.torrent"],
            [], "sftp:/volume1/torrents", "sftp:/volume1/lot", False, options,
        )))

    def test_guided_categories_for_ambiguous_video_and_ebook(self) -> None:
        backend, _ = self.make_backend()
        folder = Path(self.tmp.name) / "mixed-test"
        folder.mkdir(exist_ok=True)
        backend.config.default_category = "autres"
        cases = {
            "Video.mkv": ("", True),
            "Film.2024.1080p.mkv": ("films", False),
            "Serie.S02E03.mkv": ("series", False),
            "Livre.azw3": ("livres-bd", False),
            "Archive.zip": ("autres", False),
        }
        for name, (category, blocked) in cases.items():
            with self.subTest(name=name):
                source = folder / name
                source.write_bytes(b"fixture")
                target = create.create_torrent(source, folder, "").path
                item = core.build_preview(backend.config, target, Path(target.name), {}, None, backend.catalog)
                backend._guided_category(item, {}, Path(target.name), None)
                self.assertEqual(item.category_slug, category)
                self.assertEqual(bool(item.error), blocked)

    def test_guided_probe_targets_required_technical_attributes(self) -> None:
        backend, _ = self.make_backend()
        groups = [
            core.AttributeGroup(1, "codec-audio", "Codec audio", True, False, {11: ("aac", "AAC")}),
            core.AttributeGroup(2, "langue-audio", "Langue audio", True, False, {22: ("vo", "VO")}),
            core.AttributeGroup(3, "genre", "Genre", True, False, {33: ("action", "Action")}),
            core.AttributeGroup(4, "codec-video", "Codec vidéo", False, False, {44: ("av1", "AV1")}),
        ]
        backend.catalog = core.Catalog(categories={1: core.Category(1, "films", "Films", groups=groups)})
        item = core.PreviewItem(Path("film.torrent"), category_id=1, attribute_ids=[11])
        self.assertEqual([group.slug for group in backend._missing_technical_groups(item)], ["langue-audio"])

    def test_publish_prepare_with_generated_report_and_empty_description(self) -> None:
        backend, _ = self.make_backend()
        path = next(p for p in self.torrents.glob("*.torrent") if p.name != "casse.torrent")
        item = core.PreviewItem(
            path, meta=core.read_torrent(path), category_id=1, title="Film.2023",
            technical_report="Vidéo : H.264 / AVC · 1920 × 1080",
            extra={"_fallback_description": "Description de secours"},
        )
        backend.items[1] = item
        backend.order = [1]
        backend.connected = True
        backend.config.require_seed_verification = False
        backend.state_path = self.torrents / "test-state-absent.json"
        result = json.loads(backend.publishPrepare())
        self.assertEqual(result["to_send"], 1)
        draft = result["drafts"][0]
        self.assertTrue(draft["report_inserted"])
        self.assertIn("Description de secours", draft["description"])
        self.assertIn(item.technical_report, draft["description"])

    def test_guided_nfo_applies_missing_language_and_codec_without_manual_edit(self) -> None:
        backend, events = self.make_backend()
        group = core.AttributeGroup(
            id=1, slug="langue-audio", name="Langue audio", required=True,
            values={11: ("vff", "VFF (France)"), 12: ("multi", "MULTi")},
        )
        backend.catalog = core.Catalog(has_attribute_info=True)
        codec = core.AttributeGroup(
            id=2, slug="codec-audio", name="Codec audio", required=True, values={21: ("aac", "AAC")},
        )
        backend.catalog.add(core.Category(1, "films", "Films", groups=[group, codec]))
        path = next(p for p in self.torrents.glob("*.torrent") if p.name != "casse.torrent")
        # Le traitement automatique est réservé aux torrents d’un seul fichier.
        video = self.torrents / "Film.2023.mkv"
        video.write_bytes(b"video")
        try:
            path = create.create_torrent(video, self.torrents, "", private=True).path
            item = core.build_preview(backend.config, path, Path(path.name), {}, "films", backend.catalog)
            item.client_data_dir = str(self.torrents)
            backend.items[1] = item
            backend.order = [1]
            backend.prefs["ui_mode"] = "guide"
            self.assertIn("Langue audio", item.error)
            report = "Audio 1 : fra · AAC · 5.1"
            backend._handle("tool_done", ("nfo", "NFO enregistré", True, str(video), ["VFF (France)"], [], {}, report))
            self.assertEqual(item.extra["attributes"], [11, 21])
            self.assertEqual(item.technical_report, report)
            self.assertIsNone(item.error)
            self.assertTrue(next(event for event in events if event["type"] == "tool_done")["suggestions"][0]["applied"])
            self.assertFalse(backend.manual)
        finally:
            video.unlink()
            if path.name.startswith("Film.2023."):
                path.unlink()

    def test_scan_edit_and_publish_refused_offline(self) -> None:
        backend, events = self.make_backend()
        backend.startScan(json.dumps({"folder": str(self.torrents), "seed_mode": "off", "visibility": "all"}))
        done = self.pump_until(backend, events, "scan_done")
        self.assertEqual(done["done"], 2)
        rows = [row for event in events if event["type"] == "rows" for row in event["rows"]]
        self.assertEqual(len(rows), 2)
        broken = next(r for r in rows if r["file"] == "casse.torrent")
        self.assertEqual(broken["status"], "invalid")
        film = next(r for r in rows if r["file"] != "casse.torrent")
        self.assertTrue(film["editable"])
        self.assertNotIn("double-cliquez", film["warning"])

        detail = json.loads(backend.detail(film["id"]))
        self.assertEqual(detail["row"]["id"], film["id"])
        editor = json.loads(backend.editor(film["id"]))
        self.assertTrue(editor["categories"])

        error = backend.applyEdit(film["id"], json.dumps({"title": "Les Gardiens du Phare (2023)", "description": "court"}))
        self.assertIn("trop courte", error)
        self.assertEqual(backend.applyEdit(film["id"], json.dumps({"title": "Les Gardiens du Phare (2023)"})), "")
        updated = [e for e in events if e["type"] == "row_updated"][-1]["row"]
        self.assertEqual(updated["title"], "Les Gardiens du Phare (2023)")
        self.assertTrue(updated["manual"])

        self.assertIn("error", json.loads(backend.publishPrepare()))

    def test_drafts_receive_their_own_reports(self) -> None:
        backend, _ = self.make_backend()
        for item_id, title in ((1, "Avatar"), (2, "Avatar The Way of Water")):
            path = Path(self.tmp.name) / f"{title}.nfo"
            path.write_text(f"Codec : {title}", encoding="utf-8")
            backend.items[item_id] = core.PreviewItem(path.with_suffix(".torrent"), title=title, nfo=path)
        backend.items[3] = core.PreviewItem(Path("sans-rapport.torrent"), title="Sans rapport")
        first, second, missing = (backend._publish_draft(i) for i in (1, 2, 3))
        self.assertEqual(first["description"], "## Données techniques\nCodec : Avatar")
        self.assertEqual(second["description"], "## Données techniques\nCodec : Avatar The Way of Water")
        self.assertTrue(first["report_inserted"] and second["report_inserted"])
        self.assertFalse(missing["report_inserted"])

    def test_preferences_of_version_1_are_migrated(self) -> None:
        import veldra_prefs

        veldra_prefs.save_preferences({"seed_label": "Tailles seulement", "tmdb_label": "Pas de fiche TMDB",
                                       "visibility_label": "Privés uniquement"})
        try:
            backend, _ = self.make_backend()
            state = json.loads(backend.initialState())
            # « Pas de fiche » était le défaut de la 1.x : la 2.0 passe à « le site interroge TMDB ».
            self.assertEqual((state["seed_mode"], state["tmdb_mode"], state["visibility"]), ("fichiers", "site", "private"))
        finally:
            veldra_prefs.save_preferences({})

    def test_pref_whitelist(self) -> None:
        backend, _ = self.make_backend()
        backend.setPref("fullscreen_on_start", "true")
        backend.setPref("api_token", json.dumps("fuite"))
        self.assertTrue(backend.prefs["fullscreen_on_start"])
        self.assertNotIn("api_token", backend.prefs)

    def test_autologin_ignores_foreign_pages(self) -> None:
        backend, events = self.make_backend()
        backend.pkce = applogin.new_pkce()
        backend.on_site_url("https://evil.example/application/autorisee?code=veldra-app:" + "a" * 43)
        self.assertIsNotNone(backend.pkce)
        backend.on_site_url("https://veldra.cc/application/refusee")
        self.assertIsNone(backend.pkce)
        self.assertEqual(events[-1], {"type": "autologin", "state": "denied"})


if __name__ == "__main__":
    unittest.main()
