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
