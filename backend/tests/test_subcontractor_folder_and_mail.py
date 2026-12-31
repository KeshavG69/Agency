"""The parts that talk to storage and Outlook, with those two faked."""
from utils import bid_files, file_store


class _Crm:
    def __init__(self): self.saved = None
    def set_sharepoint_folder(self, opp, org, folder): self.saved = folder


def _folder(drive):
    return {"drive_id": drive, "folder_id": "TOP", "name": "FA1 - Desk", "web_url": "u",
            "subfolders": {"Response": {"id": "R"}}}


def test_sharepoint_makes_subcontractors_then_the_company_folder(monkeypatch):
    calls, crm = [], _Crm()
    monkeypatch.setattr(bid_files, "bid_folder", lambda org, opp: _folder("b!sp"))
    monkeypatch.setattr(bid_files, "get_crm_store", lambda: crm)
    monkeypatch.setattr(file_store, "graph_account", lambda e: "acct")
    monkeypatch.setattr(file_store, "sharepoint_entity", lambda o: "ent")

    def ensure(drive_id, parent_id, parent_path, name, account_id):
        calls.append((drive_id, parent_id, parent_path, name, account_id))
        return {"id": f"id-{name}", "webUrl": f"https://sp/{name}"}

    monkeypatch.setattr(file_store.sharepoint_writer, "ensure_folder", ensure)
    got = bid_files.subcontractor_folder("org", "opp", "Acme: Corp/West")
    assert calls == [("b!sp", "TOP", "FA1 - Desk", "Subcontractors", "acct"),
                     ("b!sp", "id-Subcontractors", "FA1 - Desk/Subcontractors", got["name"], "acct")]
    assert ":" not in got["name"] and "/" not in got["name"] and got["web_url"].startswith("https://sp/")
    # The bid's pointer now knows the Subcontractors folder, and kept what it had.
    assert crm.saved["subfolders"] == {"Response": {"id": "R"},
                                       "Subcontractors": {"id": "id-Subcontractors", "web_url": "https://sp/Subcontractors"}}


def test_google_drive_uses_its_own_call_and_an_existing_folder_is_not_made_again(monkeypatch):
    calls, crm = [], _Crm()
    folder = _folder("gdrive:root")
    folder["subfolders"]["Subcontractors"] = {"id": "S", "web_url": "w"}
    monkeypatch.setattr(bid_files, "bid_folder", lambda org, opp: folder)
    monkeypatch.setattr(bid_files, "get_crm_store", lambda: crm)
    monkeypatch.setattr(file_store.google_drive, "account", lambda org: "gacct")

    def ensure(parent, name, account_id, drive_id="gdrive:root"):
        calls.append((parent, name, account_id, drive_id))
        return {"id": "g1", "webViewLink": "https://drive/g1"}

    monkeypatch.setattr(file_store.google_drive, "ensure_folder", ensure)
    got = bid_files.subcontractor_folder("org", "opp", "Acme")
    assert calls == [("S", "Acme", "gacct", "gdrive:root")]
    assert got == {"id": "g1", "web_url": "https://drive/g1", "name": "Acme"} and crm.saved is None


class _Mail:
    def __init__(self): self.rows, self.scan = [], {}
    def threads(self, email, ids): return {}
    def add(self, org, email, opp, msg, reason, sure, sub=None):
        self.rows.append((opp, msg["message_id"], reason, sure, sub, msg.get("snippet"))); return True
    def scan_set(self, email, opp, fields): self.scan = fields


def test_looking_through_a_mailbox_keeps_only_this_bids_mail(monkeypatch):
    from tasks import bid_mail_tasks as t
    from utils import composio_utils

    bids = [{"id": "b1", "solicitation_number": "FA2518-27-SC-002", "poc_email": None, "recommended_contacts": []},
            {"id": "b2", "solicitation_number": "W91QV1-27-R-0042", "poc_email": None, "recommended_contacts": []}]
    subs = {"b1": [{"id": "s1", "opportunity_id": "b1", "contact_email": "dana@acme.com"}]}
    mail, asked = _Mail(), []
    monkeypatch.setattr(t, "_bids", lambda org: (bids, subs))
    monkeypatch.setattr(t, "get_bid_mail_store", lambda: mail)

    def search(user, query, limit=50):
        asked.append(query)
        return [{"message_id": "AAMk/abc+1=", "sender_email": "pat@acme.com", "recipients": [], "subject": "Redlines",
                 "body": "<p>Our lawyer's comments</p>", "body_is_html": True, "conversation_id": "c1"},
                {"message_id": "AAMk2", "sender_email": "x@other.org", "recipients": [], "subject": "W91QV1-27-R-0042 q",
                 "body": "", "conversation_id": "c2"},
                {"message_id": "AAMk3", "sender_email": "news@vendor.com", "recipients": [], "subject": "Sale", "body": ""}]

    monkeypatch.setattr(composio_utils, "search_messages", search)
    out = t.find_bid_mail_task.run("Me@Nexagen.com", "org", "b1")
    assert asked == ['"FA2518-27-SC-002"', "participants:acme.com"]
    # The other bid's mail and the newsletter are left out; the same mail found twice is kept once.
    assert mail.rows == [("b1", "AAMk/abc+1=", "subcontractor", True, "s1", "Our lawyer's comments")]
    assert out == {"opportunity_id": "b1", "new": 1, "searched": 2} and mail.scan["status"] == "done"


def test_a_failed_look_says_so_in_a_sentence(monkeypatch):
    from tasks import bid_mail_tasks as t

    mail = _Mail()
    monkeypatch.setattr(t, "get_bid_mail_store", lambda: mail)
    monkeypatch.setattr(t, "_bids", lambda org: (_ for _ in ()).throw(RuntimeError("mongodb://secret-host down")))
    t.find_bid_mail_task.run("me@nexagen.com", "org", "b1")
    assert mail.scan["status"] == "failed" and "secret-host" not in mail.scan["note"]
