"""The Organisation page's Description: an admin's edit is kept, and marked as theirs."""
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from routers import organizations as r

USER = {"organization_id": "org1", "email": "admin@example.com", "role": "admin"}


def _save(stored_profile, **body):
    org = {"_id": "org1", "name": "Acme", "company_profile": stored_profile}
    crud, db = MagicMock(), MagicMock()
    crud.get_by_id.return_value = org
    client = MagicMock()
    client.get_database.return_value = db
    with patch.object(r, "get_organization_crud", return_value=crud), \
         patch.object(r, "get_mongodb_client", return_value=client), \
         patch.object(r, "_with_workflow", side_effect=lambda o: o):
        r.update_organization(r.OrgUpdateRequest(name="Acme", **body), USER)
    return db["organizations"].update_one.call_args.args[1]["$set"]


def test_an_edit_is_saved_as_the_admins_own_words():
    written = {"description": "From the website.", "industry": "IT", "source_url": "https://x/about", "generated": True}
    out = _save(written, description="  We do network engineering.  ")["company_profile"]
    assert out["description"] == "We do network engineering."
    assert out["edited_by"] == "admin@example.com" and out["generated"] is False
    assert out["source_url"] == "" and out["industry"] == "IT"


def test_saving_the_page_without_touching_the_text_is_not_an_edit():
    written = {"description": "From the website.", "generated": True}
    assert "company_profile" not in _save(written, description="From the website.")


def test_a_first_description_can_be_typed_when_none_exists():
    assert _save(None, description="We do cyber.")["company_profile"]["description"] == "We do cyber."


def test_clearing_it_lets_the_next_lookup_write_a_fresh_one():
    assert _save({"description": "Old", "edited_by": "a@b.c"}, description="")["company_profile"] == {}


def test_a_very_long_description_is_refused_in_plain_words():
    with pytest.raises(HTTPException) as e:
        _save(None, description="x" * 2001)
    assert e.value.status_code == 400 and "2,000" in e.value.detail
