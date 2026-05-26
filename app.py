import os
import re
import sqlite3
from datetime import datetime, timedelta

from flask import Flask, abort, request
from linebot import LineBotApi, WebhookHandler
from linebot.exceptions import InvalidSignatureError
from linebot.models import MessageEvent, TextMessage, TextSendMessage
from apscheduler.schedulers.background import BackgroundScheduler

# ============================================================
# 環境変数（Railway の Variables に設定する）
# ============================================================
LINE_CHANNEL_ACCESS_TOKEN = os.environ.get("LINE_CHANNEL_ACCESS_TOKEN")
LINE_CHANNEL_SECRET       = os.environ.get("LINE_CHANNEL_SECRET")
LINE_GROUP_ID             = os.environ.get("LINE_GROUP_ID")  # アラート送信先グループID

line_bot_api = LineBotApi(LINE_CHANNEL_ACCESS_TOKEN)
handler      = WebhookHandler(LINE_CHANNEL_SECRET)

app = Flask(__name__)

# ============================================================
# データベース初期化
# ============================================================
DB_PATH = "connectors.db"

def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS lendings (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            connector_no  TEXT    NOT NULL,
            borrower_name TEXT    NOT NULL,
            purpose       TEXT    NOT NULL,
            borrowed_at   TEXT    NOT NULL,
            returned_at   TEXT,
            is_returned   INTEGER DEFAULT 0
        )
    """)
    conn.commit()
    conn.close()

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

# ============================================================
# Webhook エンドポイント
# ============================================================
@app.route("/callback", methods=["POST"])
def callback():
    signature = request.headers.get("X-Line-Signature", "")
    body = request.get_data(as_text=True)
    try:
        handler.handle(body, signature)
    except InvalidSignatureError:
        abort(400)
    return "OK"

# ============================================================
# メッセージ処理
# ============================================================
@handler.add(MessageEvent, message=TextMessage)
def handle_message(event):
    text = event.message.text.strip()

    # --- 借用コマンド ---
    # 書き方: 「借用 山尾和也 3 京都イベント」
    borrow_match = re.match(r"^借用\s+(.+?)\s+(\d+)\s+(.+)$", text)

    # --- 返却コマンド ---
    # 書き方: 「返却 3」
    return_match = re.match(r"^返却\s+(\d+)$", text)

    # --- 一覧コマンド ---
    list_cmd = text in ("一覧", "貸出一覧", "status", "Status")

    if borrow_match:
        reply = handle_borrow(borrow_match)
    elif return_match:
        reply = handle_return(return_match)
    elif list_cmd:
        reply = handle_list()
    elif text in ("ヘルプ", "help", "Help", "使い方"):
        reply = get_help_text()
    else:
        # コマンド以外のメッセージには反応しない
        return

    line_bot_api.reply_message(event.reply_token, TextSendMessage(text=reply))


def handle_borrow(match):
    name         = match.group(1)
    connector_no = match.group(2)
    purpose      = match.group(3)
    now          = datetime.now()

    conn = get_db()
    c    = conn.cursor()
    c.execute(
        "SELECT * FROM lendings WHERE connector_no=? AND is_returned=0",
        (connector_no,)
    )
    existing = c.fetchone()

    if existing:
        conn.close()
        return (
            f"⚠️ コネクター#{connector_no}は現在\n"
            f"【{existing['borrower_name']}さん】が使用中です。\n"
            f"返却されてからもう一度お試しください！"
        )

    c.execute(
        "INSERT INTO lendings (connector_no, borrower_name, purpose, borrowed_at) VALUES (?,?,?,?)",
        (connector_no, name, purpose, now.isoformat())
    )
    conn.commit()
    conn.close()

    return (
        f"✅ 貸出受付しました！\n"
        f"━━━━━━━━━━━\n"
        f"👤 {name}さん\n"
        f"🔌 コネクター #{connector_no}\n"
        f"📋 用途：{purpose}\n"
        f"⏰ {now.strftime('%m/%d %H:%M')}\n"
        f"━━━━━━━━━━━\n"
        f"返却時は「返却 {connector_no}」と送ってね！"
    )


def handle_return(match):
    connector_no = match.group(1)
    now          = datetime.now()

    conn = get_db()
    c    = conn.cursor()
    c.execute(
        "SELECT * FROM lendings WHERE connector_no=? AND is_returned=0",
        (connector_no,)
    )
    lending = c.fetchone()

    if not lending:
        conn.close()
        return f"❓ コネクター#{connector_no}の貸出記録が見つかりません。"

    c.execute(
        "UPDATE lendings SET is_returned=1, returned_at=? WHERE id=?",
        (now.isoformat(), lending["id"])
    )
    conn.commit()
    conn.close()

    borrowed_at = datetime.fromisoformat(lending["borrowed_at"])
    hours = max(1, int((now - borrowed_at).total_seconds() // 3600))

    return (
        f"✅ 返却完了！ありがとう！\n"
        f"━━━━━━━━━━━\n"
        f"👤 {lending['borrower_name']}さん\n"
        f"🔌 コネクター #{connector_no}\n"
        f"⏱️ 使用時間：約 {hours} 時間\n"
        f"━━━━━━━━━━━\n"
        f"またいつでも使ってね！"
    )


def handle_list():
    conn = get_db()
    c    = conn.cursor()
    c.execute(
        "SELECT * FROM lendings WHERE is_returned=0 ORDER BY borrowed_at"
    )
    lendings = c.fetchall()
    conn.close()

    if not lendings:
        return "🎉 現在、貸出中のコネクターはありません！"

    lines = ["📋 貸出中コネクター一覧\n━━━━━━━━━━━"]
    for l in lendings:
        borrowed_at = datetime.fromisoformat(l["borrowed_at"])
        days = (datetime.now() - borrowed_at).days
        day_str = f"({days}日経過)" if days > 0 else "(本日)"
        lines.append(
            f"🔌 #{l['connector_no']}  {l['borrower_name']}さん\n"
            f"   {l['purpose']}  {borrowed_at.strftime('%m/%d %H:%M')}〜 {day_str}"
        )
    return "\n".join(lines)


def get_help_text():
    return (
        "📖 コネクター管理ボット 使い方\n"
        "━━━━━━━━━━━\n"
        "【借りるとき】\n"
        "借用 名前 番号 用途\n"
        "例）借用 山尾和也 3 京都観光イベント\n\n"
        "【返却するとき】\n"
        "返却 番号\n"
        "例）返却 3\n\n"
        "【貸出状況の確認】\n"
        "一覧\n"
        "━━━━━━━━━━━\n"
        "借りた翌々日の朝8時に未返却アラートが届きます⚠️"
    )

# ============================================================
# 未返却アラート（毎朝8時に自動実行）
# ============================================================
def send_overdue_alerts():
    """借りた日から2日以上経過して未返却のコネクターにアラートを送る"""
    if not LINE_GROUP_ID:
        print("[WARN] LINE_GROUP_ID が設定されていません")
        return

    threshold = datetime.now() - timedelta(days=2)
    conn = get_db()
    c    = conn.cursor()
    c.execute(
        "SELECT * FROM lendings WHERE is_returned=0 AND borrowed_at <= ?",
        (threshold.isoformat(),)
    )
    overdue = c.fetchall()
    conn.close()

    for l in overdue:
        borrowed_at = datetime.fromisoformat(l["borrowed_at"])
        days = (datetime.now() - borrowed_at).days
        msg = (
            f"⚠️【返却アラート】\n"
            f"━━━━━━━━━━━\n"
            f"🔌 コネクター #{l['connector_no']}\n"
            f"👤 {l['borrower_name']}さん\n"
            f"📋 {l['purpose']}\n"
            f"⏰ {borrowed_at.strftime('%m/%d')}から {days} 日が経過しています\n"
            f"━━━━━━━━━━━\n"
            f"返却をお願いします！\n"
            f"「返却 {l['connector_no']}」と送信してね。"
        )
        line_bot_api.push_message(LINE_GROUP_ID, TextSendMessage(text=msg))
        print(f"[ALERT] コネクター#{l['connector_no']} ({l['borrower_name']}) にアラート送信")

# ============================================================
# アプリ起動
# ============================================================
if __name__ == "__main__":
    init_db()

    # 毎朝8時にアラートチェック
    scheduler = BackgroundScheduler(timezone="Asia/Tokyo")
    scheduler.add_job(send_overdue_alerts, "cron", hour=8, minute=0)
    scheduler.start()

    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
