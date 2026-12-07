# Contributing to NucleoStudio

NucleoStudio プロジェクトへのご関心をお寄せいただきありがとうございます！
バグ報告、機能提案、プルリクエストなど、皆様からの貢献を歓迎します。

---

## Issue の報告

バグを見つけた場合や新しい機能を提案したい場合は、[GitHub Issues](https://github.com/AZ0626/NucleoStudio/issues) から Issue を作成してください。
再現と調査をスムーズに進めるため、可能な範囲で以下の情報を含めていただけると助かります。

- 利用している OS とバージョン（例: Windows 11 x64）
- 実行形態（配布インストーラー版 / ソースコード実行と Python バージョン）
- NucleoStudio のバージョン（画面右上に表示される `v...`）
- 再現手順・入力配列（最小限のサンプル）
- 期待される動作と実際の動作、表示されたエラー内容

---

## プルリクエスト (PR) の提出

NucleoStudio へのコード変更を提案される場合は、以下の手順に従ってください。

1. このリポジトリを Fork します。
2. 新しいブランチを作成します (`git checkout -b feature/your-feature-name`)。
3. 変更を加え、ローカルでテスト・構文チェックを実行します。
4. Fork したリポジトリに push します (`git push origin feature/your-feature-name`)。
5. 本リポジトリの `main` ブランチに対してプルリクエストを作成します。

### 開発環境のセットアップ

`uv` を用いて開発用依存ライブラリを含めて環境を構築します。

```bash
git clone https://github.com/AZ0626/NucleoStudio.git
cd NucleoStudio
uv sync --group dev
uv run python main.py
```

### テスト・構文チェックの実行

PR 提出前に、以下のチェックがパスすることをご確認ください。

```powershell
# Python 単体テストスイート
uv run python -m unittest discover -s tests -v

# WebUI JavaScript 構文チェック
node --check webui\fornac_helper.js
node --check webui\primer_map.js
node --check webui\app.js
```

※ RNAstructure CLI バイナリをローカルの `bin/rnastructure/` に配置している場合は、実バイナリ統合テストも実行できます。

```powershell
uv run python -m unittest tests.test_rnastructure_engine.TestRNAstructureEngine.test_live_rnastructure_smoke -v
```

### リリース管理について

新バージョンのタグ付け・インストーラービルド・GitHub Releases への公開手順は [RELEASE.md](./RELEASE.md) にまとめています。

---

## ライセンスへの同意

本プロジェクトは **GNU General Public License v2.0 (GPLv2)** の下で公開されています。
コントリビュート（プルリクエスト等）によって提出されたコードは、すべて [LICENSE](./LICENSE)（GPLv2）の条件の下で公開されることに同意したものとみなされます。
