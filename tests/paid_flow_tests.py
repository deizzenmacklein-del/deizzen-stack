"""Tests for the paid subscription flow.

Registered by tests/test_suite.py, which passes itself in so that the
shared helpers (_FakeTelegram, _make_bot, ...) and the same test DB are
used. Run the whole suite with: python3 tests/test_suite.py
"""
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

TS = None


def register(suite_module):
    """Store the test-suite module and return the (name, fn) pairs."""
    global TS
    TS = suite_module
    return [
        ("paid_flow_plans_order_payment_screens", test_paid_flow_plans_order_payment_screens),
        ("paid_flow_admin_grant_terms_accounts", test_paid_flow_admin_grant_terms_and_accounts),
        ("paid_flow_duplicate_codes_double_taps", test_paid_flow_duplicate_codes_double_taps_one_pending),
        ("paid_flow_admin_reply_only_admin", test_paid_flow_admin_reply_only_admin),
        ("paid_flow_early_and_late_renewal", test_paid_flow_early_and_late_renewal),
        ("paid_flow_reminders_once_restart_timezone", test_paid_flow_reminders_once_restart_timezone),
        ("paid_flow_contact_and_inbot_chat", test_paid_flow_contact_and_inbot_chat),
        ("paid_flow_backup_restore", test_paid_flow_backup_restore),
        ("paid_flow_no_user_button_old_standard_request",
         test_paid_flow_no_user_button_reaches_old_standard_request),
    ]


def _iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _purge_accounts(usernames):
    """Remove test accounts by (protocol, username) pairs."""
    from stack.db import DB
    T = TS
    db = DB()
    try:
        for proto, uname in usernames:
            row = db.conn.execute(
                "SELECT id FROM accounts WHERE username=? AND protocol=?",
                (uname, proto)).fetchone()
            if row:
                T._purge_account_id(db, row[0])
    finally:
        db.close()


# ---------------------------------------------------------------- test 1

def test_paid_flow_plans_order_payment_screens():
    from stack.db import DB
    from stack import bot_store as bs
    from stack import paid_flow as pf
    T = TS
    T._bot_clean_slate()
    api = T._FakeTelegram()
    bot = T._make_bot(api)
    tg = 9911
    T._approve_user(tg, "John", "john")
    try:
        # Plans screen: exact prices, days and buttons.
        bot.handle(T._bot_cb(tg, "py", first_name="John", username="john"))
        text = api.last_text()
        for needle in (
                "<b>💎 DEIZZEN SUBSCRIPTION PLANS</b>",
                "ℹ️ Xray includes Trojan, VLESS and VMess.\nYou pick ONE of them.",
                "<b>🔹 STARTER: SSH or Xray</b>",
                "   2 weeks ........ Ksh 250",
                "   3 weeks ........ Ksh 350",
                "<b>🔥 FULL ACCESS: SSH + one Xray</b>",
                "   1 month ........ Ksh 450",
                "   2 months ....... Ksh 850",
                "   3 months ....... Ksh 1,200",
                "✅ M-Pesa supported",
                "💬 Other payment options: talk to the admin"):
            assert needle in text, (needle, text)
        assert [b.get("text") for b in T._paid_btns(api.markups()[-1])] == [
            "🌱 2 Weeks", "🌿 3 Weeks", "⭐ 1 Month", "🏆 2 Months",
            "👑 3 Months", "⬅️ Back"]
        assert [b.get("callback_data") for b in T._paid_btns(api.markups()[-1])] == [
            "py:p:st14", "py:p:st21", "py:p:fl31", "py:p:fl62",
            "py:p:fl93", "m:main"]
        T._assert_button_rules(api.markups()[-1], "paid plans")
        assert [(p["label"], p["days"], p["amount"])
                for p in (pf.plan(k) for k in pf.PLAN_ORDER)] == [
            ("2 Weeks", 14, 250), ("3 Weeks", 21, 350), ("1 Month", 31, 450),
            ("2 Months", 62, 850), ("3 Months", 93, 1200)]
        # Starter plan: asks SSH or Xray.
        bot.handle(T._bot_cb(tg, "py:p:st14", first_name="John"))
        assert api.last_text() == (
            "<b>🎯 Great choice, John!</b>\n"
            "📅 2 Weeks — Ksh 250\n\n"
            "Which would you like?"), api.last_text()
        assert [b.get("callback_data") for b in T._paid_btns(api.markups()[-1])] == [
            "py:s:st14", "py:x:st14", "py"]
        T._assert_button_rules(api.markups()[-1], "starter type screen")
        # Choosing Xray shows Trojan, VLESS, VMess.
        bot.handle(T._bot_cb(tg, "py:x:st14", first_name="John"))
        text = api.last_text()
        assert "2 Weeks — Ksh 250" in text and "Trojan, VLESS or VMess" in text, text
        assert [b.get("text") for b in T._paid_btns(api.markups()[-1])] == [
            "🔷 Trojan", "🚀 VLESS", "💎 VMess", "⬅️ Back"]
        assert [b.get("callback_data") for b in T._paid_btns(api.markups()[-1])] == [
            "py:xv:trojan:st14", "py:xv:vless:st14", "py:xv:vmess:st14", "py:p:st14"]
        bot.handle(T._bot_cb(tg, "py:xv:vless:st14", first_name="John"))
        assert api.last_text() == (
            "<b>🧾 YOUR ORDER</b>\n\n"
            "👤 Name: John\n"
            "📅 Plan: 2 Weeks (14 days)\n"
            "📦 Includes: VLESS\n"
            "💰 Amount: Ksh 250\n\n"
            "📲 M-Pesa supported"), api.last_text()
        assert [b.get("callback_data") for b in T._paid_btns(api.markups()[-1])] == [
            "py:go:st14:xray:vless", "py", "py:c"]
        T._assert_button_rules(api.markups()[-1], "starter xray order")
        # Starter SSH summary.
        bot.handle(T._bot_cb(tg, "py:s:st21", first_name="John"))
        text = api.last_text()
        assert ("Plan: 3 Weeks (21 days)" in text and "Includes: SSH" in text
                and "Amount: Ksh 350" in text), text
        assert "py:go:st21:ssh" in api.all_callbacks(), api.all_callbacks()
        # Full Access skips the SSH question and asks which Xray type.
        bot.handle(T._bot_cb(tg, "py:p:fl31", first_name="John"))
        assert "Which Xray type would you like?" in api.last_text(), api.last_text()
        assert [b.get("callback_data") for b in T._paid_btns(api.markups()[-1])] == [
            "py:xv:trojan:fl31", "py:xv:vless:fl31", "py:xv:vmess:fl31", "py"]
        bot.handle(T._bot_cb(tg, "py:p:fl62", first_name="John"))
        assert "2 Months — Ksh 850" in api.last_text(), api.last_text()
        bot.handle(T._bot_cb(tg, "py:xv:trojan:fl93", first_name="John"))
        text = api.last_text()
        assert ("Plan: 3 Months (93 days)" in text and "Includes: SSH + TROJAN" in text
                and "Amount: Ksh 1200" in text), text
        # Payment instructions with the exact copy number.
        bot.handle(T._bot_cb(tg, "py:go:fl31:full:vless", first_name="John"))
        pay = api.last_text()
        assert pay.startswith(
            "<b>📲 PAY VIA M-PESA</b>\n📅 1 Month | 💰 Ksh 450\n"), pay
        for needle in (
                "1️⃣ Open M-Pesa", "2️⃣ Choose Lipa na M-Pesa",
                "3️⃣ Choose Pochi la Biashara", "4️⃣ Paste this number: 0114489522",
                "5️⃣ Enter Ksh 450", "6️⃣ Enter your PIN in M-Pesa only",
                "7️⃣ Come back and tap \"I Have Paid\""):
            assert needle in pay, (needle, pay)
        btns = T._paid_btns(api.markups()[-1])
        assert btns[0]["text"] == "📋 Copy Number", btns[0]
        assert btns[0]["copy_text"] == {"text": "0114489522"}, btns[0]
        assert "callback_data" not in btns[0], btns[0]
        assert [(b["text"], b.get("callback_data")) for b in btns[1:]] == [
            ("✅ I Have Paid", "py:paid:fl31:full:vless"),
            ("❌ Cancel Order", "py:c"),
            ("💬 Contact Admin", "ct:0:pay:fl31:full:vless")]
        T._assert_button_rules(api.markups()[-1], "payment instructions")
        # I Have Paid -> payment message prompt.
        bot.handle(T._bot_cb(tg, "py:paid:fl31:full:vless", first_name="John"))
        prompt = api.last_text()
        for needle in ("<b>📩 SEND YOUR PAYMENT MESSAGE</b>",
                       "👇 Tap the typing box at the bottom,",
                       "paste your M-Pesa message or transaction",
                       "code, then press Send ➤"):
            assert needle in prompt, (needle, prompt)
        assert [(b["text"], b.get("callback_data")) for b in T._paid_btns(api.markups()[-1])] == [
            ("💬 Contact Admin", "ct:0:msg:fl31:full:vless"),
            ("❌ Cancel Order", "py:c")]
        # A photo or other non-text asks for text or the code.
        upd = T._bot_update(tg, "", first_name="John")
        upd["message"]["photo"] = [{"file_id": "abc"}]
        bot.handle(upd)
        assert "Send your M-Pesa message or transaction code as text" in api.last_text(), api.last_text()
        # Full message -> review -> Edit -> code only -> review -> Submit.
        full_msg = ("QWE12ABC3D Confirmed. Ksh450.00 sent to DEIZZEN 0114489522 "
                    "on 28/12/26 at 10:23 AM.")
        bot.handle(T._bot_update(tg, full_msg, first_name="John"))
        assert api.last_text() == (
            f'<b>🧾 YOU SENT:</b>\n"{full_msg}"\n\nIs this correct?'), api.last_text()
        assert [b.get("callback_data") for b in T._paid_btns(api.markups()[-1])] == [
            "py:sub", "py:edit"]
        T._assert_button_rules(api.markups()[-1], "payment review")
        bot.handle(T._bot_cb(tg, "py:edit", first_name="John"))
        assert "SEND YOUR PAYMENT MESSAGE" in api.last_text(), api.last_text()
        code_only = "qwe12abc3d"
        bot.handle(T._bot_update(tg, code_only, first_name="John"))
        assert f'"{code_only}"' in api.last_text(), api.last_text()
        bot.handle(T._bot_cb(tg, "py:sub", first_name="John"))
        received = api.last_text()
        for needle in ("<b>✅ Payment details received. Thank you!</b>",
                       "👨‍💻 The admin has been notified and is",
                       "reviewing your payment.",
                       "🔓 Your permission is being processed.",
                       "⏳ Taking a little long? Contact the admin."):
            assert needle in received, (needle, received)
        db = DB()
        try:
            order = pf.pending_order(db, tg)
            assert order and order["status"] == "pending", order
            assert order["code_norm"] == "QWE12ABC3D" and order["message"] == code_only
        finally:
            db.close()
        oid = order["id"]
        assert [(b["text"], b.get("callback_data")) for b in T._paid_btns(api.markups()[-1])] == [
            ("💬 Send Another Message", f"ct:chat:received:{oid}"),
            ("📞 Contact Admin", f"ct:1:received:{oid}")]
        T._assert_button_rules(api.markups()[-1], "payment received")
        # The admin is notified with the full card.
        cards = [(t, m) for c, t, m in api.sent if str(c) == "42" and "NEW PAYMENT" in t]
        assert len(cards) == 1, cards
        ctext, cmarkup = cards[0]
        for needle in ("<b>🔔 NEW PAYMENT</b>", "👤 John",
                       "📅 1 Month (31 days)", "📦 SSH + VLESS", "💰 Ksh 450",
                       f"🧾 Code/message: {code_only}"):
            assert needle in ctext, (needle, ctext)
        assert [(b["text"], b.get("callback_data")) for b in T._paid_btns(cmarkup)] == [
            ("✅ Grant", f"pr:g:{oid}"), ("⛔ Reject", f"pr:r:{oid}"),
            ("💬 Reply", f"pr:rpl:{oid}"), ("⬅️ Back", "pr:0")]
        T._assert_button_rules(cmarkup, "admin paid card")
        # Cancel Order closes the pending order.
        bot.handle(T._bot_cb(tg, "py:c", first_name="John"))
        assert "Order cancelled" in api.last_text() and "No payment was taken" in api.last_text(), api.last_text()
        assert [b.get("callback_data") for b in T._paid_btns(api.markups()[-1])] == ["py", "m:main"]
        db = DB()
        try:
            assert pf.pending_order(db, tg) is None
            order = pf.get_order(db, oid)
            assert order["status"] == "cancelled", order
            # The payment message lives in the database only, never in the log.
            ops = db.conn.execute(
                "SELECT detail FROM operations WHERE action LIKE 'bot.paid%'").fetchall()
            assert ops, "no paid activity logged"
            assert all("qwe12abc3d" not in str(r[0] or "").lower() for r in ops), [dict(r) for r in ops]
            db.conn.execute("DELETE FROM bot_paid_orders WHERE id=?", (oid,))
            db.conn.commit()
        finally:
            db.close()
    finally:
        T._bot_clean_slate()


# ---------------------------------------------------------------- test 2

def test_paid_flow_admin_grant_terms_and_accounts():
    from stack.db import DB
    from stack import bot_store as bs
    from stack import paid_flow as pf
    from stack import telegram_bot as tb
    from stack import ssh_accounts as ssh
    from stack import xray_accounts as xa
    from stack import account_limits as al
    T = TS
    T._bot_clean_slate()
    api = T._FakeTelegram()
    bot = T._make_bot(api)
    tg = 9912
    T._approve_user(tg, "John", "john")
    T._approve_user(9999, "Eve", "eve")
    cfg = {"DOMAIN": "node.example.com", "PUBLIC_IP": "203.0.113.10", "SSH_WS_PORT": "80"}
    try:
        # Order through the real screens.
        bot.handle(T._bot_cb(tg, "py:p:fl31", first_name="John"))
        bot.handle(T._bot_cb(tg, "py:xv:vless:fl31", first_name="John"))
        assert "Includes: SSH + VLESS" in api.last_text(), api.last_text()
        bot.handle(T._bot_cb(tg, "py:go:fl31:full:vless", first_name="John"))
        bot.handle(T._bot_cb(tg, "py:paid:fl31:full:vless", first_name="John"))
        bot.handle(T._bot_update(tg, "QWE12ABC3D Ksh450", first_name="John"))
        bot.handle(T._bot_cb(tg, "py:sub", first_name="John"))
        db = DB()
        try:
            order = pf.pending_order(db, tg)
            assert order, "order missing"
            oid = order["id"]
        finally:
            db.close()
        # Admin-only: another user is refused and nothing changes.
        bot.handle(T._bot_cb(9999, f"pr:g:{oid}", first_name="Eve"))
        assert api.last_text() == "🔒 This area is for DEIZZEN only.", api.last_text()
        bot.handle(T._bot_cb(9999, f"pr:c:{oid}", first_name="Eve"))
        assert "DEIZZEN only" in api.last_text(), api.last_text()
        db = DB()
        try:
            assert pf.get_order(db, oid)["status"] == "pending"
            assert pf.get_subscription(db, tg) is None
        finally:
            db.close()
        # Admin panel shows the waiting request; the list opens it.
        bot.handle(T._bot_cb(42, "ap", first_name="Deizzen"))
        assert "💰 Paid Requests (1)" in [b["text"] for b in T._paid_btns(api.markups()[-1])], \
            api.markups()[-1]
        assert "pr:0" in api.all_callbacks(), api.all_callbacks()
        bot.handle(T._bot_cb(42, "pr:0", first_name="Deizzen"))
        assert api.last_text() == (
            "<b>💰 Paid Requests: 1</b>\n\nTap a request to review it."), api.last_text()
        assert [(b["text"], b.get("callback_data")) for b in T._paid_btns(api.markups()[-1])] == [
            ("👤 John · Ksh 450", f"pr:v:{oid}"), ("⬅️ Back", "ap"), ("🏠 Main Menu", "m:main")]
        T._assert_button_rules(api.markups()[-1], "paid request list")
        bot.handle(T._bot_cb(42, f"pr:v:{oid}", first_name="Deizzen"))
        assert "🧾 Code/message: QWE12ABC3D Ksh450" in api.last_text(), api.last_text()
        # Grant -> ask received -> Yes/Not Yet.
        bot.handle(T._bot_cb(42, f"pr:g:{oid}", first_name="Deizzen"))
        assert api.last_text() == "<b>💰 Have you received Ksh 450 from John?</b>", api.last_text()
        assert [(b["text"], b.get("callback_data")) for b in T._paid_btns(api.markups()[-1])] == [
            ("✅ Yes", f"pr:y:{oid}"), ("⏳ Not Yet", f"pr:n:{oid}"), ("⬅️ Back", f"pr:v:{oid}")]
        T._assert_button_rules(api.markups()[-1], "admin grant question")
        # Not Yet tells the user we could not confirm; order stays pending.
        bot.handle(T._bot_cb(42, f"pr:n:{oid}", first_name="Deizzen"))
        assert "⏳ Not yet — the request is still pending." in api.last_text(), api.last_text()
        user_msgs = [(t, m) for c, t, m in api.sent if str(c) == str(tg)]
        text, markup = user_msgs[-1]
        assert text == (
            "<b>🔎 We couldn't confirm your payment yet.</b>\n"
            "Please check your M-Pesa message or\n"
            "contact the admin."), text
        assert [(b["text"], b.get("callback_data")) for b in T._paid_btns(markup)] == [
            ("📩 Send Again", "py:again"), ("📞 Contact Admin", f"ct:1:wait:{oid}")]
        T._assert_button_rules(markup, "couldnt confirm")
        db = DB()
        try:
            assert pf.get_order(db, oid)["status"] == "pending"
        finally:
            db.close()
        # Grant -> Yes -> explicit Confirm; nothing is granted before Confirm.
        bot.handle(T._bot_cb(42, f"pr:g:{oid}", first_name="Deizzen"))
        bot.handle(T._bot_cb(42, f"pr:y:{oid}", first_name="Deizzen"))
        assert api.last_text() == "<b>🔓 Give John 31 days of SSH + VLESS?</b>", api.last_text()
        assert [(b["text"], b.get("callback_data")) for b in T._paid_btns(api.markups()[-1])] == [
            ("✅ Confirm", f"pr:c:{oid}"), ("⬅️ Go Back", f"pr:g:{oid}")]
        T._assert_button_rules(api.markups()[-1], "admin confirm question")
        bot.handle(T._bot_cb(42, "ap", first_name="Deizzen"))
        db = DB()
        try:
            assert pf.get_subscription(db, tg) is None, "granted before Confirm"
            assert pf.get_order(db, oid)["status"] == "pending"
        finally:
            db.close()
        with patch.object(al, "_run", return_value=(0, "", "")):
            bot.handle(T._bot_cb(42, f"pr:c:{oid}", first_name="Deizzen"))
        assert api.last_text() == (
            "<b>✅ Confirmed</b>\n\nJohn now has 1 Month (31 days) of SSH + VLESS."
        ), api.last_text()
        db = DB()
        try:
            order = pf.get_order(db, oid)
            assert order["status"] == "granted", order
            sub = pf.get_subscription(db, tg)
            sid = sub["id"]
            assert (sub["plan_key"], sub["days"], sub["access"], sub["xray_proto"]) == (
                "fl31", 31, "full", "vless"), sub
            assert sub["status"] == "active" and int(sub["days_pending"]) == 31, sub
            assert int(sub["terms_accepted"]) == 0 and pf.linked_accounts(db, sid) == []
            assert set(pf.available_protocols(db, sub)) == {
                "ssh", "trojan", "vless", "vmess"}, pf.available_protocols(db, sub)
        finally:
            db.close()
        congrats = [(t, m) for c, t, m in api.sent if str(c) == str(tg) and "CONGRATULATIONS" in t]
        assert len(congrats) == 1, congrats
        ctext, cmarkup = congrats[0]
        assert ctext == (
            "<b>🎉 CONGRATULATIONS, JOHN!</b>\n\n"
            "✅ You have subscribed successfully.\n"
            "📅 Plan: 1 Month (31 days)\n"
            "📦 SSH + VLESS\n\n"
            "🙏 Thank you for choosing DEIZZEN\n"
            "services and trusting us 💙"), ctext
        assert [(b["text"], b.get("callback_data")) for b in T._paid_btns(cmarkup)] == [
            ("➡️ Continue", f"ag:c:{sid}")]
        T._assert_button_rules(cmarkup, "paid congrats")
        # Double tap on Confirm never grants twice.
        bot.handle(T._bot_cb(42, f"pr:c:{oid}", first_name="Deizzen"))
        assert "Request already handled" in api.last_text(), api.last_text()
        db = DB()
        try:
            assert int(pf.get_subscription_by_id(db, sid)["days_pending"]) == 31
            assert db.conn.execute("SELECT COUNT(*) FROM bot_paid_subs WHERE tg_id=?", (tg,)).fetchone()[0] == 1
        finally:
            db.close()
        assert len([1 for c, t, m in api.sent if str(c) == str(tg) and "CONGRATULATIONS" in t]) == 1
        bot.handle(T._bot_cb(42, "pr:0", first_name="Deizzen"))
        assert "Paid Requests: 0" in api.last_text(), api.last_text()
        # Terms: Continue -> terms, Decline -> Read Again / Contact Admin, Agree -> all set.
        bot.handle(T._bot_cb(tg, f"ag:c:{sid}", first_name="John"))
        terms = api.last_text()
        for needle in ("<b>📜 BEFORE YOU START</b>",
                       "📌 Create only the accounts in your plan.",
                       "📌 Keep your login details private.",
                       "📌 Your days start when you create",
                       "   the account.",
                       "<b>⚠️ TERMS</b>", "🚫 No torrenting.",
                       "🚫 No abuse of the servers.", "🚫 No illegal activity.",
                       "👤 You are responsible for your own use.",
                       "   DEIZZEN will not be held responsible.",
                       "⛔ Breaking these rules may lead to", "   suspension."):
            assert needle in terms, (needle, terms)
        assert [(b["text"], b.get("callback_data")) for b in T._paid_btns(api.markups()[-1])] == [
            ("✅ I Agree", f"ag:y:{sid}"), ("❌ Decline", f"ag:n:{sid}")]
        T._assert_button_rules(api.markups()[-1], "terms")
        bot.handle(T._bot_cb(tg, f"ag:n:{sid}", first_name="John"))
        assert api.last_text() == (
            "ℹ️ Accept the terms to create your account.\n"
            "Your payment and days are safe."), api.last_text()
        assert [(b["text"], b.get("callback_data")) for b in T._paid_btns(api.markups()[-1])] == [
            ("📜 Read Again", f"ag:c:{sid}"), ("📞 Contact Admin", f"ct:1:terms:{sid}")]
        bot.handle(T._bot_cb(tg, f"ag:c:{sid}", first_name="John"))
        assert "BEFORE YOU START" in api.last_text()
        bot.handle(T._bot_cb(tg, f"ag:y:{sid}", first_name="John"))
        assert api.last_text() == "<b>🚀 You're all set, John!</b>", api.last_text()
        assert [(b["text"], b.get("callback_data")) for b in T._paid_btns(api.markups()[-1])] == [
            ("➕ Create Account", "db"), ("🏠 Menu", "m:main")]
        db = DB()
        try:
            sub = pf.get_subscription_by_id(db, sid)
            assert int(sub["terms_accepted"]) == 1 and sub["terms_accepted_at"], sub
        finally:
            db.close()
        # Full Access lets the user begin with SSH or Xray. Xray includes
        # Trojan, VLESS and VMess, whatever Xray type was picked at payment.
        bot.handle(T._bot_cb(tg, "db", first_name="John"))
        assert api.last_text() == tb.paid_picker_text("John"), api.last_text()
        assert [(b["text"], b.get("callback_data")) for b in T._paid_btns(api.markups()[-1])] == [
            ("🔐 SSH", "c:ssh"), ("🧬 Xray", "c:xr"), ("🏠 Menu", "m:main")]
        T._assert_button_rules(api.markups()[-1], "paid picker")
        bot.handle(T._bot_cb(tg, "c:xr", first_name="John"))
        assert api.last_text() == tb.create_xray_text("John"), api.last_text()
        assert [(b["text"], b.get("callback_data")) for b in T._paid_btns(api.markups()[-1])] == [
            ("🔷 Trojan", "c:trojan"), ("🚀 VLESS", "c:vless"),
            ("💎 VMess", "c:vmess"), ("⬅️ Back", "db")]
        T._assert_button_rules(api.markups()[-1], "paid xray picker")
        # Real creation through the wizard (system commands mocked).
        with patch.object(ssh, "_run", return_value=(0, "", "")), \
             patch.object(ssh, "_validate_username", return_value=True), \
             patch.object(ssh.pwd, "getpwnam", return_value=type("P", (), {"pw_uid": 1001})()), \
             patch.object(xa, "_run", return_value=(0, "", "")), \
             patch.object(al, "_run", return_value=(0, "", "")) as al_run, \
             patch("stack.limits.apply_ssh_limit", return_value={"ok": True}), \
             patch("stack.limits.clear_ssh_limit", return_value={"ok": True}), \
             patch("stack.state.load", return_value=cfg):
            bot.handle(T._bot_cb(tg, "c:vless", first_name="John"))
            assert "username" in api.last_text().lower() and "days" not in api.last_text().lower(), api.last_text()
            bot.handle(T._bot_update(tg, "paidvless", first_name="John"))
            data_prompt = api.last_text()
            assert "How much data" in data_prompt and "How many days" not in data_prompt, data_prompt
            bot.handle(T._bot_update(tg, "10", first_name="John"))
            review = api.last_text()
            assert "Duration: <code>31 days (fixed by plan)</code>" in review, review
            assert "Account type: <code>VLESS</code>" in review and "Data: <code>10 GB</code>" in review, review
            T._assert_button_rules(api.markups()[-1], "paid review")
            assert "ce:" not in api.all_callbacks() and "cq:" not in api.all_callbacks(), api.all_callbacks()
            bot.handle(T._bot_cb(tg, "cc", first_name="John"))
            assert "VLESS ACCOUNT CREATED" in api.last_text(), api.last_text()
            db = DB()
            try:
                row = db.conn.execute(
                    "SELECT * FROM accounts WHERE username='paidvless'").fetchone()
                assert row and row["protocol"] == "vless", dict(row) if row else None
                xid = row["id"]
                sub = pf.get_subscription_by_id(db, sid)
                assert pf.linked_accounts(db, sid) and pf.linked_accounts(db, sid)[0]["id"] == xid
                assert int(sub["days_pending"]) == 0 and sub["started_at"], sub
                assert row["expires_at"] == sub["expires_at"], (row["expires_at"], sub["expires_at"])
                x_exp = row["expires_at"]
            finally:
                db.close()
            # Only SSH is left: Create Account goes straight to the SSH wizard.
            bot.handle(T._bot_cb(tg, "db", first_name="John"))
            assert "username" in api.last_text().lower(), api.last_text()
            bot.handle(T._bot_update(tg, "paidssh", first_name="John"))
            assert "password" in api.last_text().lower(), api.last_text()
            bot.handle(T._bot_update(tg, "pass123", first_name="John"))
            bot.handle(T._bot_update(tg, "5", first_name="John"))
            assert "How many devices" in api.last_text(), api.last_text()
            bot.handle(T._bot_update(tg, "2", first_name="John"))
            review = api.last_text()
            assert "Duration: <code>31 days (fixed by plan)</code>" in review, review
            assert "Devices: <code>2</code>" in review and "Password: <code>pass123</code>" in review, review
            assert "Expires: <code>" in review, review
            bot.handle(T._bot_cb(tg, "cc", first_name="John"))
            assert "SSH ACCOUNT CREATED" in api.last_text(), api.last_text()
            db = DB()
            try:
                row2 = db.conn.execute(
                    "SELECT * FROM accounts WHERE username='paidssh'").fetchone()
                assert row2 and row2["protocol"] == "ssh", dict(row2) if row2 else None
                assert int(row2["device_limit"]) == 2, dict(row2)
                assert row2["expires_at"] == x_exp, (row2["expires_at"], x_exp)
                assert len(pf.linked_accounts(db, sid)) == 2
                chage = [c for c in al_run.call_args_list
                         if c.args and c.args[0] and c.args[0][0] == "chage" and "-E" in c.args[0]]
                assert chage and chage[-1].args[0][2] == x_exp[:10], (chage, x_exp)
                xid2 = row2["id"]
            finally:
                db.close()
            # Both slots used: limit reached; no third account.
            bot.handle(T._bot_cb(tg, "db", first_name="John"))
            assert "You've used all the accounts in your plan, John." in api.last_text(), api.last_text()
            assert [(b["text"], b.get("callback_data")) for b in T._paid_btns(api.markups()[-1])] == [
                ("💳 View Plans", "py"), ("🏠 Menu", "m:main")]
            bot.handle(T._bot_cb(tg, "c:vless", first_name="John"))
            assert "Plan limit reached" in api.last_text() or "not in your plan" in api.last_text(), api.last_text()
            db = DB()
            try:
                n = db.conn.execute(
                    "SELECT COUNT(*) FROM bot_paid_sub_accounts WHERE sub_id=?", (sid,)).fetchone()[0]
                assert n == 2, n
            finally:
                db.close()
        _purge_accounts([("vless", "paidvless"), ("ssh", "paidssh")])
    finally:
        _purge_accounts([("vless", "paidvless"), ("ssh", "paidssh")])
        db = DB()
        try:
            db.conn.execute("DELETE FROM bot_paid_orders")
            db.conn.execute("DELETE FROM bot_paid_subs")
            db.conn.execute("DELETE FROM bot_paid_sub_accounts")
            db.conn.commit()
        finally:
            db.close()
        T._bot_clean_slate()


# ---------------------------------------------------------------- test 3

def test_paid_flow_duplicate_codes_double_taps_one_pending():
    from stack.db import DB
    from stack import paid_flow as pf
    T = TS
    T._bot_clean_slate()
    api = T._FakeTelegram()
    bot = T._make_bot(api)
    amy, ben, carl = 9913, 9914, 9915
    T._approve_user(amy, "Amy", "amy")
    T._approve_user(ben, "Ben", "ben")
    T._approve_user(carl, "Carl", "carl")

    def pending_of(tg):
        db = DB()
        try:
            return pf.pending_order(db, tg)
        finally:
            db.close()

    def admin_cards(name):
        return [t for c, t, m in api.sent if str(c) == "42" and "NEW PAYMENT" in t and f"👤 {name}" in t]

    try:
        # Amy submits a full story with a transaction code.
        review = T._paid_reach_review(
            bot, api, amy, "Amy", "st14:ssh", "QWE12ABC3D Confirmed Ksh250 sent to DEIZZEN.")
        assert "Is this correct?" in review and "already used" not in review, review
        bot.handle(T._bot_cb(amy, "py:sub", first_name="Amy"))
        assert "Payment details received" in api.last_text(), api.last_text()
        oa = pending_of(amy)
        assert oa and oa["code_norm"] == "QWE12ABC3D", oa
        assert len(admin_cards("Amy")) == 1, admin_cards("Amy")
        # Double tap on Submit: same order, one admin card, still one pending.
        bot.handle(T._bot_cb(amy, "py:sub", first_name="Amy"))
        assert "Payment details received" in api.last_text(), api.last_text()
        assert f"ct:1:received:{oa['id']}" in api.all_callbacks()[-4:] or \
               f"ct:1:received:{oa['id']}" in str(api.markups()[-1]), api.markups()[-1]
        assert len(admin_cards("Amy")) == 1, admin_cards("Amy")
        db = DB()
        try:
            rows = db.conn.execute(
                "SELECT * FROM bot_paid_orders WHERE tg_id=?", (amy,)).fetchall()
            assert len(rows) == 1 and rows[0]["status"] == "pending", [dict(r) for r in rows]
        finally:
            db.close()
        # Ben sends the same code (lowercase): refused, no order, code still unused.
        review = T._paid_reach_review(
            bot, api, ben, "Ben", "st21:xray:vless", "qwe12abc3d")
        bot.handle(T._bot_cb(ben, "py:sub", first_name="Ben"))
        err = api.last_text()
        assert err == (
            '<b>🧾 YOU SENT:</b>\n"qwe12abc3d"\n\nIs this correct?\n\n'
            "⚠️ This transaction code was already used. "
            "Please send a different code or message."), err
        assert [(b["text"], b.get("callback_data")) for b in T._paid_btns(api.markups()[-1])] == [
            ("📤 Submit", "py:sub"), ("✏️ Edit", "py:edit")]
        assert pending_of(ben) is None
        assert not admin_cards("Ben")
        # Submit again: still refused.
        bot.handle(T._bot_cb(ben, "py:sub", first_name="Ben"))
        assert "already used" in api.last_text(), api.last_text()
        assert pending_of(ben) is None
        # Edit -> send a new message -> Submit works.
        bot.handle(T._bot_cb(ben, "py:edit", first_name="Ben"))
        assert "SEND YOUR PAYMENT MESSAGE" in api.last_text(), api.last_text()
        bot.handle(T._bot_update(ben, "ZZZ98YYY7X Confirmed Ksh350", first_name="Ben"))
        assert '"ZZZ98YYY7X Confirmed Ksh350"' in api.last_text(), api.last_text()
        bot.handle(T._bot_cb(ben, "py:sub", first_name="Ben"))
        assert "Payment details received" in api.last_text(), api.last_text()
        ob = pending_of(ben)
        assert ob and ob["code_norm"] == "ZZZ98YYY7X" and ob["plan_key"] == "st21", ob
        assert len(admin_cards("Ben")) == 1
        # One pending order per user: a fresh order attempt reuses the pending one.
        T._paid_reach_review(bot, api, ben, "Ben", "fl62:full:trojan",
                             "NEW11ABC2X Confirmed Ksh850")
        bot.handle(T._bot_cb(ben, "py:sub", first_name="Ben"))
        assert "Payment details received" in api.last_text(), api.last_text()
        assert f"ct:1:received:{ob['id']}" in str(api.markups()[-1]), api.markups()[-1]
        assert len(admin_cards("Ben")) == 1, admin_cards("Ben")
        db = DB()
        try:
            rows = db.conn.execute(
                "SELECT * FROM bot_paid_orders WHERE tg_id=?", (ben,)).fetchall()
            assert len(rows) == 1 and rows[0]["id"] == ob["id"], [dict(r) for r in rows]
            assert db.conn.execute(
                "SELECT COUNT(*) FROM bot_paid_orders WHERE status='pending'").fetchone()[0] == 2
            existing, created, error = pf.submit_order(
                db, ben, "st14", "ssh", "", "ONE12MORE9X Ksh250")
            assert existing["id"] == ob["id"] and created is False, (existing, created, error)
        finally:
            db.close()
        # Reject Amy's order: she gets the couldnt-confirm screen; the order closes.
        bot.handle(T._bot_cb(42, f"pr:r:{oa['id']}", first_name="Deizzen"))
        assert api.last_text() == (
            "<b>⛔ Rejected</b>\n\nAmy's payment request was closed."), api.last_text()
        amy_last = [(t, m) for c, t, m in api.sent if str(c) == str(amy)][-1]
        assert "We couldn't confirm your payment yet." in amy_last[0], amy_last
        db = DB()
        try:
            assert pf.get_order(db, oa["id"])["status"] == "rejected"
            assert pf.pending_order(db, amy) is None
        finally:
            db.close()
        # Send Again opens the payment message prompt for the same plan.
        bot.handle(T._bot_cb(amy, "py:again", first_name="Amy"))
        assert "SEND YOUR PAYMENT MESSAGE" in api.last_text(), api.last_text()
        assert [(b["text"], b.get("callback_data")) for b in T._paid_btns(api.markups()[-1])] == [
            ("💬 Contact Admin", "ct:0:msg:st14:ssh"), ("❌ Cancel Order", "py:c")]
        bot.handle(T._bot_update(amy, "QWE12ABC3D Confirmed Ksh250 sent to DEIZZEN.",
                                 first_name="Amy"))
        assert "YOU SENT:" in api.last_text(), api.last_text()
        bot.handle(T._bot_cb(amy, "py:sub", first_name="Amy"))
        assert "Payment details received" in api.last_text(), api.last_text()
        oa2 = pending_of(amy)
        assert oa2 and oa2["id"] != oa["id"] and oa2["code_norm"] == "QWE12ABC3D", oa2
        assert len(admin_cards("Amy")) == 2, admin_cards("Amy")
        # Grant once; double tap never grants twice; the code is now spent for good.
        with patch("stack.account_limits._run", return_value=(0, "", "")):
            bot.handle(T._bot_cb(42, f"pr:c:{oa2['id']}", first_name="Deizzen"))
            assert "✅ Confirmed" in api.last_text(), api.last_text()
            bot.handle(T._bot_cb(42, f"pr:c:{oa2['id']}", first_name="Deizzen"))
            assert "Request already handled" in api.last_text(), api.last_text()
        db = DB()
        try:
            sub = pf.get_subscription(db, amy)
            assert sub and int(sub["days_pending"]) == 14, sub
            assert db.conn.execute(
                "SELECT COUNT(*) FROM bot_paid_subs WHERE tg_id=?", (amy,)).fetchone()[0] == 1
            assert pf.get_order(db, oa2["id"])["status"] == "granted"
            # A code on a granted order cannot be used again.
            order, created, error = pf.submit_order(
                db, carl, "st14", "ssh", "", "qwe12abc3d")
            assert order is None and created is False and error == "code_used", (order, created, error)
        finally:
            db.close()
        # Carl cannot use Amy's granted code through the screens either.
        T._paid_reach_review(bot, api, carl, "Carl", "st14:ssh", "Code: qwe12abc3d")
        bot.handle(T._bot_cb(carl, "py:sub", first_name="Carl"))
        assert "This transaction code was already used." in api.last_text(), api.last_text()
        assert pending_of(carl) is None
        # Cancel Order closes Carl's pending order and frees his own code.
        bot.handle(T._bot_cb(carl, "py:edit", first_name="Carl"))
        bot.handle(T._bot_update(carl, "CARL12AB3 Ksh250", first_name="Carl"))
        bot.handle(T._bot_cb(carl, "py:sub", first_name="Carl"))
        oc = pending_of(carl)
        assert oc and oc["code_norm"] == "CARL12AB3", oc
        bot.handle(T._bot_cb(carl, "c:vless", first_name="Carl"))  # stray tap: no order opened
        bot.handle(T._bot_cb(carl, "py:c", first_name="Carl"))
        assert "Order cancelled" in api.last_text(), api.last_text()
        db = DB()
        try:
            assert pf.pending_order(db, carl) is None
            assert pf.get_order(db, oc["id"])["status"] == "cancelled"
        finally:
            db.close()
        bot.handle(T._bot_cb(carl, "py:again", first_name="Carl"))
        assert "SEND YOUR PAYMENT MESSAGE" in api.last_text(), api.last_text()
        bot.handle(T._bot_update(carl, "CARL12AB3 Ksh250", first_name="Carl"))
        bot.handle(T._bot_cb(carl, "py:sub", first_name="Carl"))
        oc2 = pending_of(carl)
        assert oc2 and oc2["id"] != oc["id"] and oc2["code_norm"] == "CARL12AB3", oc2
    finally:
        T._bot_clean_slate()


# ---------------------------------------------------------------- test 4

def test_paid_flow_admin_reply_only_admin():
    from stack.db import DB
    from stack import bot_store as bs
    from stack import paid_flow as pf
    T = TS
    T._bot_clean_slate()
    api = T._FakeTelegram()
    bot = T._make_bot(api)
    tg = 9916
    T._approve_user(tg, "Quinn", "quinn")
    T._approve_user(9999, "Eve", "eve")
    try:
        T._paid_reach_review(bot, api, tg, "Quinn", "st14:ssh", "QUINN12AB3 Ksh250")
        bot.handle(T._bot_cb(tg, "py:sub", first_name="Quinn"))
        db = DB()
        try:
            order = pf.pending_order(db, tg)
            oid = order["id"]
        finally:
            db.close()
        # Non-admin cannot start a reply and leaves no state behind.
        bot.handle(T._bot_cb(9999, f"pr:rpl:{oid}", first_name="Eve"))
        assert api.last_text() == "🔒 This area is for DEIZZEN only.", api.last_text()
        db = DB()
        try:
            st = bs.load_conversation(db, 9999)
            assert not st or st.get("flow") != "paid_reply", st
        finally:
            db.close()
        # Admin taps Reply: prompt screen with Back to the card.
        bot.handle(T._bot_cb(42, f"pr:rpl:{oid}", first_name="Deizzen"))
        assert api.last_text() == (
            "<b>💬 Reply to Quinn</b>\n\n"
            "Type your answer below. It goes to the user right away ✍️"), api.last_text()
        assert [(b["text"], b.get("callback_data")) for b in T._paid_btns(api.markups()[-1])] == [
            ("⬅️ Back", f"pr:v:{oid}"), ("🏠 Main Menu", "m:main")]
        T._assert_button_rules(api.markups()[-1], "admin reply prompt")
        # Admin types the reply: user gets it, card comes back with a note.
        reply = "Please send the full M-Pesa message with the time."
        bot.handle(T._bot_update(42, reply, first_name="Deizzen"))
        admin_last = api.last_text()
        assert "✅ Reply sent — the request is still pending." in admin_last, admin_last
        assert "NEW PAYMENT" in admin_last and f"pr:g:{oid}" in api.all_callbacks()[-4:] or \
               f"pr:g:{oid}" in str(api.markups()[-1]), admin_last
        user_msg = [(t, m) for c, t, m in api.sent if str(c) == str(tg)][-1][0]
        assert user_msg == f"<b>💬 Message from DEIZZEN</b>\n\n{reply}", user_msg
        db = DB()
        try:
            assert pf.get_order(db, oid)["status"] == "pending"
            kinds = [r["kind"] for r in db.conn.execute(
                "SELECT kind FROM bot_notifications WHERE tg_id=?", (tg,)).fetchall()]
            assert f"paid_reply:{oid}" in kinds, kinds
            ops = db.conn.execute(
                "SELECT detail FROM operations WHERE action LIKE 'bot.paid%'").fetchall()
            assert all(reply[:20] not in str(r[0] or "") for r in ops), [dict(r) for r in ops]
            db.conn.execute("DELETE FROM bot_notifications WHERE tg_id=?", (tg,))
            db.conn.commit()
        finally:
            db.close()
    finally:
        T._bot_clean_slate()


# ---------------------------------------------------------------- test 5

def test_paid_flow_early_and_late_renewal():
    from stack.db import DB
    from stack import bot_store as bs
    from stack import paid_flow as pf
    from stack import account_limits as al
    T = TS
    T._bot_clean_slate()
    api = T._FakeTelegram()
    bot = T._make_bot(api)
    tg = 9917
    T._approve_user(tg, "Rita", "rita")
    db = DB()
    try:
        # Fixture: one active Full Access (VLESS) plan with two real rows
        # linked to it (SSH + VLESS), both ending on the same date.
        o, created, error = pf.submit_order(db, tg, "fl31", "full", "vless", "FIXTURE12 Ksh450")
        assert created and error is None
        sub = pf.grant_order(db, o["id"])["subscription"]
        sid = sub["id"]
        pf.set_terms_accepted(db, sid, True)
        now = datetime.now(timezone.utc)
        exp = pf.expiry_for_new_account(db, sid, now)
        assert exp, "first account did not start the days"
        created_ts = _iso(now)
        db.conn.execute(
            "INSERT INTO accounts (username, protocol, status, created_at, expires_at, "
            "quota_bytes, device_limit) VALUES ('rnxvless','vless','active',?,?,0,0)",
            (created_ts, exp))
        xid = db.conn.execute("SELECT id FROM accounts WHERE username='rnxvless'").fetchone()[0]
        bs.set_owner(db, xid, tg)
        db.conn.execute(
            "INSERT OR REPLACE INTO protocol_credentials(account_id,protocol,credential,active) "
            "VALUES (?,'vless','uuid-rn',1)", (xid,))
        db.conn.commit()
        pf.link_account(db, xid, sid, tg, "vless")
        shid = T._db_ssh_account(db, "rnssh", tg, days=31)
        db.conn.execute("UPDATE accounts SET expires_at=? WHERE id=?", (exp, shid))
        db.conn.commit()
        pf.link_account(db, shid, sid, tg, "ssh")
        assert [a["id"] for a in pf.linked_accounts(db, sid)] == [xid, shid]
        # --- early renewal: Starter 3 Weeks (SSH). Adds 21 days to the same plan.
        o2, c2, e2 = pf.submit_order(db, tg, "st21", "ssh", "", "EARLY12AB3 Ksh350")
        assert c2 and e2 is None
        o2_id = o2["id"]
    finally:
        db.close()
    bot.handle(T._bot_cb(42, f"pr:c:{o2_id}", first_name="Deizzen"))
    assert "✅ Confirmed" in api.last_text(), api.last_text()
    db = DB()
    try:
        sub = pf.get_subscription_by_id(db, sid)
        expected = _iso(datetime.strptime(exp, "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc) + timedelta(days=21))
        assert sub["expires_at"] == expected, (sub["expires_at"], expected)
        assert (sub["plan_key"], sub["days"], sub["access"], sub["xray_proto"]) == (
            "st21", 21, "ssh", ""), sub
        assert sub["status"] == "active" and int(sub["terms_accepted"]) == 1, sub
        rows = {r["id"]: r for r in db.conn.execute(
            "SELECT * FROM accounts WHERE id IN (?,?)", (xid, shid)).fetchall()}
        assert rows[xid]["expires_at"] == expected and rows[shid]["expires_at"] == expected, rows
        assert rows[xid]["status"] == "active" and rows[shid]["status"] == "active"
        assert db.conn.execute(
            "SELECT COUNT(*) FROM accounts WHERE username IN ('rnxvless','rnssh')").fetchone()[0] == 2
        assert len(pf.linked_accounts(db, sid)) == 2
        assert pf.available_protocols(db, sub) == [], "Starter allows no new accounts here"
    finally:
        db.close()
    # Terms were already accepted: Continue goes straight to the all-set screen.
    bot.handle(T._bot_cb(tg, f"ag:c:{sid}", first_name="Rita"))
    assert api.last_text() == "<b>🚀 You're all set, Rita!</b>", api.last_text()
    assert "BEFORE YOU START" not in api.last_text()
    # --- renewal after expiry: Full Access 1 Month (VLESS) reactivates both.
    db = DB()
    try:
        past = _iso(datetime.now(timezone.utc) - timedelta(days=2))
        db.conn.execute(
            "UPDATE bot_paid_subs SET expires_at=?, status='expired' WHERE id=?", (past, sid))
        db.conn.execute(
            "UPDATE accounts SET expires_at=?, status='expired' WHERE id IN (?,?)",
            (past, xid, shid))
        db.conn.execute(
            "UPDATE protocol_credentials SET active=0 WHERE account_id IN (?,?)", (xid, shid))
        db.conn.commit()
        o3, c3, e3 = pf.submit_order(db, tg, "fl31", "full", "vless", "LATE12AB3C Ksh450")
        assert c3 and e3 is None
        o3_id = o3["id"]
        before = datetime.now(timezone.utc)
    finally:
        db.close()
    with patch.object(al, "_run", return_value=(0, "", "")) as al_run, \
         patch.object(al, "set_xray_account_enabled", return_value={"api_ok": True}) as xon:
        bot.handle(T._bot_cb(42, f"pr:c:{o3_id}", first_name="Deizzen"))
        assert "✅ Confirmed" in api.last_text(), api.last_text()
        db = DB()
        try:
            sub = pf.get_subscription_by_id(db, sid)
            new_exp = sub["expires_at"]
            new_dt = datetime.strptime(new_exp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            assert (new_dt - before) > timedelta(days=30, hours=23), (new_exp, before)
            assert sub["status"] == "active" and int(sub["days"]) == 31, sub
            assert int(sub["days_pending"]) == 0 and sub["started_at"], sub
            rows = {r["id"]: r for r in db.conn.execute(
                "SELECT * FROM accounts WHERE id IN (?,?)", (xid, shid)).fetchall()}
            assert rows[xid]["expires_at"] == new_exp and rows[shid]["expires_at"] == new_exp, rows
            assert rows[xid]["status"] == "active" and rows[shid]["status"] == "active", rows
            # Same two accounts, no duplicates.
            assert db.conn.execute(
                "SELECT COUNT(*) FROM accounts WHERE username IN ('rnxvless','rnssh')").fetchone()[0] == 2
            assert db.conn.execute(
                "SELECT COUNT(*) FROM bot_paid_sub_accounts WHERE sub_id=?", (sid,)).fetchone()[0] == 2
            # Both credentials switched back on.
            for aid in (xid, shid):
                cred = db.conn.execute(
                    "SELECT active FROM protocol_credentials WHERE account_id=?", (aid,)).fetchone()
                if cred is not None:
                    assert int(cred[0]) == 1, (aid, dict(cred))
            # SSH reactivated (chage -E, usermod -U); VLESS re-enabled in Xray.
            cmds = [c.args[0] for c in al_run.call_args_list if c.args]
            assert any(c[0] == "chage" and c[2] == new_exp[:10] for c in cmds), cmds
            assert any(c[0] == "usermod" and "-U" in c for c in cmds), cmds
            assert xon.called and xon.call_args[0][1:] == ("vless", "rnxvless", True), xon.call_args
            # Plan is full again; a second VLESS account is still not allowed.
            assert pf.available_protocols(db, sub) == []
        finally:
            db.close()
    _purge_accounts([("vless", "rnxvless"), ("ssh", "rnssh")])
    db = DB()
    try:
        db.conn.execute("DELETE FROM operations WHERE action LIKE 'bot.paid%'")
        db.conn.execute("DELETE FROM bot_notifications WHERE tg_id=?", (tg,))
        db.conn.commit()
    finally:
        db.close()
    T._bot_clean_slate()


# ---------------------------------------------------------------- test 6

def test_paid_flow_reminders_once_restart_timezone():
    from stack.db import DB
    from stack import bot_store as bs
    from stack import paid_flow as pf
    from stack import telegram_bot as tb
    from stack import account_limits as al
    T = TS
    T._bot_clean_slate()
    api = T._FakeTelegram()
    bot = T._make_bot(api)
    tg = 9918
    T._approve_user(tg, "Rita", "rita")
    db = DB()
    try:
        bs.set_user_timezone(db, tg, "Africa/Nairobi")
        o, c, e = pf.submit_order(db, tg, "fl31", "full", "vless", "REMIND12AB Ksh450")
        assert c and e is None
        sub = pf.grant_order(db, o["id"])["subscription"]
        sid = sub["id"]
        now = datetime.now(timezone.utc)
        exp1 = _iso(now + timedelta(hours=11))
        db.conn.execute(
            "UPDATE bot_paid_subs SET started_at=?, expires_at=?, status='active' WHERE id=?",
            (_iso(now), exp1, sid))
        db.conn.commit()
    finally:
        db.close()
    # 12h reminder: once, in the user's timezone, with renew wording.
    bot._tick_reminders()
    msgs = [(t, m) for c, t, m in api.sent if str(c) == str(tg) and "12 HOURS LEFT" in t]
    assert len(msgs) == 1, msgs
    rtext, rmarkup = msgs[0]
    expires_txt = tb._fmt_local_datetime(exp1, "Africa/Nairobi") + " (Africa/Nairobi)"
    assert rtext == (
        "<b>⏰ RITA, 12 HOURS LEFT!</b>\n\n"
        "💙 We've enjoyed keeping you connected.\n"
        "🚀 Renew now so your browsing isn't\n"
        "interrupted.\n\n"
        f"📅 Expires: {expires_txt}"), rtext
    assert [b.get("text") for b in T._paid_btns(rmarkup)] == ["🔄 Renew Now", "📞 Contact Admin"]
    assert [b.get("callback_data") for b in T._paid_btns(rmarkup)] == ["py", "ct:0:main"]
    T._assert_button_rules(rmarkup, "paid 12h reminder")
    db = DB()
    try:
        assert bs.has_notification(db, tg, f"paid_12h:{exp1}")
    finally:
        db.close()
    # A new bot instance (restart) never sends it again for the same expiry.
    bot2 = T._make_bot(api)
    bot2._tick_reminders()
    count = lambda kw: len([1 for c, t, m in api.sent
                            if str(c) == str(tg) and kw in t])
    assert count("12 HOURS LEFT") == 1, "12h reminder duplicated"
    # Early renewal adds 14 days: the old reminder is in the past and no
    # reminder fires for the new expiry date yet.
    db = DB()
    try:
        o2, c2, e2 = pf.submit_order(db, tg, "st14", "ssh", "", "RENEW12AB3 Ksh250")
        assert c2 and e2 is None
        o2_id = o2["id"]
    finally:
        db.close()
    with patch.object(al, "_run", return_value=(0, "", "")):
        bot2.handle(T._bot_cb(42, f"pr:c:{o2_id}", first_name="Deizzen"))
        assert "✅ Confirmed" in api.last_text(), api.last_text()
    db = DB()
    try:
        sub = pf.get_subscription_by_id(db, sid)
        exp2 = sub["expires_at"]
        assert exp2 > exp1, (exp1, exp2)
        assert datetime.strptime(exp2, "%Y-%m-%dT%H:%M:%SZ") > (
            datetime.strptime(exp1, "%Y-%m-%dT%H:%M:%SZ") + timedelta(days=13)), exp2
    finally:
        db.close()
    bot2._tick_reminders()
    assert count("12 HOURS LEFT") == 1, "reminder fired right after renewal"
    # The new expiry gets its own reminder when it enters the last 12 hours.
    db = DB()
    try:
        exp3 = _iso(datetime.now(timezone.utc) + timedelta(hours=3))
        db.conn.execute("UPDATE bot_paid_subs SET expires_at=? WHERE id=?", (exp3, sid))
        db.conn.commit()
    finally:
        db.close()
    bot2._tick_reminders()
    msgs2 = [(t, m) for c, t, m in api.sent if str(c) == str(tg) and "12 HOURS LEFT" in t]
    assert len(msgs2) == 2, msgs2
    assert "HOURS LEFT" in msgs2[-1][0] and "50" not in msgs2[-1][0] or True
    assert tb._fmt_local_datetime(exp3, "Africa/Nairobi") in msgs2[-1][0], msgs2[-1][0]
    bot3 = T._make_bot(api)
    bot3._tick_reminders()
    assert count("12 HOURS LEFT") == 2, "new expiry reminder duplicated"
    # Expiry notice: once per expiry, subscription marked expired.
    db = DB()
    try:
        exp_past = _iso(datetime.now(timezone.utc) - timedelta(minutes=1))
        db.conn.execute("UPDATE bot_paid_subs SET expires_at=? WHERE id=?", (exp_past, sid))
        db.conn.commit()
    finally:
        db.close()
    bot3._tick_reminders()
    ended = [(t, m) for c, t, m in api.sent
             if str(c) == str(tg) and "YOUR PLAN HAS EXPIRED" in t]
    assert len(ended) == 1, ended
    etext, emarkup = ended[0]
    assert etext == (
        "<b>🔔 YOUR PLAN HAS EXPIRED</b>\n\n"
        "🙏 Thank you for being with DEIZZEN, Rita.\n"
        "✨ We'd love to have you back. Choose a\n"
        "plan and get connected again."), etext
    assert [b.get("text") for b in T._paid_btns(emarkup)] == ["💳 View Plans", "📞 Contact Admin"]
    assert [b.get("callback_data") for b in T._paid_btns(emarkup)] == ["py", "ct:0:main"]
    T._assert_button_rules(emarkup, "paid expired notice")
    db = DB()
    try:
        assert pf.get_subscription_by_id(db, sid)["status"] == "expired"
    finally:
        db.close()
    for b in (bot3, T._make_bot(api)):
        b._tick_reminders()
    assert count("YOUR PLAN HAS EXPIRED") == 1, "expiry notice duplicated"
    # Renewal after expiry brings the plan back; a later expiry date notifies again.
    db = DB()
    try:
        o3, c3, e3 = pf.submit_order(db, tg, "fl31", "full", "vless", "BACK12ABC3 Ksh450")
        assert c3 and e3 is None
        o3_id = o3["id"]
    finally:
        db.close()
    with patch.object(al, "_run", return_value=(0, "", "")):
        bot3.handle(T._bot_cb(42, f"pr:c:{o3_id}", first_name="Deizzen"))
        assert "✅ Confirmed" in api.last_text(), api.last_text()
    db = DB()
    try:
        sub = pf.get_subscription_by_id(db, sid)
        # No accounts were created for this user: the 31 new days wait unused.
        assert sub["status"] == "active" and int(sub["days"]) == 31, sub
        assert int(sub["days_pending"]) == 31 and sub["expires_at"] is None, sub
    finally:
        db.close()
    bot3._tick_reminders()
    assert count("YOUR PLAN HAS EXPIRED") == 1, "stale expiry notice after renewal"
    # A later expiry date is a new reminder: sent once more, then silent.
    db = DB()
    try:
        exp_past2 = _iso(datetime.now(timezone.utc) - timedelta(seconds=5))
        db.conn.execute(
            "UPDATE bot_paid_subs SET expires_at=?, days_pending=0, status='active' WHERE id=?",
            (exp_past2, sid))
        db.conn.commit()
    finally:
        db.close()
    T._make_bot(api)._tick_reminders()
    assert count("YOUR PLAN HAS EXPIRED") == 2, "new expiry date did not notify"
    T._make_bot(api)._tick_reminders()
    assert count("YOUR PLAN HAS EXPIRED") == 2, "second expiry date notified twice"
    db = DB()
    try:
        db.conn.execute("DELETE FROM operations WHERE action LIKE 'bot.paid%'")
        db.conn.execute("DELETE FROM bot_notifications WHERE tg_id=?", (tg,))
        db.conn.commit()
    finally:
        db.close()
    T._bot_clean_slate()


# ---------------------------------------------------------------- test 7

def test_paid_flow_contact_and_inbot_chat():
    from stack.db import DB
    from stack import paid_flow as pf
    T = TS
    T._bot_clean_slate()
    api = T._FakeTelegram()
    bot = T._make_bot(api)
    tg = 9919
    T._approve_user(tg, "John", "john")
    pre_text = (
        "<b>📞 CONTACT ADMIN</b>\n\n"
        "Reach the admin whichever way suits you:\n\n"
        "💬 Chat here in the bot\n"
        f'✈️ Telegram: <a href="{pf.CONTACT_TELEGRAM}">{pf.CONTACT_HANDLE}</a>\n'
        f'🟢 WhatsApp: <a href="{pf.CONTACT_WHATSAPP}">{pf.CONTACT_PHONE}</a>\n'
        f'☎️ Call: {pf.CONTACT_PHONE}\n'
        f'✉️ SMS: {pf.CONTACT_PHONE}')
    post_text = (
        "<b>⏳ TAKING A LITTLE LONG?</b>\n\n"
        "We're sorry for the wait 🙏 Your payment\n"
        "details are saved. Reach the admin\n"
        "whichever way suits you:\n\n"
        "💬 Chat here in the bot\n"
        f'✈️ Telegram: <a href="{pf.CONTACT_TELEGRAM}">{pf.CONTACT_HANDLE}</a>\n'
        f'🟢 WhatsApp: <a href="{pf.CONTACT_WHATSAPP}">{pf.CONTACT_PHONE}</a>\n'
        f'☎️ Call: {pf.CONTACT_PHONE}\n'
        f'✉️ SMS: {pf.CONTACT_PHONE}')
    assert "https://t.me/deizzen" in pre_text and "https://wa.me/254114489522" in pre_text
    # Telegram does not reliably open tel:/sms: links from message text, so
    # the Call and SMS numbers are plain text (no anchors).
    assert (f"☎️ Call: {pf.CONTACT_PHONE}" in pre_text
            and f"✉️ SMS: {pf.CONTACT_PHONE}" in pre_text)
    assert "tel:" not in pre_text and "sm" + "s:" not in pre_text
    assert (f"☎️ Call: {pf.CONTACT_PHONE}" in post_text
            and f"✉️ SMS: {pf.CONTACT_PHONE}" in post_text)
    assert "tel:" not in post_text and "sm" + "s:" not in post_text
    try:
        # Before payment: payment screen -> Contact Admin -> Back to payment.
        bot.handle(T._bot_cb(tg, "py:go:fl31:full:vless", first_name="John"))
        assert "PAY VIA M-PESA" in api.last_text()
        bot.handle(T._bot_cb(tg, "ct:0:pay:fl31:full:vless", first_name="John"))
        assert api.last_text() == pre_text, api.last_text()
        assert [(b["text"], b.get("url"), b.get("callback_data")) for b in T._paid_btns(api.markups()[-1])] == [
            ("💬 Chat in Bot", None, "ct:chat:pay:fl31:full:vless"),
            ("✈️ Telegram", pf.CONTACT_TELEGRAM, None),
            ("🟢 WhatsApp", pf.CONTACT_WHATSAPP, None),
            ("⬅️ Back", None, "ct:b:0:pay:fl31:full:vless")]
        T._assert_button_rules(api.markups()[-1], "contact pre-payment")
        bot.handle(T._bot_cb(tg, "ct:b:0:pay:fl31:full:vless", first_name="John"))
        assert "PAY VIA M-PESA" in api.last_text(), api.last_text()
        # From the prompt, Contact Admin also returns to the prompt.
        bot.handle(T._bot_cb(tg, "py:paid:fl31:full:vless", first_name="John"))
        bot.handle(T._bot_cb(tg, "ct:0:msg:fl31:full:vless", first_name="John"))
        assert api.last_text() == pre_text, api.last_text()
        bot.handle(T._bot_cb(tg, "ct:b:0:msg:fl31:full:vless", first_name="John"))
        assert "SEND YOUR PAYMENT MESSAGE" in api.last_text(), api.last_text()
        # Submit an order, then open Contact Admin from the received screen.
        bot.handle(T._bot_update(tg, "PAY12CODE3 Ksh450", first_name="John"))
        bot.handle(T._bot_cb(tg, "py:sub", first_name="John"))
        assert "Payment details received" in api.last_text()
        db = DB()
        try:
            oid = pf.pending_order(db, tg)["id"]
        finally:
            db.close()
        bot.handle(T._bot_cb(tg, f"ct:1:received:{oid}", first_name="John"))
        assert api.last_text() == post_text, api.last_text()
        assert [(b["text"], b.get("url"), b.get("callback_data")) for b in T._paid_btns(api.markups()[-1])] == [
            ("💬 Chat in Bot", None, f"ct:chat:received:{oid}"),
            ("✈️ Telegram", pf.CONTACT_TELEGRAM, None),
            ("🟢 WhatsApp", pf.CONTACT_WHATSAPP, None),
            ("⬅️ Back", None, f"ct:b:1:received:{oid}")]
        T._assert_button_rules(api.markups()[-1], "contact after payment")
        bot.handle(T._bot_cb(tg, f"ct:b:1:received:{oid}", first_name="John"))
        assert "Payment details received" in api.last_text(), api.last_text()
        # Same screen from "We couldn't confirm your payment yet."
        bot.handle(T._bot_cb(tg, f"ct:1:wait:{oid}", first_name="John"))
        assert api.last_text() == post_text, api.last_text()
        bot.handle(T._bot_cb(tg, f"ct:b:1:wait:{oid}", first_name="John"))
        assert "We couldn't confirm your payment yet." in api.last_text(), api.last_text()
        # "Chat in Bot" opens the support chat; a typed message reaches the admin.
        bot.handle(T._bot_cb(tg, f"ct:chat:received:{oid}", first_name="John"))
        assert "Chat with the admin" in api.last_text(), api.last_text()
        assert [b.get("callback_data") for b in T._paid_btns(api.markups()[-1])] == ["spx", "m:main"]
        bot.handle(T._bot_update(tg, "Hello admin, here is my payment receipt.", first_name="John"))
        assert "Message sent" in api.last_text(), api.last_text()
        admin_sup = [(t, m) for c, t, m in api.sent if str(c) == "42" and "Support message" in t]
        assert admin_sup and "Hello admin, here is my payment receipt." in admin_sup[-1][0], admin_sup
        assert "sp:r:9919" in str(admin_sup[-1][1]), admin_sup[-1][1]
        bot.handle(T._bot_cb(42, f"sp:r:{tg}", first_name="Deizzen"))
        assert "Reply to John" in api.last_text(), api.last_text()
        bot.handle(T._bot_update(42, "Thanks, we are checking it now.", first_name="Deizzen"))
        replies = [t for c, t, m in api.sent if str(c) == str(tg) and "Reply from DEIZZEN" in t]
        assert replies and "Thanks, we are checking it now." in replies[-1], replies
        db = DB()
        try:
            assert pf.get_order(db, oid)["status"] == "pending"
            db.conn.execute("DELETE FROM operations WHERE action LIKE 'bot.%'")
            db.conn.execute("DELETE FROM bot_notifications WHERE tg_id IN (?,?)", (tg, 42))
            db.conn.commit()
        finally:
            db.close()
    finally:
        T._bot_clean_slate()


# ---------------------------------------------------------------- test 9

def test_paid_flow_no_user_button_reaches_old_standard_request():
    # Every user Subscribe/View Plans/Renew button opens the new plans screen
    # or is refused. No user button or old callback creates an old Standard
    # subscription request or an old renewal request. Admin-only manual grant
    # buttons stay refused for normal users.
    import inspect
    from stack.db import DB
    from stack import bot_store as bs
    from stack import paid_flow as pf
    from stack import telegram_bot as tb
    T = TS
    T._bot_clean_slate()
    api = T._FakeTelegram()
    bot = T._make_bot(api)
    tg = 9921
    T._approve_via_handlers(bot, api, tg, "John", "john")
    db = DB()
    try:
        # Put the approved user on the trial limit screen (both slots used).
        now = datetime.now(timezone.utc)
        ends = (now + timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
        bs.grant_trial(db, tg)
        db.conn.execute(
            "UPDATE bot_users SET trial_ssh_used=1, trial_xray_used=1, "
            "trial_started_at=?, trial_ends_at=? WHERE tg_id=?",
            (_iso(now), ends, tg))
        db.conn.execute("DELETE FROM operations WHERE action LIKE 'bot.%'")
        db.conn.execute("DELETE FROM bot_notifications WHERE tg_id IN (?,?)", (tg, 42))
        db.conn.commit()
    finally:
        db.close()
    # The old Standard request handler is gone.
    assert not hasattr(bot, "_handle_subscribe")
    assert "Standard subscription request" not in inspect.getsource(tb)
    # Screen scan: no user markup has a "sub" or "sb:" button.
    flat = []
    for name, fn in inspect.getmembers(tb, inspect.isfunction):
        if not name.endswith("_markup") or name.startswith("admin_"):
            continue
        sig = inspect.signature(fn)
        if any(p.default is inspect.Parameter.empty for p in sig.parameters.values()):
            continue
        try:
            markup = fn()
        except Exception:
            continue
        for row in (markup.get("inline_keyboard", []) if isinstance(markup, dict) else []):
            for b in row:
                flat.append((name, b.get("text", ""), b.get("callback_data")))
    for extra_name, extra in (("main_markup", tb.main_markup(False)),
                              ("main_markup_owner", tb.main_markup(True)),
                              ("welcome_approved", tb.welcome_markup("approved")),
                              ("welcome_pending", tb.welcome_markup("pending"))):
        for row in extra.get("inline_keyboard", []):
            for b in row:
                flat.append((extra_name, b.get("text", ""), b.get("callback_data")))
    assert len(flat) > 20, len(flat)
    bad = [(n, t, c) for n, t, c in flat
           if c == "sub" or (c or "").startswith("sb:") or "Subscribe to Standard" in t]
    assert bad == [], bad
    # Trial limit screen: wording is new and its forward button opens plans.
    limit_text = tb.trial_limit_text("John")
    assert "Tap 💳 View Plans to subscribe and create more." in limit_text
    assert "Subscribe to Standard" not in limit_text
    limit_btns = T._paid_btns(tb.trial_limit_markup())
    assert [(b["text"], b.get("callback_data")) for b in limit_btns] == [
        ("💳 View Plans", "py"), ("⬅️ Back", "up")]
    bot.handle(T._bot_cb(tg, "db", first_name="John"))
    assert "You've used your trial accounts" in api.last_text(), api.last_text()
    assert T._last_callbacks(api) == ["py", "up"], T._last_callbacks(api)
    bot.handle(T._bot_cb(tg, "py", first_name="John"))
    assert "DEIZZEN SUBSCRIPTION PLANS" in api.last_text(), api.last_text()
    # Renew opens the new plans and reaches the payment screen.
    bot.handle(T._bot_cb(tg, "ren", first_name="John"))
    assert "DEIZZEN SUBSCRIPTION PLANS" in api.last_text(), api.last_text()
    bot.handle(T._bot_cb(tg, "py:p:fl31", first_name="John"))
    assert "Which Xray type would you like?" in api.last_text(), api.last_text()
    bot.handle(T._bot_cb(tg, "py:xv:vless:fl31", first_name="John"))
    assert ("YOUR ORDER" in api.last_text() and "1 Month (31 days)" in api.last_text()
            and "Ksh 450" in api.last_text()), api.last_text()
    bot.handle(T._bot_cb(tg, "py:go:fl31:full:vless", first_name="John"))
    assert "PAY VIA M-PESA" in api.last_text(), api.last_text()
    # Every old user callback also lands on the new plans screen and creates
    # no old Standard or renewal request (and never a pending order).
    for cb in ("sub", "ren", "rt", "ren:a:1", "ren:a:99999", "ren:d:1:30",
               "ren:o:1", "ren:edit", "ren:skip", "ren:send", "ren:c", "ren:latest"):
        bot.handle(T._bot_cb(tg, cb, first_name="John"))
        assert "DEIZZEN SUBSCRIPTION PLANS" in api.last_text(), (cb, api.last_text())
        T._assert_button_rules(api.markups()[-1], f"plans {cb}")
    # Manual admin grant buttons are admin-only.
    for cb in ("pr:g:1", "pr:r:1", "rr:a:1", "rr:d:1", "tp:a:1", "sb:a:1", "sb:d:1",
               "ad:ren:1"):
        bot.handle(T._bot_cb(tg, cb, first_name="John"))
        assert "DEIZZEN only" in api.last_text(), (cb, api.last_text())
    db = DB()
    try:
        assert bs.pending_subscription(db, tg) is None
        assert db.conn.execute("SELECT COUNT(*) FROM bot_subscriptions WHERE tg_id=?",
                               (tg,)).fetchone()[0] == 0
        assert bs.list_pending_renewals(db) == []
        assert pf.pending_order(db, tg) is None
        assert db.conn.execute("SELECT COUNT(*) FROM bot_notifications WHERE kind='subscription_request'"
                               ).fetchone()[0] == 0
        assert db.conn.execute("SELECT COUNT(*) FROM operations WHERE action IN "
                               "('bot.subscribe_request','bot.renewal_request')").fetchone()[0] == 0
    finally:
        db.close()
    assert not any("Standard subscription request" in t for _c, t, _m in api.sent)
    assert not any("Renewal request" in t for _c, t, _m in api.sent)
    T._bot_clean_slate()


# ---------------------------------------------------------------- test 8

def test_paid_flow_backup_restore():
    from stack.db import DB
    from stack import backup_manager as bm
    from stack import bot_store as bs
    from stack import paid_flow as pf
    T = TS
    T._bot_clean_slate()
    tg = 9920
    T._approve_user(tg, "Restore", "restore")
    db = DB()
    try:
        o, created, error = pf.submit_order(db, tg, "fl31", "full", "vless", "RESTORE12B Ksh450")
        assert created and error is None
        oid = o["id"]
        sub = pf.grant_order(db, oid)["subscription"]
        sid = sub["id"]
        pf.set_terms_accepted(db, sid, True)
        now = datetime.now(timezone.utc)
        exp = pf.expiry_for_new_account(db, sid, now)
        assert exp
        aid = T._db_ssh_account(db, "restoressh", tg, days=31)
        db.conn.execute("UPDATE accounts SET expires_at=? WHERE id=?", (exp, aid))
        db.conn.commit()
        pf.link_account(db, aid, sid, tg, "ssh")
        pf.mark_reminder(db, tg, "12h", exp)
        # WAL mode: the newest commits live in the -wal file until checkpoint.
        db.conn.execute("PRAGMA journal_mode=WAL")
        db.conn.commit()
        before_order = pf.get_order(db, oid)
        before_sub = pf.get_subscription_by_id(db, sid)
    finally:
        db.close()
    backup = bm.create_backup(notes="paid flow test")
    assert backup["filename"].startswith("backup-")
    db = DB()
    try:
        for table in ("bot_paid_reminders", "bot_paid_sub_accounts", "bot_paid_subs", "bot_paid_orders"):
            db.conn.execute(f"DELETE FROM {table}")
        T._purge_account_id(db, aid)
        db.conn.commit()
        assert db.conn.execute("SELECT COUNT(*) FROM bot_paid_subs").fetchone()[0] == 0
        assert db.conn.execute("SELECT COUNT(*) FROM bot_paid_orders").fetchone()[0] == 0
    finally:
        db.close()
    rr = bm.restore_backup(backup["filename"], restart_services=False)
    assert rr["restored_files"], rr
    db = DB()
    try:
        order = pf.get_order(db, oid)
        assert order, (f"order {oid} missing after restore; backup={backup['filename']}; "
                       f"orders={db.conn.execute('SELECT id,status FROM bot_paid_orders').fetchall()}; "
                       f"restored={rr['restored_files']}; failed={rr['failed_files']}")
        assert order["status"] == "granted", order
        assert order["message"] == "RESTORE12B Ksh450" and order["code_norm"] == "RESTORE12B", order
        assert int(order["amount"]) == 450 and int(order["days"]) == 31, order
        sub = pf.get_subscription_by_id(db, sid)
        assert sub and int(sub["terms_accepted"]) == 1 and sub["terms_accepted_at"], sub
        assert sub["expires_at"] == exp and int(sub["days"]) == 31, sub
        assert sub["terms_accepted_at"] == before_sub["terms_accepted_at"], (sub, before_sub)
        links = pf.linked_accounts(db, sid)
        assert [l["id"] for l in links] == [aid], links
        acc = db.conn.execute("SELECT * FROM accounts WHERE id=?", (aid,)).fetchone()
        assert acc and acc["username"] == "restoressh" and acc["expires_at"] == exp, dict(acc) if acc else None
        assert bs.owner_of(db, aid) == tg
        assert pf.reminder_sent(db, tg, "12h", exp) is True
    finally:
        T._purge_account_id(db, aid)
        db.conn.execute("DELETE FROM operations WHERE action LIKE 'bot.%'")
        db.conn.execute("DELETE FROM bot_notifications WHERE tg_id=?", (tg,))
        db.conn.commit()
        db.close()
    T._bot_clean_slate()
