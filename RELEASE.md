# NucleoStudio リリース手順書 (Windows 配布 & GitHub 自動更新)

本ドキュメントでは、NucleoStudio の新バージョンをビルドし、GitHub Releases 経由で配布・自動アップデート配信するまでの標準手順をまとめます。

---

## 1. 前提環境

- **Python / パッケージ管理**: Python 3.13 以上 + `uv`
- **JS 構文チェック用**: `Node.js`
- **インストーラー生成**: `Inno Setup 6` (`ISCC.exe` — 既定パス `C:\Program Files (x86)\Inno Setup 6\ISCC.exe`)
- **RNAstructure（初回フル版ビルド時のみ）**:
  - プロジェクト直下の `bin\rnastructure\` に `exe\` と `data_tables\` を配置しておくこと（`.gitignore` により Git には登録されません）。
  - `scripts\build_release.ps1` を `-Lite` なしで実行すると、アプリで使用する最小 10 ツール（`Fold`, `bifold`, `bipartition`, `partition`, `ProbKnot`, `ProbabilityPlot`, `ShapeKnots`, `MaxExpect`, `AllSub`, `draw` — `-smp.exe` 優先）と `data_tables\` のみが自動コピーされ、配布パッケージへ同梱されます。

---

## 2. リポジトリ公開設定とアプリ内アップデートの重要仕様

1. **リポジトリの公開設定は Public が必須**
   - `core/updater.py` は認証トークンを持たず、未認証の GitHub Releases REST API（`https://api.github.com/repos/az0626/NucleoStudio/releases/latest`）と公開ダウンロード URL を参照します。
   - 対象リポジトリが **Private** の場合、更新確認 API は HTTP 404 を返し、インストーラーのダウンロードも行えません。
   - ソースコードを非公開にしたい場合は、配布専用の別 **Public リポジトリ**（Releases と公開ファイル用）を用意して `core/updater.py` の `GITHUB_REPO` を向ける構成が必要になりますが、本プロジェクトは GPLv2 ライセンスのため、ソースコード自体も Public リポジトリで公開する運用が最も整合します。
2. **「Set as a pre-release」にチェックを入れないこと（超重要）**
   - GitHub API の `/releases/latest` は、**Pre-release フラグが付いたリリースを返却しません**。
   - `1.0.3-beta` のようなベータ版表記のリリースであっても、アプリ内の「更新確認」機能からアップデートを配信したい場合は、GitHub Releases 上で **「Set as the latest release」として公開（pre-release チェック OFF）** してください。
3. **アセットファイル名のルール**
   - `core/updater.py` の `select_installer_asset()` は、Release アセットから `https://` で始まり、`setup` または `installer` を含む `.exe` ファイル（例: `NucleoStudio-Setup-1.0.3.exe`）を優先選択してダウンロードします。

---

## 3. リリース手順（ステップバイステップ）

例として、バージョン `1.0.3` をリリースする場合の流れを示します。

### Step 1: 事前テストとチェック

WebUI の JavaScript 構文エラーおよび Python テストの失敗がないことを確認します。

```powershell
# 1. WebUI JavaScript 構文チェック
node --check webui\fornac_helper.js
node --check webui\primer_map.js
node --check webui\app.js

# 2. 単体テストスイート実行
uv run python -m unittest discover -s tests -v

# 3. RNAstructure 実バイナリ統合テスト（bin\rnastructure 配置環境）
uv run python -m unittest tests.test_rnastructure_engine.TestRNAstructureEngine.test_live_rnastructure_smoke -v
```

### Step 2: 依存ライブラリのライセンス一覧を更新（依存変更時）

`pyproject.toml` / `uv.lock` に変更があった場合は、`python-licenses.csv` を再生成します。

```powershell
uv sync --group dev
uv run python -m piplicenses --format=csv --with-urls --with-description | Out-File -FilePath python-licenses.csv -Encoding utf8
```

### Step 3: バージョン番号を一括更新

`tools/bump_version.py` を実行すると、以下の 4 ファイルが自動更新されます。
- `pyproject.toml` (`version`)
- `core/__init__.py` (`__version__`)
- `installer/NucleoStudio.iss` (`#define AppVersion`)
- `webui/index.html` (`id="app-version"`)

```powershell
uv run python tools/bump_version.py 1.0.3
git diff
```

### Step 4: 変更をコミット・プッシュ

```powershell
git add -A
git commit -m "chore: release v1.0.3"
git push origin main
```

### Step 5: ビルドと GitHub Release 公開（配信パターン選択）

運用に応じて **パターン A（通常アップデート向け・自動ビルド）** または **パターン B（初回フル版または手動アップロード）** を実行します。

#### パターン A: GitHub Actions 自動ビルド（アップデート向け・RNAstructure 非同梱軽量版）
既に初回インストーラー等で RNAstructure を導入済みのユーザー向けに、軽量なアップデート版を自動生成・公開する手順です。

```powershell
git tag v1.0.3
git push origin v1.0.3
```

1. タグプッシュにより `.github/workflows/release.yml` が起動し、単体テスト・PyInstaller・Inno Setup ビルドが自動実行されます。
2. 完了後、GitHub Releases に Draft ではない最新リリースとして `NucleoStudio-Setup-1.0.3.exe` と `NucleoStudio-Portable-v1.0.3-win64.zip` が公開されます。
   - ※ `.gitignore` で `bin/` はリポジトリに含まれないため、Actions で生成されるインストーラーは RNAstructure 非同梱版となります。上書きアップデート時、既にインストールフォルダ配下の `bin\rnastructure` に存在するファイルは上書き削除されず保持されます。

#### パターン B: ローカルビルド（初回配布向け・RNAstructure 同梱フル版）
初回導入ユーザー向けに `bin\rnastructure\` の最小構成を同梱したインストーラーを作成する場合の手順です。

```powershell
# RNAstructure 同梱版（フル版）をビルド
.\scripts\build_release.ps1

# ※ ローカルで RNAstructure 非同梱の軽量版だけ作りたい場合:
# .\scripts\build_release.ps1 -Lite
```

実行後、`dist\installer\` に以下が生成されます。
- `NucleoStudio-Setup-1.0.3.exe`（Windows インストーラー）
- `NucleoStudio-Portable-v1.0.3-win64.zip`（ポータブル ZIP 版）

GitHub Releases ページで新規リリース（タグ `v1.0.3`、**Pre-release は OFF**）を作成し、上記 `.exe` と `.zip` をアップロードして公開します（パターン A で作成済みの Release に対して、アセットを差し替えることも可能です）。

### Step 6: 公開後の動作検証

1. 旧バージョンの NucleoStudio を起動します。
2. 右上ヘッダの **「更新確認」** ボタンをクリックし、新バージョン（例: `v1.0.3`）が検出されることを確認します。
3. **「ダウンロードして更新」** をクリックし、ダウンロード完了後の `/SILENT` 上書きインストールとアプリ自動再起動、再起動後のタイトルバー表記（`v1.0.3`）および外部ツール状態（RNAstructure 接続済み）を確認します。

---

## 4. GPLv2 コンプライアンスチェックリスト

配布バイナリ（`.exe` / インストーラー）を公開する際は、毎回以下を満たしていることを確認してください。

- [ ] 配布パッケージ内に `LICENSE`（GPLv2 原文）、`python-licenses.csv`、`webui\vendor\LICENSES.txt` が同梱されている（`main.spec` および `installer\NucleoStudio.iss` により自動同梱）。
- [ ] 対応するバージョンのソースコード全体が GitHub 上で取得可能である。
- [ ] RNAstructure 同梱フル版を配布する場合、University of Rochester (Mathews Lab) の GPLv2 ライセンス条件に沿っている（RNAstructure のオリジナル機能・ライセンス表記を保持）。
