# ボイスパック機能 - 設計書

分類: 社内向け（クライアント提示不可）

## ドキュメント情報
- **作成日**: 2026-08-06
- **バージョン**: 1.0（2026-08-06 ユーザー承認済み）
- **対応要件**: docs/spec/voice-pack-requirements.md
- **実装**: `GPT-SoVITS/voice_packs.py`（純粋ロジック）、`GPT-SoVITS/zundamon_webui.py`（UI統合）、`GPT-SoVITS/voices/zundamon/manifest.json`（同梱パック）

---

## 1. 背景（モデル構成の事実）

GPT-SoVITS の推論は次の4層で構成される（コード検証済み）:

| 構成要素 | 役割 | 話者固有か |
|---|---|---|
| テキストフロントエンド（pyopenjtalk 規則処理） | 単語の読み・アクセント核決定 | 共有（差し替え不要） |
| GPT 重み（.ckpt） | イントネーション・リズムの実現 | 話者固有 |
| SoVITS 重み（.pth） | 声質・波形生成 | 話者固有 |
| リファレンス音声 + 書き起こし | 声質・韻律の両方に影響（GPT 段のプロンプト + SoVITS 段の音色条件） | 話者固有 |

RVC（Voice Conversion）は HuBERT / RMVPE（共有）と .pth / .index（話者固有）に分かれる。

**設計判断の核**: 話者固有要素（GPT 重み・SoVITS 重み・リファレンス音声・
テキスト・RVC 重み・index）は個別に差し替え可能にせず、**1つのボイスパックと
して束で切り替える**。片方だけの差し替えは音質崩壊・別人化を招くため許さない。

## 2. manifest.json スキーマ（schema_version 1・外部契約）

ボイスパック作成者が手書きするファイル。全キーの仕様:

| キー | 型 | 必須 | 意味 |
|---|---|---|---|
| `schema_version` | int | ✓ | `1` 固定。不一致は読込エラー |
| `id` | str | ✓ | パック識別子（voices/ 内で一意。重複時は先勝ちで後続を警告スキップ） |
| `display_name` | str | ✓ | UI 表示名 |
| `tts` | obj | △* | TTS 定義（無ければ TTS タブ無効） |
| `tts.gpt_weights` | str | ✓ | GPT 重み .ckpt へのパス |
| `tts.sovits_weights` | str | ✓ | SoVITS 重み .pth へのパス |
| `tts.reference_text` | str | ✓ | リファレンス音声の書き起こし |
| `tts.reference_language` | str | ✓ | 書き起こしの言語（inference_webui の言語名） |
| `tts.emotion_presets` | list | ✓ | 1件以上。`{"label": str, "audio": str}`。label は重複不可 |
| `rvc` | obj | △* | RVC 定義（無ければ VC タブ無効） |
| `rvc.weights` | str | ✓ | RVC 重み .pth へのパス |
| `rvc.index` | str | - | faiss index へのパス。省略/空は index なしで変換 |
| `ui` | obj | - | UI アセット |
| `ui.background_image` | str | - | 背景画像（欠損時は無地フォールバック） |
| `ui.credit_notice` | str | - | フッターの利用規約文（無ければ汎用文言） |

△* … `tts` と `rvc` の少なくとも一方は必須。

**パス解決規則**: 相対パスはマニフェストのあるディレクトリ基準で解決し
`os.path.normpath` で正規化。絶対パスはそのまま（normpath のみ）。
これによりパックは「自己完結型」（ファイル同梱）と「参照型」（既存設置場所を
`../../` で参照。同梱 zundamon パックがこの形）の両方を表現できる。

**エンコーディング**: manifest.json は UTF-8。Windows メモ帳等が付与する
UTF-8 BOM も許容する（`utf-8-sig` で読込）。

**パス命名の制約**: RVC の `vc_single` は index パス文字列全体に
`"trained"→"added"` の置換を適用する（ベンダーコードの慣習）。このため
**パックのディレクトリ名・ファイルパスに `trained` という文字列を含めない**
こと（含めると index が無警告で不使用になる）。

## 3. モジュール設計（voice_packs.py）

- 依存: 標準ライブラリのみ（json / os / dataclasses / typing）。Python 3.9 互換。
  Streamlit 非依存とし、単体テスト可能な純粋ロジックに隔離する。
- データ型: `VoicePack` / `TTSVoiceConfig` / `RVCVoiceConfig` / `VoicePackUI` /
  `EmotionPreset`（全て frozen dataclass。型逃避なし）
- `load_voice_pack(pack_dir) -> VoicePack`: 検証込み読込。問題は全て
  `VoicePackError`（メッセージにパック名と該当キーを含める。UI がそのまま
  st.warning に流すため文言は仕様の一部）
- `discover_voice_packs(voices_dir) -> (packs, warnings)`: REQ-U-101/N-101。
  不正パックは例外にせず warnings に降格（1つの typo で全体を止めない）
- `VoicePack.missing_files() -> List[str]`: REQ-N-102。**マニフェスト検証
  （構文）とファイル実在検証（配置）を分離**する設計。重みを後から配置する
  運用（README のモデルダウンロード手順）を許容するため、欠損は読込エラーに
  しない。`ui.background_image` は意図的に対象外（UI が無地フォールバックを
  持ち、生成品質に影響しないため）
- `legacy_zundamon_pack(gpt_sovits_dir) -> VoicePack`: REQ-C-101。従来の
  ハードコード構成を再現。RVC 重み/index は「優先ファイル
  （train-0814-2.pth / …_v2.index）→ ソート順で最初の .pth/.index → なし」

### 従来挙動からの意図的変更（REQ-C-102 の実装根拠）

1. **RVC 不在の非致命化**: 旧 `zundamon_webui.py` は assets/weights に .pth が
   無いと起動時 ImportError で VC 全体を停止。新実装はいずれかのパックが RVC
   重みを持てば継続し、欠損はパック単位の UI 警告・変換無効化で表現する。
2. **フォールバックのソート化**: 旧実装の `os.listdir()[0]` は OS/ファイル
   システム依存で非決定的。`sorted()` で決定化した（同一環境で同じモデルが
   選ばれることを保証）。

## 4. UI 統合設計（zundamon_webui.py）

- 起動時: `discover_voice_packs(voices/)` → 0件なら `legacy_zundamon_pack`
  にフォールバック（REQ-C-101）
- ボイス選択: タブ上部の selectbox（2件以上のときのみ表示、REQ-E-101）。
  選択は `st.session_state.selected_voice_id` に保持し、切替時（ユーザー操作・
  パック消失フォールバックの両経路）に TTS 生成状態と VC 変換結果
  （audio_bytes / generation_completed / last_selected_emotion /
  vc_audio_bytes / vc_result_message / note_collection）を
  `_reset_voice_scoped_state()` で一括リセット（REQ-E-102）
- **ウィジェット key 戦略**: Streamlit のkeyなしウィジェットは全パラメータの
  ハッシュが要素IDになり、パラメータ変化で状態が破棄される。このため
  (a) Voice selectbox に固定 key（`index` 変化でIDが変わると切替直後の
  再切替が1回無視されるスナップバックが起きる）、(b) TTS のテキスト入力・
  言語選択に固定 key（リセットで `value`/`index` が変わっても入力を保持）、
  (c) file_uploader の help にボイス名を埋め込まない（切替でアップロードが
  消えるため静的文言とする）
- **直列化**: TTS 重み（inference_webui のモジュールグローバル）と RVC の
  `weight_root` 環境変数・cwd はプロセス共有のため、モデル切替+推論を
  モジュールレベルの `_MODEL_LOCK` で直列化（並行セッションでの別ボイス
  混線防止）
- TTS 生成: `synthesize()` に選択パックの重みパスを引数で渡す。従来の
  「SoVITS_model_path 引数を無視してグローバル定数を使う」バグは修正済み
  （両コールサイトとも引数を使用）
- RVC ロード: 変換実行時に `weight_root` 環境変数をパックの重みのある
  ディレクトリに設定し `get_vc(basename)` を呼ぶ（RVC は weight_root/sid で
  解決するため）。ロード済み重みは `st.session_state.rvc_loaded_weights` で
  追跡し、異なるパスなら再ロード（REQ-E-103）。旧実装の「net_g is None の
  ときだけロード」ゲートはボイス切替に対応できないため置換
- `index_root` / `outside_index_root` は従来値（assets/indices）のまま。
  index は `vc_single(file_index=絶対パス)` で明示指定するため RVC 側の
  自動探索には依存しない
- クレジット表記（フッター）と背景画像は選択パックの ui 定義から取得

## 5. 同梱 zundamon パック

`voices/zundamon/manifest.json` は参照型パックとして従来の設置場所
（`zundamon_GPT-SoVITS/`、`reference_audios/`、RVC `assets/`）を `../../` で
参照する。**既存ユーザーはモデルの再配置なしで移行できる**（REQ US-003）。
レガシーパックと同一構成であることは parity テストで担保する。

## 6. 新ボイスの追加手順（運用）

1. 対象ボイスの GPT-SoVITS ファインチューン済み重みペアを用意
   （学習は本機能のスコープ外）
2. リファレンス音声（3〜10秒、感情ごと）とその書き起こしを用意
3. `voices/<新id>/` を作り、モデル・音声を置き（または既存設置場所を参照し）、
   manifest.json を本設計書 §2 に従って記述
4. アプリを再起動 → 選択 UI に表示される。欠損があれば起動画面に警告が出る
5. RVC でも使う場合は RVC 学習済み .pth（と .index）を `rvc` キーに記述

## 7. 残課題・注意

- docs/機能一覧.md の「ずんだもん専用」記述（システム概要・Voice Conversion 節）
  は本要件承認後に更新が必要（メインチェックアウトの未追跡ファイルのため
  本ブランチからは変更していない）
- メインチェックアウトに `zundamon_webui.py` 等の未コミット変更（torch 2.6+
  対応・FAISS 回避等）が存在する。3-way マージ（base=87113ce）を実測し
  競合 0 件・マージ結果のコンパイル成功を確認済み
- 感情プリセットのラベルはパック間で異なってよい（UI はパックのラベルを
  そのまま表示）。多言語ラベルの i18n は現状スコープ外
