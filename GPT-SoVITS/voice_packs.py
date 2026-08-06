# Voice pack discovery and loading.
#
# A "voice pack" is a directory containing a manifest.json that describes one
# selectable voice as a bundle: the GPT-SoVITS fine-tuned weight pair, the
# reference audio presets (emotion styles) with their transcript, and
# optionally an RVC voice-conversion model. The TTS reference audio/text are
# part of the bundle because they leak into both timbre and prosody of the
# generated audio, so they must always switch together with the weights.
#
# Manifest layout (schema_version 1):
# {
#   "schema_version": 1,
#   "id": "zundamon",
#   "display_name": "Zundamon",
#   "tts": {
#     "gpt_weights": "<path>",
#     "sovits_weights": "<path>",
#     "reference_text": "...",
#     "reference_language": "Japanese",
#     "emotion_presets": [{"label": "Neutral", "audio": "<path>"}, ...]
#   },
#   "rvc": {"weights": "<path>", "index": "<path or omitted>"},
#   "ui": {"background_image": "<path>", "credit_notice": "..."}
# }
#
# All paths are resolved relative to the manifest's directory (absolute paths
# are used as-is), so a pack can either be self-contained or point at model
# files installed elsewhere in the repository.

import json
import os
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

MANIFEST_FILENAME = "manifest.json"
SUPPORTED_SCHEMA_VERSION = 1


class VoicePackError(Exception):
    """Raised when a voice pack manifest is missing or invalid."""


@dataclass(frozen=True)
class EmotionPreset:
    label: str
    audio_path: str


@dataclass(frozen=True)
class TTSVoiceConfig:
    gpt_weights_path: str
    sovits_weights_path: str
    reference_text: str
    reference_language: str
    emotion_presets: Tuple[EmotionPreset, ...]


@dataclass(frozen=True)
class RVCVoiceConfig:
    weights_path: str
    # Empty string means "convert without a retrieval index".
    index_path: str


@dataclass(frozen=True)
class VoicePackUI:
    background_image_path: Optional[str] = None
    credit_notice: Optional[str] = None


@dataclass(frozen=True)
class VoicePack:
    pack_id: str
    display_name: str
    root_dir: str
    tts: Optional[TTSVoiceConfig]
    rvc: Optional[RVCVoiceConfig]
    ui: VoicePackUI

    def missing_files(self) -> List[str]:
        """Return model/audio files referenced by the manifest that do not
        exist on disk. UI-only assets (background image) are excluded because
        the app degrades gracefully without them."""
        missing: List[str] = []
        if self.tts is not None:
            for path in [self.tts.gpt_weights_path, self.tts.sovits_weights_path]:
                if not os.path.isfile(path):
                    missing.append(path)
            for preset in self.tts.emotion_presets:
                if not os.path.isfile(preset.audio_path):
                    missing.append(preset.audio_path)
        if self.rvc is not None:
            if not os.path.isfile(self.rvc.weights_path):
                missing.append(self.rvc.weights_path)
            if self.rvc.index_path and not os.path.isfile(self.rvc.index_path):
                missing.append(self.rvc.index_path)
        return missing


def _resolve_path(root_dir: str, value: str) -> str:
    if os.path.isabs(value):
        return os.path.normpath(value)
    return os.path.normpath(os.path.join(root_dir, value))


def _require_str(obj: Dict[str, Any], key: str, context: str) -> str:
    value = obj.get(key)
    if not isinstance(value, str) or not value.strip():
        raise VoicePackError(f"{context}: '{key}' must be a non-empty string")
    return value


def _parse_tts(section: Any, root_dir: str, context: str) -> TTSVoiceConfig:
    if not isinstance(section, dict):
        raise VoicePackError(f"{context}: 'tts' must be an object")
    presets_raw = section.get("emotion_presets")
    if not isinstance(presets_raw, list) or not presets_raw:
        raise VoicePackError(f"{context}: 'tts.emotion_presets' must be a non-empty list")
    presets: List[EmotionPreset] = []
    seen_labels: set = set()
    for i, item in enumerate(presets_raw):
        if not isinstance(item, dict):
            raise VoicePackError(f"{context}: 'tts.emotion_presets[{i}]' must be an object")
        label = _require_str(item, "label", f"{context} tts.emotion_presets[{i}]")
        audio = _require_str(item, "audio", f"{context} tts.emotion_presets[{i}]")
        if label in seen_labels:
            raise VoicePackError(f"{context}: duplicate emotion preset label '{label}'")
        seen_labels.add(label)
        presets.append(EmotionPreset(label=label, audio_path=_resolve_path(root_dir, audio)))
    return TTSVoiceConfig(
        gpt_weights_path=_resolve_path(root_dir, _require_str(section, "gpt_weights", f"{context} tts")),
        sovits_weights_path=_resolve_path(root_dir, _require_str(section, "sovits_weights", f"{context} tts")),
        reference_text=_require_str(section, "reference_text", f"{context} tts"),
        reference_language=_require_str(section, "reference_language", f"{context} tts"),
        emotion_presets=tuple(presets),
    )


def _parse_rvc(section: Any, root_dir: str, context: str) -> RVCVoiceConfig:
    if not isinstance(section, dict):
        raise VoicePackError(f"{context}: 'rvc' must be an object")
    weights = _require_str(section, "weights", f"{context} rvc")
    index_value = section.get("index", "")
    if index_value is None:
        index_value = ""
    if not isinstance(index_value, str):
        raise VoicePackError(f"{context}: 'rvc.index' must be a string when present")
    return RVCVoiceConfig(
        weights_path=_resolve_path(root_dir, weights),
        index_path=_resolve_path(root_dir, index_value) if index_value.strip() else "",
    )


def _parse_ui(section: Any, root_dir: str, context: str) -> VoicePackUI:
    if section is None:
        return VoicePackUI()
    if not isinstance(section, dict):
        raise VoicePackError(f"{context}: 'ui' must be an object")
    background = section.get("background_image")
    if background is not None and (not isinstance(background, str) or not background.strip()):
        raise VoicePackError(f"{context}: 'ui.background_image' must be a non-empty string when present")
    credit = section.get("credit_notice")
    if credit is not None and (not isinstance(credit, str) or not credit.strip()):
        raise VoicePackError(f"{context}: 'ui.credit_notice' must be a non-empty string when present")
    return VoicePackUI(
        background_image_path=_resolve_path(root_dir, background) if background else None,
        credit_notice=credit,
    )


def load_voice_pack(pack_dir: str) -> VoicePack:
    """Load and validate a single voice pack directory.

    Raises VoicePackError with a human-readable message on any problem with
    the manifest itself. Missing model files are NOT an error here; they are
    reported separately via VoicePack.missing_files() so the UI can list a
    pack whose weights are not downloaded yet.
    """
    manifest_path = os.path.join(pack_dir, MANIFEST_FILENAME)
    context = f"voice pack '{os.path.basename(pack_dir)}'"
    if not os.path.isfile(manifest_path):
        raise VoicePackError(f"{context}: {MANIFEST_FILENAME} not found in {pack_dir}")
    try:
        # utf-8-sig tolerates a UTF-8 BOM (e.g. manifests saved with Windows
        # Notepad) and reads plain UTF-8 unchanged
        with open(manifest_path, "r", encoding="utf-8-sig") as f:
            manifest = json.load(f)
    except (OSError, ValueError) as e:
        raise VoicePackError(f"{context}: failed to read manifest: {e}")
    if not isinstance(manifest, dict):
        raise VoicePackError(f"{context}: manifest root must be an object")

    schema_version = manifest.get("schema_version")
    if schema_version != SUPPORTED_SCHEMA_VERSION:
        raise VoicePackError(
            f"{context}: unsupported schema_version {schema_version!r} "
            f"(supported: {SUPPORTED_SCHEMA_VERSION})"
        )

    pack_id = _require_str(manifest, "id", context)
    display_name = _require_str(manifest, "display_name", context)

    root_dir = os.path.abspath(pack_dir)
    tts = _parse_tts(manifest["tts"], root_dir, context) if "tts" in manifest else None
    rvc = _parse_rvc(manifest["rvc"], root_dir, context) if "rvc" in manifest else None
    if tts is None and rvc is None:
        raise VoicePackError(f"{context}: at least one of 'tts' or 'rvc' must be defined")
    ui = _parse_ui(manifest.get("ui"), root_dir, context)

    return VoicePack(
        pack_id=pack_id,
        display_name=display_name,
        root_dir=root_dir,
        tts=tts,
        rvc=rvc,
        ui=ui,
    )


def discover_voice_packs(voices_dir: str) -> Tuple[List[VoicePack], List[str]]:
    """Scan voices_dir for pack subdirectories containing a manifest.json.

    Returns (packs sorted by display name, warning messages for directories
    that looked like packs but failed to load). A missing or empty voices_dir
    yields ([], []) — the caller decides the fallback.
    """
    packs: List[VoicePack] = []
    warnings: List[str] = []
    if not os.path.isdir(voices_dir):
        return packs, warnings
    seen_ids: Dict[str, str] = {}
    for entry in sorted(os.listdir(voices_dir)):
        pack_dir = os.path.join(voices_dir, entry)
        if not os.path.isdir(pack_dir):
            continue
        if not os.path.isfile(os.path.join(pack_dir, MANIFEST_FILENAME)):
            continue
        try:
            pack = load_voice_pack(pack_dir)
        except VoicePackError as e:
            warnings.append(str(e))
            continue
        if pack.pack_id in seen_ids:
            warnings.append(
                f"voice pack '{entry}': duplicate id '{pack.pack_id}' "
                f"(already provided by '{seen_ids[pack.pack_id]}'); skipped"
            )
            continue
        seen_ids[pack.pack_id] = entry
        packs.append(pack)
    packs.sort(key=lambda p: (p.display_name, p.pack_id))
    return packs, warnings


def _first_existing_or_fallback(preferred: str, directory: str, extension: str) -> str:
    """Return preferred if it exists; otherwise the first file in directory
    with the given extension in sorted order; otherwise empty string.

    Deterministic variant of the historical RVC auto-discovery, which used
    unsorted os.listdir() order (filesystem-dependent). See
    docs/design/voice-pack/architecture.md §3 for the rationale."""
    if os.path.isfile(preferred):
        return preferred
    if os.path.isdir(directory):
        for name in sorted(os.listdir(directory)):
            if name.endswith(extension):
                return os.path.join(directory, name)
    return ""


def legacy_zundamon_pack(gpt_sovits_dir: str) -> VoicePack:
    """Fallback pack reproducing the historical hardcoded Zundamon setup, so
    the app keeps working even when the voices/ directory is absent."""
    root = os.path.abspath(gpt_sovits_dir)
    rvc_assets = os.path.join(root, "Retrieval-based-Voice-Conversion-WebUI", "assets")
    rvc_weights = _first_existing_or_fallback(
        os.path.join(rvc_assets, "weights", "train-0814-2.pth"),
        os.path.join(rvc_assets, "weights"),
        ".pth",
    )
    rvc_index = _first_existing_or_fallback(
        os.path.join(rvc_assets, "indices", "train-0814-2_IVF256_Flat_nprobe_1_train-0814-2_v2.index"),
        os.path.join(rvc_assets, "indices"),
        ".index",
    )
    preset_files = [
        ("Neutral", "01_ref_emoNormal026.wav"),
        ("Sweet", "02_ref_emoAma026.wav"),
        ("Snippy", "03_ref_emoTsun026.wav"),
        ("Sexy", "04_ref_emoSexy026.wav"),
        ("Whispering", "05_ref_emoSasa026.wav"),
        ("Murmuring", "06_ref_emoMurmur026.wav"),
        ("Exhausted", "07_ref_emoHero026.wav"),
        ("Sobbing", "08_ref_emoSobbing026.wav"),
    ]
    return VoicePack(
        pack_id="zundamon",
        display_name="Zundamon",
        root_dir=root,
        tts=TTSVoiceConfig(
            gpt_weights_path=os.path.join(root, "zundamon_GPT-SoVITS", "GPT_weights_v2", "zudamon_style_1-e15.ckpt"),
            sovits_weights_path=os.path.join(root, "zundamon_GPT-SoVITS", "SoVITS_weights_v2", "zudamon_style_1_e8_s96.pth"),
            reference_text="私はいつもミネラルウォーターを持ち歩いています。",
            reference_language="Japanese",
            emotion_presets=tuple(
                EmotionPreset(label=label, audio_path=os.path.join(root, "reference_audios", filename))
                for label, filename in preset_files
            ),
        ),
        rvc=RVCVoiceConfig(
            # Empty weights_path (no .pth installed) is reported by
            # missing_files() and disables conversion in the UI.
            weights_path=rvc_weights or os.path.join(rvc_assets, "weights", "train-0814-2.pth"),
            index_path=rvc_index,
        ),
        ui=VoicePackUI(
            background_image_path=os.path.join(root, "imgs", "zundamon_img.png"),
            credit_notice="If you publish audio content using Zundamon from this software, please display the credit 'VOICEGER:Zundamon' near the content.",
        ),
    )
