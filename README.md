# pytilpack

[![CI][ci-badge]][ci-url]

[ci-badge]: https://github.com/ak110/pytilpack/actions/workflows/ci.yaml/badge.svg
[ci-url]: https://github.com/ak110/pytilpack/actions/workflows/ci.yaml
[![PyPI version](https://badge.fury.io/py/pytilpack2.svg)](https://badge.fury.io/py/pytilpack2)

Pythonのユーティリティ集。

## 特徴

- モジュール単位の個別import: 必要なモジュールだけ取り込む
- extrasによる依存の最小化: 対象ライブラリごとに追加インストール
- CLI同梱: `pytilpack`コマンドで各種サブコマンドを提供
- 主要Pythonライブラリ向けユーティリティ（FastAPI / Flask / Quart / SQLAlchemy / Pydanticなど）

## インストール

PyPIの配布名は `pytilpack2` で、Pythonのimport名とCLI名は `pytilpack` のまま変わらない。

[PyPIで利用する版のファイル](https://pypi.org/project/pytilpack2/#files)を確認する。
新配布はPython 3.12以上、4.0未満が対象である。使う環境のPythonや依存関係が要件を満たし、必要なextrasも導入できることを確かめる。
新配布を取得できない場合や、使う環境に導入できない場合は、既存の環境を変更しない。新規に導入する場合も[旧公開版](https://pypi.org/project/pytilpack/)（`pip install pytilpack`）を使う。

### 新配布を導入できる場合

新規の環境には次のコマンドで導入する。

```bash
pip install pytilpack2
```

既存環境から切り替える場合は、[利用者向けガイドの環境ごとの手順](https://ak110.github.io/pytilpack/guide/)を参照。
同じ環境に新旧の配布を入れない。

extras一覧と各モジュールが必要とする依存は[ドキュメント](https://ak110.github.io/pytilpack/guide/)を参照。
extras付きの導入例は `pip install 'pytilpack2[fastapi]'`。

## 主な使い方

各モジュールを個別にimportして利用する。

```python
import pytilpack.xxx
```

`xxx` には対象ライブラリ名（`httpx` や `pathlib` など）が入る。

モジュール一覧は[ドキュメント](https://ak110.github.io/pytilpack/)を参照し、APIの詳細はソースコードを読む。
一部はCLIもある。詳細は[CLIコマンド](https://ak110.github.io/pytilpack/guide/cli/)を参照。

## ドキュメント

- [アクセシビリティ](ACCESSIBILITY.md)
- [利用者向けガイド](https://ak110.github.io/pytilpack/guide/)、インストール・extras一覧・モジュール一覧・CLI
- [開発者向け情報](https://github.com/ak110/pytilpack/blob/master/docs/development/development.md)、セットアップ・モジュール追加・リリース手順
- [貢献ガイド](https://github.com/ak110/.github/blob/master/CONTRIBUTING.md)
- [セキュリティポリシー](https://github.com/ak110/.github/blob/master/SECURITY.md)
