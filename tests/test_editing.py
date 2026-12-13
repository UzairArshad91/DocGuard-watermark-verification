import pytest
from conftest import docx, held_open

from docguard import formats
from docguard.editing import CLOSED_AFTER_POLLS
from docguard.errors import DocumentBusy, InvalidInput


def text(world):
    return formats.text_lines(world.current(), ".docx")


def work_files(world):
    return [p for p in (world.home / "work").rglob("*") if p.is_file()]


def test_open_save_close(world):
    path = world.app.editing.open(world.emp, world.doc)
    assert world.launched == [path]
    with held_open(path):
        world.poll()
    path.write_bytes(docx("Salary: 2000"))
    with held_open(path):
        world.poll(3)
        assert world.version() == 2  # Stored while still open, so a crash loses little.
    world.poll(CLOSED_AFTER_POLLS + 1)
    assert text(world) == ["Salary: 2000"]
    assert work_files(world) == []
    assert world.actions(world.doc) == ["added", "opened", "edited", "closed"]
    assert world.app.documents.history(world.admin, world.doc)[0]["author"] == "Emp"
    world.app.editing.open(world.other, world.doc)


def test_closing_without_changes_adds_no_version(world):
    path = world.app.editing.open(world.emp, world.doc)
    with held_open(path):
        world.poll()
    world.poll(CLOSED_AFTER_POLLS)
    assert world.version() == 1
    assert work_files(world) == []


def test_a_brief_unlock_while_saving_is_not_a_close(world):
    path = world.app.editing.open(world.emp, world.doc)
    with held_open(path):
        world.poll()
    world.poll(CLOSED_AFTER_POLLS - 1)
    with held_open(path):
        world.poll()
    assert path.exists()


def test_only_one_person_edits_at_a_time(world):
    world.app.editing.open(world.emp, world.doc)
    with pytest.raises(DocumentBusy):
        world.app.editing.open(world.other, world.doc)
    with pytest.raises(DocumentBusy):
        world.app.editing.finish(world.other, world.doc)
    world.app.editing.finish(world.admin, world.doc)


def test_finish_by_hand_saves_the_last_change(world):
    path = world.app.editing.open(world.emp, world.doc)
    path.write_bytes(docx("Last second"))
    with held_open(path), pytest.raises(DocumentBusy):
        world.app.editing.finish(world.emp, world.doc)
    world.app.editing.finish(world.emp, world.doc)
    assert text(world) == ["Last second"]


def test_damaged_file_is_kept_until_the_user_decides(world):
    path = world.app.editing.open(world.emp, world.doc)
    with held_open(path):
        world.poll()
    path.write_bytes(b"damaged")
    world.poll(CLOSED_AFTER_POLLS + 3)
    assert path.exists()
    assert world.doc in world.app.editing.problems()
    with pytest.raises(InvalidInput):
        world.app.editing.finish(world.emp, world.doc)
    world.app.editing.discard(world.emp, world.doc)
    assert work_files(world) == []
    assert text(world) == ["Salary: 1000"]


def test_changes_are_recovered_after_a_crash(world):
    path = world.app.editing.open(world.emp, world.doc)
    path.write_bytes(docx("Typed before the crash"))
    world.app = world.start()  # The first application is abandoned without closing.
    world.app.editing.start()
    world.app.editing.stop()
    assert text(world) == ["Typed before the crash"]
    assert world.app.documents.history(world.admin, world.doc)[0]["author"] == "Emp"
    assert work_files(world) == []


def test_a_file_still_open_after_a_crash_stays_watched(world):
    path = world.app.editing.open(world.emp, world.doc)
    with held_open(path):
        world.app = world.start()
        world.app.editing.start()
        world.app.editing.stop()
        assert path.exists()
        world.poll()
    world.poll(CLOSED_AFTER_POLLS)
    assert work_files(world) == []


def test_save_as_becomes_a_new_document(world):
    path = world.app.editing.open(world.emp, world.doc)
    (path.parent / "Second copy.docx").write_bytes(docx("Copy"))
    world.app.editing.finish(world.emp, world.doc)
    titles = [row["title"] for row in world.app.documents.list_all(world.admin)]
    assert titles == ["Plan", "Second copy"]


def test_work_is_kept_when_the_account_is_disabled_meanwhile(world):
    path = world.app.editing.open(world.emp, world.doc)
    world.app.accounts.set_active(world.admin, world.emp.id, False)
    path.write_bytes(docx("Almost lost"))
    (path.parent / "Extra.docx").write_bytes(docx("Extra"))
    assert world.app.editing.close_all() == []
    assert text(world) == ["Almost lost"]


def test_failed_launch_leaves_nothing_behind(world):
    def fail(path):
        raise OSError("no program")

    world.app.editing._launch = fail
    with pytest.raises(InvalidInput):
        world.app.editing.open(world.emp, world.doc)
    assert work_files(world) == []
    world.app.editing._launch = world.launched.append
    world.app.editing.open(world.emp, world.doc)


def test_pdf_is_view_only(world):
    document_id = world.app.documents.add_bytes(world.admin, "Policy", ".pdf", b"%PDF-1.4 x")
    with pytest.raises(InvalidInput):
        world.app.editing.open(world.emp, document_id)
    assert world.app.documents.view(world.emp, document_id) == b"%PDF-1.4 x"
    assert world.actions(document_id) == ["added", "viewed"]


def test_unsafe_titles_stay_inside_the_work_folder(world):
    document_id = world.app.documents.add_bytes(
        world.admin, "..\\..\\evil:name?", ".docx", docx("x")
    )
    path = world.app.editing.open(world.emp, document_id)
    assert path.parent.parent == world.home / "work"
