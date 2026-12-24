"""A checklist line the package wrote as separate sections is set aside (never deleted) and
leaves the counts. Anything a person touched, added, or that is not Collecct's to write stays."""
from client.requirements_store import counted, replaced_by_package


def _line(**over):
    return {"title": "White Paper", "production": "write", "files": [], "gen_status": None,
            "done": False, "note": "", "added_by_person": False, **over}


def test_an_untouched_line_collecct_was_to_write_is_replaced():
    assert replaced_by_package(_line())


def test_pricing_forms_and_company_documents_stay():
    for kind in ("price", "sign", "provide"):
        assert not replaced_by_package(_line(production=kind))


def test_anything_a_person_touched_or_added_stays():
    assert not replaced_by_package(_line(added_by_person=True))
    assert not replaced_by_package(_line(done=True))
    assert not replaced_by_package(_line(note="use the 2024 version"))
    assert not replaced_by_package(_line(files=[{"name": "wp.docx"}]))
    assert not replaced_by_package(_line(gen_status="written"))


def test_the_packages_own_lines_are_never_replaced():
    assert not replaced_by_package(_line(added_by_package=True))


def test_replaced_lines_leave_the_counts():
    rows = [_line(), {**_line(title="Old"), "replaced_by_package": True}]
    assert [i["title"] for i in counted(rows)] == ["White Paper"]
