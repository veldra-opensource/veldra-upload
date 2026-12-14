#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Reconnaissance automatique des attributs (résolution, source, codecs, langues…).

Le client lit trois sources, de la plus fiable à la moins fiable :

1. **MediaInfo** (si le programme `mediainfo` est installé et que le dossier
   des données est connu) : résolution, codecs vidéo et audio, langues des
   pistes audio et sous-titres, HDR ;
2. le **NFO** posé à côté du .torrent ;
3. le **nom de la release**.

Il en tire des « caractéristiques » (1080p, WEB-DL, x265, MULTI…), puis les
rapproche des valeurs d'attributs que le site publie pour la catégorie
(`/api/v1/categories`). Aucune règle à écrire : si le site propose une valeur
« 1080p » dans le groupe « Qualité », un « 1080p » détecté la sélectionne.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional

VIDEO_EXTENSIONS = {".mkv", ".mp4", ".avi", ".m4v", ".ts", ".m2ts", ".mov", ".wmv", ".webm"}

# Caractéristique → formes reconnues dans un nom de release ou un NFO.
_PATTERNS: list[tuple[str, str]] = [
    ("2160p", r"2160p|4k|uhd"),
    ("1080p", r"1080[pi]"),
    ("720p", r"720p"),
    ("576p", r"576p"),
    ("480p", r"480p"),
    ("remux", r"remux"),
    ("bluray", r"blu-?ray|bdrip|brrip|bdmv|bd25|bd50"),
    ("webdl", r"web-?dl"),
    ("webrip", r"web-?rip"),
    ("web", r"web"),
    ("hdlight", r"hdlight|mhd"),
    ("hdtv", r"hdtv"),
    ("dvdrip", r"dvdrip|dvd-?r|dvd"),
    ("x265", r"x265|h\.?265|hevc"),
    ("x264", r"x264|h\.?264|avc"),
    ("av1", r"av1"),
    ("hdr10plus", r"hdr10\+"),
    ("hdr", r"hdr10(?!\+)|hdr"),
    ("sdr", r"sdr"),
    ("hlg", r"hlg"),
    ("dv", r"dolby\s*vision|dovi|dv"),
    ("atmos", r"atmos"),
    ("truehd", r"truehd"),
    ("dts", r"dts(?:-?hd)?(?:-?ma)?"),
    ("eac3", r"e-?ac-?3|ddp(?:5\.1|7\.1)?|dd\+"),
    ("ac3", r"(?<!e-)ac-?3|dd5\.1|dd2\.0"),
    ("aac", r"aac"),
    ("flac", r"flac"),
    ("opus", r"opus"),
    ("mp3", r"mp3"),
    ("multi", r"multi"),
    ("truefrench", r"truefrench|vff"),
    ("vfq", r"vfq"),
    ("vfi", r"vfi"),
    ("french", r"french|vf"),
    ("vostfr", r"vostfr|subfrench"),
    ("vo", r"vo"),
]
_COMPILED = [(name, re.compile(rf"(?<![a-z0-9])(?:{pattern})(?![a-z0-9])", re.IGNORECASE)) for name, pattern in _PATTERNS]

# Caractéristique → noms de valeurs possibles côté site (normalisés : minuscules,
# lettres et chiffres seulement). La première valeur qui existe l'emporte.
VALUE_SYNONYMS: dict[str, list[str]] = {
    "2160p": ["2160p", "4k2160p", "4k", "uhd", "uhd4k", "4kuhd"],
    "1440p": ["1440p"], "1080i": ["1080i"], "variable": ["variable"],
    "1080p": ["1080p", "fullhd", "fhd", "1080"],
    "720p": ["720p", "hd", "720"],
    "576p": ["576p", "sd", "576"],
    "480p": ["480p", "sd", "480"],
    "remux": ["remux", "blurayremux"],
    "bluray": ["bluray", "bdrip", "brrip", "blurayrip"],
    "webdl": ["webdl", "web"],
    "webrip": ["webrip", "web"],
    "web": ["webnonprecise", "webnonprecisee", "webinconnu", "web"],
    "hdlight": ["hdlight", "mhd"],
    "hdtv": ["hdtv", "tv"],
    "dvdrip": ["dvdrip", "dvd"],
    "x265": ["x265hevc", "x265", "hevc", "h265"],
    "x264": ["x264h264", "x264", "avc", "h264"],
    "av1": ["av1"],
    "hdr": ["hdr10", "hdr"],
    "hdr10plus": ["hdr10plus"],
    "sdr": ["sdr"],
    "hlg": ["hlg"],
    "dv": ["dolbyvision", "dv", "dovi"],
    "atmos": ["atmos", "dolbyatmos"],
    "truehd": ["truehd", "dolbytruehd"],
    "dts": ["dts", "dtshd", "dtshdma"],
    "eac3": ["eac3ddplus", "eac3dd", "eac3", "ddp", "ddplus", "dolbydigitalplus"],
    "ac3": ["ac3dd", "ac3", "dd", "dolbydigital"],
    "aac": ["aac"],
    "flac": ["flac"],
    "opus": ["opus"],
    "mp3": ["mp3"],
    "multi": ["multi", "multilangue", "multilangues"],
    "truefrench": ["truefrench", "vff", "vfffrance", "frenchvff"],
    "vfq": ["vfq", "vfqquebec", "quebecois"],
    "vfi": ["vfi"],
    "french": ["french", "vf", "francais", "vff", "vfffrance"],
    "vostfr": ["vostfr", "soustitresfr", "vost"],
    "vo": ["vo", "versionoriginale", "anglais", "english"],
    "sub_fr": ["francais"], "sub_en": ["anglais"],
    "sub_other": ["autreslangues"], "sub_none": ["aucun"],
    "sub_forced": ["forces"], "sub_sdh": ["sdhmalentendants"],
}

# Une caractéristique plus précise efface une plus générale du même domaine.
_SUPERSEDES = {
    "webdl": {"web"}, "webrip": {"web"}, "remux": {"bluray"},
    "truefrench": {"french"}, "vfq": {"french"}, "vfi": {"french"}, "vostfr": {"vo"},
}


def norm(text: str) -> str:
    import unicodedata

    text = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def features_from_text(text: str) -> list[str]:
    """Caractéristiques trouvées dans un texte, dans l'ordre de _PATTERNS."""
    cleaned = re.sub(r"[._]+", " ", text)
    found = [name for name, regex in _COMPILED if regex.search(cleaned)]
    drop = set().union(*(_SUPERSEDES.get(name, set()) for name in found)) if found else set()
    return [name for name in found if name not in drop]


def release_folder_features(name: str) -> dict[str, str]:
    """Un dossier de release doit indiquer une résolution, une source et un codec vidéo cohérents."""
    features = set(features_from_text(name))
    resolutions = set(re.findall(r"(?i)(?<![a-z0-9])(?:480p|576p|720p|1080[pi]|1440p|2160p)(?![a-z0-9])", name.lower()))
    sources = features & {"bluray", "remux", "webdl", "webrip", "hdtv", "dvdrip"}
    codecs = features & {"x264", "x265", "av1"}
    if len(resolutions) != 1 or len(sources) != 1 or len(codecs) != 1:
        return {}
    source, = sources
    if source in {"bluray", "remux"} and not re.search(r"(?i)(?<![a-z0-9])blu[._ -]?ray(?![a-z0-9])", name):
        return {}
    return {"resolution": resolutions.pop(), "source": source, "codec-video": codecs.pop()}


# ---------------------------------------------------------------------------
# MediaInfo
# ---------------------------------------------------------------------------


def mediainfo_available() -> bool:
    return shutil.which("mediainfo") is not None


def features_from_mediainfo(path: Path, timeout: float = 30) -> list[str]:
    """Résolution, codecs, langues et HDR lus par MediaInfo (liste vide sinon)."""
    tool = shutil.which("mediainfo")
    if not tool or not path.is_file():
        return []
    try:
        result = subprocess.run([tool, "--Output=JSON", str(path)], capture_output=True, timeout=timeout)
        data = json.loads(result.stdout.decode("utf-8", "replace"))
    except (OSError, subprocess.SubprocessError, ValueError):
        return []

    return features_from_mediainfo_json(data)


def features_from_mediainfo_json(data: dict) -> list[str]:
    tracks = ((data or {}).get("media") or {}).get("track") or []
    if not tracks:
        return []
    found: list[str] = []
    audio_languages: set[str] = set()
    text_languages: set[str] = set()

    for track in tracks:
        kind = str(track.get("@type") or "")
        fmt = norm(track.get("Format") or "")
        if kind == "Video":
            try:
                height = int(str(track.get("Height") or "0").split()[0])
                width = int(str(track.get("Width") or "0").split()[0])
            except ValueError:
                height = width = 0
            if width >= 3200 or height >= 2000:
                found.append("2160p")
            elif width >= 1800 or height >= 1000:
                found.append("1080p")
            elif width >= 1200 or height >= 700:
                found.append("720p")
            elif height:
                found.append("576p" if height > 500 else "480p")
            if fmt == "hevc":
                found.append("x265")
            elif fmt == "avc":
                found.append("x264")
            elif fmt == "av1":
                found.append("av1")
            hdr = norm(str(track.get("HDR_Format") or "").replace("+", "plus"))
            transfer = norm(track.get("transfer_characteristics") or track.get("TransferCharacteristics") or "")
            if "dolbyvision" in hdr:
                found.append("dv")
            if "hdr10plus" in hdr or "smpte209440" in hdr:
                found.append("hdr10plus")
            elif "hdr10" in hdr or "smpte" in hdr or ("hdr" in hdr and "dolbyvision" not in hdr) or "smpte2084" in transfer or transfer == "pq":
                found.append("hdr")
            elif "hlg" in transfer or "aribstdb67" in transfer:
                found.append("hlg")
            elif not hdr and (transfer in {"bt709", "bt601", "srgb", "bt470bg", "smpte170m", "bt202010", "bt202012"} or (not transfer and fmt == "avc" and str(track.get("BitDepth", "")) == "8")):
                found.append("sdr")
        elif kind == "Audio":
            commercial = norm(track.get("Format_Commercial_IfAny") or "")
            if "atmos" in commercial or "atmos" in norm(track.get("Format_AdditionalFeatures") or ""):
                found.append("atmos")
            mapping = {"eac3": "eac3", "ac3": "ac3", "aac": "aac", "flac": "flac", "opus": "opus",
                       "mlpfba": "truehd", "truehd": "truehd", "dts": "dts", "mpegaudio": "mp3"}
            if fmt in mapping:
                found.append(mapping[fmt])
            audio_languages.add(norm(track.get("Language") or ""))
        elif kind == "Text":
            text_languages.add(norm(track.get("Language") or ""))
            if norm(track.get("Forced") or "") in {"yes", "1", "true"}:
                found.append("sub_forced")
            if norm(track.get("HearingImpaired") or "") in {"yes", "1", "true"}:
                found.append("sub_sdh")

    audio_languages.discard("")
    french = {"fr", "fre", "fra", "french"}
    if any(track.get("@type") == "Video" for track in tracks):
        text_tracks = [track for track in tracks if track.get("@type") == "Text"]
        if not text_tracks:
            found.append("sub_none")
        else:
            english = {"en", "eng", "english"}
            if text_languages & french:
                found.append("sub_fr")
            if text_languages & english:
                found.append("sub_en")
            if text_languages - french - english - {""}:
                found.append("sub_other")
        found.append("_subtitle_tracks_known")
    if len(audio_languages) > 1 and audio_languages & french:
        found.append("multi")
    elif audio_languages & french:
        found.append("french")
    elif audio_languages:
        found.append("vo")
        if text_languages & french:
            found.append("vostfr")

    unique: list[str] = []
    for name in found:
        if name not in unique:
            unique.append(name)
    return unique


def features_from_nfo(text: str) -> list[str]:
    features = features_from_text(text)
    # Les rapports FFmpeg indiquent « Vidéo : ... 720 × 480 », tandis que
    # MediaInfo met largeur et hauteur sur deux lignes du bloc Video.
    dimensions = []
    for line in text.splitlines():
        if re.match(r"^\s*vid[ée]o\s*(?:\d+)?\s*:", line, re.I):
            match = re.search(r"\b(\d{3,4})\s*[×xX]\s*(\d{3,4})\b", line)
            if match:
                dimensions.append((int(match[1]), int(match[2]), False))
    blocks = re.split(r"(?im)^\s*(Général|General|Vidéo|Video|Audio|Texte|Text|Menu|Image)(?: #\d+)?[ \t]*\r?$", text)
    tracks = list(zip(blocks[1::2], blocks[2::2]))
    for section, block in tracks:
        if section.casefold() not in {"vidéo", "video"}:
            continue
        width = re.search(r"(?im)^\s*(?:Width|Largeur)\s*:\s*([\d \u00a0\u202f]+)", block)
        height = re.search(r"(?im)^\s*(?:Height|Hauteur)\s*:\s*([\d \u00a0\u202f]+)", block)
        if width and height:
            dimensions.append((int(re.sub(r"\s", "", width[1])), int(re.sub(r"\s", "", height[1])), bool(re.search(r"(?im)^\s*Scan type\s*:\s*Interlaced", block))))
    resolutions = set()
    for width, height, interlaced in dimensions:
        if interlaced and height == 1080:
            resolutions.add("1080i")
        elif (width >= 3200 and 1200 <= height <= 2160) or height == 2160:
            resolutions.add("2160p")
        elif (width >= 2400 and 800 <= height <= 1440) or height == 1440:
            resolutions.add("1440p")
        elif (width >= 1800 and 600 <= height <= 1080) or height == 1080:
            resolutions.add("1080p")
        elif (width >= 1200 and 400 <= height <= 720) or height == 720:
            resolutions.add("720p")
        elif height == 576:
            resolutions.add("576p")
        elif height == 480:
            resolutions.add("480p")
    if len(resolutions) == 1:
        features = [f for f in features if f not in {"480p", "576p", "720p", "1080p", "1080i", "1440p", "2160p"}]
        features.insert(0, next(iter(resolutions)))
    languages: set[str] = set()
    ffmpeg_languages: set[str] = set()
    french_variants: set[str] = set()
    aliases = {"fra": "fr", "fre": "fr", "eng": "en", "deu": "de", "ger": "de",
               "spa": "es", "por": "pt", "ita": "it", "jpn": "ja"}
    in_audio = False
    for line in text.splitlines():
        stripped = line.strip()
        track = re.match(r"Audio\s+\d+\s*:\s*([a-z]{2,3})((?:[-_][a-z0-9]+)*)\s*·", stripped, re.I)
        if track:
            tag = track[1].lower()
            language = aliases.get(tag, tag)
            ffmpeg_languages.add(language)
            if language == "fr":
                label = re.match(r"\s*(VFF|VFQ|VFI|VOF)\b", stripped.rsplit("·", 1)[-1], re.I)
                region = track[2].casefold().replace("_", "-")
                french_variants.add(label[1].lower() if label else {"": "vff", "-fr": "vff", "-ca": "vfq"}.get(region, ""))
        if re.fullmatch(r"(?:Général|General|Vidéo|Video|Audio|Texte|Text|Menu|Image)(?: #\d+)?", stripped, re.I):
            in_audio = stripped.casefold().startswith("audio")
        elif in_audio:
            key, _, value = stripped.partition(":")
            if key.strip().casefold() in {"language", "langue"} and value.strip():
                languages.add(norm(value))
    if len(languages) > 1 or len(ffmpeg_languages - {"und", "zxx", "mul"}) > 1:
        features = [feature for feature in features if feature != "multi"]
        features.insert(0, "multi")
    elif ffmpeg_languages == {"fr"}:
        features = [feature for feature in features if feature not in {
            "multi", "vo", "vostfr", "french", "truefrench", "vfq", "vfi",
        }]
        if len(french_variants) == 1:
            variant = french_variants.pop()
            if variant in {"vff", "vfq", "vfi"}:
                features.insert(0, "truefrench" if variant == "vff" else variant)
    elif languages and not languages.intersection({"francais", "french", "fr", "fra", "fre", "und", "unknown", "inconnu"}):
        if any(section.casefold() in {"text", "texte"} and re.search(
            r"(?im)^(?:Langue|Language)[ \t]*:[ \t]*(?:Français|French|fr|fra|fre)[ \t]*\r?$", block,
        ) for section, block in tracks):
            features.insert(0, "vostfr")
    return features


def release_tags_from_nfo(text: str) -> tuple[str, str, str, bool, str]:
    """Lit les pistes des rapports FFmpeg et MediaInfo."""
    video = re.findall(r"^Vidéo\s*:\s*([^\r\n]+)", text, re.I | re.M)
    depth = codec = ""
    if len(video) == 1:
        fields = [field.strip() for field in video[0].split("·")]
        codec = {"h265hevc": "HEVC", "h264avc": "H264"}.get(norm(fields[0]), "")
        depths = {match[1] for field in fields
                  if (match := re.fullmatch(r"(?:yuva?\d{3}p|gbrap?|gray)(8|10|12)(?:le|be)", field, re.I))}
        if len(depths) == 1:
            depth = depths.pop() + "bits"

    codecs = {"eac3": "DDP", "ac3": "AC3", "aac": "AAC", "dts": "DTS",
              "flac": "FLAC", "opus": "Opus", "mp3": "MP3"}
    audio = [line.split("·") for line in re.findall(r"^Audio\s+\d+\s*:\s*([^\r\n]+)", text, re.I | re.M)]
    sections = re.split(r"(?im)^\s*(Vidéo|Video|Audio|Texte|Text|Image|Menu)(?: #\d+)?[ \t]*\r?$", text)
    if not video:
        videos = [block for section, block in zip(sections[1::2], sections[2::2])
                  if section.casefold() in {"video", "vidéo"}]
        if len(videos) == 1:
            block = videos[0]
            bits = re.search(r"(?im)^(?:Bit depth|Profondeur binaire)\s*:\s*(8|10|12)\s*bits?\b", block)
            depth = bits[1] + "bits" if bits else ""
            fmt = re.search(r"(?im)^Format[ \t]*:[ \t]*(AVC|HEVC)[ \t]*\r?$", block)
            if fmt:
                codec = {"avc": "H264", "hevc": "HEVC"}[fmt[1].lower()]
    if not audio:
        for section, block in zip(sections[1::2], sections[2::2]):
            if section.casefold() != "audio":
                continue
            fmt = re.search(r"(?im)^Format[ \t]*:[ \t]*([^\r\n]+)", block)
            layout = re.search(r"(?im)^(?:Channel layout|Agencement des canaux)[ \t]*:[ \t]*L[ \t]+R[ \t]*\r?$", block)
            audio.append(["", fmt[1].strip() if fmt else "", "2.0" if layout else "", ""])
    french_variants = {
        match[1].upper() if (match := re.match(r"\s*(VFF|VFQ|VFI|VOF)\b", fields[-1], re.I)) else ""
        for fields in audio
        if re.fullmatch(r"\s*(?:fr|fra|fre)(?:[-_][a-z0-9]+)*\s*", fields[0], re.I)
    }
    variant = french_variants.pop() if len(french_variants) == 1 else ""
    track_codecs = ["aac" if norm(fields[1]) == "aaclc" else norm(fields[1])
                    for fields in audio if len(fields) >= 2]
    distinct = set(track_codecs)
    if len(distinct) > 1:
        return depth, codec, "", True, variant
    tag = codecs.get(track_codecs[0], "") if audio and len(track_codecs) == len(audio) else ""
    if tag:
        layouts = []
        for fields in audio:
            layout = next((match[1] for field in fields[2:-1]
                           if (match := re.fullmatch(r"([1-9]\.[01])(?:\([^)]*\))?", field.strip()))), "")
            layouts.append(layout)
        if layouts[0] and len(set(layouts)) == 1:
            tag += layouts[0]
    return depth, codec, tag, False, variant


def main_video_file(paths: Iterable[tuple[Optional[Path], int]]) -> Optional[Path]:
    """Le plus gros fichier vidéo d'un torrent (celui que MediaInfo lira)."""
    best: Optional[tuple[int, Path]] = None
    for path, size in paths:
        if path is None or path.suffix.lower() not in VIDEO_EXTENSIONS:
            continue
        if best is None or size > best[0]:
            best = (size, path)
    return best[1] if best else None


def read_nfo_text(path: Optional[Path], limit: int = 256 * 1024) -> str:
    if path is None:
        return ""
    try:
        data = path.read_bytes()[:limit]
    except OSError:
        return ""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp437", "replace")


# ---------------------------------------------------------------------------
# Rapprochement avec les valeurs du site
# ---------------------------------------------------------------------------


@dataclass
class Detection:
    """Valeurs choisies automatiquement, groupe par groupe."""

    by_group: dict[int, list[int]] = field(default_factory=dict)
    sources: dict[int, str] = field(default_factory=dict)  # id de valeur → origine (nom, NFO, MediaInfo)


def match_groups(groups: list[Any], features_by_source: list[tuple[str, list[str]]]) -> Detection:
    """Choisit, pour chaque groupe, les valeurs correspondant aux caractéristiques.

    `groups` : objets AttributeGroup (id, multiple, values {id: (slug, nom)}).
    `features_by_source` : [(origine, [caractéristiques])], de la plus fiable
    à la moins fiable. Pour un groupe à choix unique, la source la plus fiable
    et la caractéristique la plus précise l'emportent.
    """
    detection = Detection()
    for group in groups:
        if group.id is None or not group.values:
            continue
        lookup: dict[str, int] = {}
        for value_id, (slug, name) in group.values.items():
            for key in (norm(slug), norm(name.replace("+", "plus"))):
                if key and key not in lookup:
                    lookup[key] = value_id

        chosen: list[int] = []
        subtitle_group = norm(group.slug) in {"soustitres", "subtitle", "subtitles"}
        audio_language_group = norm(group.slug) in {"langueaudio", "langue", "audiolanguage"}
        for origin, features in features_by_source:
            if audio_language_group and origin in {"NFO", "MediaInfo", "NFO échantillonné"} and "multi" in features and "multi" in lookup:
                value_id = lookup["multi"]
                chosen = [value_id]
                detection.sources.setdefault(value_id, origin)
                break
            for feature in features:
                if subtitle_group and not feature.startswith("sub_"):
                    continue
                if not subtitle_group and feature.startswith("sub_"):
                    continue
                if feature.startswith("_"):
                    continue
                for candidate in VALUE_SYNONYMS.get(feature, [feature]):
                    value_id = lookup.get(candidate)
                    if value_id is not None:
                        if value_id not in chosen:
                            chosen.append(value_id)
                            detection.sources.setdefault(value_id, origin)
                        break
            if subtitle_group and "_subtitle_tracks_known" in features:
                break
            if chosen and (not group.multiple or (origin == "MediaInfo" and not audio_language_group)):
                break
        if chosen:
            detection.by_group[group.id] = chosen if group.multiple else chosen[:1]
    return detection
