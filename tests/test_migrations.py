from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect

from tinylabrat.models import Base


def test_home_primary_upgrade_opts_out_and_queues_retirement_with_one_backup(tmp_path, config):
    import json
    import sqlite3
    import time

    from tinylabrat.local import migrate

    path = tmp_path / "home-primary.db"
    cfg = Config("alembic.ini")
    cfg.attributes["database_url"] = "sqlite:///" + path.as_posix()
    command.upgrade(cfg, "0010")
    with sqlite3.connect(path) as c:
        c.execute("INSERT INTO workspaces VALUES ('T1','encrypted','BOT','LEAD',1,'AAPP001')")
        c.execute(
            "INSERT INTO dashboards (team_id,channel_id,message_ts,refreshed_at,pinned) VALUES ('T1','C1','old',1,1)"
        )
        c.execute(
            "INSERT INTO project_sections (id,team_id,channel_id,title,kind,note,created_at) VALUES ('note','T1','C1','Notes','freeform','Saved note',1)"
        )
    upgraded = config.model_copy(update={"database_url": cfg.attributes["database_url"]})
    migrate(upgraded)
    backup = path.with_name(path.name + ".before-home-primary-backup")
    before = backup.read_bytes()
    migrate(upgraded)
    assert backup.read_bytes() == before
    with sqlite3.connect(backup) as c:
        assert c.execute("SELECT version_num FROM alembic_version").fetchone() == ("0010",)
    with sqlite3.connect(path) as c:
        assert c.execute(
            "SELECT message_ts,pinned,shortcut_enabled,message_kind FROM dashboards"
        ).fetchone() == ("old", 1, 0, "legacy")
        assert c.execute("SELECT note FROM project_sections").fetchone() == ("Saved note",)
        payload, done, run_at = c.execute(
            "SELECT payload,done,run_at FROM jobs WHERE key='dashboard:C1'"
        ).fetchone()
        assert json.loads(payload) == {"channel": "C1"} and not done and run_at <= time.time()


def test_native_design_upgrade_keeps_data_and_makes_an_unchanged_backup(tmp_path, config):
    import sqlite3

    from tinylabrat.local import migrate

    path = tmp_path / "native.db"
    url = "sqlite:///" + path.as_posix()
    cfg = Config("alembic.ini")
    cfg.attributes["database_url"] = url
    command.upgrade(cfg, "0009")
    with sqlite3.connect(path) as c:
        c.execute("INSERT INTO workspaces VALUES ('T1','saved-encrypted-token','BOT','LEAD',1)")
        c.execute(
            "INSERT INTO dashboards (team_id,channel_id,message_ts,refreshed_at,pinned) VALUES ('T1','C1','saved-pin',1,1)"
        )
        c.execute(
            "INSERT INTO user_hubs (team_id,user_id,message_ts,digest_ts,last_digest_at,notification_mode,page,mode,banner,created_at,welcomed_at,home_enabled,home_state) VALUES ('T1','A','saved-hub','saved-digest',123,'off',0,'active','',1,2,1,'{\"channel\":\"C1\"}')"
        )
        c.execute(
            "INSERT INTO project_sections (id,team_id,channel_id,title,kind,note,created_at) VALUES ('note','T1','C1','Lab notes','freeform','Keep this text',1)"
        )
        c.execute(
            "INSERT INTO project_rows (id,team_id,section_id,title,assignees,current,target,population,visit,created_at) VALUES ('visit','T1','note','Saved row','[]',7,40,'Group A','Follow-up',1)"
        )
    migrate(config.model_copy(update={"database_url": url}))
    backup = path.with_name(path.name + ".before-native-design-backup")
    before = backup.read_bytes()
    migrate(config.model_copy(update={"database_url": url}))
    assert backup.read_bytes() == before
    with sqlite3.connect(path) as c:
        assert c.execute("SELECT app_id,token FROM workspaces").fetchone() == (None, "saved-encrypted-token")
        assert c.execute("SELECT message_ts FROM dashboards").fetchone() == ("saved-pin",)
        assert c.execute(
            "SELECT message_ts,digest_ts,notification_mode,home_state FROM user_hubs"
        ).fetchone() == ("saved-hub", "saved-digest", "off", '{"channel":"C1"}')
        assert c.execute("SELECT note FROM project_sections").fetchone() == ("Keep this text",)
        assert c.execute("SELECT current,target,population,visit FROM project_rows").fetchone() == (
            7,
            40,
            "Group A",
            "Follow-up",
        )
    with sqlite3.connect(backup) as c:
        assert c.execute("SELECT version_num FROM alembic_version").fetchone() == ("0009",)


def test_workspace_upgrade_preserves_existing_home_and_keeps_one_backup(tmp_path, config):
    import sqlite3

    from tinylabrat.local import migrate

    path = tmp_path / "workspace.db"
    url = "sqlite:///" + path.as_posix()
    cfg = Config("alembic.ini")
    cfg.attributes["database_url"] = url
    command.upgrade(cfg, "0008")
    with sqlite3.connect(path) as c:
        c.execute("INSERT INTO workspaces VALUES ('T1','encrypted','BOT','LEAD',1)")
        c.execute(
            "INSERT INTO user_hubs (team_id,user_id,message_ts,digest_ts,last_digest_at,notification_mode,page,mode,banner,created_at,welcomed_at,home_enabled) VALUES ('T1','A','saved-hub','saved-digest',123,'off',0,'active','',1,2,1)"
        )
        c.execute("INSERT INTO dashboards (team_id,channel_id,refreshed_at,pinned) VALUES ('T1','C1',1,1)")
        c.execute(
            "INSERT INTO project_sections (id,team_id,channel_id,title,kind,note,created_at) VALUES ('note','T1','C1','Roles','freeform','Saved lab notes',1)"
        )
    migrate(config.model_copy(update={"database_url": url}))
    backup = path.with_name(path.name + ".before-home-workspace-backup")
    before = backup.read_bytes()
    migrate(config.model_copy(update={"database_url": url}))
    assert backup.read_bytes() == before
    with sqlite3.connect(path) as c:
        assert c.execute(
            "SELECT home_state,message_ts,digest_ts,notification_mode,home_enabled FROM user_hubs"
        ).fetchone() == ("{}", "saved-hub", "saved-digest", "off", 1)
        assert c.execute("SELECT note FROM project_sections").fetchone() == ("Saved lab notes",)
        assert c.execute("SELECT token FROM workspaces").fetchone() == ("encrypted",)
    with sqlite3.connect(backup) as c:
        assert c.execute("SELECT version_num FROM alembic_version").fetchone() == ("0008",)


def test_migration_upgrade_matches_models_and_downgrades(tmp_path, config, monkeypatch):
    url = "sqlite:///" + (tmp_path / "migration.db").as_posix()
    monkeypatch.setattr("tinylabrat.config.settings", lambda: config.model_copy(update={"database_url": url}))
    alembic = Config("alembic.ini")
    command.upgrade(alembic, "head")
    engine = create_engine(url)
    with engine.connect() as connection:
        assert compare_metadata(MigrationContext.configure(connection), Base.metadata) == []
    command.downgrade(alembic, "base")
    assert set(inspect(engine).get_table_names()) <= {"alembic_version"}
    engine.dispose()


def test_existing_task_is_preserved_and_private_delivery_queued(tmp_path, config):
    import sqlite3

    from tinylabrat.local import migrate

    url = "sqlite:///" + (tmp_path / "existing.db").as_posix()
    cfg = Config("alembic.ini")
    cfg.attributes["database_url"] = url
    command.upgrade(cfg, "0001")
    with sqlite3.connect(tmp_path / "existing.db") as c:
        c.execute("INSERT INTO workspaces VALUES ('T1','encrypted','BOT','LEAD',1)")
        c.execute(
            "INSERT INTO tasks (id,team_id,channel_id,creator_id,assignee_id,title,description,priority,status,due_at,created_at,message_ts) "
            "VALUES ('task1','T1','C1','LEAD','MEMBER','Saved task','Notes','normal','in_progress',9999999999,1,'old-public')"
        )
    migrate(config.model_copy(update={"database_url": url}))
    with sqlite3.connect(tmp_path / "existing.db") as c:
        assert c.execute("SELECT user_id,status FROM task_members").fetchone() == ("MEMBER", "in_progress")
        assert c.execute("SELECT title,message_ts FROM tasks").fetchone() == ("Saved task", "old-public")
        assert c.execute("SELECT kind FROM jobs WHERE key='private-migration:task1'").fetchone() == (
            "task_message",
        )
    assert (tmp_path / "existing.db.before-members-backup").exists()


def test_hub_upgrade_preserves_existing_assignments_and_makes_backup(tmp_path, config):
    import sqlite3

    from tinylabrat.local import migrate

    url = "sqlite:///" + (tmp_path / "old.db").as_posix()
    cfg = Config("alembic.ini")
    cfg.attributes["database_url"] = url
    command.upgrade(cfg, "0002")
    with sqlite3.connect(tmp_path / "old.db") as c:
        c.execute("INSERT INTO workspaces VALUES ('T1','encrypted','BOT','LEAD',1)")
        c.execute(
            "INSERT INTO tasks (id,team_id,channel_id,creator_id,assignee_id,title,description,priority,status,due_at,created_at) "
            "VALUES ('task1','T1','C1','LEAD','A','Saved task','Notes','normal','not_started',9999999999,1)"
        )
        c.execute(
            "INSERT INTO task_members (team_id,task_id,user_id,status,dm_channel,dm_ts) VALUES ('T1','task1','A','not_started','D-A','old-card')"
        )
    migrate(config.model_copy(update={"database_url": url}))
    with sqlite3.connect(tmp_path / "old.db") as c:
        assert c.execute("SELECT title FROM tasks").fetchone() == ("Saved task",)
        assert c.execute("SELECT dm_ts FROM task_members").fetchone() == ("old-card",)
        assert c.execute("SELECT COUNT(*) FROM user_hubs").fetchone()[0] == 2
        assert c.execute("SELECT COUNT(*) FROM jobs WHERE kind='channel_welcome'").fetchone()[0] == 2
    assert (tmp_path / "old.db.before-hub-backup").exists()


def test_project_upgrade_preserves_history_and_refreshes_existing_messages(tmp_path, config):
    import sqlite3

    from tinylabrat.local import migrate

    path = tmp_path / "hub.db"
    url = "sqlite:///" + path.as_posix()
    cfg = Config("alembic.ini")
    cfg.attributes["database_url"] = url
    command.upgrade(cfg, "0003")
    with sqlite3.connect(path) as c:
        c.execute("INSERT INTO workspaces VALUES ('T1','encrypted','BOT','LEAD',1)")
        c.execute("INSERT INTO dashboards VALUES ('T1','C1','saved-pin',123,1)")
        c.execute(
            "INSERT INTO tasks (id,team_id,channel_id,creator_id,assignee_id,title,description,priority,status,due_at,created_at,completed_at) VALUES ('task1','T1','C1','LEAD','A','Done task','Notes','normal','completed',9999999999,1,2)"
        )
        c.execute(
            "INSERT INTO task_members (team_id,task_id,user_id,status,completed_at) VALUES ('T1','task1','A','completed',2)"
        )
        c.execute(
            "INSERT INTO jobs (id,team_id,key,kind,payload,run_at,done,attempts) VALUES ('job','T1','dashboard:C1','dashboard','{}',9999999999,1,2)"
        )
    migrate(config.model_copy(update={"database_url": url}))
    migrate(config.model_copy(update={"database_url": url}))
    with sqlite3.connect(path) as c:
        assert c.execute("SELECT status,hidden FROM task_members").fetchone() == ("completed", 0)
        assert c.execute("SELECT message_ts,section_id,section_page FROM dashboards").fetchone() == (
            "saved-pin",
            None,
            0,
        )
        assert c.execute("SELECT done,attempts FROM jobs WHERE id='job'").fetchone() == (0, 0)
        assert c.execute("SELECT token FROM workspaces").fetchone() == ("encrypted",)
    backup = path.with_name(path.name + ".before-project-sections-backup")
    with sqlite3.connect(backup) as c:
        assert c.execute("SELECT version_num FROM alembic_version").fetchone() == ("0003",)


def test_editor_upgrade_preserves_manual_rows_and_locks_editor(tmp_path, config):
    import sqlite3

    from tinylabrat.local import migrate

    path = tmp_path / "sections.db"
    url = "sqlite:///" + path.as_posix()
    cfg = Config("alembic.ini")
    cfg.attributes["database_url"] = url
    command.upgrade(cfg, "0004")
    with sqlite3.connect(path) as c:
        c.execute("INSERT INTO workspaces VALUES ('T1','encrypted','BOT','LEAD',1)")
        c.execute(
            "INSERT INTO dashboards (team_id,channel_id,message_ts,refreshed_at,pinned,section_id,section_page) VALUES ('T1','C1','saved-pin',123,1,'S1',0)"
        )
        c.execute("INSERT INTO project_sections VALUES ('S1','T1','C1','Manual goals',1)")
        c.execute("INSERT INTO project_rows VALUES ('R1','T1','S1','Participants','[\"A\"]',12,40,1)")
    migrate(config.model_copy(update={"database_url": url}))
    with sqlite3.connect(path) as c:
        assert c.execute("SELECT title,kind FROM project_sections").fetchone() == ("Manual goals", "general")
        assert c.execute("SELECT current,target,population,visit FROM project_rows").fetchone() == (
            12,
            40,
            None,
            None,
        )
        assert c.execute("SELECT message_ts,section_id FROM dashboards").fetchone() == ("saved-pin", None)
    assert path.with_name(path.name + ".before-project-editor-backup").exists()


def test_freeform_upgrade_preserves_existing_forms_and_protects_notes_on_downgrade(tmp_path, config):
    import hashlib
    import sqlite3

    import pytest

    from tinylabrat.local import migrate

    path = tmp_path / "editor.db"
    url = "sqlite:///" + path.as_posix()
    cfg = Config("alembic.ini")
    cfg.attributes["database_url"] = url
    command.upgrade(cfg, "0005")
    with sqlite3.connect(path) as c:
        c.execute("INSERT INTO workspaces VALUES ('T1','saved-encrypted-token','BOT','LEAD',1)")
        c.execute(
            "INSERT INTO dashboards (team_id,channel_id,message_ts,refreshed_at,pinned,section_id,section_page) VALUES ('T1','C1','saved-pin',123,1,'S1',0)"
        )
        c.execute(
            "INSERT INTO project_sections (id,team_id,channel_id,title,created_at,kind) VALUES ('S1','T1','C1','Collection',1,'collection')"
        )
        c.execute(
            "INSERT INTO project_rows (id,team_id,section_id,title,assignees,current,target,created_at) VALUES ('R1','T1','S1','MoCap','[\"A\"]',0,1,1)"
        )
    migrate(config.model_copy(update={"database_url": url}))
    backup = path.with_name(path.name + ".before-freeform-backup")
    backup_hash = hashlib.sha256(backup.read_bytes()).hexdigest()
    migrate(config.model_copy(update={"database_url": url}))
    assert hashlib.sha256(backup.read_bytes()).hexdigest() == backup_hash
    with sqlite3.connect(path) as c:
        assert c.execute("SELECT title,kind,note FROM project_sections").fetchone() == (
            "Collection",
            "collection",
            "",
        )
        assert c.execute("SELECT title,assignees,current,target FROM project_rows").fetchone() == (
            "MoCap",
            '["A"]',
            0,
            1,
        )
        assert c.execute("SELECT message_ts,section_id FROM dashboards").fetchone() == ("saved-pin", "S1")
        assert c.execute("SELECT token FROM workspaces").fetchone() == ("saved-encrypted-token",)
        c.execute("UPDATE project_sections SET note='Important saved note'")
    with sqlite3.connect(backup) as c:
        assert c.execute("SELECT version_num FROM alembic_version").fetchone() == ("0005",)
    with pytest.raises(RuntimeError, match="Cannot remove freeform text"):
        command.downgrade(cfg, "0005")
    with sqlite3.connect(path) as c:
        assert c.execute("SELECT note FROM project_sections").fetchone() == ("Important saved note",)


def test_channel_access_upgrade_preserves_hubs_and_requeues_members_once(tmp_path, config):
    import json
    import sqlite3

    from tinylabrat.local import migrate

    path = tmp_path / "access.db"
    url = "sqlite:///" + path.as_posix()
    cfg = Config("alembic.ini")
    cfg.attributes["database_url"] = url
    command.upgrade(cfg, "0006")
    with sqlite3.connect(path) as c:
        c.execute("INSERT INTO workspaces VALUES ('T1','saved-token','BOT','LEAD',1)")
        c.execute(
            "INSERT INTO dashboards (team_id,channel_id,refreshed_at,pinned,section_page) VALUES ('T1','C1',1,1,0)"
        )
        c.execute(
            "INSERT INTO user_hubs (team_id,user_id,channel_id,message_ts,last_digest_at,notification_mode,page,mode,banner,created_at,welcomed_at,editor_until) VALUES ('T1','A','D-A','saved-hub',123,'off',0,'active','',1,1,0)"
        )
        c.execute(
            "INSERT INTO jobs (id,team_id,key,kind,payload,run_at,done,attempts) VALUES ('J1','T1','hub-refresh:A','hub_refresh','{}',9999999999,1,4)"
        )
    migrate(config.model_copy(update={"database_url": url}))
    migrate(config.model_copy(update={"database_url": url}))
    assert path.with_name(path.name + ".before-channel-access-backup").exists()
    with sqlite3.connect(path) as c:
        assert c.execute("SELECT token FROM workspaces").fetchone() == ("saved-token",)
        assert c.execute("SELECT message_ts,welcomed_at,notification_mode FROM user_hubs").fetchone() == (
            "saved-hub",
            1,
            "off",
        )
        done, attempts = c.execute("SELECT done,attempts FROM jobs WHERE id='J1'").fetchone()
        assert done == 0 and attempts == 0
        scans = c.execute("SELECT payload FROM jobs WHERE key LIKE 'channel-access-v7:%'").fetchall()
        assert [json.loads(row[0]) for row in scans] == [{"channel": "C1", "user": "BOT"}]


def test_home_upgrade_preserves_hub_tasks_notes_and_connection_with_backup(tmp_path, config):
    import sqlite3

    from tinylabrat.local import migrate

    path = tmp_path / "home.db"
    url = "sqlite:///" + path.as_posix()
    cfg = Config("alembic.ini")
    cfg.attributes["database_url"] = url
    command.upgrade(cfg, "0007")
    with sqlite3.connect(path) as c:
        c.execute("INSERT INTO workspaces VALUES ('T1','saved-token','BOT','LEAD',1)")
        c.execute(
            "INSERT INTO user_hubs (team_id,user_id,channel_id,message_ts,last_digest_at,notification_mode,page,mode,banner,created_at,welcomed_at,editor_until) VALUES ('T1','A','D-A','saved-hub',123,'off',0,'active','',1,1,0)"
        )
        c.execute(
            "INSERT INTO project_sections (id,team_id,channel_id,title,kind,note,created_at) VALUES ('S1','T1','C1','Plan','freeform','Saved note',1)"
        )
    migrate(config.model_copy(update={"database_url": url}))
    migrate(config.model_copy(update={"database_url": url}))
    assert path.with_name(path.name + ".before-app-home-backup").exists()
    with sqlite3.connect(path) as c:
        assert c.execute(
            "SELECT message_ts,welcomed_at,notification_mode,home_enabled FROM user_hubs"
        ).fetchone() == ("saved-hub", 1, "off", 0)
        assert c.execute("SELECT token FROM workspaces").fetchone() == ("saved-token",)
        assert c.execute("SELECT note FROM project_sections").fetchone() == ("Saved note",)
        assert c.execute("SELECT COUNT(*) FROM jobs WHERE kind='home_refresh'").fetchone() == (0,)


def test_recruitment_focus_upgrade_preserves_existing_goals_and_makes_backup(tmp_path, config):
    import sqlite3

    from tinylabrat.local import migrate

    path = tmp_path / "focus.db"
    cfg = Config("alembic.ini")
    cfg.attributes["database_url"] = "sqlite:///" + path.as_posix()
    command.upgrade(cfg, "0011")
    with sqlite3.connect(path) as c:
        c.execute("INSERT INTO workspaces VALUES ('T1','encrypted','BOT','LEAD',1,'AAPP001')")
        c.execute("INSERT INTO dashboards (team_id,channel_id,refreshed_at,pinned) VALUES ('T1','C1',1,0)")
        c.execute(
            "INSERT INTO project_sections (id,team_id,channel_id,title,kind,note,created_at) VALUES ('rec','T1','C1','Recruitment','recruitment','',1)"
        )
        c.execute(
            "INSERT INTO project_rows (id,team_id,section_id,title,assignees,current,target,population,visit,created_at) VALUES ('visit','T1','rec','Demo goal','[]',5,20,'Demo','Baseline',1)"
        )
    upgraded = config.model_copy(update={"database_url": cfg.attributes["database_url"]})
    migrate(upgraded)
    backup = path.with_name(path.name + ".before-recruitment-focus-backup")
    before = backup.read_bytes()
    with sqlite3.connect(path) as c:
        assert c.execute("SELECT focus_row_id FROM project_sections").fetchone() == (None,)
        assert c.execute("SELECT current,target FROM project_rows").fetchone() == (5, 20)
        c.execute("UPDATE project_sections SET focus_row_id='visit' WHERE id='rec'")
    migrate(upgraded)
    assert backup.read_bytes() == before
    with sqlite3.connect(path) as c:
        assert c.execute("SELECT focus_row_id FROM project_sections").fetchone() == ("visit",)
    with sqlite3.connect(backup) as c:
        assert c.execute("SELECT version_num FROM alembic_version").fetchone() == ("0011",)


def test_multiple_focus_upgrade_retains_old_selection_and_backup(tmp_path, config):
    import json
    import sqlite3

    from tinylabrat.local import migrate

    path = tmp_path / "multi-focus.db"
    cfg = Config("alembic.ini")
    cfg.attributes["database_url"] = "sqlite:///" + path.as_posix()
    command.upgrade(cfg, "0012")
    with sqlite3.connect(path) as c:
        c.execute("INSERT INTO workspaces VALUES ('T1','encrypted','BOT','LEAD',1,'AAPP001')")
        c.execute("INSERT INTO dashboards (team_id,channel_id,refreshed_at,pinned) VALUES ('T1','C1',1,0)")
        c.execute(
            "INSERT INTO project_sections (id,team_id,channel_id,title,kind,note,created_at,focus_row_id) VALUES ('rec','T1','C1','Recruitment','recruitment','',1,'visit')"
        )
        c.execute(
            "INSERT INTO project_rows (id,team_id,section_id,title,assignees,current,target,population,visit,created_at) VALUES ('visit','T1','rec','Demo goal','[]',5,20,'Demo','Baseline',1)"
        )
    upgraded = config.model_copy(update={"database_url": cfg.attributes["database_url"]})
    migrate(upgraded)
    backup = path.with_name(path.name + ".before-multiple-focus-backup")
    before = backup.read_bytes()
    with sqlite3.connect(path) as c:
        assert json.loads(c.execute("SELECT focus_row_ids FROM project_sections").fetchone()[0]) == ["visit"]
        assert c.execute("SELECT current,target FROM project_rows").fetchone() == (5, 20)
    migrate(upgraded)
    assert backup.read_bytes() == before
    with sqlite3.connect(backup) as c:
        assert c.execute("SELECT version_num FROM alembic_version").fetchone() == ("0012",)
