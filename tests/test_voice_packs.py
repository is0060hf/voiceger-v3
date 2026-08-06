"""
ボイスパック機能（音声モデル差し替え）- テストコード

対応要件: docs/spec/voice-pack-requirements.md
対応設計: docs/design/voice-pack/architecture.md
"""

import json
import os
import sys
import importlib.util

import pytest

# voice_packs のインポート（既存テストと同じ importlib 直読み方式）
GPT_SOVITS_DIR = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "GPT-SoVITS")
)
spec = importlib.util.spec_from_file_location(
    "voice_packs", os.path.join(GPT_SOVITS_DIR, "voice_packs.py")
)
voice_packs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(voice_packs)

VoicePackError = voice_packs.VoicePackError


def make_manifest(**overrides):
    """有効なマニフェスト dict を生成し、overrides で上書きする。"""
    manifest = {
        "schema_version": 1,
        "id": "testvoice",
        "display_name": "Test Voice",
        "tts": {
            "gpt_weights": "models/gpt.ckpt",
            "sovits_weights": "models/sovits.pth",
            "reference_text": "テスト用の参照文です。",
            "reference_language": "Japanese",
            "emotion_presets": [
                {"label": "Neutral", "audio": "ref/neutral.wav"},
                {"label": "Happy", "audio": "ref/happy.wav"},
            ],
        },
        "rvc": {
            "weights": "rvc/voice.pth",
            "index": "rvc/voice.index",
        },
        "ui": {
            "background_image": "img/bg.png",
            "credit_notice": "Test credit",
        },
    }
    manifest.update(overrides)
    return manifest


def write_pack(root, pack_dirname, manifest):
    """root/pack_dirname/manifest.json を書き、パックディレクトリを返す。"""
    pack_dir = root / pack_dirname
    pack_dir.mkdir(parents=True, exist_ok=True)
    (pack_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
    )
    return pack_dir


# ---------------------------------------------------------------------------
# REQ-U-101/102: マニフェスト読込とパス解決
# ---------------------------------------------------------------------------

class TestLoadVoicePack:
    def test_full_manifest_loads_with_resolved_paths(self, tmp_path):
        pack_dir = write_pack(tmp_path, "testvoice", make_manifest())
        pack = voice_packs.load_voice_pack(str(pack_dir))

        assert pack.pack_id == "testvoice"
        assert pack.display_name == "Test Voice"
        # 相対パスはマニフェストのディレクトリ基準で解決される（REQ-U-102）
        assert pack.tts.gpt_weights_path == str(pack_dir / "models" / "gpt.ckpt")
        assert pack.tts.sovits_weights_path == str(pack_dir / "models" / "sovits.pth")
        assert pack.tts.reference_text == "テスト用の参照文です。"
        assert pack.tts.reference_language == "Japanese"
        assert [p.label for p in pack.tts.emotion_presets] == ["Neutral", "Happy"]
        assert pack.tts.emotion_presets[0].audio_path == str(pack_dir / "ref" / "neutral.wav")
        assert pack.rvc.weights_path == str(pack_dir / "rvc" / "voice.pth")
        assert pack.rvc.index_path == str(pack_dir / "rvc" / "voice.index")
        assert pack.ui.background_image_path == str(pack_dir / "img" / "bg.png")
        assert pack.ui.credit_notice == "Test credit"

    def test_absolute_paths_are_kept(self, tmp_path):
        abs_ckpt = str(tmp_path / "elsewhere" / "gpt.ckpt")
        manifest = make_manifest()
        manifest["tts"]["gpt_weights"] = abs_ckpt
        pack_dir = write_pack(tmp_path, "testvoice", manifest)
        pack = voice_packs.load_voice_pack(str(pack_dir))
        assert pack.tts.gpt_weights_path == abs_ckpt

    def test_relative_parent_paths_are_normalized(self, tmp_path):
        manifest = make_manifest()
        manifest["tts"]["gpt_weights"] = "../shared/gpt.ckpt"
        pack_dir = write_pack(tmp_path, "testvoice", manifest)
        pack = voice_packs.load_voice_pack(str(pack_dir))
        assert pack.tts.gpt_weights_path == str(tmp_path / "shared" / "gpt.ckpt")

    def test_rvc_index_omitted_means_no_index(self, tmp_path):
        manifest = make_manifest()
        del manifest["rvc"]["index"]
        pack_dir = write_pack(tmp_path, "testvoice", manifest)
        pack = voice_packs.load_voice_pack(str(pack_dir))
        assert pack.rvc.index_path == ""

    def test_tts_only_pack_is_valid(self, tmp_path):
        manifest = make_manifest()
        del manifest["rvc"]
        pack_dir = write_pack(tmp_path, "testvoice", manifest)
        pack = voice_packs.load_voice_pack(str(pack_dir))
        assert pack.rvc is None
        assert pack.tts is not None

    def test_rvc_only_pack_is_valid(self, tmp_path):
        manifest = make_manifest()
        del manifest["tts"]
        pack_dir = write_pack(tmp_path, "testvoice", manifest)
        pack = voice_packs.load_voice_pack(str(pack_dir))
        assert pack.tts is None
        assert pack.rvc is not None

    def test_bom_manifest_is_accepted(self, tmp_path):
        # Windows のメモ帳等が付ける UTF-8 BOM 付き manifest も読めること
        pack_dir = tmp_path / "bomvoice"
        pack_dir.mkdir()
        payload = json.dumps(make_manifest(id="bomvoice"), ensure_ascii=False)
        (pack_dir / "manifest.json").write_bytes(b"\xef\xbb\xbf" + payload.encode("utf-8"))
        pack = voice_packs.load_voice_pack(str(pack_dir))
        assert pack.pack_id == "bomvoice"

    def test_ui_section_optional(self, tmp_path):
        manifest = make_manifest()
        del manifest["ui"]
        pack_dir = write_pack(tmp_path, "testvoice", manifest)
        pack = voice_packs.load_voice_pack(str(pack_dir))
        assert pack.ui.background_image_path is None
        assert pack.ui.credit_notice is None


# ---------------------------------------------------------------------------
# REQ-N-101: 不正マニフェストは VoicePackError
# ---------------------------------------------------------------------------

class TestInvalidManifests:
    def test_missing_manifest_file(self, tmp_path):
        pack_dir = tmp_path / "empty"
        pack_dir.mkdir()
        with pytest.raises(VoicePackError, match="empty"):
            voice_packs.load_voice_pack(str(pack_dir))

    def test_broken_json(self, tmp_path):
        pack_dir = tmp_path / "broken"
        pack_dir.mkdir()
        (pack_dir / "manifest.json").write_text("{not json", encoding="utf-8")
        with pytest.raises(VoicePackError, match="broken"):
            voice_packs.load_voice_pack(str(pack_dir))

    @pytest.mark.parametrize("bad_version", [0, 2, "1", None])
    def test_unsupported_schema_version(self, tmp_path, bad_version):
        manifest = make_manifest(schema_version=bad_version)
        pack_dir = write_pack(tmp_path, "badver", manifest)
        with pytest.raises(VoicePackError, match="schema_version"):
            voice_packs.load_voice_pack(str(pack_dir))

    @pytest.mark.parametrize("missing_key", ["id", "display_name"])
    def test_missing_required_top_level_key(self, tmp_path, missing_key):
        manifest = make_manifest()
        del manifest[missing_key]
        pack_dir = write_pack(tmp_path, "badtop", manifest)
        with pytest.raises(VoicePackError, match=missing_key):
            voice_packs.load_voice_pack(str(pack_dir))

    def test_neither_tts_nor_rvc(self, tmp_path):
        manifest = make_manifest()
        del manifest["tts"]
        del manifest["rvc"]
        pack_dir = write_pack(tmp_path, "nothing", manifest)
        with pytest.raises(VoicePackError, match="tts"):
            voice_packs.load_voice_pack(str(pack_dir))

    def test_empty_emotion_presets(self, tmp_path):
        manifest = make_manifest()
        manifest["tts"]["emotion_presets"] = []
        pack_dir = write_pack(tmp_path, "nopresets", manifest)
        with pytest.raises(VoicePackError, match="emotion_presets"):
            voice_packs.load_voice_pack(str(pack_dir))

    def test_duplicate_preset_labels(self, tmp_path):
        manifest = make_manifest()
        manifest["tts"]["emotion_presets"] = [
            {"label": "Neutral", "audio": "a.wav"},
            {"label": "Neutral", "audio": "b.wav"},
        ]
        pack_dir = write_pack(tmp_path, "duplabel", manifest)
        with pytest.raises(VoicePackError, match="Neutral"):
            voice_packs.load_voice_pack(str(pack_dir))

    @pytest.mark.parametrize(
        "missing_key",
        ["gpt_weights", "sovits_weights", "reference_text", "reference_language"],
    )
    def test_missing_tts_key(self, tmp_path, missing_key):
        manifest = make_manifest()
        del manifest["tts"][missing_key]
        pack_dir = write_pack(tmp_path, "badtts", manifest)
        with pytest.raises(VoicePackError, match=missing_key):
            voice_packs.load_voice_pack(str(pack_dir))

    def test_rvc_without_weights(self, tmp_path):
        manifest = make_manifest()
        del manifest["rvc"]["weights"]
        pack_dir = write_pack(tmp_path, "badrvc", manifest)
        with pytest.raises(VoicePackError, match="weights"):
            voice_packs.load_voice_pack(str(pack_dir))


# ---------------------------------------------------------------------------
# REQ-U-101 / REQ-N-101: 探索
# ---------------------------------------------------------------------------

class TestDiscoverVoicePacks:
    def test_missing_voices_dir(self, tmp_path):
        packs, warnings = voice_packs.discover_voice_packs(str(tmp_path / "nonexistent"))
        assert packs == []
        assert warnings == []

    def test_packs_sorted_by_display_name(self, tmp_path):
        write_pack(tmp_path, "b_dir", make_manifest(id="voice_b", display_name="Bravo"))
        write_pack(tmp_path, "a_dir", make_manifest(id="voice_a", display_name="Alpha"))
        packs, warnings = voice_packs.discover_voice_packs(str(tmp_path))
        assert [p.display_name for p in packs] == ["Alpha", "Bravo"]
        assert warnings == []

    def test_invalid_pack_is_skipped_with_warning(self, tmp_path):
        write_pack(tmp_path, "good", make_manifest(id="good", display_name="Good"))
        bad_dir = tmp_path / "bad"
        bad_dir.mkdir()
        (bad_dir / "manifest.json").write_text("{broken", encoding="utf-8")
        packs, warnings = voice_packs.discover_voice_packs(str(tmp_path))
        assert [p.pack_id for p in packs] == ["good"]
        assert len(warnings) == 1
        assert "bad" in warnings[0]

    def test_duplicate_ids_keep_first_and_warn(self, tmp_path):
        write_pack(tmp_path, "dir1", make_manifest(id="dup", display_name="First"))
        write_pack(tmp_path, "dir2", make_manifest(id="dup", display_name="Second"))
        packs, warnings = voice_packs.discover_voice_packs(str(tmp_path))
        assert [p.display_name for p in packs] == ["First"]
        assert len(warnings) == 1
        assert "dup" in warnings[0]

    def test_non_pack_entries_are_ignored(self, tmp_path):
        write_pack(tmp_path, "real", make_manifest(id="real", display_name="Real"))
        (tmp_path / "no_manifest_dir").mkdir()
        (tmp_path / "stray_file.txt").write_text("x", encoding="utf-8")
        packs, warnings = voice_packs.discover_voice_packs(str(tmp_path))
        assert [p.pack_id for p in packs] == ["real"]
        assert warnings == []


# ---------------------------------------------------------------------------
# REQ-N-102: 欠損ファイル報告
# ---------------------------------------------------------------------------

class TestMissingFiles:
    def test_all_files_missing_are_listed(self, tmp_path):
        pack_dir = write_pack(tmp_path, "testvoice", make_manifest())
        pack = voice_packs.load_voice_pack(str(pack_dir))
        missing = pack.missing_files()
        # TTS 重み2 + プリセット音声2 + RVC 重み1 + index1 = 6
        assert len(missing) == 6
        assert pack.tts.gpt_weights_path in missing
        assert pack.rvc.index_path in missing

    def test_no_missing_when_files_exist(self, tmp_path):
        pack_dir = write_pack(tmp_path, "testvoice", make_manifest())
        for rel in [
            "models/gpt.ckpt",
            "models/sovits.pth",
            "ref/neutral.wav",
            "ref/happy.wav",
            "rvc/voice.pth",
            "rvc/voice.index",
        ]:
            target = pack_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"dummy")
        pack = voice_packs.load_voice_pack(str(pack_dir))
        assert pack.missing_files() == []

    def test_background_image_is_excluded(self, tmp_path):
        # 設計判断: UI 背景画像は生成品質に影響せず無地フォールバックがあるため
        # missing_files の対象外（docs/design/voice-pack/architecture.md §3）
        pack_dir = write_pack(tmp_path, "testvoice", make_manifest())
        pack = voice_packs.load_voice_pack(str(pack_dir))
        assert not os.path.exists(pack.ui.background_image_path)
        assert pack.ui.background_image_path not in pack.missing_files()

    def test_empty_index_is_not_reported(self, tmp_path):
        manifest = make_manifest()
        del manifest["rvc"]["index"]
        pack_dir = write_pack(tmp_path, "testvoice", manifest)
        pack = voice_packs.load_voice_pack(str(pack_dir))
        assert "" not in pack.missing_files()


# ---------------------------------------------------------------------------
# REQ-C-101/102: レガシー互換パック
# ---------------------------------------------------------------------------

class TestLegacyZundamonPack:
    def _make_root(self, tmp_path):
        root = tmp_path / "GPT-SoVITS"
        (root / "Retrieval-based-Voice-Conversion-WebUI" / "assets" / "weights").mkdir(parents=True)
        (root / "Retrieval-based-Voice-Conversion-WebUI" / "assets" / "indices").mkdir(parents=True)
        return root

    def test_static_structure(self, tmp_path):
        root = self._make_root(tmp_path)
        pack = voice_packs.legacy_zundamon_pack(str(root))
        assert pack.pack_id == "zundamon"
        assert pack.tts.gpt_weights_path == str(
            root / "zundamon_GPT-SoVITS" / "GPT_weights_v2" / "zudamon_style_1-e15.ckpt"
        )
        assert pack.tts.sovits_weights_path == str(
            root / "zundamon_GPT-SoVITS" / "SoVITS_weights_v2" / "zudamon_style_1_e8_s96.pth"
        )
        assert pack.tts.reference_text == "私はいつもミネラルウォーターを持ち歩いています。"
        assert pack.tts.reference_language == "Japanese"
        assert [p.label for p in pack.tts.emotion_presets] == [
            "Neutral", "Sweet", "Snippy", "Sexy",
            "Whispering", "Murmuring", "Exhausted", "Sobbing",
        ]
        assert all(
            p.audio_path.startswith(str(root / "reference_audios"))
            for p in pack.tts.emotion_presets
        )

    def test_preferred_rvc_files_win(self, tmp_path):
        root = self._make_root(tmp_path)
        weights_dir = root / "Retrieval-based-Voice-Conversion-WebUI" / "assets" / "weights"
        indices_dir = root / "Retrieval-based-Voice-Conversion-WebUI" / "assets" / "indices"
        (weights_dir / "aaa_first.pth").write_bytes(b"x")
        (weights_dir / "train-0814-2.pth").write_bytes(b"x")
        preferred_index = "train-0814-2_IVF256_Flat_nprobe_1_train-0814-2_v2.index"
        (indices_dir / "aaa_first.index").write_bytes(b"x")
        (indices_dir / preferred_index).write_bytes(b"x")
        pack = voice_packs.legacy_zundamon_pack(str(root))
        assert pack.rvc.weights_path == str(weights_dir / "train-0814-2.pth")
        assert pack.rvc.index_path == str(indices_dir / preferred_index)

    def test_sorted_fallback_when_preferred_missing(self, tmp_path):
        # REQ-C-102-2: フォールバックはソート順で決定的に選ぶ
        root = self._make_root(tmp_path)
        weights_dir = root / "Retrieval-based-Voice-Conversion-WebUI" / "assets" / "weights"
        (weights_dir / "zzz.pth").write_bytes(b"x")
        (weights_dir / "aaa.pth").write_bytes(b"x")
        pack = voice_packs.legacy_zundamon_pack(str(root))
        assert pack.rvc.weights_path == str(weights_dir / "aaa.pth")
        assert pack.rvc.index_path == ""

    def test_no_rvc_files_reports_missing(self, tmp_path):
        # REQ-C-102-1: RVC 不在でもパック生成は成功し、欠損として報告される
        root = self._make_root(tmp_path)
        pack = voice_packs.legacy_zundamon_pack(str(root))
        assert pack.rvc.weights_path.endswith("train-0814-2.pth")
        assert pack.rvc.weights_path in pack.missing_files()


# ---------------------------------------------------------------------------
# REQ-C-101: 同梱 zundamon マニフェストとレガシーパックの等価性（parity）
# ---------------------------------------------------------------------------

class TestShippedZundamonManifest:
    def test_shipped_manifest_matches_legacy_pack(self):
        voices_dir = os.path.join(GPT_SOVITS_DIR, "voices")
        packs, warnings = voice_packs.discover_voice_packs(voices_dir)
        assert warnings == []
        assert "zundamon" in [p.pack_id for p in packs]
        shipped = next(p for p in packs if p.pack_id == "zundamon")
        legacy = voice_packs.legacy_zundamon_pack(GPT_SOVITS_DIR)

        # TTS: 重み・参照テキスト・言語・プリセット（ラベルとパス）が一致
        assert shipped.tts.gpt_weights_path == legacy.tts.gpt_weights_path
        assert shipped.tts.sovits_weights_path == legacy.tts.sovits_weights_path
        assert shipped.tts.reference_text == legacy.tts.reference_text
        assert shipped.tts.reference_language == legacy.tts.reference_language
        assert [
            (p.label, p.audio_path) for p in shipped.tts.emotion_presets
        ] == [
            (p.label, p.audio_path) for p in legacy.tts.emotion_presets
        ]

        # RVC: 従来の優先ファイル名を指す（レガシーの動的フォールバックとは
        # 独立に、出荷マニフェストは明示的に優先ファイルを指定する）
        assert os.path.basename(shipped.rvc.weights_path) == "train-0814-2.pth"
        assert os.path.basename(shipped.rvc.index_path) == (
            "train-0814-2_IVF256_Flat_nprobe_1_train-0814-2_v2.index"
        )

        # UI: 背景・クレジットが一致
        assert shipped.ui.background_image_path == legacy.ui.background_image_path
        assert shipped.ui.credit_notice == legacy.ui.credit_notice
