# NucleoStudio

[![License: GPL v2](https://img.shields.io/badge/License-GPL%20v2-blue.svg)](https://www.gnu.org/licenses/old-licenses/gpl-2.0.en.html)
[![Python 3.13+](https://img.shields.io/badge/python-3.13+-blue.svg)](https://www.python.org/downloads/)

NucleoStudio（ヌクレオスタジオ）は、核酸配列の検証・操作、多段階 PCR シミュレーション・自動プライマー設計、および RNA/DNA の二次構造・複合体予測をオフライン完結のデスクトップ UI（`pywebview` + `fornac`）で一元提供するバイオインフォマティクス・アプリケーションです。

---

## 主な機能

### 1. プライマー検証 (Primer Validation)
- **Primer3 + 長鎖 RNAstructure 自動フォールバック**:
  - 60 bp 以下は Primer3 で高速評価し、60 bp を超える長鎖プライマーは自動的に RNAstructure（ヘアピン／ホモダイマー／ヘテロダイマー）へフォールバックして ΔG・二次構造を評価します。
- **総合チェック**: プライマー長・GC含量・ハイブリダイゼーション Tm／Tm 差・3' 末端安定性・鋳型/PCR 産物に対する特異性（Sense / Antisense 両鎖の非特異結合探索）を一括判定。
- **統合ビューア（結合マップ + fornac 2D 構造）**:
  - 鋳型 DNA・PCR 産物上の結合マップと塩基ハイライトを画面内のサブタブで確認可能。
  - 各二次構造を `fornac` によりインタラクティブに 2D 表示し、Watson-Crick 塩基対と Wobble (G·U / G·T)・非標準対合を視覚的に区別表示して SVG 形式で保存できます。
- **柔軟なレイアウト**: スプリッターのドラッグにより左右ペインや 5' / 3' 結果欄、熱力学表と構造図のサイズ比率を自由に調整可能。

### 2. 配列ユーティリティ (Sequence Utility)
- **配列クリーンアップ**: 空白・改行・Word コメントタグ（例: `[AA1.1]`）の除去と大文字化、非標準塩基の検出通知。
- **プロモーター認識 DNA → RNA 転写**: T7 / T3 / SP6 プロモーター（またはカスタム指定）の +1 転写開始位置を認識して転写領域のみを切り出して RNA 化（プロモーター未検出時は全長 `T→U` 変換へフォールバック）。
- **タンパク質翻訳**: 開始コドン（`AUG`）から終止コドンまでのアミノ酸翻訳。
- **ワンクリックコピー**: 結果をクリップボードへ即座にコピー。

### 3. PCR シミュレーション & プライマー自動設計アシスタント
- **多段階 PCR シミュレーション**: 5' 末端に付加配列（タグ・プロモーター・クローニング配列等）を含むプライマー群について、各ステージの 3' アニーリング探索・伸長・最終目的産物一致を段階別に検証。
- **自動 PCR 設計アシスタント**: 初期鋳型と最終目的配列から、Final PCR（30 mer 以下・付加配列なし）および中間長鎖ステージを逆算設計し、ワンクリックでシミュレーターへ反映。

### 4. 核酸構造・複合体予測 (Nucleic Acid Structure & Complex Prediction)
RNAstructure CLI 連携および独自の DNA-RNA ハイブリッドエンジンにより、一本鎖・二量体・異種複合体の構造をオフライン解析します。
- **構造タイプ**:
  - 単鎖 (Single Strand)
  - ホモ二量体 (Homo-dimer: 同一鎖同士の 2 鎖複合体)
  - ヘテロ複合体 (Hetero-dimer: 異なる 2 鎖 — RNA+RNA, DNA+DNA, および Sugimoto 1995 パラメータによる RNA+DNA / DNA+RNA ハイブリッド)
- **分子種・予測モード・温度設定**:
  - **分子種**: RNA（標準 Turner）、RNA（DMEM 生理条件・37.0°C）、DNA（`--DNA`）
  - **予測モード**: `ProbKnot`（シュードノット対応・塩基対確率）、`ShapeKnots`（RNA 単鎖・37°C・ΔG 算出可のシュードノット探索）、`MFE`、`MEA`（MaxExpect）、`AllSub`（準最適構造群列挙）
  - **反応温度**: 既定 `26.0°C`（ワンクリックプリセット: 26 / 30 / 33 / 37 / 55°C、任意温度指定可）
  - **長鎖最適化 & 中断機能**: 400 nt 超での最大対合距離自動制限（300 nt）や、実行中の計算キャンセルに対応。
- **任意配列 ROI ハイライト & 構造制約**:
  - 任意のモチーフ配列（`T`/`U` 自動同一視）を複数登録し、`fornac`・露出度グラフ・ROI 統計表に即時ハイライト（予測後の追加・削除も再計算不要）。
  - 強制一本鎖・強制塩基対・禁止塩基対の制約指定に対応。
- **多彩な可視化**:
  - `fornac` 2D 構造（塩基種別色分け初期表示 / 露出度 / 構造 / 鎖別 / ROI / 5'→3' 位置・Watson-Crick vs Wobble vs 非標準対合の区別・SVG エクスポート）
  - 一本鎖露出度グラフ / ドットプロット（上三角: アンサンブル確率、下三角: 予測構造）
  - テキスト・構造詳細（`T→U` / `U→T` 変換ボタン、Dot-Bracket コピー、複数構造時は準最適構造一覧切替）

### 5. 共通 UI・運用機能
- **右クリックコンテキストメニュー**: 全画面で「貼り付け」「切り取り」「コピー」「すべて選択」「選択テキストをコピー」に対応。
- **アプリ内アップデート確認**: ヘッダの「更新確認」ボタンから GitHub Releases の最新バージョンを確認し、ダウンロードから上書きアップデートを実行可能。

---

## 動作要件

- **OS**: Windows 10 / 11 (x64) ※配布インストーラー対象（Python ソースコード実行はクロスプラットフォーム対応基盤）
- **Python**: 3.13 以上（ソースコードから起動する場合）
- **外部解析エンジン（構造予測機能）**:
  - RNAstructure（v6.x CLI — 配布用初回フル版インストーラーには最小構成を同梱）

---

## インストールと起動方法

### エンドユーザー向け（Windows インストーラー）
1. [GitHub Releases](https://github.com/AZ0626/NucleoStudio/releases) から最新の `NucleoStudio-Setup-<version>.exe`（初回導入時は RNAstructure 同梱のフル版）をダウンロードして実行します。
2. インストール先（既定: `%LOCALAPPDATA%\Programs\NucleoStudio`、管理者権限不要）を導入後、スタートメニューまたはデスクトップから `NucleoStudio` を起動します。
3. 以降のバージョンアップは、アプリ右上の **「更新確認」** ボタンから行えます。

### 開発者向け（ソースコードから実行）
パッケージマネージャー `uv` を使用して環境を構築します。

```bash
git clone https://github.com/AZ0626/NucleoStudio.git
cd NucleoStudio
uv sync --group dev
uv run python main.py
```

※ リリースビルドおよび配布手順の詳細は [RELEASE.md](./RELEASE.md) を参照してください。

---

## プロジェクト構成

```text
NucleoStudio/
├── core/                        # コアロジック
│   ├── __init__.py              # アプリバージョン (__version__)
│   ├── config.py                # 設定・RNAstructure バイナリ検出
│   ├── dna_utils.py             # DNA 配列ユーティリティ
│   ├── models.py                # プライマー検証・PCR データモデル
│   ├── pcr_designer.py          # 多段階 PCR 自動設計
│   ├── pcr_simulator.py         # 多段階 PCR シミュレーター
│   ├── sequence_utils.py        # 配列整形・プロモーター認識転写・翻訳
│   ├── thermodynamics.py        # Primer3 + RNAstructure 二次構造計算
│   ├── updater.py               # GitHub Releases 更新確認・ダウンロード
│   ├── validator.py             # プライマー検証ロジック
│   └── structure/               # 核酸構造・複合体予測モジュール
│       ├── rnastructure_engine.py
│       ├── hybrid_folder.py     # Sugimoto (1995) DNA-RNA ハイブリッド予測
│       ├── ct_parser.py         # CT/PFS/DotPlot 解析・ROI 検出
│       ├── primer3_engine.py
│       └── models.py
├── webui/                       # PyWebView デスクトップ UI (HTML/CSS/JS + API)
│   ├── api.py                   # Python-JS ブリッジ・ジョブ管理・クリップボード
│   ├── server.py                # ローカル HTTP サーバー
│   ├── index.html / styles.css / app.js
│   ├── fornac_helper.js         # fornac ラッパー・塩基対区別・SVG 出力
│   ├── primer_map.js            # 鋳型/アンプリコン結合マップ描画
│   └── vendor/                  # fornac, d3 等 (ライセンス: vendor/LICENSES.txt)
├── installer/                   # Inno Setup 6 インストーラースクリプト
├── scripts/                     # ビルド自動化スクリプト (build_release.ps1)
├── tools/                       # バージョン一括更新スクリプト (bump_version.py)
├── tests/                       # 単体・統合テストスイート
├── .github/workflows/           # GitHub Actions 自動リリースワークフロー
├── gui/                         # 旧 tkinter / ttkbootstrap UI (レガシー)
├── main.py                      # アプリエントリーポイント
├── main.spec                    # PyInstaller ビルド仕様
├── pyproject.toml               # プロジェクト・依存関係定義
├── RELEASE.md                   # リリース手順書
└── CONTRIBUTING.md              # コントリビューションガイド
```

---

## 組み込みオープンソースライブラリ・外部ツール

本プロジェクトは以下のオープンソースソフトウェアを利用・連携しています。各ソフトウェアの作者およびコントリビューターに感謝します。

- **[primer3-py](https://github.com/libnano/primer3-py)**: Simple primer design and analysis (GPLv2)
- **[RNAstructure](https://rna.urmc.rochester.edu/RNAstructure.html)** (Mathews Lab, University of Rochester): RNA/DNA secondary structure prediction CLI (GPLv2)
- **[pywebview](https://github.com/r0x0r/pywebview)**: Native desktop webview wrapper (BSD-3-Clause)
- **[fornac](https://github.com/ViennaRNA/fornac)** (v1.1.8): Force-directed RNA/DNA secondary structure visualization (Apache-2.0)
- **[D3.js](https://github.com/d3/d3)** (v3.5.17): Data-Driven Documents (BSD-3-Clause)
- **[ttkbootstrap](https://github.com/israel-dryer/ttkbootstrap)**: Theme extension for tkinter (MIT AND (Apache-2.0 OR BSD-2-Clause))

※ Python 依存ライブラリの全ライセンス一覧は [python-licenses.csv](./python-licenses.csv)、WebUI 同梱ライブラリのライセンスは [webui/vendor/LICENSES.txt](./webui/vendor/LICENSES.txt) をご参照ください。

---

## ライセンス

本プロジェクトは `primer3-py` および `RNAstructure` との連携・同梱に伴い、**GNU General Public License v2.0 (GPLv2)** のもとで公開されます。
詳細は [LICENSE](./LICENSE) ファイルを参照してください。
