"""Load record files that Claude prepared for the farm (data_imports/*.csv) once,
when the app starts. Each file name ends in -<kind>.csv (animals, weights, ...),
and files run in name order. It uses the same checks as the Import records page,
so nothing already in the app is added twice. When a file has run, a task on the
Today page says how many records were added and lists anything skipped."""
import glob
import os
import sqlite3
import uuid
from flask import g
import db

HERE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data_imports")


def run(app):
    from blueprints import records_import as ri
    files = sorted(glob.glob(os.path.join(HERE, "*.csv")))
    if not files:
        return
    with app.app_context():
        db.execute("CREATE TABLE IF NOT EXISTS applied_imports (name TEXT PRIMARY KEY, "
                   "applied_at TEXT NOT NULL DEFAULT (datetime('now')), summary TEXT)")
        admin = db.query("SELECT * FROM users WHERE role='admin' AND active=1 ORDER BY id LIMIT 1", one=True) \
            or db.query("SELECT * FROM users WHERE role='admin' ORDER BY id LIMIT 1", one=True)
        if not admin:
            return
        for path in files:
            name = os.path.basename(path)
            kind = name.rsplit("-", 1)[-1][:-4]
            if kind not in ri.KINDS:
                continue
            try:  # claim the file first so two app workers never load it twice
                db.execute("INSERT INTO applied_imports (name) VALUES (?)", (name,))
            except sqlite3.IntegrityError:
                continue
            try:
                with app.test_request_context("/admin/import-records/commit", method="POST"):
                    g.user = admin
                    rows = ri._check(kind, ri._read(path))
                    added = sum(r["ok"] for r in rows)
                    skipped = [f"{r['data'].get('species', '')} {r['data'].get('tag_id', '')} "
                               f"{r['data'].get('measured_on', '')}: {'; '.join(r['errors'])}".strip()
                               for r in rows if not r["ok"]]
                    token = uuid.uuid4().hex
                    with open(path, encoding="utf-8") as src, \
                            open(os.path.join(ri._dir(), f"{token}.csv"), "w", encoding="utf-8") as dst:
                        dst.write(src.read())
                with app.test_request_context("/admin/import-records/commit", method="POST",
                                              data={"token": token, "kind": kind}):
                    g.user = admin
                    ri.commit()
                    summary = f"{added} {kind} added, {len(skipped)} skipped"
                    desc = summary + (".\nSkipped (already in the app, or the tag is not in the register):\n- "
                                      + "\n- ".join(skipped[:80]) if skipped else ".")
                    db.execute("UPDATE applied_imports SET summary=? WHERE name=?", (summary, name))
                    db.execute("INSERT INTO tasks (task_type, title, description, due_date, priority, created_by) "
                               "VALUES ('follow_up', ?, ?, date('now'), 'normal', ?)",
                               (f"Herd book loaded: {summary}", desc, admin["id"]))
            except Exception:  # leave the app running; allow a retry on the next start
                app.logger.exception("one-time import %s failed", name)
                db.execute("DELETE FROM applied_imports WHERE name=?", (name,))
