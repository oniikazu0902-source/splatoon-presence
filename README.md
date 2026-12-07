# splatoon-presence

スプラトゥーン3 で今遊んでいるモードとステージを、Discord のプロフィール (Rich Presence) に出す Windows 用アプリです。
ステージ情報は [splatoon3.ink](https://splatoon3.ink/) から取ります。モードの切り替えは、スマホで開く Web ページから行います。

- 太字の行は「Splatoon 3 ガチヤグラ」、その下にモード名とステージ名を出します。
- 大きい画像はステージです。右下の小さい丸はルールのアイコンです。
- サーモンランでは、ブキ・ステージ・オカシラのアイコンを出します。
- プライベートマッチでは、プラベのマークを出します。
- 待機中は、直前に遊んでいたモードのステージと、切り替えまでの残り時間を出します。
- 募集中にすると、人数を「(2/4)」のように出します。満員になると「募集中」の文字だけ消えます。
- プレイ時間は、経過時間・残り時間・自動から選べます。

## 使い方

1. Python 3.10 以上を入れます (`winget install Python.Python.3.12`)。
2. `setup.bat` を開きます。仮想環境を作り、ライブラリを入れ、Windows 起動時の自動起動を登録して、アプリを起動します。
3. 表示された URL をスマホで開きます。PC と同じ Wi-Fi か、[Tailscale](https://tailscale.com/) でつないでください。

止めるときは `stop.bat` を開きます。

初回起動時に `config.json` ができます。URL の合言葉 (`key`) は自動で作られます。項目は `config.example.json` と同じです。

| 項目 | 内容 |
| --- | --- |
| `client_id` | Discord アプリの ID。そのままで「Splatoon 3 をプレイ中」と出ます。自分のアプリを使う場合は差し替えてください |
| `port` | スマホ用ページのポート |
| `key` | スマホ用ページの URL に付ける合言葉 (空なら自動生成) |
| `image_base` | ステージ2枚を上下に並べた画像を作る Worker の URL (下記)。空なら1枚目だけ出します |

## ステージ2枚の合成画像 (任意)

Discord は公開 URL の画像しか表示できないので、2枚のステージ画像を1枚にする処理を Cloudflare Workers に置いています。

```
cd cf-worker
npm install
npx wrangler login
npx wrangler deploy
```

表示された `https://splatoon-presence-img.<あなたのサブドメイン>.workers.dev` を `config.json` の `image_base` に入れて、アプリを再起動してください。

## 注意

- Discord を管理者として起動していると、アプリから接続できません (WinError 5)。普通に起動し直してください。
- アクティビティにボタンを付けると、ほかの人からアクティビティ自体が見えなくなります。そのため、このアプリではボタンを付けていません。
- ルールやオカシラのアイコン画像は [Inkipedia](https://splatoonwiki.org/) のものを直接参照しています。

スプラトゥーンは任天堂の商標です。このアプリは非公式です。
