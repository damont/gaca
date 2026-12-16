"""The owner tools (`gaca-api pair | device | status`). Pairing's own output is covered in test_pairing.py."""
import asyncio

import pytest

from conftest import make_owner
from gaca_api import cli
from gaca_api.config import settings
from gaca_api.db import client
from gaca_api.services import pairing as pairing_service


@pytest.fixture
def server(tmp_path, monkeypatch):
    """An initialised server database with no owner."""
    db = tmp_path / "gaca.db"
    monkeypatch.setattr(settings, "db_path", str(db))

    async def init():
        await client.connect()
        await client.close()
    asyncio.run(init())
    return db


def test_it_refuses_to_invent_a_database(tmp_path, monkeypatch, capsys):
    ghost = tmp_path / "nowhere" / "gaca.db"
    monkeypatch.setattr(settings, "db_path", str(ghost))
    assert cli.main(["pair"]) == 2
    assert not ghost.exists() and not ghost.parent.exists()
    assert "No database at" in capsys.readouterr().err


def test_a_new_code_replaces_the_old_one(server, capsys):
    cli.main(["pair", "--no-qr"]); first = capsys.readouterr().out.split("Pairing code:")[1].split()[0]
    cli.main(["pair", "--no-qr"]); second = capsys.readouterr().out.split("Pairing code:")[1].split()[0]

    async def try_code(code):
        await client.connect()
        try:
            await pairing_service._check_code(code)
            return True
        except pairing_service.PairingRefused:
            return False
        finally:
            await client.close()
    assert asyncio.run(try_code(second)) is True
    assert asyncio.run(try_code(first)) is False


def test_codes_are_issued_even_with_an_owner_so_more_phones_can_pair(server, capsys):
    async def seed():
        await client.connect()
        await make_owner(name="O", email="o@example.com")
        await client.close()
    asyncio.run(seed())
    assert cli.main(["pair", "--no-qr"]) == 0
    assert "Pairing code:" in capsys.readouterr().out


def test_status_before_and_after_pairing(server, capsys):
    assert cli.main(["status"]) == 0
    assert "no owner yet" in capsys.readouterr().out

    async def pair_one():
        await client.connect()
        try:
            code, _ = await pairing_service.issue_code()
            await pairing_service.pair(code, "Pixel 7")
        finally:
            await client.close()
    asyncio.run(pair_one())
    assert cli.main(["status"]) == 0
    assert "paired devices: 1" in capsys.readouterr().out


def test_the_old_sign_in_commands_are_gone(capsys):
    for old in ("setup-code", "reset-password"):
        with pytest.raises(SystemExit):
            cli.main([old])


def test_status_says_which_push_channels_are_on(server, capsys, monkeypatch, tmp_path):
    for name in ("fcm_credentials_path", "apns_key_path", "apns_key_id", "apns_team_id"):
        monkeypatch.setattr(settings, name, None)  # not whatever this machine's own .env says
    cli.main(["status"])
    assert "push notifications: Android off, iPhone off (re-run ./install.sh" in capsys.readouterr().out
    key = tmp_path / "k.json"
    key.write_text("{}")
    monkeypatch.setattr(settings, "fcm_credentials_path", str(key))
    cli.main(["status"])
    assert "push notifications: Android on, iPhone off" in capsys.readouterr().out
    apns = tmp_path / "a.p8"
    apns.write_text("x")
    monkeypatch.setattr(settings, "apns_key_path", str(apns))
    monkeypatch.setattr(settings, "apns_key_id", "ABC123DEFG")
    monkeypatch.setattr(settings, "apns_team_id", "TEAM123456")
    cli.main(["status"])
    assert "Android on, iPhone on" in capsys.readouterr().out
    monkeypatch.setattr(settings, "apns_team_id", None)  # a half-configured iPhone is off, as the server treats it
    cli.main(["status"])
    assert "iPhone off" in capsys.readouterr().out


def test_settings_find_the_repos_env_from_any_directory():
    from pathlib import Path

    from gaca_api.config import Settings

    first = Path(Settings.model_config["env_file"][0])
    assert first.is_absolute() and first.name == ".env" and first.parent == Path(__file__).resolve().parents[2]


def test_skills_status_and_restore(tmp_path, capsys, monkeypatch):
    from gaca_api import cli
    from gaca_api.provisioning import skill_sync

    home = tmp_path / "hermes"
    (home / "skills").mkdir(parents=True)
    (home / ".env").write_text("")
    source = tmp_path / "src"
    (source / "alpha").mkdir(parents=True)
    (source / "alpha" / "SKILL.md").write_text("alpha v1")
    monkeypatch.setattr(skill_sync, "default_source", lambda: source)
    skill_sync.sync(source, home / "skills", default_profile=True)

    assert cli.main(["skills", "status", "--hermes-home", str(home)]) == 0
    assert "No GACA skill file has been edited" in capsys.readouterr().out

    (home / "skills" / "gaca" / "alpha" / "SKILL.md").write_text("alpha edited")
    assert cli.main(["skills", "status", "--hermes-home", str(home), "--diff"]) == 0
    out = capsys.readouterr().out
    assert "alpha/SKILL.md" in out and "+alpha edited" in out and "gaca-preferences" in out

    assert cli.main(["skills", "restore", "--hermes-home", str(home)]) == 0
    assert "restored alpha/SKILL.md" in capsys.readouterr().out
    assert (home / "skills" / "gaca" / "alpha" / "SKILL.md").read_text() == "alpha v1"
    kept = list((home / "gaca-skill-edits").glob("*/default/alpha/SKILL.md"))
    assert len(kept) == 1 and kept[0].read_text() == "alpha edited"


def test_skills_status_and_restore_can_be_limited_to_one_profile(tmp_path, capsys, monkeypatch):
    from gaca_api import cli
    from gaca_api.provisioning import skill_sync

    home = tmp_path / "hermes"
    (home / "profiles" / "toolshed" / "skills").mkdir(parents=True)
    (home / "skills").mkdir()
    (home / ".env").write_text("")
    (home / "profiles" / "toolshed" / ".env").write_text("")
    source = tmp_path / "src"
    (source / "alpha").mkdir(parents=True)
    (source / "alpha" / "SKILL.md").write_text("alpha v1")
    monkeypatch.setattr(skill_sync, "default_source", lambda: source)
    for skills, default in ((home / "skills", True), (home / "profiles" / "toolshed" / "skills", False)):
        skill_sync.sync(source, skills, default_profile=default)
        (skills / "gaca" / "alpha" / "SKILL.md").write_text("edited")

    assert cli.main(["skills", "status", "--hermes-home", str(home), "--profile", "toolshed"]) == 0
    out = capsys.readouterr().out
    assert "toolshed" in out and "default " not in out
    assert cli.main(["skills", "restore", "alpha", "--hermes-home", str(home), "--profile", "toolshed"]) == 0
    assert (home / "profiles" / "toolshed" / "skills" / "gaca" / "alpha" / "SKILL.md").read_text() == "alpha v1"
    assert (home / "skills" / "gaca" / "alpha" / "SKILL.md").read_text() == "edited"  # the other profile untouched


def test_profile_list_forget_and_vips(server, capsys):
    from gaca_api.db import users as users_db
    from gaca_api.schemas.profile import KnownActivityIn
    from gaca_api.services import profile as profile_service

    async def seed():
        await client.connect()
        owner = await make_owner()
        entry, _ = await profile_service.add_known_activity(owner, KnownActivityIn(text="My own trades", sender="Robinhood.com"), added_by="agent")
        await client.close()
        return entry.id

    entry_id = asyncio.run(seed())
    assert cli.main(["profile", "list"]) == 0
    out = capsys.readouterr().out
    assert entry_id in out and "My own trades" in out and "sender contains 'robinhood.com'" in out and "agent" in out

    assert cli.main(["profile", "vips", "Mom", "landlord@example.com"]) == 0
    assert "Mom, landlord@example.com" in capsys.readouterr().out

    assert cli.main(["profile", "forget", "nope"]) == 1
    assert cli.main(["profile", "forget", entry_id]) == 0
    assert cli.main(["profile", "list"]) == 0
    assert "(none)" in capsys.readouterr().out
