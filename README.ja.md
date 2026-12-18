# JDMC Customer Agent Harness

[English README](README.md)

百貨店の日本語顧客対応エージェントと、それを評価・改善するハーネスです。すべてローカルの [Ollama](https://ollama.com/) で動き、クラウドのAPIは呼びません。

対象の店舗は、東京都みどり区みどり野にある **JDMC百貨店** です。**店舗・町・テナント・イベント・電話番号・周辺施設はすべて架空です。** 実在の店舗やブランドとの類似は意図したものではありません。

## このリポジトリに含まれるもの

- **エージェント**: 小さな構造化ナレッジベース（`data/`）だけを根拠に、日本語で質問に答えます。プランナー（モデル）が質問をツール呼び出しのJSONプランに変換し、ツールがナレッジベースを検索し、同じモデルが検索結果から回答を書きます。対象が分からないときは聞き返し、データにない情報は案内できないと答えます。
- **オフライン評価ハーネス**: 319件のGoldenケース（`golden_v001`）、決定的な事実照合とプロセス判定、LLM Judge、比較のためのマニフェストと設定フィンガープリントつきの正式Baseline。
- **自己改善ループ**: LLMがエージェントのプロンプト・設定の修正案を出し、候補を作業用セットで評価してから非公開セットで確認します。採用された候補も自動では反映しません。
- **スタッフ試験運用ページ**: ローカルで動く小さなWebサーバー（チャット画面と確認画面）。個人情報の伏せ字、90日で削除される記録、確認済みの会話をGolden候補として書き出す機能があります。

## 必要なもの

- Python 3.13
- ローカルで動いている Ollama（Docker外で動かす場合は通常 `http://localhost:11434`）
- 下記モデルを動かせるメモリ（既定のエージェントモデルは26Bです）
- 任意: `make` を使う場合は Docker と Compose

既定のモデル:

| 役割 | 既定モデル | 環境変数 |
|---|---|---|
| エージェント（プランと回答） | `gemma4:26b` | `AGENT_MODEL` |
| Judge | `qwen3:1.7b` | `JUDGE_MODEL` |
| Embedding（カバレッジ・OOD判定） | `qwen3-embedding:0.6b` | `EMBEDDING_MODEL` |
| 改善案の提案 | `gpt-oss:20b` | `IMPROVER_MODEL` |
| Golden候補の生成 | `qwen3:1.7b` | `GOLDEN_GENERATOR_MODEL` |

```bash
ollama pull gemma4:26b
ollama pull qwen3:1.7b
ollama pull qwen3-embedding:0.6b
ollama pull gpt-oss:20b   # 自己改善ループを使うときだけ必要
```

エージェントには `--model` または `AGENT_MODEL` で他の Ollama モデルも指定できます。

## はじめかた

コマンドはすべてリポジトリのルートで実行してください（CLIは現在のディレクトリをプロジェクトのルートとして扱います）。

```bash
python3.13 -m venv .venv
.venv/bin/pip install -e ".[dev]"

# 組み込みの既定値は Docker 用のホスト名なので、ローカルではこれを設定する
export OLLAMA_BASE_URL=http://localhost:11434
```

質問を1つだけ聞く（`agent` コマンドは標準入力から質問を読むので、パイプで渡せます）:

```bash
echo "化粧品売場は何階ですか？" | .venv/bin/jdmc-agent agent
```

対話チャット（`exit` または Ctrl-D で終了。`--debug` でプランとツール結果も表示）:

```bash
.venv/bin/jdmc-agent agent
.venv/bin/jdmc-agent agent --model qwen3:30b --debug
```

モデルが最後まで動くかの簡易確認（固定の8問。クラッシュしないかだけを見て、採点はしません）:

```bash
.venv/bin/jdmc-agent eval-smoke
```

Golden 319件すべてのオフライン評価（エージェントとJudgeを実行するため、1台のマシンでは時間がかかります）:

```bash
.venv/bin/jdmc-agent eval-offline
```

CLIにはGoldenの一部だけを評価するオプションはありません。短時間の確認には `eval-smoke` を使ってください。

パッケージをインストールしない場合は、`PYTHONPATH=src` を設定して `python -m jdmc_customer_agent.cli.main` を `jdmc-agent` の代わりに使えます。

## Docker と make

`make` のターゲットは Python 3.13 のコンテナ内で CLI を実行し、ホストの Ollama に `http://host.docker.internal:11434` で接続します。

```bash
make build
make help
make agent MODEL=gemma4:26b
make model-baseline MODEL=gemma4:26b
make check
```

`docker compose` は任意の `.env` を読みます。`.env.example` をコピーして使ってください。Docker外で動かすCLIは `.env` を読みません。試験運用サーバーには `make` ターゲットがないので、ローカルのCLIで起動します（[docs/usage.md](docs/usage.md) を参照）。

## ディレクトリ構成

```text
agent/
  prompts/        プランナー・回答（system）・断りの見直し・Judge のプロンプト
  config/         ルーティング分類、ツール説明、Few-shot プラン、検索設定
data/             架空のナレッジベース（テナント・イベント・周辺施設・店舗情報）
eval/
  datasets/       golden_v001（JSONL・CSV・マニフェスト・作業用/非公開の分割・出典カタログ）
  baselines/      正式評価の結果（model-baseline が作成。同梱していません）
  results/ reports/ embeddings/   実行結果とキャッシュ（コミットしない）
improvement/      自己改善ループの候補と履歴（コミットしない）
src/jdmc_customer_agent/
  agent/          プランナーとランタイム
  tools/          ナレッジベース検索ツール
  providers/      Ollama クライアント
  schemas/        データ・プラン・トレース・Goldenケースの Pydantic モデル
  evaluation/     オフライン評価、事実照合、プロセス判定、Judge、Baseline、結果ページ
  online_eval/    Embedding カバレッジ、OOD 校正、Golden 候補の生成
  improvement/    自己改善ループ
  trial/          試験運用サーバー、記録、伏せ字
  cli/            コマンドライン（jdmc-agent）
  common/         環境変数からの設定
tests/            単体テストと結合テスト（Ollama 不要）
docs/             アーキテクチャ、仕様、使い方、試験運用のテスター案内
```

## ドキュメント

- [docs/architecture.md](docs/architecture.md): 構成要素とデータの流れ
- [docs/specification.md](docs/specification.md): ツール、プランのスキーマ、データとGoldenケースのスキーマ、採点規則、実行結果ファイル
- [docs/usage.md](docs/usage.md): 全コマンド、環境変数、評価、改善ループ、試験運用サーバー、トラブルシューティング
- [docs/trial/stage1-guide.md](docs/trial/stage1-guide.md): 試験運用のテスター案内
- [CONTRIBUTING.md](CONTRIBUTING.md)

評価結果は同梱していません。`make model-baseline MODEL=...` で自分の環境の結果を作ってください。

## 制約

- ナレッジベースは固定のスナップショットです。エージェントの基準日は 2026-11-01（スナップショットの日付）に固定され、評価はそれ以外の日付では実行できません。
- Judge は小さなモデルで、判定を誤ることがあります。よくある誤りは事実照合・聞き返し判定・断り判定で拾いますが、スコアを信じる前に `results.jsonl` のケースごとのトレースを読んでください。
- モデルによっては、temperature 0 と固定 seed でも完全には再現しません。

## ライセンス

MIT。[LICENSE](LICENSE) を参照してください。
