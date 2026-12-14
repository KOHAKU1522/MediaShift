# MediaShift

動画・音声を MP3 または H.264/AAC の MP4 に変換する日本語のローカル Web アプリです。ファイル選択やドラッグ＆ドロップ、切り抜き、品質設定、バックグラウンド変換、端末内の履歴、ライト・ダーク切り替えに対応します。

## Docker で起動

Docker Engine または Docker Desktop と Docker Compose v2 が必要です。プロジェクト直下で実行します。

```powershell
Copy-Item .env.example .env
docker compose up --build
```

ブラウザーで http://localhost:5173 を開きます。停止は `docker compose down` です。スマートフォンから同じ LAN 上で開く場合は `.env` の `BIND_IP` をホストの LAN IP に設定し、スマートフォンからその IP のポート 5173 に接続します。LAN 上にも公開されるため、信頼できるネットワークで使ってください。

## Docker を使わずに起動

Node.js 22、npm、Python 3.11 以上、FFmpeg と FFprobe（PATH に登録済みで、libmp3lame と libx264 が有効）が必要です。PowerShell のターミナルを二つ開き、それぞれプロジェクト直下から実行します。

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log --no-proxy-headers
```

```powershell
npm --prefix frontend ci
npm run dev
```

http://localhost:5173 を開きます。フロントエンドのビルドは `npm run build` です。API の確認は http://127.0.0.1:8000/api/health で行えます。ネイティブ起動では、バックエンドの設定は起動前に PowerShell で `$env:設定名 = '値'` として指定します。Vite の設定は `frontend/.env.local` でも指定できます。

### iPhone の Safari で開く

バックエンドを起動したまま、プロジェクト直下で `npm run dev:lan` を実行します。PC と iPhone を同じ Wi-Fi に接続し、ターミナルの `Network` に表示された Wi-Fi 側のアドレス（例 `http://192.168.1.20:5173/`）を iPhone の Safari で開きます。Windows ファイアウォールの確認が出た場合はプライベートネットワークを選びます。LAN の HTTP 接続では、MediaShift の URL 入力欄を長押しして貼り付けられます。

## 操作と対応形式

ファイルタブで入力を選択し、出力形式・品質・ファイル名を設定します。切り抜きは秒単位の入力とスライダーで調整でき、対応ブラウザーでは元のメディアで範囲を試聴できます。変換を開始すると進捗率と経過時間が表示され、完了後はダウンロードできます。

- 入力は MP4、MOV、AVI、MKV、WEBM、MP3、WAV、M4A、AAC、FLAC。
- MP3 は 128・192・256・320 kbps。既定は 192 kbps。
- MP4 は 360・480・720・1080p とオリジナル。720p を設定できる場合は 720p を初期値とし、それ未満ではオリジナルを使用します。入力を超える画質は選べません。
- 元の入力に音声トラックがある場合に MP3、映像トラックがある場合に MP4 を選べます。ブラウザーで再生できない入力も、FFmpeg が対応していれば変換できます。

## URL 取得

中央の「コピーしたURLをダウンロード」を押すと、コピー済みの URL を読み取り、変換可能なメディアを全編変換してダウンロードを開始します。通常は MP3 192 kbps、音声トラックがない場合は MP4 を使用します。クリップボードの読み取りが許可されない場合は、案内に従って URL 欄に貼り付けると処理が始まります。

YouTube の公開動画は、yt-dlp で音声トラックを取得し、FFmpeg で MP3 に変換できます。Node.js 22 以上が必要です。ログインが必要な動画、ライブ配信、配信側で取得できない動画はファイル入力を使用してください。取得が許可された動画で使用してください。`ENABLE_YOUTUBE_AUDIO=false` にすると oEmbed でタイトルとサムネイルを表示する方式に切り替わります。

直接配信ファイルは `ENABLE_DIRECT_MEDIA=true` に設定し、`DIRECT_MEDIA_HOSTS` に取得が許可された HTTPS ホストを完全一致・カンマ区切りで登録すると利用できます。初期状態は無効です。YouTube 音声取得は `backend/app/youtube_audio.py` で、送信先を YouTube の配信ドメインと公開 IP に限定するローカルプロキシを経由します。

## 環境変数

| 変数 | 初期値 | 用途 |
| --- | --- | --- |
| `MAX_UPLOAD_MB` | `100` | 入力サイズ上限（MiB）。出力はこの3倍まで |
| `MAX_DURATION_SECONDS` | `1800` | 入力の再生時間上限 |
| `MAX_CONVERSIONS` | `2` | 同時変換数 |
| `CONVERSION_TIMEOUT_SECONDS` | `600` | 変換実行時間の上限 |
| `FILE_TTL_SECONDS` | `1800` | 入力と変換結果の保存期間 |
| `RATE_LIMIT_PER_MINUTE` | `20` | 接続元ごとの POST 上限。Compose ではプロキシ全体で共有 |
| `MAX_PENDING_JOBS` | `8` | 待機中と処理中のジョブの合計上限 |
| `MAX_STORED_MEDIA` | `24` | 入力メディアの保持件数の目安 |
| `MAX_STORED_JOBS` | `48` | ジョブ記録の保持件数 |
| `MEDIA_TEMP_DIR` | `.mediashift-temp` / Docker は `/media-work` | 専用の一時ファイルディレクトリ |
| `MEDIA_TMPFS_SIZE` | `2g` | Docker のメディア用一時領域上限 |
| `CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | クロスオリジン接続を許可するオリジン |
| `ENABLE_DIRECT_MEDIA` / `DIRECT_MEDIA_HOSTS` | `false` / 空 | 直接配信の有効化と許可ホスト |
| `ENABLE_YOUTUBE_METADATA` | `true` | YouTube メタデータの有効化 |
| `ENABLE_YOUTUBE_AUDIO` | `true` | YouTube の公開動画から音声を取得 |
| `VITE_API_BASE_URL` | `/api` | フロントエンドの API ベース URL。ビルド時設定 |
| `API_PROXY_TARGET` | `http://127.0.0.1:8000` | Vite が使用する開発時プロキシ先 |
| `BIND_IP` / `FRONTEND_PORT` | `127.0.0.1` / `5173` | Compose のフロント公開アドレス |

## API

エラー形式は `{"error":{"code":"invalid_request","message":"入力内容をご確認ください。"}}` です。変換作成で返る `token` を、以降のジョブ操作に `Authorization: Bearer <token>` として付けます。入力の `media_id` も推測困難なアクセストークンとして取り扱います。

| メソッドとパス | 入出力 |
| --- | --- |
| GET `/api/health` | API と FFmpeg/FFprobe の確認 |
| POST `/api/media/info` | JSON `{url}`。タイトル、長さ、形式など。提供元によって項目が異なる |
| POST `/api/media/upload` | multipart の `file`。変換用 ID と入力情報 |
| GET `/api/media/{id}/preview` | 入力ファイルのプレビュー |
| POST `/api/convert` | JSON `{media_id, format, quality, name?, start?, end?}`。時刻は秒、品質は文字列。202 とジョブ ID・トークン |
| GET `/api/jobs/{job_id}` | 状態、進捗率、結果サイズ、保存期限（Unix 秒） |
| POST `/api/jobs/{job_id}/cancel` | キャンセルを要求 |
| GET `/api/download/{job_id}` | 完了ファイル。期限切れは 410 |
| DELETE `/api/jobs/{job_id}` | 実行中なら停止し、ジョブと変換結果を削除 |

## 構成と既知の制約

React/Vite の画面 → 同一オリジンのプロキシ → FastAPI → FFprobe・FFmpeg。変換は単一 API プロセス内のジョブストアで実行し、フロントエンドは状態をポーリングします。履歴・外観は LocalStorage に保存します。ファイルやジョブのアクセスキーは履歴に含めません。ページを再読み込みすると、そのページからのダウンロード操作は復元されません。

取得プロバイダーは HTTPS の許可ホスト、DNS、各リダイレクトを検証し、検証済みの IP に接続先を固定して元ホストの TLS 証明書を確認します。FFmpeg/FFprobe の入力はローカルファイルに限定し、生成したファイル名と引数配列を使用します。Compose ではバックエンドを非 root、読み取り専用、権限追加不可で起動します。一時ファイルは有効期限、処理失敗・キャンセル、サーバー再起動時に整理されます。Docker の一時領域が満杯になると、処理を再試行する前に保存期限待ちや領域調整が必要になる場合があります。

### Netlify に公開する

`netlify.toml` は Git リポジトリからフロントエンドをビルドする設定です。変換用の FastAPI・FFmpeg は別の HTTPS ホストで動かし、Netlify のビルド環境変数 `VITE_API_BASE_URL` にその API の URL（例 `https://api.example.com/api`）を設定します。フロントエンドから直接 API に接続するため、バックエンドの `CORS_ORIGINS` には Netlify の公開 URL のオリジンを追加します。

`render.yaml` は Render の無料 Web サービス向けの設定です。Render では変換を一度に 1 件実行します。休止や再起動で一時ファイルとジョブが削除された場合は、元の URL またはファイルから変換し直してください。

一般公開前に、ジョブ所有者の管理、利用者別クォータ、負荷・ディスク対策、ワーカーのネットワーク隔離、監視、TLS、プロキシ制限を用意してください。変換ジョブは現在、単一 API プロセスのメモリで管理します。

## テスト

FFmpeg と FFprobe が PATH にある環境で、バックエンドの起動手順と同じ仮想環境を使います。

```powershell
cd backend
.\.venv\Scripts\python.exe -m pip install httpx
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

テストは合成動画を入力とし、音声と動画の出力形式、切り抜き、画質上限、ジョブへのアクセス制御、ダウンロード、保存期限、キャンセルを確認します。
