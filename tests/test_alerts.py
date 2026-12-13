import pytest
from conftest import PIN

from docguard.accounts import MAX_ATTEMPTS
from docguard.errors import AccessDenied, DocGuardError, InvalidInput


@pytest.fixture(autouse=True)
def no_real_key(monkeypatch):
    monkeypatch.delenv("RESEND_API_KEY", raising=False)


@pytest.fixture
def outbox(world):
    sent = []
    world.app.alerts._send = lambda *message: sent.append(message)
    world.app.alerts.configure(world.admin, "boss@example.com", "re_secret")
    return sent


def lock_out(world):
    for _ in range(MAX_ATTEMPTS):
        with pytest.raises(AccessDenied):
            world.app.accounts.sign_in("Emp", "wrong")


def test_locked_account_is_emailed_once(world, outbox):
    lock_out(world)
    world.app.alerts.deliver()
    world.app.alerts.deliver()
    [(key, recipient, subject, text)] = outbox
    assert (key, recipient) == ("re_secret", "boss@example.com")
    assert "Account locked" in subject and "Emp" in text


def test_export_email_leaves_out_the_local_path(world, outbox, tmp_path):
    world.app.documents.export(world.admin, world.doc, tmp_path / "copy.docx")
    world.app.alerts.deliver()
    assert "Plan" in outbox[0][3] and str(tmp_path) not in outbox[0][3]


def test_tampering_is_found_and_emailed_once(world, outbox):
    next((world.home / "vault").glob("*.dgv")).write_bytes(b"tampered")
    for _ in range(2):
        world.app.alerts.scan()
        world.app.alerts.deliver()
    assert len(outbox) == 1
    assert "Stored data was altered" in outbox[0][2] and "Plan.docx" in outbox[0][3]


def test_failed_emails_are_kept_for_later(world, outbox):
    def offline(*_):
        raise DocGuardError("offline")

    working, world.app.alerts._send = world.app.alerts._send, offline
    lock_out(world)
    with pytest.raises(DocGuardError):
        world.app.alerts.deliver()
    world.app.alerts._send = working
    world.app.alerts.deliver()
    assert len(outbox) == 1


def test_turning_alerts_on_does_not_email_the_past(world):
    lock_out(world)
    sent = []
    world.app.alerts._send = lambda *message: sent.append(message)
    world.app.alerts.deliver()
    world.app.alerts.configure(world.admin, "boss@example.com", "re_secret")
    world.app.alerts.deliver()
    assert sent == []


def test_settings_are_checked_and_admin_only(world):
    alerts = world.app.alerts
    with pytest.raises(AccessDenied):
        alerts.configure(world.emp, "me@example.com", "re_x")
    with pytest.raises(InvalidInput, match="key"):
        alerts.configure(world.admin, "boss@example.com")
    with pytest.raises(InvalidInput, match="valid"):
        alerts.configure(world.admin, "boss", "re_x")
    alerts.configure(world.admin, "boss@example.com", "re_x")
    alerts.configure(world.admin, "other@example.com")  # Keeps the stored key.
    assert alerts.has_key() and alerts.recipient(world.admin) == "other@example.com"
    assert "re_x" not in " ".join(e["detail"] for e in world.app.audit.entries())
    assert world.app.accounts.sign_in("Emp", PIN)
