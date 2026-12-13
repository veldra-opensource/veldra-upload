"""Création de torrents via le module Create de ruTorrent."""

from __future__ import annotations

import base64
import json
import posixpath
import re
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import veldra_upload as core


def auto_piece_kib(total_size: int) -> int:
    from veldra_create import auto_piece_length

    piece = auto_piece_length(total_size)
    # Les gros packs peuvent dépasser la cible du créateur local à 16 Mio.
    limit = 32 * 1024 * 1024
    while piece < limit and total_size > piece * 16_384:
        piece *= 2
    return piece // 1024


def create_pack(profile, source: str, announce: str, progress, *, expected_size: int | None = None,
                piece_kib: int | None = None, cancel=None) -> bytes:
    core.seed.check_cancel(cancel)
    address = urllib.parse.urlsplit(profile.get("address", "").strip())
    tracker = urllib.parse.urlsplit(announce)
    if (profile.get("type") != "rutorrent" or address.scheme != "https"
            or not address.hostname or address.username or address.password
            or address.query or address.fragment):
        raise ValueError("Mémorisez une connexion ruTorrent HTTPS dans « Envoyer au client… ».")
    if (tracker.scheme not in {"https", "http", "udp"} or not tracker.hostname
            or tracker.fragment or any(ord(char) < 32 for char in announce)):
        raise ValueError("L’URL d’annonce du tracker est invalide.")
    if not source.startswith("/") or any(ord(char) < 32 for char in source):
        raise ValueError("Le fichier ou le dossier doit avoir un chemin absolu vu par ruTorrent.")
    base = address.geturl().rstrip("/")
    origin = f"{address.scheme}://{address.netloc}"
    credentials = f"{profile.get('username', '')}:{profile.get('password', '')}"
    headers = {
        "Authorization": "Basic " + base64.b64encode(credentials.encode()).decode("ascii"),
        "Content-Type": "application/x-www-form-urlencoded",
        "Origin": origin,
        "Referer": base + "/",
    }

    class TemporaryConnectionError(ValueError):
        pass

    def request(plugin, **fields):
        query = urllib.parse.urlencode(fields).encode()
        req = urllib.request.Request(f"{base}/plugins/{plugin}/action.php", data=query, headers=headers)
        try:
            with core._OPENER.open(req, timeout=30) as response:
                body = response.read(core.MAX_TORRENT_BYTES + 1)
        except urllib.error.HTTPError as exc:
            message = f"Le module {plugin} de ruTorrent a répondu HTTP {exc.code}."
            if exc.code in (408, 429, 500, 502, 503, 504):
                raise TemporaryConnectionError(message) from None
            raise ValueError(message) from None
        except OSError:
            raise TemporaryConnectionError(
                "Connexion interrompue. Vérifiez la console ruTorrent avant de relancer."
            ) from None
        if len(body) > core.MAX_TORRENT_BYTES:
            raise ValueError("La réponse de ruTorrent dépasse 2 Mio.")
        return body

    if piece_kib is None:
        piece_kib = auto_piece_kib(expected_size) if expected_size is not None else 8192
    task = json.loads(request(
        "create", cmd="create", path_edit=source, trackers=announce, piece_size=piece_kib,
        private=1, start_seeding=0, comment="", source="",
    ))
    task_id = str(task.get("no", "")) if isinstance(task, dict) else ""
    if not re.fullmatch(r"[a-fA-F0-9]{10,40}\.[0-9]{1,16}|[0-9]{1,30}", task_id):
        raise ValueError("ruTorrent n’a pas confirmé le lancement. Vérifiez le chemin vu par ruTorrent.")
    progress()
    def check_cancel():
        if cancel is not None and cancel():
            try:
                request("_task", cmd="kill", no=task_id)
                state = json.loads(request("_task", cmd="check", no=task_id))
                if not isinstance(state, dict) or (state.get("status") in (-1, "-1") and str(state.get("pid", "")) != "0"):
                    raise ValueError("arrêt non confirmé")
            except (ValueError, TypeError):
                raise ValueError("Arrêt ruTorrent non confirmé : vérifiez la console de la seedbox.") from None
            raise core.seed.ScanCancelled("Création annulée")

    def follow(plugin, command):
        retry_until = time.monotonic() + 300
        while True:
            check_cancel()
            try:
                return request(plugin, cmd=command, no=task_id)
            except TemporaryConnectionError:
                if time.monotonic() >= retry_until:
                    raise ValueError(
                        f"Suivi ruTorrent interrompu (tâche {task_id}). Le calcul peut continuer sur la seedbox. "
                        "Consultez cette tâche avant de relancer une création."
                    ) from None
                progress()
                for _ in range(20):
                    check_cancel()
                    time.sleep(0.25)

    deadline = time.monotonic() + 12 * 3600
    status = task.get("status")
    while status in (-1, "-1") and time.monotonic() < deadline:
        for _ in range(12):
            check_cancel()
            time.sleep(0.25)
        task = json.loads(follow("_task", "check"))
        status = task.get("status") if isinstance(task, dict) else None
        # Un calcul de plusieurs dizaines de minutes sans aucun signe donne
        # l'impression d'une application figée : on prévient à chaque sondage,
        # même quand ruTorrent ne dit rien de plus que « en cours ».
        progress()
    check_cancel()
    if status in (-1, "-1"):
        raise ValueError("Le calcul continue peut-être sur la seedbox. Ouvrez la console ruTorrent.")
    if status not in (0, "0"):
        raise ValueError("La création a échoué sur la seedbox. Consultez la console ruTorrent.")
    data = follow("create", "getfile")
    check_cancel()
    with tempfile.TemporaryDirectory(prefix="veldra-rutorrent-") as directory:
        path = Path(directory) / "result.torrent"
        path.write_bytes(data)
        meta = core.read_torrent(path)
    expected_name = posixpath.basename(source.rstrip("/"))
    expected_pack = expected_size is None
    if (not meta.private or meta.multi_file != expected_pack or meta.root_name != expected_name
            or meta.announce_urls != [announce] or (not expected_pack and meta.size != expected_size)):
        raise ValueError("Le torrent reçu ne correspond pas au contenu et au tracker demandés.")
    if meta.piece_length != piece_kib * 1024:
        raise ValueError("ruTorrent n’a pas utilisé la taille de pièces demandée.")
    return data
