#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Veldra Upload — interface « bureau ».

Une fenêtre sans cadre qui se comporte comme un petit système : écran de
démarrage animé, écran de connexion (jeton à gauche, site Veldra dans un
navigateur intégré à droite), puis un bureau avec le logiciel d'upload à
gauche et l'explorateur de fichiers à droite.

Architecture :

* l'interface est une page HTML locale (`veldra_ui/`) affichée par Qt
  WebEngine ; elle parle à Python par QWebChannel (objet `Backend`) ;
* le site est affiché dans une **seconde vue, isolée** : profil privé
  (rien n'est écrit sur le disque), aucun pont vers Python, navigation
  limitée au site, téléchargements et permissions refusés. L'application
  ne lit ni les champs, ni les cookies, ni le contenu des pages du site :
  seulement l'adresse de la page et la balise publique
  `<meta name="veldra-session">` ;
* toute la logique (analyse, publication, création, mises à jour) est celle
  de `veldra_upload` et des modules de la version 1.8, inchangée.

Sans PySide6 (lancement depuis les sources sans l'avoir installé),
`launch_desktop` revient à l'interface classique Tkinter.
"""

from __future__ import annotations

import csv
import json
import os
import queue
import tempfile
import re
import sys
import threading
import time
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

import veldra_upload as core  # noqa: E402
import veldra_update as updater  # noqa: E402
import veldra_prefs as prefs_store  # noqa: E402
import veldra_create as creator  # noqa: E402
import veldra_system as system  # noqa: E402
import veldra_applogin as applogin  # noqa: E402
import veldra_outils as outils  # noqa: E402
import veldra_sftp as sftp  # noqa: E402

from PySide6.QtCore import (  # noqa: E402
    QFile, QIODevice, QObject, QPoint, QRect, QTimer, QUrl, Qt, Signal, Slot,
)
from PySide6.QtCore import QEvent, QEventLoop
from PySide6.QtGui import QColor, QDesktopServices, QGuiApplication, QIcon, QKeySequence, QShortcut  # noqa: E402
from PySide6.QtWebChannel import QWebChannel, QWebChannelAbstractTransport  # noqa: E402
from PySide6.QtWebEngineCore import (  # noqa: E402
    QWebEngineHttpRequest, QWebEnginePage, QWebEngineProfile, QWebEngineScript, QWebEngineSettings,
)
from PySide6.QtWebEngineWidgets import QWebEngineView  # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog, QMainWindow, QWidget  # noqa: E402

APP_TITLE = "Veldra Upload"
MIN_WIDTH, MIN_HEIGHT = 1100, 700

# Fiche TMDB par défaut : le site la cherche lui-même (affiche, résumé), pour
# qu'aucun torrent n'arrive sur le site sans fiche. « Pas de fiche » reste
# possible dans les réglages de l'analyse.
DEFAULT_TMDB_MODE = "site"

PACK_KINDS = {"": "Automatique", "Épisode": "Épisode", "Saison complète": "Saison complète",
              "Série complète": "Série complète"}

VISIBILITY_LABELS = {"all": "Tous", "private": "Privés uniquement", "public": "Publics uniquement"}
SEED_MODES = {"rapide": "Rapide (échantillon)", "complet": "Complète (toutes les pièces)",
              "fichiers": "Tailles seulement", "off": "Aucune"}


def ui_dir() -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / "veldra_ui"


def _duree(secondes: int) -> str:
    """Durée parlée : « 45 s », « 3 min 05 s », « 1 h 12 min »."""
    if secondes < 60:
        return f"{secondes} s"

    minutes, reste = divmod(secondes, 60)

    if minutes < 60:
        return f"{minutes} min {reste:02d} s"

    heures, minutes = divmod(minutes, 60)

    return f"{heures} h {minutes:02d} min"


def base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def load_config() -> core.Config:
    for name in ("config.json", "config.example.json"):
        candidate = base_dir() / name
        if candidate.exists():
            try:
                return core.load_config(candidate)
            except SystemExit:
                continue
    return core.Config()


# ---------------------------------------------------------------------------
# Pages web
# ---------------------------------------------------------------------------


class ShellPage(QWebEnginePage):
    """Page de l'interface : ne quitte jamais ses fichiers locaux."""

    def __init__(self, profile: QWebEngineProfile, home: QUrl, parent: QObject) -> None:
        super().__init__(profile, parent)
        self.home = home

    def acceptNavigationRequest(self, url: QUrl, nav_type, is_main_frame: bool) -> bool:  # noqa: N802
        if url.scheme() == "file" and url.toLocalFile() == self.home.toLocalFile():
            return True
        if url.scheme() == "https" and nav_type == QWebEnginePage.NavigationType.NavigationTypeLinkClicked:
            QDesktopServices.openUrl(url)
        return False

    def createWindow(self, _type):  # noqa: N802
        return None

    def javaScriptConsoleMessage(self, level, message, line, source) -> None:  # noqa: N802
        if os.environ.get("VELDRA_UI_DEBUG"):
            print(f"[ui] {message} ({line})", file=sys.stderr, flush=True)


class SitePage(QWebEnginePage):
    """Le site Veldra, isolé : rien d'autre que le site n'y est chargé."""

    def __init__(self, profile: QWebEngineProfile, parent: QObject, window: "DesktopWindow") -> None:
        super().__init__(profile, parent)
        self.window = window

    def acceptNavigationRequest(self, url: QUrl, nav_type, is_main_frame: bool) -> bool:  # noqa: N802
        if not is_main_frame:
            return True
        target = url.toString()
        if url.scheme() in ("about", "data") or applogin.same_site(self.window.site_base, target):
            return True
        # Un lien vers un autre site s'ouvre dans le navigateur habituel.
        if url.scheme() in ("http", "https") and nav_type == QWebEnginePage.NavigationType.NavigationTypeLinkClicked:
            QDesktopServices.openUrl(url)
        return False

    def createWindow(self, _type):  # noqa: N802
        # target="_blank" : on reste dans la même vue.
        return self

    def javaScriptConsoleMessage(self, *args) -> None:  # noqa: N802 - silence
        return


# ---------------------------------------------------------------------------
# Pont Python ↔ interface
# ---------------------------------------------------------------------------


class Backend(QObject):
    """Objet exposé à la page `veldra_ui` sous le nom `backend`."""

    event = Signal(str)

    def __init__(self, window: "DesktopWindow") -> None:
        super().__init__(window)
        self.win = window
        self.config = load_config()
        self.queue: "queue.Queue[tuple[str, Any]]" = queue.Queue()
        self.prefs = prefs_store.load_preferences()
        self._migrate_prefs()
        self.manual: dict[str, dict[str, str]] = dict(self.prefs.get("manual") or {})
        learned = [r for r in self.prefs.get("attribute_rules") or [] if isinstance(r, dict)]
        self.config.attribute_rules = learned + list(self.config.attribute_rules)
        if isinstance(self.prefs.get("check_updates"), bool):
            self.config.check_updates = self.prefs["check_updates"]

        self.catalog = core.Catalog.offline_catalog()
        self.connected = False
        self.connecting = False
        self.username = ""
        self.account: Optional[core.AccountStatus] = None
        self.upload_blocked: Optional[str] = None

        self.items: dict[int, core.PreviewItem] = {}
        self.order: list[int] = []
        self.next_id = 1
        self.folder: Optional[Path] = None
        self.scan_options: dict = {}
        self.scanning = False
        self.publishing = False
        self.stop_requested = threading.Event()
        self.create_cancel = threading.Event()
        self.creating = False
        self.updating = False
        self.pending_release: Optional[updater.ReleaseInfo] = None
        self.seeding = core.seed.SeedSettings()
        self.state_path = base_dir() / "state.json"
        self.pkce: Optional[applogin.Pkce] = None
        # État de la session du site intégré (balise publique veldra-session)
        # et ouverture automatique de cette session à partir du jeton.
        self.site_session = ""
        self.site_open_tried = False
        # Outils avancés : seedbox, analyse annulable, client BitTorrent, NFO.
        self.seedbox = outils.Seedbox()
        self.seedbox_connecting = False
        self.directory_slots = threading.BoundedSemaphore(4)
        self.scan_cancel = threading.Event()
        self.stage: Optional[tempfile.TemporaryDirectory] = None
        self.tool_busy = ""
        self.scan_remote: Optional[str] = None
        self.client_password_fallback = ""
        self.client_probe_id = 0
        self.guided_publication = False

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._pump)
        self.timer.start(60)

    # ------------------------------------------------------------ utilitaires

    def _migrate_prefs(self) -> None:
        """Préférences de la 1.x : libellés affichés → codes."""
        p = self.prefs
        if "seed_mode" not in p and p.get("seed_label"):
            p["seed_mode"] = next((k for k, v in SEED_MODES.items() if v == p["seed_label"]), "rapide")
        if "tmdb_mode" not in p and p.get("tmdb_label"):
            mode = next((k for k, v in core.tmdb.MODE_LABELS.items() if v == p["tmdb_label"]), "off")
            # « Pas de fiche » était le réglage par défaut de la 1.x, pas un
            # choix : la 2.0 demande la fiche au site (voir DEFAULT_TMDB_MODE).
            p["tmdb_mode"] = DEFAULT_TMDB_MODE if mode == "off" else mode
        if "visibility" not in p and p.get("visibility_label"):
            p["visibility"] = next((k for k, v in VISIBILITY_LABELS.items() if v == p["visibility_label"]), "all")

    def emit(self, kind: str, **data: Any) -> None:
        self.event.emit(json.dumps({"type": kind, **data}, ensure_ascii=False, default=str))

    def log(self, message: str, level: str = "info") -> None:
        self.emit("log", message=message, level=level, time=datetime.now().strftime("%H:%M:%S"))

    def toast(self, message: str, level: str = "info") -> None:
        self.emit("toast", message=message, level=level)

    def save_prefs(self) -> None:
        self.prefs["manual"] = self.manual
        try:
            prefs_store.save_preferences(self.prefs)
        except OSError as exc:
            self.log(f"Préférences non enregistrées : {exc.__class__.__name__}", "warn")

    def _site(self) -> str:
        return str(self.prefs.get("site") or self.config.base_url)

    # ---------------------------------------------------------- état initial

    @Slot(result=str)
    def initialState(self) -> str:  # noqa: N802
        p = self.prefs
        seed_mode = p.get("seed_mode") or self.config.seed_check or "rapide"
        data_dir = p.get("data_dir") or self.config.data_dir or ""
        suggested = system.suggested_data_dir()
        state = {
            "version": core.__version__,
            "system": system.system_name(),
            "frozen": updater.is_frozen(),
            "site": self._site(),
            "storage": prefs_store.storage_label(),
            "remember_token": bool(p.get("remember_token")),
            "auto_connect": bool(p.get("auto_connect")),
            "has_saved_token": bool(p.get("remember_token")) and bool(prefs_store.load_secret("api_token")),
            "fullscreen_on_start": bool(p.get("fullscreen_on_start")),
            "first_run": not p.get("launched_before"),
            "check_updates": bool(self.config.check_updates),
            "show_hidden": bool(p.get("show_hidden")),
            "folder": p.get("folder") or "",
            "data_dir": data_dir,
            "data_dir_manual": bool(p.get("data_dir_manual", False)),
            "suggested_data_dir": suggested,
            "csv": p.get("csv") or "",
            "seed_mode": seed_mode if seed_mode in SEED_MODES else "rapide",
            "seed_modes": SEED_MODES,
            "tmdb_mode": p.get("tmdb_mode") or ("own" if self.config.tmdb_mode == "own" else DEFAULT_TMDB_MODE),
            "tmdb_modes": core.tmdb.MODE_LABELS,
            "tmdb_remember": bool(p.get("remember_tmdb")),
            "has_tmdb_key": bool(prefs_store.load_secret("tmdb_key")) if p.get("remember_tmdb") else False,
            "visibility": p.get("visibility") or self.config.visibility or "all",
            "visibilities": VISIBILITY_LABELS,
            "recursive": p.get("recursive", True) is not False,
            "limit": int(p.get("limit") or 0),
            "explorer_path": p.get("explorer_path") or p.get("folder") or str(Path.home()),
            "split": p.get("split") or 0.5,
            "places": [place.as_dict() for place in system.places()],
            "clients": [client.as_dict() for client in system.torrent_clients()],
            "categories": self._category_choices(),
            "theme": p.get("theme") if p.get("theme") in ("dark", "light") else "dark",
            "pack_kind": p.get("pack_kind") if p.get("pack_kind") in PACK_KINDS else "",
            "pack_kinds": PACK_KINDS,
            "seedbox": self._seedbox_state(),
            "client": self._client_state(),
            "has_node": bool(outils.node_executable(base_dir())),
            # Mode d'affichage : « guide » pose une question à la fois et
            # n'attend qu'un dossier ; « expert » ouvre l'interface complète,
            # inchangee. Le guide est le defaut tant que rien n'a ete choisi :
            # il s'adresse a celui qui ouvre l'application pour la premiere
            # fois, et se desactive d'une case a cocher.
            "ui_mode": p.get("ui_mode") if p.get("ui_mode") in ("guide", "expert") else "guide",
        }
        if not self.win.self_test:
            p["launched_before"] = True
            self.save_prefs()
        self.win.ui_ready = True
        if os.environ.get("VELDRA_UPLOAD_WEBVIEW2_SMOKE") == "1" and getattr(self.win, "webview2", None) and not self.win.webview2.fallback:
            print("Interface WebView2 : OK", flush=True)
            QTimer.singleShot(100, self.win.close)
        return json.dumps(state, ensure_ascii=False)

    def _category_choices(self) -> list[dict]:
        if self.connected:
            cats = [c for c in self.catalog.categories.values() if c.slug and c.can_upload]
            return sorted(({"slug": c.slug, "label": c.name or c.slug} for c in cats), key=lambda c: c["label"].casefold())
        return [{"slug": slug, "label": slug} for slug in sorted(core.OFFLINE_CATEGORY_IDS)]

    @Slot(str, str)
    def setPref(self, key: str, value_json: str) -> None:  # noqa: N802
        allowed = {
            "fullscreen_on_start", "show_hidden", "folder", "data_dir", "data_dir_manual", "csv", "seed_mode", "tmdb_mode",
            "visibility", "recursive", "limit", "explorer_path", "split", "auto_connect", "check_updates",
            "theme", "pack_kind", "ui_mode",
        }
        if key not in allowed:
            return
        try:
            value = json.loads(value_json)
        except ValueError:
            return
        self.prefs[key] = value
        if key == "check_updates":
            self.config.check_updates = bool(value)
        if key == "auto_connect" and value and not self.prefs.get("remember_token"):
            self.prefs["auto_connect"] = False
        self.save_prefs()

    # ----------------------------------------------------------------- fenêtre

    @Slot()
    def minimize(self) -> None:
        self.win.showMinimized()

    @Slot()
    def toggleMaximize(self) -> None:  # noqa: N802
        if self.win.isFullScreen():
            self.win.showNormal()
        elif self.win.isMaximized():
            self.win.showNormal()
        else:
            self.win.showMaximized()

    @Slot()
    def toggleFullscreen(self) -> None:  # noqa: N802
        self.win.toggle_fullscreen()

    @Slot()
    def close(self) -> None:
        self.win.close()

    @Slot()
    def forceQuit(self) -> None:  # noqa: N802
        self.create_cancel.set()
        self.scan_cancel.set()
        self.stop_requested.set()
        self.win.force_close()

    @Slot()
    def startMove(self) -> None:  # noqa: N802
        if self.win.isMaximized() or self.win.isFullScreen():
            return
        handle = self.win.windowHandle()
        if handle is not None:
            handle.startSystemMove()

    @Slot(str)
    def startResize(self, edges: str) -> None:  # noqa: N802
        if self.win.isMaximized() or self.win.isFullScreen():
            return
        flags = Qt.Edge(0)
        for letter, edge in (("t", Qt.Edge.TopEdge), ("b", Qt.Edge.BottomEdge),
                             ("l", Qt.Edge.LeftEdge), ("r", Qt.Edge.RightEdge)):
            if letter in edges:
                flags |= edge
        handle = self.win.windowHandle()
        if handle is not None and flags:
            handle.startSystemResize(flags)

    # ------------------------------------------------------------ site intégré

    @Slot(int, int, int, int, bool)
    def setSiteRect(self, x: int, y: int, w: int, h: int, visible: bool) -> None:  # noqa: N802
        self.win.place_site(QRect(x, y, w, h), visible)

    @Slot(str)
    def siteCommand(self, command: str) -> None:  # noqa: N802
        self.win.site_command(command)

    @Slot(bool, bool)
    def autoLoginStart(self, remember: bool, auto_connect: bool) -> None:  # noqa: N802
        """« Oui » : ouvre la page de consentement du site."""
        self.prefs["remember_token"] = bool(remember)
        self.prefs["auto_connect"] = bool(auto_connect and remember)
        self.save_prefs()
        try:
            site = core.validate_base_url(self._site())
        except SystemExit as exc:
            self.emit("autologin", state="error", message=str(exc))
            return
        self.pkce = applogin.new_pkce()
        self.win.site_load(applogin.authorize_url(site, self.pkce))
        self.emit("autologin", state="consent")

    @Slot()
    def autoLoginCancel(self) -> None:  # noqa: N802
        self.pkce = None
        self.emit("autologin", state="idle")

    def on_site_url(self, url: str) -> None:
        """Adresse de la page du site (jamais son contenu)."""
        site = self._site()
        self.emit("site_url", url=url)
        if self.pkce is None:
            return
        if applogin.is_denied_page(site, url):
            self.pkce = None
            self.emit("autologin", state="denied")
            return
        code = applogin.callback_code(site, url)
        if code is None:
            return
        pkce, self.pkce = self.pkce, None
        self.emit("autologin", state="exchanging")
        threading.Thread(target=self._exchange_worker, args=(site, code, pkce.verifier), daemon=True).start()

    def _exchange_worker(self, site: str, code: str, verifier: str) -> None:
        try:
            token, username = applogin.exchange(site, code, verifier, system.device_label(), self.config.timeout_seconds)
        except applogin.AppLoginError as exc:
            self.queue.put(("autologin_failed", str(exc)))
            return
        self.queue.put(("autologin_token", (token, username)))

    def on_site_session(self, state: str) -> None:
        self.site_session = state
        self.emit("site_session", state=state)
        if state == "invite":
            self._open_site_session()

    def _open_site_session(self) -> None:
        """Connecté par jeton : ouvre aussi la session du site intégré.

        Une seule tentative par connexion : un refus (portée absente, site
        pas encore à jour) ne doit pas boucler à chaque page.
        """
        if not self.connected or not self.config.token or self.site_open_tried or self.site_session == "connecte":
            return
        self.site_open_tried = True
        threading.Thread(
            target=self._site_code_worker, args=(self.config.base_url, self.config.token), daemon=True,
        ).start()

    @Slot()
    def retrySiteSession(self) -> None:  # noqa: N802
        """Ouverture de la fenêtre « Site » : nouvelle tentative si besoin.

        Utile quand le droit « ouvrir le site » a été accordé au jeton après
        la connexion du logiciel : pas besoin de se reconnecter.
        """
        if not self.connected or self.site_session == "connecte":
            return
        if time.monotonic() - getattr(self, "_site_retry_at", 0.0) < 5:
            return
        self._site_retry_at = time.monotonic()
        self.site_open_tried = False
        self._open_site_session()

    def _site_code_worker(self, site: str, token: str) -> None:
        try:
            code = applogin.site_session_code(site, token, self.config.timeout_seconds)
        except applogin.ScopeMissing as exc:
            self.queue.put(("site_open_failed", ("scope", str(exc))))
            return
        except applogin.AppLoginError as exc:
            self.queue.put(("site_open_failed", ("other", str(exc))))
            return
        self.queue.put(("site_code", (site, code)))

    # -------------------------------------------------------------- connexion

    @Slot(str, bool, bool)
    def connectToken(self, token: str, remember: bool, auto_connect: bool) -> None:  # noqa: N802
        self.prefs["remember_token"] = bool(remember)
        self.prefs["auto_connect"] = bool(auto_connect and remember)
        self.save_prefs()
        if not remember:
            prefs_store.delete_secret("api_token")
        self._connect(token.strip())

    @Slot(result=bool)
    def connectSaved(self) -> bool:  # noqa: N802
        token = prefs_store.load_secret("api_token") if self.prefs.get("remember_token") else ""
        if not token:
            return False
        self._connect(token)
        return True

    @Slot(str)
    def setSite(self, site: str) -> None:  # noqa: N802
        try:
            cleaned = core.validate_base_url(site)
        except SystemExit as exc:
            self.toast(str(exc), "error")
            return
        self.prefs["site"] = cleaned
        self.save_prefs()
        self.win.site_base = cleaned
        self.win.site_load(cleaned + "/")
        self.emit("site_changed", site=cleaned)

    def _connect(self, token: str) -> None:
        if self.connecting or self.connected or self.scanning or self.publishing:
            return
        if not token:
            self.emit("connect_failed", message="Collez votre jeton API (Paramètres › Accès, portée « Publier des torrents »).")
            return
        try:
            site = core.validate_base_url(self._site())
        except SystemExit as exc:
            self.emit("connect_failed", message=str(exc))
            return
        self.connecting = True
        self.emit("connecting")
        threading.Thread(target=self._connect_worker, args=(site, token), daemon=True).start()

    def _connect_worker(self, site: str, token: str) -> None:
        config = replace(self.config)
        config.base_url = site
        config.token = token
        try:
            catalog = core.fetch_catalog(config)
        except SystemExit as exc:
            self.queue.put(("connect_failed", str(exc)))
            return
        except Exception as exc:  # noqa: BLE001
            self.queue.put(("connect_failed", f"Erreur inattendue : {exc.__class__.__name__}"))
            return
        account = core.fetch_account(config)
        self.queue.put(("connected", (site, token, catalog, account)))

    def _on_connected(self, site: str, token: str, catalog: core.Catalog, account: core.AccountStatus) -> None:
        self.connecting = False
        self.account = account
        self.upload_blocked = account.blocking_reason()
        self.config.base_url = site
        self.config.token = token
        self.catalog = catalog
        self.connected = True
        self.username = account.username
        if self.upload_blocked and account.reason == "nouveau_membre":
            wait = core.format_wait(account.wait_seconds)
            status = f"Publication possible dans {wait}." if wait else "Publication pas encore ouverte."
        elif self.upload_blocked:
            status = "Publication impossible."
        else:
            status = f"{len(catalog.categories)} catégorie(s) disponibles."
        try:
            if self.prefs.get("remember_token"):
                prefs_store.store_secret("api_token", token)
            else:
                prefs_store.delete_secret("api_token")
        except (OSError, ValueError) as exc:
            self.log(f"Jeton non mémorisé : {exc.__class__.__name__}", "warn")
        self.save_prefs()
        who = f" ({self.username})" if self.username else ""
        self.log(f"Connecté à {site}{who}{' — ' + account.role_label if account.role_label else ''}.", "ok")
        self.site_open_tried = False
        self._open_site_session()
        self.emit(
            "connected", site=site, username=self.username, role=account.role_label, status=status,
            blocked=self.upload_blocked or "", categories=self._category_choices(),
            can_create_with_announce=bool(account.announce_urls),
        )
        if self.upload_blocked:
            self.log("⚠ " + self.upload_blocked.replace("\n", " "), "warn")
        if self.order and self.folder:
            self.log("Nouvelle analyse avec les catégories et attributs du site…")
            self._start_scan(self.scan_options)
        self._refresh()

    @Slot()
    def disconnect(self) -> None:
        if self.publishing or self.scanning:
            self.toast("Attendez la fin de l'opération en cours.", "warn")
            return
        self.connected = False
        self.username = ""
        self.upload_blocked = None
        self.account = None
        self.config.token = ""
        self.catalog = core.Catalog.offline_catalog()
        self.site_open_tried = False
        # Le site intégré se déconnecte avec le logiciel : sa session privée
        # est simplement oubliée (aucun cookie n'est lu, ils sont effacés).
        self.win.site_forget_session()
        self.log("Déconnecté. Le jeton a été effacé de la mémoire de la fenêtre.")
        self.emit("disconnected", categories=self._category_choices())
        self._refresh()

    @Slot()
    def forgetToken(self) -> None:  # noqa: N802
        prefs_store.delete_secret("api_token")
        self.prefs["remember_token"] = False
        self.prefs["auto_connect"] = False
        self.save_prefs()
        self.toast("Jeton oublié sur cet ordinateur.", "ok")
        self.emit("token_forgotten")

    # --------------------------------------------------------------- fichiers

    @Slot(int, str)
    def listDirectory(self, request_id: int, path: str) -> None:  # noqa: N802
        if not self.directory_slots.acquire(blocking=False):
            self.emit("directory_result", request_id=request_id, data=self._directory_error(path))
            return
        show_hidden = bool(self.prefs.get("show_hidden"))

        def worker() -> None:
            try:
                if outils.is_remote(path):
                    data = self.seedbox.list_directory(path, show_hidden)
                else:
                    data = system.list_directory(path or str(Path.home()), show_hidden)
            except Exception:
                data = self._directory_error(path)
            finally:
                self.directory_slots.release()
            self.queue.put(("directory_result", (request_id, data)))

        threading.Thread(target=worker, daemon=True).start()

    @staticmethod
    def _directory_error(path: str) -> dict:
        return {"path": path, "entries": [], "crumbs": [], "parent": None,
                "torrents": 0, "error": "Lecture du dossier indisponible. Réessayez."}

    @Slot(int, str, str, bool)
    def previewContent(self, request_id: int, source: str, method: str, each: bool) -> None:  # noqa: N802
        if not self.directory_slots.acquire(blocking=False):
            self.emit("content_result", request_id=request_id, data={"error": "Attendez la fin des lectures en cours."})
            return
        def worker():
            try:
                data = outils.creation_inventory(source, method, each, self.seedbox)
                if method != "audiobooks" and data["torrents"] == 1:
                    name = data["name"]
                    parsed = core.tmdb.parse_release_name(name)
                    if any(core.tmdb.parse_release_name(entry["path"]).kind == "tv" for entry in data["entries"]):
                        parsed.kind = "tv"
                    identifier = re.search(r"\[tmdbid-(\d+)\]", name, re.I)
                    tmdb_id = identifier[1] if identifier else None
                    if not tmdb_id and self.config.token and self.config.tmdb_mode != "off":
                        key = self.config.tmdb_key or (prefs_store.load_secret("tmdb_key") if self.prefs.get("remember_tmdb") else "")
                        if key:
                            try:
                                match = core.tmdb.TmdbClient(key, self.config.tmdb_language).search(parsed)
                                if match:
                                    tmdb_id = match.tmdb_id
                            except (core.tmdb.TmdbError, OSError):
                                pass
                    versions = core.existing_versions(replace(self.config, timeout_seconds=5), tmdb_id, parsed.kind)
                    if versions is not None:
                        data["existing_versions"] = versions
            except (OSError, ValueError, EOFError, creator.CreateError) as exc:
                data = {"error": str(exc)}
            except Exception as exc:
                data = {"error": f"Lecture impossible ({type(exc).__name__})."}
            finally:
                self.directory_slots.release()
            self.queue.put(("content_result", (request_id, data)))
        threading.Thread(target=worker, daemon=True).start()

    @Slot(int, result=str)
    def torrentContent(self, item_id: int) -> str:  # noqa: N802
        item = self.items.get(item_id)
        if item is None or item.meta is None:
            return json.dumps({"error": "Torrent introuvable."})
        meta = item.meta
        entries = [{"path": "/".join(parts) if meta.multi_file else meta.root_name, "size": size,
                    "padding": index in meta.padding_indexes}
                   for index, (parts, size) in enumerate(meta.files)]
        return json.dumps({"name": meta.root_name, "entries": entries, "count": len(entries), "size": meta.size, "torrents": 1}, ensure_ascii=False)

    @Slot(result=str)
    def places(self) -> str:
        return json.dumps([place.as_dict() for place in system.places()], ensure_ascii=False)

    def _pick_path(self, kind: str, title: str, start: str = "", filters: str = "") -> str:
        host = getattr(self.win, "webview2", None)
        if host and not host.fallback:
            return host.pick_path(kind, title, start or str(Path.home()), filters)
        if kind == "folder":
            return QFileDialog.getExistingDirectory(self.win, title, start or str(Path.home())) or ""
        picker = QFileDialog.getSaveFileName if kind == "save" else QFileDialog.getOpenFileName
        return picker(self.win, title, start or str(Path.home()), filters or "Tous les fichiers (*)")[0] or ""

    @Slot(str, str, result=str)
    def pickFolder(self, title: str, start: str) -> str:  # noqa: N802
        return self._pick_path("folder", title, start)

    @Slot(str, str, result=str)
    def pickFile(self, title: str, filters: str) -> str:  # noqa: N802
        return self._pick_path("open", title, filters=filters)

    @Slot(str)
    def openInSystem(self, path: str) -> None:  # noqa: N802
        if not system.open_in_file_manager(path):
            self.toast("Impossible d'ouvrir l'explorateur du système.", "warn")

    @Slot(str)
    def openUrl(self, url: str) -> None:  # noqa: N802
        if url.startswith("https://"):
            QDesktopServices.openUrl(QUrl(url))

    # ------------------------------------------------------------ outils avancés

    def _seedbox_state(self) -> dict:
        saved = self.prefs.get("seedbox") if isinstance(self.prefs.get("seedbox"), dict) else {}
        # La lecture SFTP peut garder le verrou réseau plusieurs secondes.
        session = self.seedbox.session
        connected = bool(session and session.transport.is_active())
        return {
            "connected": connected,
            "label": self.seedbox.label(),
            "home": (outils.PREFIX + session.home) if connected else "",
            "host": saved.get("host", ""), "port": int(saved.get("port") or 22), "user": saved.get("user", ""),
            "fingerprint": saved.get("fingerprint", ""), "remember": bool(saved.get("remember")),
            "auto_connect": bool(saved.get("auto_connect", saved.get("remember"))),
            "has_password": bool(saved.get("remember")) and bool(prefs_store.load_secret("seedbox_password")),
        }

    def _client_state(self) -> dict:
        saved = self.prefs.get("client") if isinstance(self.prefs.get("client"), dict) else {}
        return {
            "type": saved.get("type", ""), "address": saved.get("address", ""), "username": saved.get("username", ""),
            "folder": "", "remember": bool(saved.get("remember")),
            "has_password": bool(saved.get("remember")) and bool(self._client_password()),
            "configured": bool(saved.get("type")) and bool(saved.get("address")),
            "types": outils.CLIENT_TYPES,
        }

    def _client_password(self) -> str:
        """Mot de passe du client : coffre du système, ou mémoire de la session
        quand le coffre a refusé l'écriture (il n'y en a pas toujours un)."""
        return prefs_store.load_secret("client_password") or self.client_password_fallback

    def _busy(self) -> bool:
        if self.scanning or self.publishing or self.creating or self.tool_busy:
            self.toast("Une opération est déjà en cours : attendez sa fin.", "warn")
            return True
        return False

    @Slot(str, str, result=bool)
    def renameLocalMedia(self, start: str, tmdb_key: str) -> bool:  # noqa: N802
        if self._busy():
            return False
        if sys.platform != "win32":
            self.toast("Le renommage n'est disponible que sous Windows.", "warn")
            return False
        try:
            import veldra_rename as renamer
        except ImportError as exc:
            self.toast(f"Renommage indisponible : {exc}", "warn")
            return False
        folder = self._pick_path("folder", "Dossier des médias à renommer", start)
        if not folder:
            return False
        # Sans ce filet, la moindre erreur refermait la fenêtre sans un mot et
        # le renommage passait pour un bouton mort.
        try:
            root = renamer.resolved(Path(folder))
            key = tmdb_key.strip()
            if not key and self.prefs.get("remember_tmdb"):
                key = prefs_store.load_secret("tmdb_key") or ""
            if not key:
                key = core.tmdb.load_key(base_dir())
        except Exception as exc:
            self.toast(f"Dossier illisible : {exc.__class__.__name__} — {exc}", "warn")
            return False
        self.rename_tmdb_key = key
        self.emit("rename_event", event={"type":"tmdb_status","text":"TMDB : clé disponible" if key else "TMDB : aucune clé disponible"})
        self.rename_root = root
        self.rename_entries = {}
        saved_sources = self.prefs.get("rename_sources", {})
        saved_sources = dict(saved_sources) if isinstance(saved_sources, dict) else {}
        self.rename_cancel = threading.Event()
        self.rename_phase = "working"
        self.tool_busy = "rename"
        self._refresh()

        def analyze() -> None:
            try:
                client = core.tmdb.TmdbClient(key, self.config.tmdb_language) if key else None
                paths = sorted(p for p in root.iterdir() if p.suffix.lower() in renamer.VIDEO | renamer.BOOKS | renamer.COMICS | renamer.AUDIO)
                if not paths:
                    self.queue.put(("rename_event", {"type": "empty", "text":
                        "Aucun média directement dans « " + root.name + " ». Seuls les fichiers du dossier choisi "
                        "sont examinés, pas ceux de ses sous-dossiers : choisissez le dossier qui contient les vidéos."}))
                for index, path in enumerate(paths):
                    if self.rename_cancel.is_set():
                        break
                    try:
                        before = renamer.snapshot(renamer.ordinary(path))
                    except (ValueError, OSError):
                        continue
                    fields, note = renamer.describe(path, lambda p: outils.media_report(base_dir(), str(p)), client, saved_sources.get(renamer.source_identity(path, before), ""))
                    item_id = str(index)
                    self.rename_entries[item_id] = (path, before)
                    self.queue.put(("rename_event", {"type": "row", "row": {"id": item_id, "original": path.name, "extension": path.suffix, "fields": fields, "proposed": renamer.propose(fields,path.suffix), "note": note}, "done": index + 1, "total": len(paths)}))
                self.queue.put(("rename_event", {"type": "ready"}))
            except Exception as exc:
                self.queue.put(("rename_event", {"type": "error", "text": str(exc)}))

        threading.Thread(target=analyze, daemon=True).start()
        return True

    @Slot(str, str, result=bool)
    def renameRememberSource(self, item_id: str, source: str) -> bool:  # noqa: N802
        if self.tool_busy != "rename" or self.rename_phase != "ready":
            return False
        import veldra_rename as renamer
        if item_id not in self.rename_entries or not renamer.normalize_source(source):
            return False
        path, before = self.rename_entries[item_id]
        try:
            if path.suffix.lower() not in renamer.VIDEO or renamer.snapshot(renamer.ordinary(path)) != before:
                return False
            previous = self.prefs.get("rename_sources", {})
            saved = dict(previous) if isinstance(previous, dict) else {}
            key = renamer.source_identity(path, before)
            saved.pop(key, None)
            saved[key] = renamer.normalize_source(source)
            self.prefs["rename_sources"] = dict(list(saved.items())[-5000:])
            prefs_store.save_preferences(self.prefs)
            return True
        except (OSError, ValueError):
            return False

    @Slot(str, str, str, str, result=bool)
    def renameSearch(self, item_id: str, title: str, kind: str, key: str) -> bool:  # noqa: N802
        if self.tool_busy != "rename" or self.rename_phase != "ready" or kind not in ("movie","tv"):
            return False
        if item_id not in self.rename_entries or not title.strip() or len(title)>255:
            return False
        import veldra_rename as renamer
        key=key.strip() or self.rename_tmdb_key
        if not key:
            self.emit("rename_event", event={"type":"tmdb_results","id":item_id,"error":"Renseignez votre clé TMDB."})
            return True
        self.rename_tmdb_key=key
        self.rename_phase="searching"

        def search() -> None:
            try:
                client=core.tmdb.TmdbClient(key,self.config.tmdb_language)
                results=renamer.tmdb_candidates(client,title.strip(),kind)
                self.queue.put(("rename_event",{"type":"tmdb_results","id":item_id,"results":results}))
            except core.tmdb.TmdbError as exc:
                self.queue.put(("rename_event",{"type":"tmdb_results","id":item_id,"error":str(exc)}))

        threading.Thread(target=search,daemon=True).start()
        return True

    @Slot(str, result=bool)
    def renameReply(self, answer: str) -> bool:  # noqa: N802
        if self.tool_busy != "rename" or self.rename_phase != "ready":
            return False
        import veldra_rename as renamer
        try:
            edits = json.loads(answer)
        except ValueError:
            return False
        self.rename_phase = "applying"

        def apply() -> None:
            try:
                count = renamer.apply_plan(self.rename_root, self.rename_entries, edits)
                self.queue.put(("rename_event", {"type": "complete", "text": f"{count} fichier(s) renommé(s)."}))
                self.queue.put(("rename_done", 0))
            except (OSError, ValueError) as exc:
                self.queue.put(("rename_event", {"type": "error", "text": str(exc)}))

        threading.Thread(target=apply, daemon=True).start()
        return True

    @Slot()
    def renameAbort(self) -> None:  # noqa: N802
        if self.tool_busy == "rename" and self.rename_phase != "applying":
            self.rename_cancel.set()
            self.rename_phase = "cancelled"
            # Toujours rendre la main : fermer la fenêtre pendant l'analyse
            # laissait l'application occupée, et tout outil ouvert ensuite se
            # refermait aussitôt sur « une opération est déjà en cours ».
            self.queue.put(("rename_done", 0))

    @Slot()
    def seedboxConnectSaved(self) -> None:  # noqa: N802
        saved = self._seedbox_state()
        if self.win.self_test or saved["connected"] or not all(
            saved[key] for key in ("auto_connect", "has_password", "host", "user", "fingerprint")
        ):
            return
        self.seedboxConnect(json.dumps({**saved, "automatic": True}))

    @Slot(str)
    def seedboxConnect(self, options_json: str) -> None:  # noqa: N802
        if self.seedbox_connecting:
            return
        try:
            o = json.loads(options_json)
            port = int(o.get("port") or 22)
        except (ValueError, TypeError):
            self.emit("seedbox", state="error", message="Port invalide.")
            return
        saved = self._seedbox_state()
        password = str(o.get("password") or "")
        if not password and saved["has_password"] and o.get("host") == saved["host"] and o.get("user") == saved["user"]:
            password = prefs_store.load_secret("seedbox_password")
        values = {"host": str(o.get("host") or "").strip(), "port": port, "user": str(o.get("user") or "").strip(),
                  "fingerprint": str(o.get("fingerprint") or "").strip(), "remember": bool(o.get("remember"))}
        values["auto_connect"] = values["remember"] and bool(o.get("auto_connect"))
        values["automatic"] = bool(o.get("automatic"))
        if values["automatic"] and (not password or not values["fingerprint"]):
            return
        self.seedbox_connecting = True
        self.emit("seedbox", state="connecting")
        threading.Thread(target=self._seedbox_worker, args=(values, password), daemon=True).start()

    def _seedbox_worker(self, values: dict, password: str) -> None:
        try:
            self.seedbox.connect(values["host"], values["port"], values["user"], password, values["fingerprint"])
        except sftp.FingerprintRequired as exc:
            self.queue.put(("seedbox_fingerprint", (values, exc.fingerprint)))
            return
        except (sftp.SftpError, OSError, ValueError) as exc:
            self.queue.put(("seedbox_failed", (str(exc), values["automatic"])))
            return
        self.queue.put(("seedbox_connected", (values, password)))

    @Slot()
    def seedboxDisconnect(self) -> None:  # noqa: N802
        if self.scanning or self.tool_busy:
            self.toast("Attendez la fin de l'opération en cours.", "warn")
            return
        self.seedbox.close()
        self.log("Seedbox déconnectée.")
        self.emit("seedbox", state="disconnected", seedbox=self._seedbox_state())

    @Slot()
    def seedboxForget(self) -> None:  # noqa: N802
        self.prefs.pop("seedbox", None)
        prefs_store.delete_secret("seedbox_password")
        self.save_prefs()
        self.emit("seedbox", state="forgotten", seedbox=self._seedbox_state())

    @Slot(str, str, result=str)
    def pickSave(self, title: str, suggested: str) -> str:  # noqa: N802
        return self._pick_path("save", title, suggested, "NFO (*.nfo);;Tous les fichiers (*)")

    @Slot(str)
    def clientSend(self, options_json: str) -> None:  # noqa: N802
        if self._busy():
            return
        try:
            o = json.loads(options_json)
        except ValueError:
            return
        ids = [int(i) for i in o.get("ids") or [] if int(i) in self.items]
        items = [(i, self.items[i]) for i in ids if self.items[i].meta is not None and not self.items[i].invalid_format]
        if not items:
            self.emit("alert", title="Rien à envoyer", message="Aucun torrent lisible dans la sélection.")
            return
        password = str(o.get("password") or "")
        saved = self._client_state()
        if not password and o.get("address") == saved["address"]:
            password = self._client_password()
        profile = {"type": o.get("type"), "address": str(o.get("address") or "").strip(),
                   "username": str(o.get("username") or "").strip(), "password": password}
        automatic = o.get("automatic", True) is not False
        folder = "" if automatic else outils.client_folder(str(o.get("folder") or ""), profile)
        if not automatic and not folder:
            self.emit("alert", title="Dossier des données", message="Choisissez un dossier pour l'envoi manuel.")
            return
        try:
            outils.check_client_profile(profile)
        except ValueError as exc:
            self.emit("alert", title="Client BitTorrent", message=str(exc))
            return
        if o.get("remember"):
            self.prefs["client"] = {"type": profile["type"], "address": profile["address"],
                                    "username": profile["username"], "remember": True}
            self._remember_client_password(password)
        else:
            self.prefs["client"] = {"type": profile["type"], "address": profile["address"],
                                    "username": profile["username"]}
            self.client_password_fallback = password
            prefs_store.delete_secret("client_password")
        self.save_prefs()
        # L'envoi memorise la connexion sans le dire a l'interface : la fenetre
        # de creation croyait alors n'avoir aucun client et redemandait de se
        # connecter, alors que le moteur, lui, l'avait deja.
        self.emit("client_state", client=self._client_state(), quiet=True)
        self.tool_busy = "client"
        self._refresh()
        name = outils.CLIENT_TYPES.get(str(profile["type"]), "client")
        self.log(f"Envoi de {len(items)} torrent(s) à {name} ({folder or 'dossiers automatiques'})…")
        self.emit("tool_started", tool="client", count=len(items))
        announces = None
        if o.get("after_publish") is True:
            announces = list(self.account.announce_urls) if self.account else []
        threading.Thread(target=self._client_worker, args=(items, profile, folder, name, announces, announces is not None),
                         daemon=True).start()

    def _client_worker(self, items: list, profile: dict, folder: str, name: str, announces=None,
                       start: bool = False) -> None:
        done = 0
        reason = ""
        attention = 0
        for index, (item_id, item) in enumerate(items, start=1):
            self.queue.put(("tool_progress", ("client", index, len(items), item.path.name)))
            try:
                destination = folder
                if not destination:
                    detected = outils.resolve_client_folder(item.meta, self._client_candidates(item), self.seedbox)
                    if not detected:
                        raise ValueError("dossier automatique introuvable : vérifiez les données ou choisissez un dossier manuel")
                    destination = outils.client_folder(detected, profile)
                if start:
                    status = outils.send_to_client(base_dir(), item, profile, destination, announces, start=True)
                    attention += not status.endswith("vérifié et démarré")
                elif announces is not None:
                    status = outils.send_to_client(base_dir(), item, profile, destination, announces)
                else:
                    status = outils.send_to_client(base_dir(), item, profile, destination)
                done += 1
                self.queue.put(("log", (f"  {item.path.name} : {status}", "ok")))
            except (ValueError, OSError) as exc:
                reason = str(exc)
                self.queue.put(("log", (f"  {item.path.name} : {exc} — envoi arrêté, vérifiez le client.", "error")))
                break
        summary = f"{name} : {done}/{len(items)} torrent(s) ajouté(s)."
        if reason:
            summary += f" {reason}"
        if attention:
            summary += f" Vérifiez le partage de {attention} torrent(s) dans le client."
        self.queue.put(("tool_done", ("client", summary, done == len(items) and not attention)))

    @Slot()
    def probeClient(self) -> None:  # noqa: N802
        self.client_probe_id += 1
        request = self.client_probe_id
        saved = self._client_state()
        if not saved["configured"]:
            self.emit("client_health", state="absent")
            return
        profile = outils.check_client_profile({**saved, "password": self._client_password()})
        self.emit("client_health", state="checking")

        def worker() -> None:
            try:
                status = outils.run_node(base_dir(), "send-client.mjs", {"profile": profile, "probe": True}, timeout=30)
                ok = status.get("connected") is True
            except (OSError, ValueError):
                ok = False
            self.queue.put(("client_health", (request, ok)))

        threading.Thread(target=worker, daemon=True).start()

    @Slot(str)
    def clientSave(self, options_json: str) -> None:  # noqa: N802
        """Mémoriser la connexion seule : créer un .torrent sur la seedbox l'exige
        avant tout envoi, donc avant qu'un dossier de .torrent ait été analysé."""
        try:
            o = json.loads(options_json)
        except ValueError:
            return
        password = str(o.get("password") or "")
        saved = self._client_state()
        if not password and o.get("address") == saved["address"]:
            password = self._client_password()
        profile = {"type": o.get("type"), "address": str(o.get("address") or "").strip(),
                   "username": str(o.get("username") or "").strip(), "password": password}
        try:
            profile = outils.check_client_profile(profile)
        except ValueError as exc:
            self.emit("alert", title="Client BitTorrent", message=str(exc))
            return
        self.prefs["client"] = {"type": profile["type"], "address": profile["address"],
                                "username": profile["username"], "remember": True}
        self._remember_client_password(password)
        self.save_prefs()
        self.emit("client_state", client=self._client_state())
        self.toast(f"Connexion à {outils.CLIENT_TYPES.get(str(profile['type']), 'votre client')} mémorisée.", "ok")

    def _remember_client_password(self, password: str) -> None:
        """Le coffre du système peut refuser d'écrire : la connexion reste alors
        utilisable pour la session, au lieu de redemander sans fin."""
        self.client_password_fallback = password

        if not password:
            return

        try:
            prefs_store.store_secret("client_password", password)
        except OSError as exc:
            self.log(f"Mot de passe du client gardé pour cette session seulement : {exc.__class__.__name__}", "warn")

    @Slot()
    def clientForget(self) -> None:  # noqa: N802
        self.prefs.pop("client", None)
        self.client_password_fallback = ""
        prefs_store.delete_secret("client_password")
        self.save_prefs()
        self.emit("client_state", client=self._client_state())

    @Slot(str)
    def nfoCreate(self, options_json: str) -> None:  # noqa: N802
        if self._busy():
            return
        try:
            o = json.loads(options_json)
        except ValueError:
            return
        source = str(o.get("source") or "").strip()
        target = str(o.get("target") or "").strip()
        remote_target = outils.remote_path(target)
        if not source or not target or (remote_target is None and not Path(target).is_absolute()):
            self.emit("alert", title="NFO", message="Choisissez la vidéo et un emplacement complet pour le NFO.")
            return
        if (outils.is_remote(source) or remote_target is not None) and not self.seedbox.connected:
            self.emit("alert", title="Seedbox déconnectée", message="Reconnectez la seedbox pour accéder à la vidéo ou à la destination.")
            return
        if not outils.is_remote(source) and not Path(source).is_file():
            self.emit("alert", title="Vidéo introuvable", message=source)
            return
        self.tool_busy = "nfo"
        self._refresh()
        self.emit("tool_started", tool="nfo", count=1)
        self.log(f"Analyse technique de {source.rsplit('/', 1)[-1]} (FFmpeg)…")
        threading.Thread(target=self._nfo_worker, args=(source, target), daemon=True).start()

    def _nfo_worker(self, source: str, target: str) -> None:
        try:
            report = outils.media_report(base_dir(), source, self.seedbox)
        except (ValueError, OSError, EOFError) as exc:
            self.queue.put(("tool_done", ("nfo", f"Analyse impossible : {exc}", False)))
            return

        detected = report.get("detected", {})
        audio = detected.get("langue-audio", [])
        subtitles = detected.get("sous-titres", [])
        codecs = self._nfo_codecs(str(report["description"]))
        for group in codecs:
            codecs[group] = sorted(set(codecs[group]) | set(detected.get(group, [])))
        try:
            data = str(report["description"]).encode("utf-8")
            if len(data) > core.MAX_NFO_BYTES:
                raise ValueError("Le rapport dépasse la taille maximale d’un NFO.")
            remote_target = outils.remote_path(target)
            if remote_target is not None:
                target = self.seedbox.save_nfo(remote_target, data)
            else:
                with Path(target).open("xb") as file:
                    file.write(data)
            message, ok = f"NFO enregistré : {target}", True
        except (ValueError, OSError, EOFError) as exc:
            message, ok = f"NFO non enregistré : {exc}", False
        self.queue.put(("tool_done", ("nfo", message, ok, source, audio, subtitles, codecs, report["description"])))

    @staticmethod
    def _nfo_video_paths(item) -> list[str]:
        from pathlib import PurePosixPath

        meta = item.meta
        folder = item.client_data_dir
        if meta is None or not folder:
            return []
        remote = outils.remote_path(folder)
        root = PurePosixPath(remote) if remote is not None else Path(folder)
        if meta.multi_file:
            paths = [root.joinpath(meta.root_name, *parts) for parts in sorted(core.pack_videos(meta))]
        else:
            paths = [root / meta.root_name] if Path(meta.root_name).suffix.lower() in core.PACK_VIDEO_EXTENSIONS else []
        return [outils.PREFIX + str(path) if remote is not None else str(path) for path in paths]

    def _read_existing_nfo(self, item) -> dict:
        from pathlib import PurePosixPath

        source = next(iter(self._nfo_video_paths(item)), "")
        remote = outils.remote_path(source)
        paths = []
        if source:
            video = PurePosixPath(remote) if remote is not None else Path(source)
            paths = [video.with_name(video.name + suffix) for suffix in (".nfo", ".MediaInfo.nfo")]
            paths.append(video.with_suffix(".nfo"))
        for path in paths:
            try:
                if remote is not None:
                    with self.seedbox.lock:
                        session = self.seedbox.require()
                        data = session.read_bounded(str(path.parent), (path.name,), core.MAX_NFO_BYTES)
                else:
                    data = core.read_regular_file(path, core.MAX_NFO_BYTES)
            except (OSError, EOFError, ValueError):
                continue
            return self._existing_nfo_info(data, video.name)
        if item.nfo is not None:
            try:
                data = core.read_regular_file(item.nfo, core.MAX_NFO_BYTES)
            except (OSError, ValueError):
                return {"episode": item.nfo.name}
            return self._existing_nfo_info(data, item.nfo.name)
        return {}

    @staticmethod
    def _nfo_codecs(text: str) -> dict[str, list[str]]:
        video_labels = {"x264": "x264 / H.264", "x265": "x265 / HEVC", "av1": "AV1"}
        audio_labels = {"ac3": "AC3 / DD", "eac3": "E-AC3 / DD+", "dts": "DTS",
                        "aac": "AAC", "flac": "FLAC", "opus": "Opus", "mp3": "MP3"}
        video = set()
        audio = set()
        section = ""
        for line in text.splitlines():
            line = line.strip()
            heading = re.fullmatch(r"(General|Video|Audio|Text|Menu|Image)(?: #\d+)?", line, re.I)
            if heading:
                section = heading[1].casefold()
                continue
            ffmpeg = re.match(r"^(Vidéo|Audio)(?: +\d+)? *: *(.*)$", line, re.I)
            mediainfo = re.match(r"^Format *: *(.*)$", line, re.I)
            if ffmpeg:
                fields = ffmpeg[2].split("·")
                is_video = ffmpeg[1].casefold() == "vidéo"
                value = fields[0] if is_video else fields[1] if len(fields) > 1 else ""
            elif mediainfo and section in {"audio", "video"}:
                is_video = section == "video"
                value = mediainfo[1]
            else:
                continue
            labels = video_labels if is_video else audio_labels
            target = video if is_video else audio
            tokens = set(core.attrs.features_from_text(value))
            if "eac3" in tokens:
                tokens.discard("ac3")
            target.update(labels[token] for token in tokens if token in labels)
        return {"codec-video": sorted(video), "codec-audio": sorted(audio)}

    @staticmethod
    def _existing_nfo_info(data: bytes, episode: str) -> dict:
        text = data.decode("utf-8-sig", "replace")
        # Le rapport FFmpeg de Veldra place le code langue avant le codec.
        tags = re.findall(r"^Audio +\d+ *: *([a-z]{2,3})(?:[-_][a-z0-9]+)* *·", text, re.I | re.M)
        aliases = {"fre": "fr", "fra": "fr", "eng": "en", "ger": "de", "deu": "de", "spa": "es", "por": "pt"}
        languages = {aliases.get(tag.lower(), tag.lower()) for tag in tags} - {"und", "zxx", "mul"}
        subtitles = set()
        for line in re.findall(r"^Sous-titres +\d+ *: *(.*)$", text, re.I | re.M):
            fields = [part.strip().casefold() for part in line.split("·")]
            tag = re.split(r"[-_]", fields[0], maxsplit=1)[0]
            language = aliases.get(tag, tag)
            if language == "fr":
                subtitles.add("Français")
            elif language == "en":
                subtitles.add("Anglais")
            elif re.fullmatch(r"[a-z]{2,3}", language) and language not in {"und", "zxx", "mul"}:
                subtitles.add("Autres langues")
            if "forcés" in fields[1:]:
                subtitles.add("Forcés")
        return {"episode": episode, "audio": "MULTi" if len(languages) >= 2 else "", "subtitles": sorted(subtitles), **Backend._nfo_codecs(text)}

    def _nfo_track_suggestions(self, source: str, audio: list[str], subtitles: list[str], codecs: dict[str, list[str]]) -> list[dict]:
        from pathlib import PurePosixPath

        remote = outils.remote_path(source)
        video = PurePosixPath(remote) if remote is not None else Path(source)
        suggestions = []
        for item_id, item in self.items.items():
            paths = self._nfo_video_paths(item)
            if remote is None:
                matches = any(not outils.is_remote(path) and Path(path) == video for path in paths)
            else:
                matches = source in paths
            if matches:
                suggestions.append({"id": item_id, "episode": video.name, "audio": audio[0] if len(audio) == 1 else "", "subtitles": subtitles, **codecs})
        return suggestions

    def _apply_nfo_attributes(self, suggestion: dict, report: str = "") -> bool:
        item = self.items[suggestion["id"]]
        if item.meta is None or len(self._nfo_video_paths(item)) != 1:
            return False
        category = self.catalog.categories.get(item.category_id)
        if category is None:
            return False
        features = core.attrs.features_from_nfo(report) if report else []
        applied = False
        for group in category.groups:
            if group.slug not in {"langue-audio", "codec-audio", "codec-video", "sous-titres", "resolution", "dynamique"}:
                continue
            if any(value in group.values for value in item.attribute_ids):
                continue
            labels = suggestion.get(group.slug, [])
            if group.slug == "langue-audio":
                labels = [suggestion["audio"]] if suggestion["audio"] else []
            elif group.slug == "sous-titres":
                labels = suggestion["subtitles"]
            values = [value for value, (_, label) in group.values.items()
                      if any(core.attrs.norm(label) == core.attrs.norm(found) for found in labels)]
            if not values and features:
                detector = core.attrs.match_groups([replace(group, multiple=True)], [("NFO", features)])
                values = detector.by_group.get(group.id, [])
            if not values or (not group.multiple and len(values) != 1):
                continue
            item.attribute_ids.extend(values)
            for value in values:
                item.attribute_labels.append(f"{group.label} : {group.values[value][1]} (auto, NFO)")
            applied = True
        item.existing_nfo_info = suggestion
        if report:
            item.technical_report = report
        if item.category_error and item.error == item.category_error and item.category_error.startswith("attribut obligatoire manquant :"):
            missing = [g.label for g in category.groups if g.required
                       and not any(value in g.values for value in item.attribute_ids)]
            item.error = item.category_error = str(core.MissingAttributes(missing, [], [])) if missing else None
        if not item.category_error and applied:
            item.extra["attributes"] = item.attribute_ids
        self.emit("row_updated", row=self._row(suggestion["id"]))
        return applied

    def _remote_create(self, options: dict, announce: str) -> None:
        source = outils.remote_path(str(options.get("source") or "")) or ""
        destination = outils.remote_path(str(options.get("output") or "")) or ""
        method = str(options.get("method") or "seedbox")
        if not self.seedbox.connected:
            self.emit("alert", title="Seedbox déconnectée", message="Reconnectez la seedbox pour créer ce torrent.")
            return
        if not source or not destination:
            self.emit("alert", title="Création sur la seedbox",
                      message="Le contenu et le dossier des .torrent doivent être sur la seedbox.")
            return
        profile = {}
        if method in {"rutorrent", "qbittorrent"}:
            saved = self._client_state()
            if saved["type"] != method or not saved["configured"]:
                self.emit("alert", title="Client BitTorrent non connecté",
                          message="Mémorisez d'abord la connexion avec « Connecter le client maintenant », "
                                  "sous le choix de la méthode.")
                return
            profile = {"type": method, "address": saved["address"], "username": saved["username"],
                       "password": self._client_password(),
                       "source_path": str(options.get("client_source") or "").strip()}
        piece_size = options.get("piece_size_mib", "auto")
        if method == "rutorrent":
            if piece_size not in ("auto", "8", "16", "32"):
                self.emit("alert", title="Taille des pièces", message="Choisissez Auto, 8, 16 ou 32 Mio.")
                return
            profile["piece_kib"] = None if piece_size == "auto" else int(piece_size) * 1024
        self.create_cancel.clear()
        self.creating = True
        self.tool_busy = "create"
        self._refresh()
        self.emit("create_started", count=1)
        if method == "seedbox" and options.get("each") and isinstance(options.get("guided_scan"), dict):
            target = self._remote_batch_create_worker
            args = (source, destination, announce, options["guided_scan"])
        else:
            target = self._remote_create_worker
            args = (method, source, destination, announce, profile, options.get("guided_scan"))
        threading.Thread(target=target, args=args, daemon=True).start()

    def _remote_batch_create_worker(self, source: str, destination: str, announce: str, guided_scan: dict) -> None:
        import posixpath

        made, errors = [], []
        cancel = self.create_cancel.is_set
        try:
            data = self.seedbox.list_directory(outils.PREFIX + source)
            if data.get("error") or data.get("truncated"):
                raise ValueError(data.get("error") or "Le dossier est trop grand pour la création guidée.")
            entries = [entry for entry in data["entries"] if self._guided_create_entry(entry["name"])]
            for index, entry in enumerate(entries, 1):
                core.seed.check_cancel(cancel)
                name = entry["name"]
                path = posixpath.join(source, name)
                last = 0.0

                def progress(done: int, total: int) -> None:
                    nonlocal last
                    now = time.monotonic()
                    if now - last > 0.2 or done == total:
                        self.queue.put(("create_progress", (index, len(entries), name, done, total, "")))
                        last = now

                try:
                    target = self.seedbox.create_torrent(path, destination, announce, entry["dir"], progress, cancel)
                    made.append(posixpath.basename(target))
                except (ValueError, OSError, EOFError) as exc:
                    errors.append(f"{name} : {exc}")
        except core.seed.ScanCancelled:
            pass
        except Exception as exc:
            errors.append(str(exc))
        if not made and not errors and not cancel():
            errors.append("Aucun contenu à partager dans ce dossier.")
        self.queue.put(("remote_create_done", (
            made, errors, outils.PREFIX + destination, outils.PREFIX + source, cancel(), guided_scan,
        )))

    @staticmethod
    def _guided_create_entry(name: str) -> bool:
        return not name.startswith(".") and not name.lower().endswith(
            (".torrent", ".torrent.tmp", ".nfo", ".srt", ".ass", ".sub", ".jpg", ".jpeg", ".png")
        )

    def _remote_create_worker(self, method: str, source: str, destination: str, announce: str,
                              profile: dict, guided_scan: dict | None = None) -> None:
        import posixpath
        name = posixpath.basename(source)
        made, errors = [], []
        cancelled = False
        try:
            core.seed.check_cancel(self.create_cancel.is_set)
            size = self.seedbox.creation_source_size(source)
            pack = size is None
            if method == "qbittorrent":
                import tempfile
                self.queue.put(("create_progress", (1, 1, name + " (calcul par qBittorrent)", 0, 0, "")))
                client = core.seed.QBittorrent(profile["address"], profile["username"], profile["password"])
                data = client.create_torrent(profile.get("source_path") or source, announce, cancel=self.create_cancel.is_set)
                core.seed.check_cancel(self.create_cancel.is_set)
                with tempfile.TemporaryDirectory() as folder:
                    candidate = Path(folder) / "result.torrent"
                    candidate.write_bytes(data)
                    meta = core.read_torrent(candidate)
                    if not meta.private or announce not in meta.announce_urls or meta.root_name != name or (size is not None and meta.size != size):
                        raise ValueError("Le torrent renvoyé par qBittorrent ne correspond pas à la demande.")
                target = self.seedbox.save_torrent(destination, name, data)
            elif method == "rutorrent":
                total_size = size
                requested_piece = profile.get("piece_kib")
                if pack and requested_piece is None:
                    with self.seedbox.lock:
                        session = self.seedbox.require()
                        _, files = session.creation_files(
                            source, pack=True, include_annexes=True, cancel=self.create_cancel.is_set,
                        )
                    total_size = sum(file_size for _, file_size in files)
                piece_kib = requested_piece if requested_piece is not None else outils.rutorrent.auto_piece_kib(total_size)
                mode = "Auto" if requested_piece is None else "manuelle"
                self.queue.put(("info", f"ruTorrent : taille des pièces {core.human_size(piece_kib * 1024)} ({mode})."))
                debut = time.monotonic()

                def avance() -> None:
                    ecoule = int(time.monotonic() - debut)
                    self.queue.put(("create_progress", (
                        1, 1, f"{name} (calcul sur la seedbox par ruTorrent)", 0, 0, _duree(ecoule),
                    )))

                avance()
                data = outils.create_with_rutorrent(
                    {**profile, "address": profile["address"]}, outils.client_folder(outils.PREFIX + source, profile),
                    announce, avance, expected_size=size, piece_kib=piece_kib, cancel=self.create_cancel.is_set)
                core.seed.check_cancel(self.create_cancel.is_set)
                target = self.seedbox.save_torrent(destination, name, data)
            else:
                last = [0.0]

                def progress(done: int, total: int) -> None:
                    now = time.monotonic()
                    if now - last[0] > 0.2 or done == total:
                        last[0] = now
                        self.queue.put(("create_progress", (1, 1, name, done, total)))
                target = self.seedbox.create_torrent(source, destination, announce, pack, progress, self.create_cancel.is_set)
            made.append(posixpath.basename(target))
        except core.seed.ScanCancelled:
            cancelled = True
        except (ValueError, OSError, EOFError) as exc:
            errors.append(f"{name} : {exc}")
        except Exception as exc:  # always release the creation state
            errors.append(f"{name} : erreur de création ({type(exc).__name__})")
        self.queue.put(("remote_create_done", (
            made, errors, outils.PREFIX + destination, outils.PREFIX + posixpath.dirname(source), cancelled, guided_scan,
        )))

    # ---------------------------------------------------------------- analyse

    @Slot(str)
    def startScan(self, options_json: str) -> None:  # noqa: N802
        try:
            options = json.loads(options_json)
        except ValueError:
            return
        self._start_scan(options)

    def _start_scan(self, options: dict) -> None:
        if self._busy():
            return
        folder_text = str(options.get("folder") or "").strip()
        remote_folder = outils.remote_path(folder_text)
        data_text = str(options.get("data_dir") or "").strip()
        remote_data = outils.remote_path(data_text)
        if (remote_folder or remote_data) and not self.seedbox.connected:
            self.emit("alert", title="Seedbox déconnectée",
                      message="Connectez la seedbox depuis l'explorateur (à droite, « Seedbox ») puis relancez l'analyse.")
            return
        folder = Path(folder_text) if not remote_folder else None
        if folder is not None and (not folder_text or not folder.is_dir()):
            self.emit("alert", title="Dossier introuvable", message="Choisissez le dossier qui contient vos .torrent.")
            return
        csv_text = str(options.get("csv") or "").strip()
        overrides: dict = {}
        if csv_text:
            try:
                overrides = core.load_csv_overrides(Path(csv_text))
            except (SystemExit, OSError, UnicodeDecodeError) as exc:
                self.emit("alert", title="CSV illisible", message=str(exc))
                return
        if data_text and not remote_data and not Path(data_text).is_dir():
            self.emit("alert", title="Dossier des données introuvable", message=data_text)
            return
        seed_config = replace(self.config)
        seed_config.data_dir = None if remote_data else data_text or None
        seed_config.seed_check = str(options.get("seed_mode") or "rapide")
        try:
            seeding = core.seed_settings(seed_config)
        except core.seed.SeedError as exc:
            self.emit("alert", title="Vérification du seed", message=str(exc))
            return
        self.scan_cancel.clear()
        seeding.cancel = self.scan_cancel.is_set
        if remote_data:
            seeding.remote_verify = self.seedbox.verifier(remote_data, self.scan_cancel.is_set)
        mode = str(options.get("tmdb_mode") or DEFAULT_TMDB_MODE)
        self.config.tmdb_mode = mode if mode in core.tmdb.MODE_LABELS else DEFAULT_TMDB_MODE
        tmdb_client = None
        if self.config.tmdb_mode == "own":
            key = str(options.get("tmdb_key") or "").strip()
            remember = bool(options.get("tmdb_remember"))
            if not key and self.prefs.get("remember_tmdb"):
                key = prefs_store.load_secret("tmdb_key")
            if not key:
                self.emit("alert", title="Clé TMDB manquante", message="Collez votre clé TMDB, ou choisissez un autre mode.")
                return
            try:
                core.tmdb.forget_key(base_dir())
                if remember:
                    prefs_store.store_secret("tmdb_key", key)
                elif options.get("tmdb_key"):
                    prefs_store.delete_secret("tmdb_key")
                self.prefs["remember_tmdb"] = remember
            except OSError as exc:
                self.log(f"Clé TMDB non mémorisée : {exc.__class__.__name__}", "warn")
            tmdb_client = core.tmdb.TmdbClient(key, self.config.tmdb_language)
        elif self.config.tmdb_mode == "site" and self.prefs.get("remember_tmdb"):
            key = prefs_store.load_secret("tmdb_key")
            if key:
                tmdb_client = core.tmdb.TmdbClient(key, self.config.tmdb_language)

        visibility = str(options.get("visibility") or "all")
        if visibility not in VISIBILITY_LABELS:
            visibility = "all"
        forced = str(options.get("category") or "") or None
        try:
            limit = max(0, int(options.get("limit") or 0))
        except (TypeError, ValueError):
            limit = 0
        recursive = options.get("recursive", True) is not False
        pack_kind = str(options.get("pack_kind") or "")
        pack_kind = pack_kind if pack_kind in PACK_KINDS and pack_kind else None
        if pack_kind == "Série complète":
            recursive = not bool(options.get("created_files"))
            forced = forced or "series"

        self._clear_stage()
        if remote_folder:
            self.stage = tempfile.TemporaryDirectory(prefix="veldra-seedbox-")
            folder = Path(self.stage.name)
        assert folder is not None
        self.scan_remote = remote_folder
        self.folder = folder
        self.seeding = seeding
        self.config.data_dir = None if remote_data else data_text or None
        self.scan_options = {**options, "tmdb_key": ""}
        self.prefs.update({
            "folder": folder_text, "data_dir": data_text, "csv": csv_text, "seed_mode": seed_config.seed_check,
            "tmdb_mode": self.config.tmdb_mode, "visibility": visibility, "recursive": recursive, "limit": limit,
        })
        if not options.get("guided"):
            self.prefs["pack_kind"] = pack_kind or ""
        self.save_prefs()
        self.items.clear()
        self.order.clear()
        self.scanning = True
        self.emit("scan_started", folder=folder_text, data_dir=data_text, pack_kind=pack_kind or "")
        self.log(f"Analyse de {folder_text} …")
        self._refresh()
        threading.Thread(
            target=self._scan_worker,
            args=(folder, recursive, limit, forced, visibility, overrides, seeding, tmdb_client, remote_folder, pack_kind),
            daemon=True,
        ).start()

    def _display_path(self, path: Path) -> str:
        """Chemin réel d'un .torrent : sur la seedbox s'il y a été copié pour l'analyse."""
        if self.stage is not None and self.scan_remote and self.folder is not None:
            try:
                relative = path.relative_to(self.folder).as_posix()
            except ValueError:
                return str(path)
            return outils.PREFIX + self.scan_remote.rstrip("/") + "/" + relative
        return str(path)

    def _clear_stage(self) -> None:
        if self.stage is not None:
            core._DIR_LISTING_CACHE.clear()
            self.stage.cleanup()
            self.stage = None

    @Slot()
    def scanCancel(self) -> None:  # noqa: N802
        if self.scanning:
            self.scan_cancel.set()
            self.log("Arrêt de l'analyse demandé…", "warn")

    @staticmethod
    def _tvmaze_genres(tvdb_id: str) -> list[str]:
        import urllib.request

        try:
            url = f"https://api.tvmaze.com/lookup/shows?thetvdb={int(tvdb_id)}"
            with urllib.request.urlopen(url, timeout=5) as response:
                show = json.loads(response.read(256 * 1024))
        except (OSError, ValueError):
            return []
        if not isinstance(show, dict) or str((show.get("externals") or {}).get("thetvdb")) != tvdb_id:
            return []
        return [genre for genre in show.get("genres", []) if isinstance(genre, str)]

    def _guide_genres(self, item, cache: dict[str, list[str]]) -> None:
        category = self.catalog.categories.get(item.category_id)
        if category is None or item.meta is None or item.category_slug not in {"films", "series"}:
            return
        group = next((group for group in category.groups if core.attrs.norm(group.label) == "genre" or group.slug == "genre"), None)
        if group is None or any(value in group.values for value in item.attribute_ids):
            return

        genres = item.tmdb_genres
        source = "TMDB"
        if not genres and item.category_slug == "series" and self.config.tmdb_mode == "site":
            release = f"{item.meta.name} {item.path.stem}"
            tag = re.search(r"\[tvdbid-(\d+)\]", release, re.I)
            tvdb_id = str(item.extra.get("tvdb_id") or (tag[1] if tag else ""))
            if tvdb_id.isascii() and tvdb_id.isdecimal():
                if tvdb_id not in cache:
                    cache[tvdb_id] = self._tvmaze_genres(tvdb_id)
                genres = cache[tvdb_id]
                source = "TVmaze"
        aliases = {
            "comedy": "comedie", "drama": "drame", "crime": "policier", "fantasy": "fantastique",
            "horror": "epouvantehorreur", "horreur": "epouvantehorreur",
            "sciencefiction": "sciencefiction", "history": "historique", "romantic": "romance",
            "documentary": "documentaire", "reality": "realite",
        }
        wanted = {aliases.get(core.attrs.norm(genre), core.attrs.norm(genre)) for genre in genres}
        matches = [(value, label) for value, (slug, label) in group.values.items()
                   if wanted.intersection({core.attrs.norm(slug), core.attrs.norm(label)})]
        if not group.multiple and len(matches) != 1:
            return
        for value, label in matches:
            item.attribute_ids.append(value)
            item.attribute_labels.append(f"{group.label} : {label} (auto, {source})")
        if matches:
            item.extra["attributes"] = item.attribute_ids

    def _scan_worker(self, folder: Path, recursive: bool, limit: int, forced: Optional[str], visibility: str,
                     overrides: dict, seeding: "core.seed.SeedSettings", tmdb_client,
                     remote_folder: Optional[str] = None, pack_kind: Optional[str] = None) -> None:
        cancel = self.scan_cancel.is_set
        try:
            selected_names = self.scan_options.get("created_files")
            selected_names = {name for name in selected_names if isinstance(name, str) and Path(name).name == name and name.lower().endswith(".torrent")} if isinstance(selected_names, list) else set()
            if remote_folder:
                self.queue.put(("info", "Seedbox : copie des .torrent (et de leurs NFO et images) pour l'analyse…"))
                files = self.seedbox.stage_torrents(remote_folder, folder, recursive, limit, cancel, names=selected_names)
            else:
                files = core.discover_torrents(folder, recursive, cancel=cancel)
            if selected_names:
                files = [path for path in files if path.parent == folder and path.name in selected_names]
            total = len(files)
            if limit > 0:
                files = files[:limit]
            self.queue.put(("info", f"{total} fichier(s) .torrent trouvé(s) ; analyse de {len(files)}."))
            self.queue.put(("info", f"Filtre : {core.VISIBILITY_LABELS[visibility]}. Seed : {core._seed_label(seeding)}."))
            filtered = 0
            genre_cache: dict[str, list[str]] = {}
            version_cache = {}
            for index, torrent_path in enumerate(files, start=1):
                core.seed.check_cancel(cancel)
                try:
                    relative = torrent_path.relative_to(folder)
                except ValueError:
                    relative = torrent_path
                origin_path = Path(self._display_path(torrent_path)) if remote_folder else None
                if pack_kind == "Série complète":
                    try:
                        meta = core.read_torrent(torrent_path)
                        folder_name = (remote_folder or str(folder)).replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
                        if not core.is_integral_candidate(meta, folder_name, bool(selected_names)):
                            filtered += 1
                            continue
                    except (ValueError, OSError):
                        pass  # présenter les erreurs de lecture habituelles
                item = core.build_preview(self.config, torrent_path, relative, overrides, forced, self.catalog,
                                          pack_kind=pack_kind, origin_path=origin_path)
                manual = self.manual.get(item.meta.info_hash) if item.meta is not None else None
                if manual:
                    merged = dict(overrides)
                    merged[relative.as_posix()] = {**(core.find_override(relative, overrides) or {}), **manual}
                    item = core.build_preview(self.config, torrent_path, relative, merged, None, self.catalog,
                                              pack_kind=pack_kind, origin_path=origin_path)
                if self.scan_options.get("guided") and item.meta and not manual and not forced:
                    self._guided_category(item, overrides, relative, pack_kind)
                if item.meta is not None and not core.matches_visibility(item.meta, visibility):
                    filtered += 1
                else:
                    explicit_id = re.search(r"\[tmdbid-([0-9]+)\]", item.meta.name, re.I) if item.meta else None
                    if self.config.tmdb_mode != "off" and item.category_slug in {"series", "films"}:
                        if explicit_id:
                            item.extra.setdefault("tmdb_id", explicit_id[1])
                        if self.scan_options.get("guided") and item.extra.get("tmdb_id"):
                            item.extra.setdefault("tmdb_type", "tv" if item.category_slug == "series" else "movie")
                            item.extra["tmdb_lookup"] = True
                            item.tmdb_note = f"TMDB : fiche nº {item.extra['tmdb_id']} identifiée"
                        else:
                            core.apply_tmdb(item, self.config, tmdb_client, overrides, relative)
                    elif self.config.tmdb_mode != "site":
                        core.apply_tmdb(item, self.config, tmdb_client, overrides, relative)
                    if item.tmdb_season_counts and not manual:
                        override = core.find_override(relative, overrides)
                        core.validate_preview_category(item, self.config, override, forced, self.catalog,
                                                       pack_kind=pack_kind)
                    core.apply_site_tmdb(item, self.config)
                    tmdb_id = item.extra.get("tmdb_id") or (explicit_id[1] if explicit_id else None)
                    tmdb_type = item.extra.get("tmdb_type") or ("tv" if item.category_slug == "series" else "movie")
                    if tmdb_id:
                        key = (str(tmdb_id), tmdb_type)
                        if key not in version_cache:
                            version_cache[key] = core.existing_versions(replace(self.config, timeout_seconds=5), *key)
                        item.existing_versions = version_cache[key]
                    current_seeding = seeding
                    if item.meta is not None:
                        item.client_data_dir = outils.resolve_client_folder(item.meta, self._client_candidates(item), self.seedbox, cancel)
                        if item.client_data_dir:
                            guided_media = self.scan_options.get("guided") and item.category_slug in {"films", "series"}
                            missing_technical = self._missing_technical_groups(item) if guided_media and not manual else []
                            needs_dolby_probe = (
                                guided_media and not manual and len(core.pack_videos(item.meta)) == 1
                                and re.search(r"(?i)\b(?:HEVC|H[._ -]?265|x265|2160p)\b",
                                              " ".join((item.title, *item.attribute_labels)))
                                and not re.search(r"(?i)\b(?:DV|Dolby Vision|SDR)\b", item.title)
                            )
                            if needs_dolby_probe or (missing_technical and not item.meta.multi_file):
                                video = next(iter(self._nfo_video_paths(item)), "")
                                if video:
                                    core.seed.check_cancel(cancel)
                                    try:
                                        report = outils.media_report(base_dir(), video, self.seedbox)["description"]
                                        if len(report.encode("utf-8")) <= core.MAX_NFO_BYTES:
                                            item.technical_report = report
                                            override = overrides.get("hash:" + item.meta.info_hash.lower()) or core.find_override(relative, overrides)
                                            core.validate_preview_category(item, self.config, override, forced, self.catalog, pack_kind=pack_kind)
                                    except (OSError, ValueError, EOFError) as exc:
                                        self.queue.put(("info", f"Analyse technique indisponible : {exc}"))
                            if (item.category_slug in {"series", "films"} and item.meta.multi_file
                                    and item.category_error and not manual
                                    and (any(group.slug in {"resolution", "langue-audio"} for group in missing_technical) if guided_media else
                                         any(group in item.category_error for group in ("Résolution", "Langue audio")))):
                                item.technical_features = outils.sample_pack_nfo(item.meta, item.client_data_dir, self.seedbox, cancel)
                                if item.technical_features:
                                    override = overrides.get("hash:" + item.meta.info_hash.lower()) or core.find_override(relative, overrides)
                                    core.validate_preview_category(item, self.config, override, forced, self.catalog, pack_kind=pack_kind)
                            remote = outils.remote_path(item.client_data_dir)
                            current_seeding = replace(seeding, data_dir=None if remote else Path(item.client_data_dir),
                                                      remote_verify=self.seedbox.verifier(remote, cancel) if remote else None)
                    if self.scan_options.get("guided") or (item.category_error and "Langue audio" in item.category_error):
                        item.existing_nfo_info = self._read_existing_nfo(item)
                    if self.scan_options.get("guided") and self.config.tmdb_mode != "off":
                        self._guide_genres(item, genre_cache)
                    core.apply_seed_check(item, current_seeding)
                    self.queue.put(("row", item))
                if index % 10 == 0 or index == len(files):
                    self.queue.put(("progress", (index, len(files))))
            self.queue.put(("scan_done", (len(files), total, filtered)))
        except core.seed.ScanCancelled:
            self.queue.put(("scan_cancelled", None))
        except Exception as exc:  # noqa: BLE001
            self.queue.put(("scan_cancelled", None) if self.scan_cancel.is_set() else ("scan_fatal", str(exc)))

    def _guided_category(self, item, overrides: dict, relative: Path, pack_kind: Optional[str]) -> None:
        override = overrides.get("hash:" + item.meta.info_hash.lower()) or core.find_override(relative, overrides)
        if override and any(override.get(key) for key in ("category", "category_id", "categorie", "catégorie")):
            return
        videos = core.pack_videos(item.meta)
        if videos and item.category_slug in {"", "autres", "films"} and any(
            core.tmdb.parse_release_name(parts[-1]).kind == "tv" for parts in videos
        ):
            core.validate_preview_category(item, self.config, override, "series", self.catalog, pack_kind=pack_kind)
        elif videos and item.category_slug in {"", "autres"}:
            item.category_id = None
            item.category_slug = ""
            item.error = item.category_error = "Choisissez la catégorie Films ou Séries."
        elif not videos and item.category_slug in {"", "autres"}:
            suffixes = {Path(parts[-1]).suffix.lower() for parts, _ in item.meta.files if parts}
            fallback = "livres-bd" if suffixes & {".epub", ".pdf", ".mobi", ".azw3", ".cbz", ".cbr", ".m4b"} else "autres"
            if self.catalog.lookup(fallback) is not None:
                core.validate_preview_category(item, self.config, override, fallback, self.catalog, pack_kind=pack_kind)

    @staticmethod
    def _guided_season(item) -> Optional[tuple[str, int]]:
        if not item.meta or item.category_slug != "series":
            return None
        parsed = core._tmdb_release(item)
        if parsed.season and parsed.query and not core.season_range(item.meta.name):
            return (parsed.query.casefold(), parsed.season)
        return None

    def _client_candidates(self, item) -> list[str]:
        data_dir = str(self.scan_options.get("data_dir") or "")
        try:
            relative = item.path.relative_to(self.folder).parent.parts if self.folder else ()
        except ValueError:
            relative = ()
        candidates = outils.client_folder_candidates(item.meta, data_dir, relative)
        if item.client_data_dir and item.client_data_dir not in candidates:
            candidates.insert(0, item.client_data_dir)
        return candidates

    # ------------------------------------------------------------------ lignes

    def _missing_technical_groups(self, item) -> list:
        category = self.catalog.categories.get(item.category_id)
        if not category:
            return []
        measured = {"codec-audio", "codec-video", "langue-audio", "resolution", "dynamique", "sous-titres"}
        return [
            group for group in category.groups if group.required and group.slug in measured
            and not any(value in group.values for value in item.attribute_ids)
        ]

    def _row(self, item_id: int) -> dict:
        item = self.items[item_id]
        meta = item.meta
        attrs = ", ".join(label.split(" : ", 1)[-1] for label in item.attribute_labels)
        manual = bool(meta and meta.info_hash in self.manual)
        if item.invalid_format:
            status, warning = "invalid", item.error or "Format torrent invalide"
        elif item.error or meta is None:
            status, warning = "error", item.error or "Fichier illisible"
        else:
            status, warning = "ok", ""
        # Les messages du moteur parlent du tableau de l'ancienne fenêtre.
        guided = self.scan_options.get("guided")
        warning = re.sub(r"\s*\(double-cliquez[^)]*\)", "" if guided else " : à choisir avec « Corriger »", warning)
        result = getattr(item, "_desktop_result", None)
        if result:
            status, warning = result
        category = self.catalog.categories.get(item.category_id)
        suggested = core.suggest_veldra_title(item)[:255] if meta and guided else ""
        versions = self._place_versions(item)
        conflict = self._place_conflict(item, item.title, versions)
        if not result and getattr(item, "_checking_place", False):
            status, warning = "blocked", "Vérification de la place en cours…"
        elif conflict and not result:
            status, warning = "blocked", self._place_message(conflict)
        missing_audio = bool(item.category_error and category and any(
            group.required and group.slug == "langue-audio"
            and not any(value in group.values for value in item.attribute_ids)
            for group in category.groups
        ))
        return {
            "id": item_id,
            "file": item.path.name,
            "title": item.title or item.path.name,
            "category": item.category_slug or "",
            "attrs": attrs,
            "size": core.human_size(meta.size) if meta else "",
            "files": meta.file_count if meta else 0,
            "kind": meta.kind if meta else "",
            "private": bool(meta.private) if meta else True,
            "hash": meta.info_hash if meta else "",
            "status": status,
            "warning": warning,
            "manual": manual,
            "seed": item.seed_note or "",
            "client_data_dir": item.client_data_dir,
            "nfo_source": next(iter(self._nfo_video_paths(item)), ""),
            "existing_nfo": getattr(item, "existing_nfo_info", {}),
            "editable": meta is not None,
            "category_error": bool(item.category_error),
            "missing_audio": missing_audio,
            "missing_technical": [group.label for group in self._missing_technical_groups(item)] if guided else [],
            "video": bool(meta and core.pack_videos(meta)),
            "suggested": suggested,
            "tmdb_note": item.tmdb_note or "",
            "tmdb_id": item.extra.get("tmdb_id") or "",
            "tmdb_type": item.extra.get("tmdb_type") or ("tv" if item.category_slug == "series" else "movie"),
            "season": self._guided_season(item) if guided else None,
            "existing_versions": versions,
            "place": self._place_attributes(item),
            "place_taken": conflict,
        }

    @Slot(int, result=str)
    def detail(self, item_id: int) -> str:
        item = self.items.get(item_id)
        if item is None:
            return "{}"
        meta = item.meta
        lines: list[str] = []
        if meta is not None:
            lines.append(f"{core.human_size(meta.size)} · {meta.file_count} fichier(s) · {meta.kind}")
            lines.append(f"{meta.piece_count} pièce(s) de {core.human_size(meta.piece_length)}")
            lines.append(f"NFO : {item.nfo.name}" if item.nfo else "NFO : aucun")
            lines.append(f"Captures : {', '.join(p.name for p in item.screenshots)}" if item.screenshots else "Captures : aucune")
            if item.tmdb_note:
                lines.append(item.tmdb_note)
            if item.seed_note:
                lines.append(f"Seed : {item.seed_note}")
            if item.attribute_labels:
                lines.append("Attributs : " + ", ".join(item.attribute_labels))
            if meta.announce:
                # La clé personnelle (passkey) de l'annonce n'est jamais affichée.
                lines.append(f"Annonce : {core.mask_announce(meta.announce)}")
        if not item.description and item.extra.get("tmdb_lookup"):
            description = "(remplie par le site à partir de la fiche TMDB)"
        else:
            description = item.description or "(aucune description)"
        return json.dumps({
            "row": self._row(item_id),
            "lines": lines,
            "path": self._display_path(item.path),
            "description": description,
            "info_hash": meta.info_hash if meta else "",
            "error": re.sub(r"\s*\(double-cliquez[^)]*\)", " : à choisir avec « Corriger »", item.error or ""),
        }, ensure_ascii=False)

    # ------------------------------------------------------------- correction

    @Slot(int, result=str)
    def editor(self, item_id: int) -> str:
        item = self.items.get(item_id)
        if item is None or item.meta is None:
            return json.dumps({"error": "Ce fichier n'est pas un .torrent valide."}, ensure_ascii=False)
        categories = []
        for c in sorted(self.catalog.categories.values(), key=lambda c: (c.name or c.slug or "").casefold()):
            if not c.slug or not c.can_upload:
                continue
            categories.append({
                "id": c.id, "slug": c.slug, "label": f"{c.name} ({c.slug})" if c.name else c.slug,
                "groups": [{
                    "slug": g.slug, "label": g.label, "required": bool(g.required), "multiple": bool(g.multiple),
                    "values": [{"id": vid, "slug": slug, "name": name} for vid, (slug, name) in g.values.items()],
                } for g in c.groups],
            })
        return json.dumps({
            "id": item_id,
            "file": item.path.name,
            "title": item.title,
            "category_id": item.category_id,
            "chosen": list(item.attribute_ids),
            "tmdb_query": core._tmdb_release(item).query,
            "description": item.description,
            "categories": categories,
            "connected": self.connected,
            "has_manual": item.meta.info_hash in self.manual,
            "tmdb_id": item.extra.get("tmdb_id") or "",
            "season": self._guided_season(item),
            "min_description": core.DESCRIPTION_MIN_LENGTH,
        }, ensure_ascii=False)

    @Slot(int, str, result=str)
    def applyEdit(self, item_id: int, payload_json: str) -> str:  # noqa: N802
        item = self.items.get(item_id)
        if item is None or item.meta is None or self.scanning or self.publishing:
            return "Correction impossible pour le moment."
        try:
            payload = json.loads(payload_json)
        except ValueError:
            return "Données invalides."
        override: dict[str, str] = dict(self.manual.get(item.meta.info_hash, {})) if self.scan_options.get("guided") else {}
        title = str(payload.get("title") or "").strip()
        if title and title != item.title:
            override["title"] = title
        category = str(payload.get("category") or "")
        if category:
            override["category"] = category
        if "tmdb_id" in payload:
            tmdb_id = str(payload.get("tmdb_id") or "").strip()
            if tmdb_id:
                if category not in {"films", "series"} or not re.fullmatch(r"[1-9][0-9]{0,9}", tmdb_id):
                    return "Saisissez l’identifiant numérique d’une fiche TMDB dans la catégorie Films ou Séries."
                override["tmdb_id"] = tmdb_id
                override["tmdb_type"] = "tv" if category == "series" else "movie"
        tokens = [str(t) for t in payload.get("tokens") or []]
        if tokens:
            override["attributes"] = ",".join(tokens)
        description = str(payload.get("description") or "").strip()
        if description and description != (item.description or "").strip():
            if len(description) < core.DESCRIPTION_MIN_LENGTH:
                return f"Description trop courte : au moins {core.DESCRIPTION_MIN_LENGTH} caractères."
            override["description"] = description
        rule_text = str(payload.get("rule") or "").strip()
        season = self._guided_season(item) if payload.get("share_season") is True else None
        self._apply_manual(item_id, override, rule_text, tokens)
        if season:
            self._share_guided_season(item_id, season, override, tokens)
        return self.items[item_id].category_error or ""

    def _share_guided_season(self, item_id: int, season: tuple[str, int], override: dict, tokens: list[str]) -> None:
        audio = [token for token in tokens if token.startswith("langue-audio:")]
        for other_id in self.order:
            other = self.items[other_id]
            if other_id == item_id or self._guided_season(other) != season or getattr(other, "_desktop_result", None):
                continue
            row = self._row(other_id)
            shared = dict(self.manual.get(other.meta.info_hash, {}))
            if audio and row["missing_audio"]:
                shared["attributes"] = ",".join([*self._attribute_tokens(other), *audio])
            if override.get("tmdb_id") and not other.extra.get("tmdb_id"):
                shared.update(tmdb_id=override["tmdb_id"], tmdb_type="tv")
            if shared != self.manual.get(other.meta.info_hash, {}):
                self._apply_manual(other_id, shared, "", [])

    @Slot(int)
    def resetEdit(self, item_id: int) -> None:  # noqa: N802
        item = self.items.get(item_id)
        if item is None or item.meta is None:
            return
        self.manual.pop(item.meta.info_hash, None)
        self._apply_manual(item_id, {}, "", [])
        self.manual.pop(item.meta.info_hash, None)
        self.save_prefs()
        self.emit("row_updated", row=self._row(item_id))

    def _apply_manual(self, item_id: int, override: dict, rule_text: str, rule_values: list[str]) -> None:
        item = self.items[item_id]
        assert item.meta is not None
        self.manual[item.meta.info_hash] = override
        if rule_text and rule_values:
            pattern = "(?i)" + re.escape(rule_text)
            learned = self.prefs.setdefault("attribute_rules", [])
            for value in rule_values:
                rule = {"pattern": pattern, "attribute": value}
                if rule not in learned:
                    learned.append(rule)
                    self.config.attribute_rules.insert(0, dict(rule))
            self.log(f"Règle mémorisée : titres contenant « {rule_text} » → {', '.join(rule_values)}", "ok")
        self.save_prefs()
        folder = self.folder or item.path.parent
        try:
            relative = item.path.relative_to(folder)
        except ValueError:
            relative = item.path
        base: dict = {}
        csv_text = str(self.prefs.get("csv") or "").strip()
        if csv_text:
            try:
                base = core.load_csv_overrides(Path(csv_text))
            except (SystemExit, OSError, UnicodeDecodeError):
                base = {}
        merged = dict(base)
        merged[relative.as_posix()] = {**(core.find_override(relative, base) or {}), **override}
        new = core.build_preview(self.config, item.path, relative, merged, None, self.catalog,
                                 origin_path=item.origin_path)
        core.apply_site_tmdb(new, self.config)
        same_category = new.category_slug == item.category_slug
        tmdb_id = new.extra.get("tmdb_id")
        previous_id = item.extra.get("tmdb_id")
        if same_category and not tmdb_id and override:
            for key in ("tmdb_id", "tmdb_type", "tmdb_lookup", "imdb_id", "tvdb_id", "_fallback_description"):
                if key in item.extra:
                    new.extra[key] = item.extra[key]
            new.tmdb_note = item.tmdb_note
            new.tmdb_genres = item.tmdb_genres
            if not override.get("description") and item.extra.get("tmdb_lookup"):
                new.description = item.description
        if tmdb_id and new.category_slug in {"films", "series"}:
            new.extra["tmdb_lookup"] = True
            new.tmdb_note = f"TMDB : fiche nº {tmdb_id} sélectionnée"
        same_identity = same_category and str(new.extra.get("tmdb_id") or "") == str(previous_id or "")
        new.existing_versions = getattr(item, "existing_versions", None) if same_identity else None
        new.client_data_dir = item.client_data_dir
        new.technical_report = item.technical_report
        if new.technical_report:
            core.validate_preview_category(new, self.config, merged[relative.as_posix()], None, self.catalog)
        new.existing_nfo_info = getattr(item, "existing_nfo_info", {})
        if item.error and item.error.startswith("pas en seed") and not new.error:
            new.error = item.error
        if item.seed_note and not new.error:
            new.seed_note = item.seed_note
        self.items[item_id] = new
        if new.existing_versions is None and tmdb_id and self.connected:
            new._checking_place = True
            config = replace(self.config, timeout_seconds=5)
            kind = new.extra.get("tmdb_type") or ("tv" if new.category_slug == "series" else "movie")

            def lookup_versions() -> None:
                versions = core.existing_versions(config, tmdb_id, kind)
                self.queue.put(("guided_versions", (item_id, new, versions)))

            threading.Thread(target=lookup_versions, daemon=True).start()
        self.log(f"Corrigé : {item.path.name}" + (f" — {new.error}" if new.error else ""), "ok" if not new.error else "warn")
        self.emit("row_updated", row=self._row(item_id))
        self._refresh()

    # ------------------------------------------------------------- publication

    def _sendable(self, item: core.PreviewItem) -> bool:
        return item.meta is not None and item.error is None and item.category_id is not None

    def _refresh(self) -> None:
        sendable = sum(1 for i in self.order if self._sendable(self.items[i]))
        errors = sum(1 for i in self.order if not self._sendable(self.items[i]))
        already = []
        already_published = []
        if self.scan_options.get("guided") and self.order and not self.scanning and not self.publishing:
            try:
                uploads = core.load_state(self.state_path)["uploads"]
                already = [i for i in self.order if self.items[i].meta and self.items[i].meta.info_hash in uploads]
                already_published = [i for i in already if uploads[self.items[i].meta.info_hash].get("status") in {"active", "pending"}]
            except SystemExit:
                pass  # publishStart displays the state-file error.
        self.emit(
            "status", connected=self.connected, scanning=self.scanning, publishing=self.publishing,
            creating=self.creating, tool=self.tool_busy, sendable=sendable, errors=errors, total=len(self.order),
            can_publish=self.connected and not self.scanning and not self.publishing and not self.upload_blocked and sendable > 0,
            blocked=self.upload_blocked or "", already=already, already_published=already_published,
        )

    @Slot(result=str)
    def publishPrepare(self) -> str:  # noqa: N802
        if not self.connected:
            return json.dumps({"error": "Connectez-vous pour publier."}, ensure_ascii=False)
        if self.upload_blocked:
            return json.dumps({"error": self.upload_blocked}, ensure_ascii=False)
        if self.config.require_seed_verification and not self.seeding.enabled:
            return json.dumps({"error": "Indiquez le dossier des données et activez leur vérification avant publication."}, ensure_ascii=False)
        try:
            state = core.load_state(self.state_path)
        except SystemExit as exc:
            return json.dumps({"error": f"État de reprise illisible : {exc}"}, ensure_ascii=False)
        uploads = state["uploads"]
        candidates = [i for i in self.order if self._sendable(self.items[i])]
        already = [i for i in candidates if self.items[i].meta.info_hash in uploads]  # type: ignore[union-attr]
        to_send = [i for i in candidates if self.items[i].meta.info_hash not in uploads]  # type: ignore[union-attr]
        return json.dumps({
            "to_send": len(to_send),
            "drafts": [self._publish_draft(i) for i in to_send],
            "description_max": core.DESCRIPTION_MAX_LENGTH,
            "already": len(already),
            "blocked": len(self.order) - len(candidates),
            "site": self.config.base_url,
            "username": self.username,
            "seed_checked": bool(self.seeding.enabled),
            "tmdb_site": self.config.tmdb_mode == "site",
            "minutes": round(len(to_send) * max(self.config.delay_seconds, 0) / 60),
        }, ensure_ascii=False)

    @Slot(result=str)
    def publicationRequests(self) -> str:  # noqa: N802
        if not self.connected:
            return "[]"
        return json.dumps(core.open_content_requests(replace(self.config, timeout_seconds=2)), ensure_ascii=False)

    @Slot(int, int, str)
    def searchGuideTmdb(self, request_id: int, item_id: int, title: str) -> None:  # noqa: N802
        from urllib.parse import urlencode

        item = self.items.get(item_id)
        if not item or item.category_slug not in {"films", "series"} or not title.strip():
            self.emit("content_result", request_id=request_id, data={"error": "Saisis un titre de film ou de série."})
            return
        kind = "tv" if item.category_slug == "series" else "movie"
        if not self.connected or not self.config.token:
            self.emit("content_result", request_id=request_id, data={"error": "Connecte-toi à Veldra pour rechercher une fiche."})
            return
        config = replace(self.config, timeout_seconds=8)
        query = urlencode({"q": title.strip()[:255], "tmdb_type": kind})

        def search() -> None:
            try:
                response = core.api_get_json(config, f"/api/v1/tmdb/recherche?{query}")
                rows = response.get("results") if isinstance(response, dict) else None
                if not isinstance(rows, list):
                    raise ValueError("Résultats absents")
                data = {"results": [row for row in rows[:20] if isinstance(row, dict)
                                    and type(row.get("id")) is int and row["id"] > 0
                                    and isinstance(row.get("title"), str)]}
            except (SystemExit, OSError, ValueError):
                data = {"error": "La recherche TMDB via Veldra est indisponible. Tu peux toujours saisir un lien ou un identifiant."}
            self.queue.put(("content_result", (request_id, data)))

        threading.Thread(target=search, daemon=True).start()

    def _place_attributes(self, item):
        prepared = {}
        for token in self._attribute_tokens(item):
            group, separator, value = token.partition(":")
            if separator and group in core.VERSION_GROUPS:
                prepared.setdefault(group, []).append(value)
        return prepared

    def _place_versions(self, item, title=None):
        versions = getattr(item, "existing_versions", None)
        if versions is None:
            return None
        category = self.catalog.categories.get(item.category_id)
        values = {group.slug: {str(key): value[0] for key, value in group.values.items()}
                  for group in (category.groups if category else []) if group.slug in core.VERSION_GROUPS}
        kind = item.extra.get("tmdb_type") or ("tv" if item.category_slug == "series" else "movie")
        versions = [version for version in versions if
                    core.same_place_scope(kind, title or item.title, str(version.get("title") or ""))]
        return [{**version, "attributes": {
            group: [values.get(group, {}).get(str(value), str(value)) for value in selected]
            for group, selected in version["attributes"].items() if isinstance(selected, list)
        }} if isinstance(version.get("attributes"), dict) else version for version in versions]

    def _place_conflict(self, item, title, versions=None):
        if not item.extra.get("tmdb_id"):
            return None
        kind = item.extra.get("tmdb_type") or ("tv" if item.category_slug == "series" else "movie")
        prepared = self._place_attributes(item)
        return next((version for version in (versions if versions is not None else self._place_versions(item, title)) or []
                     if core.matching_version(prepared, version, kind, title)), None)

    @staticmethod
    def _place_message(version):
        return f"Place prise : {version.get('title', '')} (fiche n° {version.get('id', '?')})"

    def _publish_draft(self, item_id: int) -> dict:
        item = self.items[item_id]
        suggested = core.suggest_veldra_title(item)[:255]
        default = item.title
        if item.meta and default in (item.meta.name, item.path.stem):
            default = suggested or default
        versions = self._place_versions(item, default)
        description = item.description
        report_inserted = False
        report_warning = ""
        if item.nfo is not None or item.technical_report:
            result = {"report": item.technical_report} if item.technical_report else self._technical_report(item, item.nfo)
            report = result.get("report", "")
            if report:
                heading = "## Données techniques"
                block = report if report.startswith(heading) else heading + "\n" + report
                intro = description.strip() or item.extra.get("_fallback_description", "")
                proposed = intro if block in intro else "\n\n".join(filter(None, (intro, block)))
                if len(proposed.encode("utf-16-le")) // 2 <= core.DESCRIPTION_MAX_LENGTH:
                    description = proposed
                    report_inserted = True
                else:
                    report_warning = "Le rapport détecté dépasse la longueur disponible dans cette description."
            else:
                report_warning = result.get("error", "")
        return {
            "id": item_id, "file": item.path.name, "title": default, "original_title": item.title, "suggested": suggested,
            "category": item.category_slug, "tmdb_id": item.extra.get("tmdb_id"),
            "tmdb_type": item.extra.get("tmdb_type") or ("tv" if item.category_slug == "series" else "movie"),
            "existing_versions": versions,
            "place": self._place_attributes(item),
            "place_taken": self._place_conflict(item, default, versions),
            "description": description, "description_note": item.extra.get("_description_note", ""),
            "has_nfo": item.nfo is not None,
            "report_inserted": report_inserted, "report_warning": report_warning,
        }

    @Slot(int, result=str)
    def publishTechnicalReport(self, item_id: int) -> str:  # noqa: N802
        item = self.items.get(item_id)
        if item is None or not self._sendable(item):
            return json.dumps({"error": "Ce torrent ne fait plus partie de l’aperçu."})
        path = item.nfo
        if path is None:
            chosen = self._pick_path("open", "Ouvrir un rapport technique", filters="Rapports techniques (*.nfo *.txt)")
            if not chosen:
                return "{}"
            path = Path(chosen)
        return json.dumps(self._technical_report(item, path), ensure_ascii=False)

    @Slot(int, int)
    def generateTechnicalReport(self, request_id: int, item_id: int) -> None:  # noqa: N802
        item = self.items.get(item_id)
        if item is None or item.meta is None or not item.client_data_dir:
            self.emit("content_result", request_id=request_id, data={"error": "Renseignez le dossier des données puis relancez l’analyse."})
            return
        if not self.directory_slots.acquire(blocking=False):
            self.emit("content_result", request_id=request_id, data={"error": "Attendez la fin des lectures en cours."})
            return

        def worker():
            try:
                meta = item.meta
                candidates = set(core.pack_videos(meta))
                videos = [(parts, size) for parts, size in meta.files if parts in candidates]
                if not videos:
                    raise ValueError("Aucune vidéo exploitable dans ce torrent.")
                by_container = {}
                for parts, size in videos:
                    extension = Path(parts[-1]).suffix.upper().lstrip(".")
                    by_container.setdefault(extension, []).append((parts, size))
                reports = []
                for extension, entries in sorted(by_container.items()):
                    ordered = sorted(entries)
                    largest = max(ordered, key=lambda video: video[1])
                    sample_indices = (0, len(ordered) - 1) if item.meta.multi_file else ()
                    selected = list(dict.fromkeys([largest, *(ordered[i] for i in sample_indices)]))
                    samples = []
                    signatures = []
                    for parts, size in selected:
                        try:
                            segments = (meta.root_name, *parts) if meta.multi_file else (meta.root_name,)
                            remote = outils.remote_path(item.client_data_dir)
                            if remote is not None:
                                with self.seedbox.lock:
                                    session = self.seedbox.require()
                                    path = session.checked_path(session.directory(remote), segments, expected_size=size)
                                source = outils.PREFIX + path
                            else:
                                root = Path(item.client_data_dir).resolve()
                                path = root.joinpath(*segments).resolve()
                                if not path.is_relative_to(root) or not path.is_file() or path.stat().st_size != size:
                                    raise ValueError("La vidéo ne correspond pas au torrent.")
                                source = str(path)
                            result = outils.media_report(base_dir(), source, self.seedbox)
                            sample = str(result["description"]).strip()
                            if not sample:
                                raise ValueError("Rapport technique vide.")
                            signatures.append((result.get("detected"), result.get("audioTracks")))
                        except (OSError, ValueError, EOFError):
                            if len(videos) == 1:
                                raise
                            sample = f"Fichier : {parts[-1]} — analyse indisponible."
                        samples.append(sample)
                    if len(videos) > 1:
                        heading = f"### {extension} — {len(entries)} vidéo(s), {len(signatures)} analysée(s)"
                        if any(signature != signatures[0] for signature in signatures[1:]):
                            heading += "\nDes différences ont été détectées entre les fichiers analysés."
                        reports.append(heading + "\n" + "\n\n".join(samples))
                    else:
                        reports.extend(samples)
                report = "\n\n".join(reports)
                if not report or len(report.encode("utf-8")) > core.MAX_NFO_BYTES:
                    raise ValueError("Rapport technique vide ou trop volumineux.")
                data = {"report": self._label_pack_containers(item, report)}
            except (OSError, ValueError, EOFError) as exc:
                data = {"error": str(exc)}
            except Exception:
                data = {"error": "Impossible d’analyser la vidéo."}
            finally:
                self.directory_slots.release()
            self.queue.put(("content_result", (request_id, data)))

        threading.Thread(target=worker, daemon=True).start()

    @staticmethod
    def _label_pack_containers(item: core.PreviewItem, report: str) -> str:
        meta = item.meta
        if meta is None or not meta.multi_file:
            return report
        videos = core.pack_videos(meta)
        if len(videos) < 2:
            return report
        counts: dict[str, int] = {}
        for parts in videos:
            extension = Path(parts[-1]).suffix[1:].upper()
            counts[extension] = counts.get(extension, 0) + 1
        containers = [f"{extension} ({count})" for extension, count in sorted(counts.items())]
        label = "Conteneurs du pack (d’après les extensions) : "
        if any(line.startswith(label) for line in report.splitlines()):
            return report
        report = re.sub(r"(?m)^Conteneur([ \t]*:)", r"Conteneur du fichier analysé\1", report)
        inventory = label + ", ".join(containers)
        heading = "## Données techniques\n"
        if report.startswith(heading):
            return heading + inventory + "\n" + report[len(heading):]
        return inventory + "\n" + report

    @staticmethod
    def _technical_report(item: core.PreviewItem, path: Path) -> dict[str, str]:
        try:
            data = core.read_regular_file(path, core.MAX_NFO_BYTES)
            try:
                report = data.decode("utf-8-sig").strip()
            except UnicodeDecodeError:
                report = data.decode("cp437").strip()
        except (OSError, ValueError):
            return {"error": "Impossible de lire ce rapport technique."}
        if not report:
            return {"error": "Le rapport technique est vide."}
        source = next((label.removeprefix("Source : ") for label in item.attribute_labels
                       if label.startswith("Source : ")), "")
        source = re.sub(r" \(auto[^)]*\)$", "", source)
        if source:
            report = re.sub(r"(?m)^(Source[ \t]*:[ \t]*)à renseigner[ \t]*(?=\r?$)",
                            lambda match: match[1] + source, report)
        return {"report": Backend._label_pack_containers(item, report), "intro": item.extra.get("_fallback_description", "")}

    @Slot(str, result=str)
    def publishStart(self, drafts_json: str) -> str:  # noqa: N802
        return self._publish_start(drafts_json)

    @Slot(str, result=str)
    def publishGuided(self, selection_json: str) -> str:  # noqa: N802
        return self._publish_start(selection_json, guided=True)

    @Slot(int, int, result=str)
    def retryPublicationRequest(self, item_id: int, request_id: int) -> str:  # noqa: N802
        item = self.items.get(item_id)
        if not item or not getattr(item, "_request_closed", False):
            return "Ce dépôt ne peut plus être repris."
        return self._publish_start(json.dumps({item_id: {
            "title": item.title, "description": item.description, "request_id": request_id,
            "generated_report": item.extra.get("_generated_nfo", ""),
            "force_pending": item.extra.get("_force_pending", False),
        }}), guided=getattr(item, "_request_guided", False), retry=True)

    def _publish_start(self, drafts_json: str, guided: bool = False, retry: bool = False) -> str:
        if not self.connected or self.publishing or self.scanning or self.creating or self.tool_busy or self.upload_blocked:
            return "La publication est indisponible pour le moment."
        if self.config.require_seed_verification and not self.seeding.enabled:
            return "Indiquez le dossier des données et activez leur vérification avant publication."
        try:
            state = core.load_state(self.state_path)
        except SystemExit as exc:
            return f"État de reprise illisible : {exc}"
        uploads = state["uploads"]
        to_send = [i for i in self.order if self._sendable(self.items[i])
                   and self.items[i].meta.info_hash not in uploads]  # type: ignore[union-attr]
        try:
            drafts = json.loads(drafts_json)
        except ValueError:
            return "Aperçu de publication invalide."
        if guided or retry:
            # Les entrées choisies doivent toujours être publiables au moment du clic.
            if not isinstance(drafts, dict) or not set(drafts).issubset({str(i) for i in to_send}):
                return "La liste des torrents a changé. Vérifiez la sélection."
            to_send = [i for i in to_send if str(i) in drafts]
            if guided and not retry:
                drafts = {
                    str(i): {
                        "title": drafts[str(i)].get("title") if isinstance(drafts[str(i)], dict) else drafts[str(i)],
                        "request_id": drafts[str(i)].get("request_id") if isinstance(drafts[str(i)], dict) else None,
                        "description": self.items[i].description, "force_pending": True,
                    } for i in to_send
                }
        if not guided and not retry and isinstance(drafts, dict):
            to_send = [i for i in to_send if str(i) in drafts or not self._publish_draft(i)["place_taken"]]
        if not to_send:
            return "Aucun fichier valide à publier."
        if not isinstance(drafts, dict) or set(drafts) != {str(i) for i in to_send}:
            return "La liste des torrents a changé. Fermez cet aperçu et ouvrez-le à nouveau."
        validated = {}
        for i in to_send:
            draft = drafts[str(i)]
            if not isinstance(draft, dict):
                return "Aperçu de publication invalide."
            request_id = draft.get("request_id")
            if request_id is not None and (type(request_id) is not int or request_id < 0):
                return "Demande de contenu invalide."
            title = draft.get("title")
            description = draft.get("description")
            item = self.items[i]
            if not isinstance(title, str) or not 1 <= len(title.strip()) <= 255 or any(ord(char) < 32 for char in title):
                return f"Titre invalide pour {item.path.name}. Saisissez entre 1 et 255 caractères sur une ligne."
            if getattr(item, "_checking_place", False):
                return "Vérification de la place en cours. Réessayez après sa fin."
            if conflict := self._place_conflict(item, title.strip()):
                return self._place_message(conflict)
            if not isinstance(description, str):
                return "Description invalide."
            description = description.strip()
            if description != item.description.strip() and (
                (description and not core.DESCRIPTION_MIN_LENGTH <= len(description) <= core.DESCRIPTION_MAX_LENGTH)
                or (not description and not item.extra.get("tmdb_lookup"))
            ):
                return f"Description invalide pour {item.path.name}. Vérifiez sa longueur."
            generated = draft.get("generated_report", "")
            if not isinstance(generated, str) or len(generated.encode("utf-8", "replace")) > core.MAX_NFO_BYTES:
                return "Rapport technique invalide."
            note = draft.get("description_note", item.extra.get("_description_note", ""))
            if not isinstance(note, str):
                return "Complément de description invalide."
            note = note.strip()
            base_description = description or item.extra.get("_fallback_description", "")
            if note and len(core.append_description_note(base_description, note)) > core.DESCRIPTION_MAX_LENGTH:
                return f"Description et complément trop longs pour {item.path.name}."
            validated[i] = (title.strip(), description, generated, note)
        for i, (title, description, generated, note) in validated.items():
            item = self.items[i]
            item.extra["_generated_nfo"] = generated
            item.extra["_description_note"] = note
            item.extra["_force_pending"] = drafts[str(i)].get("force_pending") is True
            item.extra.pop("request_id", None)
            if request_id := drafts[str(i)].get("request_id"):
                item.extra["request_id"] = request_id
            item._request_closed = False
            if title != item.title or description != item.description:
                item.title = title
                item.description = description
                self.emit("row_updated", row=self._row(i))
        report_path = base_dir() / f"upload-report-{datetime.now():%Y%m%d-%H%M%S}.csv"
        self.publishing = True
        self.guided_publication = guided
        self.stop_requested.clear()
        self._refresh()
        self.log(f"Publication de {len(to_send)} fichier(s)… rapport : {report_path}")
        self.emit("publish_started", total=len(to_send))
        threading.Thread(target=self._publish_worker, args=(to_send, state, report_path), daemon=True).start()
        return ""

    @Slot()
    def publishStop(self) -> None:  # noqa: N802
        if self.publishing:
            self.stop_requested.set()
            self.log("Arrêt demandé : le fichier en cours se termine, puis la publication s'arrête.", "warn")

    def _publish_worker(self, ids: list[int], state: dict, report_path: Path) -> None:
        counters: dict[str, int] = {}
        published: list = []
        submitted_ids: list[int] = []
        own_duplicates: list[str] = []
        report = core.Report(report_path)
        try:
            for index, item_id in enumerate(ids, start=1):
                if self.stop_requested.is_set():
                    break
                item = self.items[item_id]
                self.queue.put(("publish_progress", (index, len(ids), item.path.name)))
                seeding = self.seeding
                if self.guided_publication and item.client_data_dir:
                    remote = outils.remote_path(item.client_data_dir)
                    seeding = replace(seeding, data_dir=None if remote else Path(item.client_data_dir),
                                      remote_verify=self.seedbox.verifier(remote, self.stop_requested.is_set) if remote else None)
                core.apply_seed_check(item, seeding)
                if item.error:
                    self.queue.put(("log", (f"{item.path.name} : {item.error}", "warn")))
                    self.queue.put(("row_updated_seed", item_id))
                    counters["failed"] = counters.get("failed", 0) + 1
                    report.add(file=item.path, info_hash=item.meta.info_hash, title=item.title,
                               category=item.category_slug, status="failed", message=item.error)
                    continue
                check_tmdb = self.guided_publication and item.extra.get("tmdb_lookup")
                result = core.send_item(self.config, item, state["uploads"], state, self.state_path)
                if check_tmdb and result.counter in ("sent", "pending"):
                    response_tmdb = (result.response or {}).get("tmdb") or {}
                    summary = core._tmdb_summary(response_tmdb).strip(" —") if isinstance(response_tmdb, dict) else ""
                    if summary and summary not in result.message:
                        result.message = " — ".join(filter(None, (result.message, summary)))
                    elif not summary and "TMDB :" not in result.message:
                        note = "TMDB : aucun statut renvoyé pour le dépôt accepté."
                        result.message = " ".join(filter(None, (result.message, note)))
                        result.label += " — " + note
                counters[result.counter] = counters.get(result.counter, 0) + 1
                if result.counter == "own_duplicate":
                    own_duplicates.append(result.label)
                if result.counter in ("sent", "pending"):
                    submitted_ids.append(item_id)
                if result.counter in ("sent", "pending") and result.torrent_id not in (None, ""):
                    if self.config.seeders_check_after_upload:
                        published.append(result.torrent_id)
                meta = item.meta
                report.add(file=item.path, info_hash=meta.info_hash if meta else "", title=item.title,
                           category=item.category_slug, status=result.report_status,
                           http_status=result.http_status, id=result.torrent_id, message=result.message[:300])
                self.queue.put(("published", (item_id, result)))
                if len(published) == 3:
                    self.queue.put(("tracker_seed", core.check_account_seed_batch(self.config, published)))
                    published.clear()
                if result.fatal:
                    self.queue.put(("publish_blocked", result.message))
                    self.stop_requested.set()
                    break
                if result.paused and index < len(ids):
                    deadline = time.monotonic() + self.config.delay_seconds
                    while time.monotonic() < deadline and not self.stop_requested.is_set():
                        time.sleep(0.2)
            if published and self.config.seeders_check_after_upload and not self.stop_requested.is_set():
                self.queue.put(("tracker_seed", core.check_account_seed_batch(self.config, published)))
        except Exception as exc:  # noqa: BLE001
            self.queue.put(("info", f"Erreur pendant la publication : {exc.__class__.__name__} : {exc}"))
        finally:
            report.close()
            self.queue.put(("publish_done", (counters, report_path, self.stop_requested.is_set(), submitted_ids, own_duplicates)))

    # -------------------------------------------------------------- export CSV

    @Slot()
    def exportCsv(self) -> None:  # noqa: N802
        if not self.order:
            self.emit("alert", title="Rien à exporter", message="Lancez d'abord une analyse.")
            return
        suggested = str(Path.home() / f"apercu-veldra-{datetime.now():%Y%m%d-%H%M%S}.csv")
        chosen = self._pick_path("save", "Exporter l'aperçu en CSV", suggested, "CSV (*.csv)")
        if not chosen:
            return
        try:
            with open(chosen, "w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(["file", "status", "title", "category", "description", "size_bytes", "files",
                                 "private", "info_hash", "error", "attributes"])
                for item_id in self.order:
                    item = self.items[item_id]
                    meta = item.meta
                    try:
                        relative = item.path.relative_to(self.folder) if self.folder else item.path
                    except ValueError:
                        relative = item.path
                    status = "invalid" if item.invalid_format else ("erreur" if item.error or meta is None else "valide")
                    writer.writerow(core.csv_safe_row([
                        relative.as_posix(), status, item.title, item.category_slug, item.description,
                        meta.size if meta else "", meta.file_count if meta else "",
                        "oui" if meta and meta.private else "non", meta.info_hash if meta else "",
                        item.error or "", ",".join(self._attribute_tokens(item)),
                    ]))
        except OSError as exc:
            self.emit("alert", title="Export impossible", message=str(exc))
            return
        self.log(f"CSV exporté : {chosen}", "ok")
        self.toast("CSV exporté.", "ok")

    def _attribute_tokens(self, item: core.PreviewItem) -> list[str]:
        category = self.catalog.categories.get(item.category_id) if item.category_id is not None else None
        tokens: list[str] = []
        for value_id in item.attribute_ids:
            for group in (category.groups if category else []):
                if value_id in group.values:
                    tokens.append(f"{group.slug}:{group.values[value_id][0]}")
                    break
            else:
                tokens.append(str(value_id))
        return tokens

    # --------------------------------------------------------- création .torrent

    @Slot(str)
    def createStart(self, options_json: str) -> None:  # noqa: N802
        # Ces refus étaient muets : la création semblait sans effet.
        if self.creating:
            self.toast("Une création est déjà en cours : attendez sa fin ou annulez-la.", "warn")
            return
        if self.publishing:
            self.toast("Publication en cours : attendez sa fin avant de créer un torrent.", "warn")
            return
        try:
            options = json.loads(options_json)
        except ValueError:
            self.toast("Demande de création illisible. Rouvrez la fenêtre de création.", "warn")
            return
        if self.tool_busy or self.scanning:
            self.toast("Une opération est déjà en cours : attendez sa fin.", "warn")
            return
        if outils.is_remote(str(options.get("source") or "")) or outils.is_remote(str(options.get("output") or "")):
            announce = str(options.get("announce") or "").strip()
            if not announce and self.account and self.account.announce_urls:
                announce = self.account.announce_urls[0]
            if not announce:
                self.emit("alert", title="Adresse d'annonce", message="Connectez-vous à Veldra (ou collez votre adresse d'annonce) pour créer un torrent privé sur la seedbox.")
                return
            self._remote_create(options, announce)
            return
        source = Path(str(options.get("source") or "").strip())
        output_text = str(options.get("output") or "").strip()
        if not str(source) or not source.exists():
            self.emit("alert", title="Contenu introuvable", message=str(source))
            return
        if not output_text:
            self.emit("alert", title="Dossier manquant", message="Choisissez où enregistrer les .torrent.")
            return
        output = Path(output_text)
        library_root = None
        if options.get("method") == "audiobooks":
            try:
                sources = creator.audiobook_folders(source)
            except (creator.CreateError, OSError) as exc:
                self.emit("alert", title="Livres audio", message=str(exc))
                return
            library_root = source
        elif options.get("each"):
            if not source.is_dir():
                self.emit("alert", title="Dossier attendu", message="Cette option demande un dossier.")
                return
            try:
                guided = isinstance(options.get("guided_scan"), dict)
                sources = sorted(p for p in source.iterdir() if not p.is_symlink() and (
                    self._guided_create_entry(p.name) if guided else
                    not p.name.startswith(".") and not p.name.lower().endswith((".torrent", ".torrent.tmp", ".nfo"))
                ))
            except OSError as exc:
                self.emit("alert", title="Dossier inaccessible", message=str(exc))
                return
            if not sources:
                self.emit("alert", title="Dossier vide", message="Aucun contenu à partager dans ce dossier.")
                return
        else:
            sources = [source]
        announce = self.account.announce_urls[0] if self.account and self.account.announce_urls else ""
        if not announce and not options.get("without_announce"):
            self.emit("create_needs_confirm")
            return
        self.creating = True
        self.create_cancel.clear()
        self._refresh()
        self.emit("create_started", count=len(sources))
        threading.Thread(
            target=self._create_worker, args=(sources, output, bool(options.get("private", True)), announce, library_root),
            daemon=True,
        ).start()

    @Slot()
    def createCancel(self) -> None:  # noqa: N802
        if self.creating:
            self.create_cancel.set()
            self.emit("create_cancelling")

    def _create_worker(self, sources: list[Path], output: Path, private: bool, announce: str, library_root=None) -> None:
        made, errors = [], []
        last = [0.0]
        for index, source in enumerate(sources, start=1):
            if self.create_cancel.is_set():
                break

            def progress(done: int, total: int, index=index, name=source.name) -> None:
                now = time.monotonic()
                if now - last[0] > 0.2 or done == total:
                    last[0] = now
                    self.queue.put(("create_progress", (index, len(sources), name, done, total)))

            try:
                created = creator.create_torrent(source, output, announce, private=private,
                                                 progress=progress, cancelled=self.create_cancel.is_set, library_root=library_root)
                made.append(created)
            except (creator.CreateError, OSError) as exc:
                if not self.create_cancel.is_set():
                    errors.append(f"{source.name} : {exc}")
        self.queue.put(("create_done", (made, errors, output, sources, library_root)))

    # ------------------------------------------------------------ mises à jour

    @Slot(bool)
    def checkUpdate(self, manual: bool) -> None:  # noqa: N802
        if self.updating:
            return
        threading.Thread(target=self._check_update_worker, args=(manual,), daemon=True).start()

    def _check_update_worker(self, manual: bool) -> None:
        try:
            release = updater.check_for_update(core.__version__)
        except Exception as exc:  # noqa: BLE001
            if manual:
                message = str(exc) if isinstance(exc, updater.UpdateError) else exc.__class__.__name__
                self.queue.put(("update_error", f"Vérification impossible : {message}"))
            return
        self.queue.put(("update_result", (release, manual)))

    @Slot()
    def installUpdate(self) -> None:  # noqa: N802
        release = self.pending_release
        if release is None or self.updating:
            return
        if self.publishing:
            self.toast("Mise à jour reportée : une publication est en cours.", "warn")
            return
        self.updating = True
        threading.Thread(target=self._update_worker, args=(release,), daemon=True).start()

    def _update_worker(self, release: updater.ReleaseInfo) -> None:
        def progress(received: int, total: int) -> None:
            if total:
                self.queue.put(("update_progress", received * 100 // total))

        try:
            target = updater.update_executable(release, progress)
        except (updater.UpdateError, OSError) as exc:
            self.queue.put(("update_error", f"Mise à jour impossible : {exc}"))
            return
        self.queue.put(("update_installed", (release, target)))

    @Slot()
    def restartApp(self) -> None:  # noqa: N802
        target = getattr(self, "_installed_target", None)
        if target is None:
            return
        self.win.allow_close = True
        self.win.close()
        updater.restart(target, [])

    # ------------------------------------------------------------ boucle d'événements

    def _pump(self) -> None:
        handled = 0
        rows: list[dict] = []
        try:
            while handled < 400:
                kind, payload = self.queue.get_nowait()
                handled += 1
                if kind == "row":
                    item_id = self.next_id
                    self.next_id += 1
                    self.items[item_id] = payload
                    self.order.append(item_id)
                    rows.append(self._row(item_id))
                    if payload.invalid_format:
                        self.log(f"⚠ {payload.path.name} : {payload.error}", "warn")
                    elif payload.error:
                        self.log(f"✗ {payload.path.name} : {payload.error}", "warn")
                    continue
                if rows:
                    self.emit("rows", rows=rows)
                    rows = []
                self._handle(kind, payload)
        except queue.Empty:
            pass
        if rows:
            self.emit("rows", rows=rows)

    def _handle(self, kind: str, payload: Any) -> None:
        if kind == "info":
            self.log(str(payload))
        elif kind == "rename_event":
            if self.rename_phase == "cancelled":
                if payload.get("type") in ("ready", "error", "tmdb_results"):
                    self._handle("rename_done", 0)
                return
            if payload.get("type") in ("ready", "error", "tmdb_results"):
                self.rename_phase = "ready"
            self.emit("rename_event", event=payload)
        elif kind == "rename_done":
            self.rename_phase = "done"
            self.emit("rename_event", event={"type": "done", "code": payload})
            self.tool_busy = ""
            self._refresh()
            self.toast("Session de renommage terminée." if payload == 0 else "Le renommage a été interrompu.", "info" if payload == 0 else "warn")
        elif kind == "tracker_seed":
            warnings = 0
            for message in payload:
                warning = "ATTENTION" in message or "état inconnu" in message
                self.log(message, "warn" if warning else "ok")
                warnings += int(warning)
            if warnings:
                self.toast(f"Tracker Veldra : {warnings}/{len(payload)} torrent(s) sans seed confirmé. Consultez le journal.", "warn")
        elif kind == "row_updated_seed":
            self.emit("row_updated", row=self._row(payload))
        elif kind == "progress":
            done, total = payload
            self.emit("scan_progress", done=done, total=total)
        elif kind == "scan_done":
            done, total, filtered = payload
            invalid = sum(1 for i in self.order if self.items[i].invalid_format)
            errors = sum(1 for i in self.order if self.items[i].error and not self.items[i].invalid_format)
            ready = sum(1 for i in self.order if self._sendable(self.items[i]))
            self.scanning = False
            self.log(f"Terminé : {done} inspecté(s), {filtered} filtré(s), {invalid} format(s) invalide(s), "
                     f"{errors} erreur(s).", "ok")
            self.emit("scan_done", done=done, total=total, filtered=filtered, invalid=invalid, errors=errors, ready=ready)
            self._refresh()
        elif kind == "log":
            message, level = payload
            self.log(message, level)
        elif kind == "directory_result":
            request_id, data = payload
            self.emit("directory_result", request_id=request_id, data=data)
        elif kind == "content_result":
            request_id, data = payload
            self.emit("content_result", request_id=request_id, data=data)
        elif kind == "guided_versions":
            item_id, item, versions = payload
            if self.items.get(item_id) is item:
                item.existing_versions = versions
                item._checking_place = False
                self.emit("row_updated", row=self._row(item_id))
        elif kind == "client_health":
            request, ok = payload
            if request == self.client_probe_id:
                self.emit("client_health", state="connected" if ok else "unavailable")
        elif kind == "seedbox_fingerprint":
            self.seedbox_connecting = False
            values, fingerprint = payload
            self.emit("seedbox", state="fingerprint", fingerprint=fingerprint, values=values)
        elif kind == "seedbox_failed":
            self.seedbox_connecting = False
            message, automatic = payload
            self.log(f"Seedbox : {message}", "error")
            self.emit("seedbox", state="error", message=message, automatic=automatic)
        elif kind == "seedbox_connected":
            self.seedbox_connecting = False
            values, password = payload
            remember = bool(values.get("remember"))
            self.prefs["seedbox"] = {k: values[k] for k in ("host", "port", "user", "fingerprint")} | {"remember": remember, "auto_connect": values["auto_connect"]}
            try:
                if remember and password:
                    prefs_store.store_secret("seedbox_password", password)
                elif not remember:
                    prefs_store.delete_secret("seedbox_password")
            except OSError as exc:
                self.log(f"Mot de passe de la seedbox non mémorisé : {exc.__class__.__name__}", "warn")
            self.save_prefs()
            self.log(f"Seedbox connectée : {self.seedbox.label()}.", "ok")
            self.emit("seedbox", state="connected", seedbox=self._seedbox_state(), automatic=values["automatic"])
        elif kind == "tool_progress":
            tool, index, total, name = payload
            self.emit("tool_progress", tool=tool, index=index, total=total, name=name)
        elif kind == "tool_done":
            tool, message, ok, *details = payload
            self.tool_busy = ""
            self.log(message, "ok" if ok else "warn")
            suggestions = self._nfo_track_suggestions(*details[:4]) if details else []
            if tool == "nfo" and ok and self.prefs.get("ui_mode", "guide") == "guide":
                report = details[4] if len(details) > 4 else ""
                for suggestion in suggestions:
                    suggestion["applied"] = self._apply_nfo_attributes(suggestion, report)
            self.emit("tool_done", tool=tool, message=message, ok=ok, suggestions=suggestions)
            self._refresh()
        elif kind == "remote_create_done":
            made, errors, output, parent, cancelled, guided_scan = payload
            self.creating = False
            self.tool_busy = ""
            for name in made:
                self.log(f"Créé sur la seedbox : {name}", "ok")
            for error in errors:
                self.log(f"Non créé : {error}", "warn")
            auto_scan = bool(made) and isinstance(guided_scan, dict)
            self.emit("create_done", made=len(made), files=made, errors=errors, output=output,
                      data_parent=parent, cancelled=cancelled, auto_scan=auto_scan)
            if auto_scan:
                try:
                    self._start_scan({
                        **guided_scan, "folder": output, "data_dir": parent, "created_files": made,
                        "recursive": False, "limit": 0, "pack_kind": "", "guided": True,
                    })
                except Exception as exc:
                    self.log(f"Impossible de lancer l’analyse après la création : {exc}", "error")
                    self.emit("alert", title="Analyse indisponible", message=str(exc))
            self._refresh()
        elif kind == "scan_cancelled":
            self.scanning = False
            self.log("Analyse arrêtée.", "warn")
            self.emit("scan_done", done=len(self.order), total=len(self.order), filtered=0, invalid=0, errors=0,
                      ready=sum(1 for i in self.order if self._sendable(self.items[i])), cancelled=True)
            self._refresh()
        elif kind == "scan_fatal":
            self.scanning = False
            self.log(f"Erreur : {payload}", "error")
            self.emit("alert", title="Erreur pendant l'analyse", message=str(payload))
            self._refresh()
        elif kind == "connected":
            self._on_connected(*payload)
        elif kind == "connect_failed":
            self.connecting = False
            self.log(f"Connexion refusée : {payload}", "error")
            self.emit("connect_failed", message=str(payload))
        elif kind == "autologin_token":
            token, username = payload
            self.emit("autologin", state="connected", username=username)
            # Jeton obtenu sans copier-coller : il est mémorisé de façon
            # sécurisée comme un jeton collé, si l'utilisateur l'a choisi.
            self._connect(token)
        elif kind == "site_code":
            site, code = payload
            if self.connected and applogin.same_site(self.win.site_base, site):
                self.win.site_open_session(site, code)
                self.log("Site Veldra : session ouverte dans la fenêtre.", "ok")
        elif kind == "site_open_failed":
            reason, message = payload
            self.log(f"Site non connecté automatiquement : {message}", "warn")
            if reason == "scope":
                self.emit("site_scope_missing", message=message)
            else:
                self.emit("toast", message=f"Le site n'a pas pu être connecté : {message}", level="warn")
        elif kind == "autologin_failed":
            self.emit("autologin", state="error", message=str(payload))
        elif kind == "publish_progress":
            index, total, name = payload
            self.emit("publish_progress", index=index, total=total, name=name)
        elif kind == "published":
            item_id, result = payload
            item = self.items[item_id]
            item._request_closed = result.report_status == "request_closed"
            item._request_accepted = result.http_status == 201
            item._request_guided = self.guided_publication
            ok = result.counter in ("sent", "pending", "probable")
            item._desktop_result = ("sent" if ok else result.counter if result.counter in {"refused", "own_duplicate"} else "failed", result.label)  # type: ignore[attr-defined]
            self.log(f"  {item.path.name} : {result.label}", "ok" if ok else "warn")
            self.emit("row_updated", row=self._row(item_id))
        elif kind == "publish_blocked":
            self.upload_blocked = str(payload)
            self.log(f"Lot arrêté : {payload}", "error")
            self.emit("alert", title="Publication refusée par le site", message=str(payload))
        elif kind == "publish_done":
            counters, report_path, stopped, submitted_ids, own_duplicates = payload
            labels = {"sent": "en ligne", "pending": "en attente de validation", "probable": "probablement publiés",
                      "duplicate": "doublons", "own_duplicate": "doublons de ce compte", "refused": "refusés (place prise)", "failed": "échecs"}
            summary = ", ".join(f"{labels.get(k, k)} : {v}" for k, v in sorted(counters.items())) or "aucun envoi"
            self.publishing = False
            self.log(("Publication arrêtée" if stopped else "Publication terminée") + f" — {summary}.", "ok")
            self.log(f"Rapport : {report_path}")
            self.guided_publication = False
            self.emit("publish_done", summary=summary, stopped=stopped, report=str(report_path),
                      submitted_ids=submitted_ids, own_duplicates=own_duplicates,
                      fulfilled_request=any(self.items[i].extra.get("request_id") and
                                           getattr(self.items[i], "_request_accepted", False) for i in submitted_ids),
                      closed_requests=[{"id": i, "file": self.items[i].path.name,
                                        "request_id": self.items[i].extra["request_id"]}
                                       for i in self.order if getattr(self.items[i], "_request_closed", False)])
            self._refresh()
        elif kind == "create_progress":
            index, count, name, done, total, *reste = payload
            # Sans taille connue — ruTorrent calcule sur la seedbox et ne la
            # donne pas — un « 0 o / 0 o » laissait croire à un blocage.
            attente = reste[0] if reste else ""
            self.emit("create_progress", index=index, count=count, name=name,
                      percent=int(1000 * done / total) / 10 if total else 0,
                      busy=not total,
                      text=attente or (f"{core.human_size(done)} / {core.human_size(total)}" if total else ""))
        elif kind == "create_done":
            made, errors, output, sources, library_root = payload
            self.creating = False
            for created in made:
                self.log(f"Créé : {created.path.name} ({core.human_size(created.size)}, {created.pieces} pièces)", "ok")
            for error in errors:
                self.log(f"Non créé : {error}", "warn")
            parent = str(library_root.parent if library_root else sources[0].parent) if sources else ""
            self.emit("create_done", made=len(made), files=[created.path.name for created in made], errors=errors, output=str(output), data_parent=parent, cancelled=self.create_cancel.is_set())
            self._refresh()
        elif kind == "update_result":
            release, manual = payload
            if release is None:
                if manual:
                    self.emit("update_none", version=core.__version__)
                return
            self.pending_release = release
            self.log(f"Nouvelle version disponible : {release.version}", "ok")
            self.emit("update_available", version=release.version, current=core.__version__,
                      notes=(release.notes or "")[:2000], page=release.page_url,
                      installable=updater.is_frozen() and not updater.is_windows_quick_start() and bool(release.asset_url),
                      quick_start=updater.is_windows_quick_start(),
                      system=system.system_name(), asset=release.asset_name or "")
        elif kind == "update_progress":
            self.emit("update_progress", percent=payload)
        elif kind == "update_error":
            self.updating = False
            self.log(str(payload), "error")
            self.emit("update_error", message=str(payload))
        elif kind == "update_installed":
            release, target = payload
            self.updating = False
            self._installed_target = target
            self.log(f"Version {release.version} installée (empreinte vérifiée).", "ok")
            self.emit("update_installed", version=release.version)


# ---------------------------------------------------------------------------
# Fenêtre
# ---------------------------------------------------------------------------


class WebView2Transport(QWebChannelAbstractTransport):
    def __init__(self, window, executable: str) -> None:
        super().__init__(window)
        self.window = window
        self.executable = executable
        self.process = None
        self.outgoing = queue.Queue()
        self.closing = False
        self.fallback = False

        self.received.connect(self._receive)
        self.exited.connect(self._finished)

    received = Signal(bytes)
    exited = Signal()

    def start(self) -> None:
        from base64 import b64encode
        import subprocess

        resource = QFile(":/qtwebchannel/qwebchannel.js")
        if not resource.open(QIODevice.OpenModeFlag.ReadOnly):
            self._finished()
            return
        script = bytes(resource.readAll())
        resource.close()
        script += b"""
        const transport = {
            send: message => chrome.webview.postMessage(JSON.parse(message))
        };
        chrome.webview.addEventListener("message", event => {
            if (transport.onmessage) transport.onmessage({data: event.data});
        });
        window.qt = {webChannelTransport: transport};
        document.addEventListener("DOMContentLoaded", () => {
            document.documentElement.classList.add("native-webview");
        });
        """
        try:
            self.process = subprocess.Popen(
                [self.executable, str(ui_dir())],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        except OSError:
            self._finished()
            return

        self.outgoing.put(b64encode(script) + b"\n")
        threading.Thread(target=self._write, daemon=True).start()
        threading.Thread(target=self._read, daemon=True).start()
        QTimer.singleShot(20000, self._check_startup)

    def _write(self) -> None:
        with self.process.stdin as pipe:
            try:
                while (payload := self.outgoing.get()) is not None:
                    pipe.write(payload)
                    pipe.flush()
            except OSError:
                pass

    def _read(self) -> None:
        with self.process.stdout as pipe:
            for line in pipe:
                self.received.emit(line.rstrip())
        self.process.wait()
        self.exited.emit()

    def _check_startup(self) -> None:
        if not self.closing and not self.window.ui_ready:
            self.process.kill()

    def sendMessage(self, message: dict) -> None:  # noqa: N802
        if not self.closing:
            self.outgoing.put(json.dumps(message, ensure_ascii=True).encode("ascii") + b"\n")

    def pick_path(self, kind: str, title: str, start: str, filters: str) -> str:
        from base64 import b64encode
        if getattr(self, "_dialog_loop", None) is not None or self.closing:
            return ""
        native_filters = []
        for group in (filters or "Tous les fichiers (*)").split(";;"):
            label, sep, patterns = group.rpartition("(")
            native_filters.extend([label.strip() if sep else group, ";".join(patterns.rstrip(")").split()) if sep else "*.*"])
        values = [title, start, "|".join(native_filters)]
        self._dialog_loop = QEventLoop()
        self._dialog_result = ""
        self._dialog_id = getattr(self, "_dialog_id", 0) + 1
        message = f"dialog:{self._dialog_id}:{kind}:" + ":".join(b64encode(value.encode("utf-8")).decode("ascii") for value in values)
        self.outgoing.put(message.encode("ascii") + b"\n")
        self._dialog_loop.exec()
        self._dialog_loop = None
        return self._dialog_result

    @Slot(bytes)
    def _receive(self, line: bytes) -> None:
        if line.startswith(b"dialog-result:"):
            from base64 import b64decode
            _, identifier, value = line.split(b":", 2)
            if getattr(self, "_dialog_loop", None) is not None and identifier == str(self._dialog_id).encode("ascii"):
                try:
                    self._dialog_result = b64decode(value, validate=True).decode("utf-8")
                except (ValueError, UnicodeError):
                    self._dialog_result = ""
                self._dialog_loop.quit()
            return
        if line == b"close":
            self.window.close()
            return
        try:
            message = json.loads(line)
        except ValueError:
            return
        if isinstance(message, dict):
            self.messageReceived.emit(message, self)

    def shutdown(self) -> None:
        self.closing = True
        self.outgoing.put(None)
        QTimer.singleShot(2000, self._terminate)

    def _terminate(self) -> None:
        if self.process.poll() is None:
            self.process.kill()

    @Slot()
    def _finished(self) -> None:
        if getattr(self, "_dialog_loop", None) is not None:
            self._dialog_loop.quit()
        if self.closing:
            QApplication.instance().quit()
            return
        if self.fallback:
            return
        self.outgoing.put(None)
        self.fallback = True
        self.window.channel.disconnectFrom(self)
        self.window.shell.page().setWebChannel(self.window.channel)
        self.window.setWindowTitle(APP_TITLE + " — moteur classique (WebView2 indisponible)")
        self.window.shell.load(QUrl.fromLocalFile(str(ui_dir() / "index.html")))
        self.window.show()


class DesktopWindow(QMainWindow):
    def __init__(self, self_test: bool = False) -> None:
        super().__init__()
        self.allow_close = False
        self.self_test = self_test
        self.ui_ready = False
        self.setWindowTitle(APP_TITLE)
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        self.setMinimumSize(MIN_WIDTH, MIN_HEIGHT)
        icon = ui_dir() / "icone.png"
        if icon.exists():
            self.setWindowIcon(QIcon(str(icon)))

        self.container = QWidget(self)
        self.container.setStyleSheet("background:#07090e;")
        self.setCentralWidget(self.container)

        self.backend = Backend(self)
        self.site_base = core.validate_base_url(self.backend._site()) if self._site_ok() else core.Config().base_url

        # Interface : profil privé, aucune donnée sur le disque.
        self.shell_profile = QWebEngineProfile(self)
        self.shell = QWebEngineView(self.container)
        home = QUrl.fromLocalFile(str(ui_dir() / "index.html"))
        self.shell.setPage(ShellPage(self.shell_profile, home, self.shell))
        self.shell.page().setBackgroundColor(Qt.GlobalColor.transparent)
        self.shell.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        settings = self.shell.settings()
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False)
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
        self.channel = QWebChannel(self)
        self.channel.registerObject("backend", self.backend)
        self._inject_webchannel(self.shell.page())
        host = os.environ.get("VELDRA_UPLOAD_WEBVIEW2_HOST")
        if sys.platform == "win32" and getattr(sys, "frozen", False):
            packaged_host = Path(sys._MEIPASS) / "webview2" / "UploadHost.exe"
            if packaged_host.is_file():
                host = host or str(packaged_host)
                os.environ.setdefault("VELDRA_UPLOAD_WEBVIEW2_SITE", "1")
        self.webview2 = WebView2Transport(self, host) if host else None
        if self.webview2:
            self.channel.connectTo(self.webview2)
        else:
            self.shell.page().setWebChannel(self.channel)
            self.shell.load(home)

        # Site : second profil privé, sans pont vers Python.
        self.site_profile = QWebEngineProfile(self)
        self.site_profile.setHttpUserAgent(self.site_profile.httpUserAgent() + " VeldraUpload/" + core.__version__)
        self.site_profile.downloadRequested.connect(self._refuse_download)
        self.site = QWebEngineView(self.container)
        self.site.setPage(SitePage(self.site_profile, self.site, self))
        site_settings = self.site.settings()
        for attribute in (
            QWebEngineSettings.WebAttribute.JavascriptCanAccessClipboard,
            QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls,
            QWebEngineSettings.WebAttribute.ScreenCaptureEnabled,
            QWebEngineSettings.WebAttribute.PluginsEnabled,
        ):
            site_settings.setAttribute(attribute, False)
        self.site.urlChanged.connect(lambda url: self.backend.on_site_url(url.toString()))
        self.site.loadFinished.connect(self._site_loaded)
        self.site.page().loadStarted.connect(lambda: self.backend.emit("site_loading", loading=True))
        self.site.hide()
        self.site_rect = QRect()
        self.site_started = False

        for keys, action in (
            ("F11", self.toggle_fullscreen),
            ("Escape", self._escape),
            ("Ctrl+Q", self.close),
        ):
            QShortcut(QKeySequence(keys), self, activated=action)

    def _site_ok(self) -> bool:
        try:
            core.validate_base_url(self.backend._site())
            return True
        except SystemExit:
            return False

    @staticmethod
    def _inject_webchannel(page: QWebEnginePage) -> None:
        resource = QFile(":/qtwebchannel/qwebchannel.js")
        if not resource.open(QIODevice.OpenModeFlag.ReadOnly):
            return
        source = bytes(resource.readAll()).decode("utf-8")
        resource.close()
        script = QWebEngineScript()
        script.setName("qwebchannel")
        script.setSourceCode(source)
        script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        script.setRunsOnSubFrames(False)
        page.scripts().insert(script)

    def _refuse_download(self, download) -> None:
        download.cancel()
        self.backend.toast("Les téléchargements se font depuis votre navigateur habituel.", "warn")

    def _site_loaded(self, ok: bool) -> None:
        self.backend.emit("site_loading", loading=False, ok=ok)
        # Seule la balise publique <meta name="veldra-session"> est lue, dans
        # un monde JavaScript isolé de celui du site.
        self.site.page().runJavaScript(
            "(document.querySelector('meta[name=\"veldra-session\"]')||{}).content||''",
            QWebEngineScript.ScriptWorldId.ApplicationWorld,
            lambda value: self.backend.on_site_session(str(value or "")),
        )

    # ------------------------------------------------------------- géométrie

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.shell.setGeometry(self.container.rect())
        self.backend.emit("window_state", maximized=self.isMaximized(), fullscreen=self.isFullScreen())

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if hasattr(self, "backend"):
            self.backend.emit("window_state", maximized=self.isMaximized(), fullscreen=self.isFullScreen())

    def place_site(self, rect: QRect, visible: bool) -> None:
        self.site_rect = rect
        if not visible or rect.width() < 50 or rect.height() < 50:
            self.site.hide()
            return
        if not self.site_started:
            self.site_started = True
            self.site.load(QUrl(self.site_base + "/"))
        self.site.setGeometry(rect)
        self.site.show()
        self.site.raise_()

    def site_load(self, url: str) -> None:
        self.site_started = True
        self.site.load(QUrl(url))

    def site_open_session(self, site: str, code: str) -> None:
        """Ouvre la session du site par POST, avec l'en-tête de l'application."""
        from urllib.parse import urlencode

        request = QWebEngineHttpRequest(QUrl(site.rstrip("/") + applogin.OPEN_SESSION_PATH),
                                        QWebEngineHttpRequest.Method.Post)
        request.setHeader(applogin.OPEN_SESSION_HEADER.encode("ascii"), b"session")
        request.setHeader(b"Content-Type", b"application/x-www-form-urlencoded")
        request.setPostData(urlencode({"code": code}).encode("ascii"))
        self.site_started = True
        self.site.load(request)

    def site_forget_session(self) -> None:
        self.site_profile.cookieStore().deleteAllCookies()
        if self.site_started:
            self.site_load(self.site_base + "/connexion")

    def site_command(self, command: str) -> None:
        if command == "back":
            self.site.back()
        elif command == "forward":
            self.site.forward()
        elif command == "reload":
            self.site.reload()
        elif command == "home":
            self.site_load(self.site_base + "/")
        elif command == "pending":
            self.site_load(self.site_base + "/upload#mes-envois")
        elif command == "login":
            self.site_load(self.site_base + "/connexion")
        elif command == "external":
            QDesktopServices.openUrl(self.site.url())

    def toggle_fullscreen(self) -> None:
        if self.isFullScreen():
            self.showMaximized() if getattr(self, "_was_maximized", False) else self.showNormal()
        else:
            self._was_maximized = self.isMaximized()
            self.showFullScreen()

    def _escape(self) -> None:
        if self.isFullScreen():
            self.toggle_fullscreen()
        else:
            self.backend.emit("escape")

    def closeEvent(self, event) -> None:  # noqa: N802
        if self.backend.publishing or self.backend.creating or self.backend.scanning or self.backend.tool_busy:
            event.ignore()
            if not self.allow_close:
                self.backend.emit("confirm_quit")
            return
        if not self.self_test:
            self.backend.save_prefs()
        self.backend.scan_cancel.set()
        self.backend.seedbox.close()
        self.backend._clear_stage()
        self.site.setPage(None)
        self.shell.setPage(None)
        super().closeEvent(event)
        if event.isAccepted() and self.webview2 and not self.webview2.fallback:
            self.webview2.shutdown()

    @Slot()
    def force_close(self) -> None:
        if self.allow_close:
            return
        self.allow_close = True
        self.backend.emit("quit_waiting")
        self._finish_close()

    def _finish_close(self) -> None:
        if self.backend.creating or self.backend.publishing or self.backend.scanning or self.backend.tool_busy:
            QTimer.singleShot(150, self._finish_close)
        else:
            self.close()


def _place_first_window(window: DesktopWindow, fullscreen: bool) -> None:
    screen = QGuiApplication.primaryScreen()
    if fullscreen:
        window.showFullScreen()
        return
    if screen is not None:
        area = screen.availableGeometry()
        width = max(MIN_WIDTH, int(area.width() * 0.88))
        height = max(MIN_HEIGHT, int(area.height() * 0.88))
        width, height = min(width, area.width()), min(height, area.height())
        window.resize(width, height)
        window.move(area.center() - QPoint(width // 2, height // 2))
    window.show()


def _hide_own_console() -> None:
    """Windows : cache la console ouverte par l'exécutable lui-même.

    L'exécutable reste une application console pour que la ligne de commande
    fonctionne depuis un terminal. Lancé d'un double-clic, Windows lui ouvre
    une console vide : on la cache. Lancé depuis un terminal (la console
    est partagée avec d'autres processus), on n'y touche pas.
    """
    if not system.is_windows():
        return
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        processes = (ctypes.c_uint32 * 4)()
        if kernel32.GetConsoleProcessList(processes, 4) == 1:
            window = kernel32.GetConsoleWindow()
            if window:
                ctypes.windll.user32.ShowWindow(window, 0)  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001 - jamais bloquant
        pass


def self_test(timeout: float = 45.0) -> int:
    """Vérifie que l'interface s'ouvre et que la page parle à Python (CI)."""
    os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setQuitOnLastWindowClosed(False)
    window = DesktopWindow(self_test=True)
    window.resize(MIN_WIDTH, MIN_HEIGHT)
    if window.webview2:
        window.webview2.start()
    else:
        window.show()
    started = time.monotonic()
    result = {"code": 1}

    def poll() -> None:
        if window.ui_ready and window.webview2 and window.webview2.fallback:
            print("Interface bureau : WebView2 indisponible", file=sys.stderr, flush=True)
        elif window.ui_ready:
            result["code"] = 0
            print("Interface WebView2 : OK" if window.webview2 else "Interface bureau : OK", flush=True)
        elif time.monotonic() - started < timeout:
            QTimer.singleShot(200, poll)
            return
        else:
            print("Interface bureau : la page ne répond pas", file=sys.stderr, flush=True)
        window.allow_close = True
        window.close()
        if window.webview2 and not window.webview2.fallback:
            QTimer.singleShot(3000, app.quit)
        else:
            app.quit()

    QTimer.singleShot(200, poll)
    app.exec()
    return result["code"]


def launch_desktop(initial_dir: Optional[Path] = None, visibility: Optional[str] = None) -> int:
    core.configure_stdout()
    _hide_own_console()
    # Chromium : pas de bac à sable GPU capricieux sur les vieux pilotes, et
    # une échelle correcte sur les écrans haute densité.
    os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-logging")
    QApplication.setApplicationName(APP_TITLE)
    QApplication.setOrganizationName("Veldra")
    app = QApplication.instance() or QApplication(sys.argv)
    window = DesktopWindow()
    if initial_dir and Path(initial_dir).is_dir():
        window.backend.prefs["folder"] = str(initial_dir)
        window.backend.prefs["explorer_path"] = str(initial_dir)
    if visibility in VISIBILITY_LABELS:
        window.backend.prefs["visibility"] = visibility
    prefs = window.backend.prefs
    first_run = not prefs.get("launched_before")
    if window.webview2:
        window.webview2.start()
    else:
        _place_first_window(window, bool(prefs.get("fullscreen_on_start")) and not first_run)
    return app.exec()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Veldra Upload — interface bureau.")
    parser.add_argument("folder", nargs="?", type=Path, help="Dossier de .torrent à préremplir.")
    ns = parser.parse_args()
    sys.exit(launch_desktop(ns.folder))
