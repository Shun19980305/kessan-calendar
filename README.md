# kessan-calendar

## 決算短信PDFの更新

GitHub Actions の **Earnings PDF links and Pages** が、月〜金の日本時間18時（UTC 09:00）に実行されます。Actions タブから **Run workflow** で `main` を指定して手動実行できます。前日分（月曜日は金〜日曜日分）を優先し、過去の未登録行も再確認します。掲載銘柄の決算短信欄が空欄で、検証済みの公式PDFが一意に見つかった場合に更新します。

取得元は [内田洋行（8057）の決算短信一覧](https://www.uchida.co.jp/company/ir/library/financial_report.html) と [トリケミカル研究所（4369）のIRニュース](https://www.trichemical.com/ir/) です。対象を増やす場合は、各社の利用条件を確認し、`scripts/update_disclosures.py` の `SOURCES` に公式一覧、PDFの配信元とパス、決算月を登録します。未登録銘柄や照合できない資料はログに記録され、未反映のまま再確認の対象に残ります。日付キーは現行カレンダーに合わせて2026年の `MMDD` です。

PDFは検証時に読み取り、Gitにはリンクだけを保存します。各社の著作権とリンク条件は [内田洋行のサイト案内](https://www.uchida.co.jp/system_form/form/common01/linkinfo_form.html)、[内田洋行のIR利用条件](https://www.uchida.co.jp/company/ir/legal.html)、[トリケミカル研究所のサイト案内](https://www.trichemical.com/disclaimer/) を参照してください。

[JPXの無料TDnet閲覧サービス](https://www.jpx.co.jp/listing/disclosure/01.html) は自動取得を控えるよう案内しています。契約済みの [JPX総研のTDnet API](https://www.jpx.co.jp/markets/paid-info-listing/tdnet/02.html) のキーを `TDNET_API_KEY` に設定すると、TDnetの開示情報と全文PDFでも照合します。APIの文書応答はPDFのデータまたは期限付きURLのため、公開するリンクには企業IRに掲載されたPDF URLを使用します。キーが未設定の場合は企業IRで検証します。

## GitHubの設定

1. **Settings → Pages → Build and deployment → Source** を **GitHub Actions** に切り替えます。既存URLは [決算発表カレンダー](https://shun19980305.github.io/kessan-calendar/) です。
2. **Settings → Actions → General** で GitHub Actions とワークフローが参照する公式アクションを許可します。更新ジョブで標準の `GITHUB_TOKEN` に `contents: write` を付与します。`main` にブランチ保護やルールセットを適用する場合、更新ジョブのコミットを許可する必要があります。
3. `github-pages` 環境にデプロイ対象ブランチの制限がある場合は `main` を許可します。TDnet APIの契約がある場合は **Settings → Secrets and variables → Actions** に `TDNET_API_KEY` を登録します。
4. マージ後に `main` でワークフローを手動実行し、**Deploy the calendar** と公開URLを確認できます。更新ジョブが作成したコミットは、同じワークフロー内でそのまま公開されます。

## テスト

```sh
python3 -B -m unittest discover -s scripts -v
python3 -B scripts/update_disclosures.py --date 2026-12-03 --code 8057 --dry-run --require-match
```

実データ取得には `pdftotext`（Poppler）が必要です。2つ目のコマンドは、対象行に決算短信リンクが未登録の `index.html` で実行します。初期登録後の再検証には、変更前の `index.html` を別ファイルに保存し、`--index` で指定できます。

## 公開決算カレンダーJSON v1

- [イベントと確認済み資料のJSON](https://shun19980305.github.io/kessan-calendar/earnings/v1/index.json)
- [JSON Schema](https://shun19980305.github.io/kessan-calendar/earnings/v1/schema.json)

GitHub Pagesの静的JSONです。日付・コード検索はクライアント側で行います。例えばDotへ「上記JSONの `schema_version` が1で `stale_after` を過ぎていないことを確認し、`calendar_date="2026-11-30"` かつ `code="4369"` の行を抽出してください。資料を読む場合は `document_status="verified"` の `pdf_url` を使用してください」と指定します。証券コードは文字列です。発表日が確定済みの資料だけで検索する場合は `publication_date` を使います。

`calendar_date` と `calendar_period` はカレンダーの予定情報です。確認できた発表日と対象期を `publication_date` と `fiscal_period` に掲載します。状態は `verified`（確認済み）、`not_listed`（未掲載）、`unverified_link`（画面上のリンクはあるが、このJSONの一次資料確認対象外）です。未確認の値は `null`、訂正資料の有無を確認できない場合は `unknown` です。既知の場合だけ `official_ir_url` を掲載します。発行元を確認済みのPDFだけをJSONの直リンクに掲載します。

`generated_at` はJSONの生成時刻、資料の `last_updated_at` は確認時刻です。取得・照合またはスキーマ検証の失敗時はPagesの更新を止め、前回成功した公開内容を保持します。新しいビルドがない場合に現在の情報と誤認しないよう、利用側で `stale_after` と `calendar_year` を確認してください。既存のHTML・PDFボタン・平日の更新スケジュールと同じPagesデプロイで配信します。公開JSONの項目には予定・資料のメタデータのみを含め、株価・財務指標や非公開分析は含めません。

### 公開前の負荷試験（2026年12月9日）

3・10・20・50社は重複しない銘柄で段階的に対象を増やしました。一次発行元が確認できたURLだけを取得し、同じPDFは再取得せず後続段階で結果を再利用しました。未確認リンクと未掲載行に対して自動取得は行っていません。

| 対象 | 取得対象PDF | 未確認リンク | 未掲載 | 取得・本文・数値照合 | 追加処理時間 |
|---|---:|---:|---:|---|---:|
| 3社 | 2 | 0 | 1 | 各2/2 | 4.790秒 |
| 10社 | 4 | 2 | 4 | 各4/4 | 26.775秒 |
| 20社 | 4 | 5 | 11 | 各4/4（再利用） | 0.001秒未満 |
| 50社 | 4 | 11 | 35 | 各4/4（再利用） | 0.001秒未満 |

PDF4件について発表日、会社名、証券コード、対象期、売上高と営業利益の一致を確認し、取得失敗、期不一致、重複は各0件でした。10・20・50件のPDF取得負荷は資料不足で未検証です。既存JavaScriptの構文検証と回帰を含む15テストも実施しました。
