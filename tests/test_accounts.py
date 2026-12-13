import pytest
from conftest import PIN

from docguard import accounts as accounts_module
from docguard.errors import AccessDenied, InvalidInput


def test_pins_are_not_stored_in_the_database(world):
    for path in world.home.glob("docguard.db*"):
        assert PIN.encode() not in path.read_bytes()


def test_sign_in_ignores_letter_case_in_names(world):
    assert world.app.accounts.sign_in(" emp ", PIN) == world.emp


def test_wrong_pin_and_unknown_name_look_the_same(world):
    messages = set()
    for name in ("Emp", "Nobody"):
        with pytest.raises(AccessDenied) as error:
            world.app.accounts.sign_in(name, "wrong")
        messages.add(str(error.value))
    assert len(messages) == 1


def test_repeated_wrong_pins_lock_the_account(world, monkeypatch):
    for _ in range(accounts_module.MAX_ATTEMPTS):
        with pytest.raises(AccessDenied):
            world.app.accounts.sign_in("Emp", "wrong")
    with pytest.raises(AccessDenied, match="Too many"):
        world.app.accounts.sign_in("Emp", PIN)
    later = accounts_module.time.time() + accounts_module.LOCK_SECONDS + 1
    monkeypatch.setattr(accounts_module.time, "time", lambda: later)
    assert world.app.accounts.sign_in("Emp", PIN) == world.emp


def test_disabled_users_lose_access_at_once(world):
    world.app.accounts.set_active(world.admin, world.emp.id, False)
    with pytest.raises(AccessDenied):
        world.app.accounts.sign_in("Emp", PIN)
    with pytest.raises(AccessDenied):
        world.app.documents.list_all(world.emp)


def test_the_last_admin_cannot_be_disabled(world):
    with pytest.raises(InvalidInput):
        world.app.accounts.set_active(world.admin, world.admin.id, False)


def test_setup_works_only_once(world):
    with pytest.raises(AccessDenied):
        world.app.accounts.create_first_admin("Intruder", "i@example.com", PIN)


@pytest.mark.parametrize(
    "name, email, pin",
    [("", "a@example.com", PIN), ("New", "nonsense", PIN), ("New", "a@example.com", "1234"),
     ("emp", "a@example.com", PIN), ("New", "EMP@example.com", PIN)],
)
def test_invalid_users_are_refused(world, name, email, pin):
    with pytest.raises(InvalidInput):
        world.app.accounts.create(world.admin, name, email, pin, "employee")


def test_changing_a_pin(world):
    world.app.accounts.set_pin(world.admin, world.emp.id, "another-pin")
    with pytest.raises(AccessDenied):
        world.app.accounts.sign_in("Emp", PIN)
    world.app.accounts.sign_in("Emp", "another-pin")
