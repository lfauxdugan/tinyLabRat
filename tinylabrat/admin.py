"""Host-operator CLI. Requires database credentials; no unauthenticated admin HTTP API."""

import argparse
import json
from pathlib import Path

from sqlalchemy import select

from .db import sessions
from .models import Role
from .service import delete_workspace, tasks, workspace


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["export", "delete", "retry-failed"])
    parser.add_argument("team")
    parser.add_argument("--output")
    parser.add_argument("--confirm-team")
    args = parser.parse_args()
    with sessions().begin() as s:
        workspace(s, args.team)
        if args.action == "delete":
            if args.confirm_team != args.team:
                parser.error("--confirm-team must equal the team ID")
            delete_workspace(s, args.team)
        elif args.action == "export":
            if not args.output:
                parser.error("--output required; protect this file as sensitive")
            from .models import Dashboard, UserHub, Workspace
            from .projects import sections

            data = {
                "team_id": args.team,
                "owner_id": s.get(Workspace, args.team).owner_id,
                "tasks": [
                    {
                        **{c.name: getattr(t, c.name) for c in t.__table__.columns},
                        "assignees": [
                            {
                                "user_id": m.user_id,
                                "status": m.status,
                                "completed_at": m.completed_at,
                                "hidden_from_personal_list": m.hidden,
                            }
                            for m in t.members
                        ],
                    }
                    for t in tasks(s, args.team)
                ],
                "roles": [
                    {"user_id": r.user_id, "role": r.role}
                    for r in s.scalars(select(Role).where(Role.team_id == args.team))
                ],
                "dashboards": [
                    d.channel_id for d in s.scalars(select(Dashboard).where(Dashboard.team_id == args.team))
                ],
                "notification_settings": [
                    {"user_id": h.user_id, "mode": h.notification_mode}
                    for h in s.scalars(select(UserHub).where(UserHub.team_id == args.team))
                ],
                "project_sections": [
                    {
                        "channel_id": d.channel_id,
                        "sections": [
                            {
                                "id": group.id,
                                "title": group.title,
                                "kind": group.kind,
                                "text": group.note,
                                "items": [
                                    {
                                        "id": row.id,
                                        "title": row.title,
                                        "assignees": json.loads(row.assignees),
                                        "completed": row.current,
                                        "target": row.target,
                                        "population": row.population,
                                        "visit": row.visit,
                                    }
                                    for row in group.rows
                                ],
                            }
                            for group in sections(s, args.team, d.channel_id)
                        ],
                    }
                    for d in s.scalars(select(Dashboard).where(Dashboard.team_id == args.team))
                ],
            }
            with Path(args.output).open("x", encoding="utf-8") as out:
                json.dump(data, out, indent=2)
        else:
            import time

            from .models import Job

            for job in s.scalars(select(Job).where(Job.team_id == args.team, Job.last_error.is_not(None))):
                job.done, job.attempts, job.run_at, job.last_error = False, 0, time.time(), None


if __name__ == "__main__":
    main()
