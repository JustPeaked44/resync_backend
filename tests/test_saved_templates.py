"""Saved templates: several per student, kept as uploaded, renamed, deleted, private to their owner, and apart from scan reports.

The Supabase client is replaced by a small in-memory stand-in (a table plus a storage bucket), so these tests run the real service and the
real routes, but not the real database. Migration 022 itself has to be run by the owner in Supabase."""
import io
import uuid
import zipfile
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import main
from services import templates
from services.db_service import DatabasePersistenceService

_NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
HEADINGS = ["CHAPTER 1", "Introduction", "Background of the Study", "CHAPTER 2", "Review of Related Literature",
            "CHAPTER 3", "Research Methodology", "Results and Discussion", "Conclusion", "References"]


def docx(lines, marker=""):
    run = lambda text: f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>"
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", f"<w:document {_NS}><w:body>{''.join(run(line) for line in lines)}</w:body></w:document>")
        if marker:
            z.writestr("word/media/marker.txt", marker)   # makes each fixture's bytes different
    return out.getvalue()


class Query:
    def __init__(self, db, table):
        self.db, self.table, self.filters, self.op, self.payload, self.order_by = db, table, [], "select", None, None

    def select(self, columns): return self
    def eq(self, column, value): self.filters.append((column, value)); return self
    def order(self, column, desc=False): self.order_by = (column, desc); return self
    def insert(self, row): self.op, self.payload = "insert", row; return self
    def update(self, row): self.op, self.payload = "update", row; return self
    def delete(self): self.op = "delete"; return self

    def execute(self):
        rows = self.db.rows
        match = [r for r in rows if all(r.get(c) == v for c, v in self.filters)]
        if self.op == "insert":
            if self.db.fail_insert:
                raise RuntimeError("insert failed")
            row = {"saved_template_created_at": "2026-12-25T10:00:00+00:00", "saved_template_updated_at": "2026-12-25T10:00:00+00:00", **self.payload}
            rows.append(row)
            return SimpleNamespace(data=[row])
        if self.op == "update":
            for r in match:
                r.update(self.payload)
            return SimpleNamespace(data=match)
        if self.op == "delete":
            for r in match:
                rows.remove(r)
            return SimpleNamespace(data=match)
        if self.order_by:
            match = sorted(match, key=lambda r: r[self.order_by[0]], reverse=self.order_by[1])
        return SimpleNamespace(data=list(match))


class Bucket:
    def __init__(self, db): self.db = db
    def upload(self, path, data, options=None): self.db.files[path] = data
    def download(self, path): return self.db.files[path]
    def remove(self, paths):
        for p in paths:
            self.db.files.pop(p, None)


class FakeClient:
    def __init__(self):
        self.rows, self.files, self.fail_insert = [], {}, False
        self.storage = SimpleNamespace(from_=lambda bucket: Bucket(self))

    def table(self, name):
        assert name == "saved_template", name
        return Query(self, name)


@pytest.fixture
def api(monkeypatch):
    fake = FakeClient()
    monkeypatch.setattr(DatabasePersistenceService, "get_client", classmethod(lambda cls: fake))
    who = {"id": "user-a"}
    async def current():
        return who["id"]
    main.app.dependency_overrides[main.get_authenticated_user_id] = current
    client = TestClient(main.app)
    client.fake, client.who = fake, who
    yield client
    main.app.dependency_overrides.clear()


def save(api, name, lines=HEADINGS, marker="", **fields):
    data = docx(lines, marker or name)
    return api.post("/api/templates", files={"file": (f"{name}.docx", data)},
                    data={"name": name, "chapters": '[{"title":"CHAPTER 1","sections":["Introduction"]}]', **fields}), data


def test_several_templates_are_kept_and_a_new_one_never_replaces_the_old(api):
    first, first_bytes = save(api, "CCS thesis format", department="Computer Studies", institution="University of Cebu")
    second, second_bytes = save(api, "Nursing format", department="Nursing")
    assert first.status_code == 201 and second.status_code == 201
    listed = api.get("/api/templates").json()["items"]
    assert {t["name"] for t in listed} == {"CCS thesis format", "Nursing format"}
    ccs = next(t for t in listed if t["name"] == "CCS thesis format")
    assert (ccs["department"], ccs["institution"], ccs["file_name"]) == ("Computer Studies", "University of Cebu", "CCS thesis format.docx")
    assert ccs["created_at"] and ccs["chapters"] == [{"title": "CHAPTER 1", "sections": ["Introduction"]}]
    assert "saved_template_file_path" not in ccs and "file_path" not in ccs   # the storage path stays on the server


def test_each_template_opens_its_own_file_byte_for_byte(api):
    a, a_bytes = save(api, "Format A")
    b, b_bytes = save(api, "Format B")
    assert a_bytes != b_bytes
    got_a = api.get(f"/api/templates/{a.json()['id']}/file")
    got_b = api.get(f"/api/templates/{b.json()['id']}/file")
    assert got_a.content == a_bytes and got_b.content == b_bytes
    assert got_a.headers["content-type"].startswith("application/vnd.openxmlformats")


def test_rename_changes_the_name_only_and_never_the_file(api):
    made, data = save(api, "Old name")
    template_id = made.json()["id"]
    renamed = api.patch(f"/api/templates/{template_id}", json={"name": "New name", "department": "IT"})
    assert renamed.status_code == 200 and renamed.json()["name"] == "New name" and renamed.json()["department"] == "IT"
    assert api.get(f"/api/templates/{template_id}/file").content == data


def test_a_name_must_be_given_and_cannot_be_used_twice(api):
    assert save(api, "   ")[0].status_code == 422
    assert save(api, "Same")[0].status_code == 201
    again = save(api, "same", marker="other")[0]
    assert again.status_code == 409 and "already have" in again.json()["detail"]
    other = save(api, "Different")[0].json()["id"]
    assert api.patch(f"/api/templates/{other}", json={"name": "SAME"}).status_code == 409


def test_delete_removes_the_row_and_the_file_and_nothing_else(api):
    keep, _ = save(api, "Keep")
    drop, _ = save(api, "Drop")
    assert api.delete(f"/api/templates/{drop.json()['id']}").json() == {"deleted": True}
    assert [t["name"] for t in api.get("/api/templates").json()["items"]] == ["Keep"]
    assert len(api.fake.files) == 1
    assert api.get(f"/api/templates/{drop.json()['id']}/file").status_code == 404


def test_deleting_a_template_does_not_touch_scan_reports(api, monkeypatch):
    """The service only ever reads and writes its own table: it asks the database for no other one (the fake refuses any other table)."""
    made, _ = save(api, "Used in a scan")
    assert api.delete(f"/api/templates/{made.json()['id']}").status_code == 200   # FakeClient.table asserts the name is saved_template


def test_one_student_cannot_see_change_or_delete_anothers_template(api):
    made, _ = save(api, "Mine")
    template_id = made.json()["id"]
    api.who["id"] = "user-b"
    assert api.get("/api/templates").json()["items"] == []
    assert api.get(f"/api/templates/{template_id}/file").status_code == 404
    assert api.patch(f"/api/templates/{template_id}", json={"name": "Stolen"}).status_code == 404
    assert api.delete(f"/api/templates/{template_id}").status_code == 404
    api.who["id"] = "user-a"
    assert [t["name"] for t in api.get("/api/templates").json()["items"]] == ["Mine"]


def test_a_file_that_is_not_a_template_is_refused_and_nothing_is_kept(api):
    response = save(api, "A paper", lines=["Introduction"] + ["word " * 60] * 10)[0]
    assert response.status_code == 422
    assert api.fake.rows == [] and api.fake.files == {}
    pdf = api.post("/api/templates", files={"file": ("x.pdf", b"%PDF")}, data={"name": "x"})
    assert pdf.status_code == 422


def test_a_failed_save_leaves_no_file_behind(api):
    api.fake.fail_insert = True
    assert save(api, "Broken")[0].status_code == 503
    assert api.fake.files == {}


def test_a_missing_table_says_the_server_is_not_set_up(api, monkeypatch):
    class Missing:
        def table(self, name): raise RuntimeError("{'code': 'PGRST205', 'message': \"Could not find the table 'public.saved_template' in the schema cache\"}")
    monkeypatch.setattr(DatabasePersistenceService, "get_client", classmethod(lambda cls: Missing()))
    response = api.get("/api/templates")
    assert response.status_code == 503 and "not set up" in response.json()["detail"]


def test_a_bad_id_is_a_not_found(api):
    assert api.delete("/api/templates/not-an-id").status_code == 404
    assert api.get(f"/api/templates/{uuid.uuid4()}/file").status_code == 404
