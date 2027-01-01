"""Download verified data from the fork's workflow. No model or notification calls."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
from zipfile import ZipFile
from datetime import datetime, timezone

from release_watch import SOURCES, report

REPO = "antuzinski/handy-listens"
WORKFLOW = "release-watch.yml"


def api(path):
    gh = os.environ.get("HANDY_GH", "gh")
    return subprocess.check_output([gh, "api", f"repos/{REPO}/actions/{path}"], timeout=90)


def latest():
    query = "workflows/" + WORKFLOW + "/runs?branch=main&status=success&per_page=5"
    run = next(r for r in json.loads(api(query))["workflow_runs"]
               if r["event"] in ("schedule", "workflow_dispatch") and r["head_repository"]["full_name"] == REPO)
    return run


def unpack(raw, digest, head):
    if digest != "sha256:" + hashlib.sha256(raw).hexdigest():
        raise ValueError("Artifact digest mismatch")
    with ZipFile(io.BytesIO(raw)) as z:
        if z.getinfo("releases.json").file_size > 16 * 1024 * 1024:
            raise ValueError("Review packet size")
        packet = json.loads(z.read("releases.json"))
    if packet["head"] != head or packet["schema"] != 1:
        raise ValueError("Unexpected report source")
    return packet


def download(run):
    artifacts = json.loads(api(f"runs/{run['id']}/artifacts"))["artifacts"]
    chosen, = [a for a in artifacts if a["name"] == "handy-releases" and not a["expired"]]
    return unpack(api(f"artifacts/{chosen['id']}/zip"), chosen["digest"], run["head_sha"])


def ingest(db, packet, run_id):
    if packet["schema"] != 1:
        raise ValueError("Bad schema")
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS queue(
            repo TEXT, tag TEXT, release_id INTEGER, published TEXT, payload TEXT,
            status TEXT DEFAULT 'pending', PRIMARY KEY(repo,tag), UNIQUE(repo,release_id))""")
        db.execute("CREATE TABLE IF NOT EXISTS checks(id INTEGER PRIMARY KEY, checked TEXT, head TEXT)")
        allowed = dict(SOURCES.values())
        for row in packet["releases"]:
            repo, tag = row["repo"], row["tag"]
            if repo not in allowed or not tag or not isinstance(row["id"], int):
                raise ValueError("Unexpected release")
            if tag == allowed[repo]:
                continue
            report(row)
            db.execute("INSERT OR IGNORE INTO queue(repo,tag,release_id,published,payload) VALUES(?,?,?,?,?)",
                       (repo, tag, row["id"], row["date"], json.dumps(row, ensure_ascii=False)))
        db.execute("INSERT OR IGNORE INTO checks VALUES(?,?,?)", (run_id,packet["checked"],packet["head"]))


def pending(db):
    return [json.loads(r[0]) for r in db.execute(
        "SELECT payload FROM queue WHERE status='pending' ORDER BY published,repo,release_id")]


def sync(folder):
    folder.mkdir(exist_ok=True, parents=True)
    run = latest()
    db = sqlite3.connect(folder/"queue.sqlite3")
    try:
        db.execute("CREATE TABLE IF NOT EXISTS checks(id INTEGER PRIMARY KEY, checked TEXT, head TEXT)")
        if not db.execute("SELECT 1 FROM checks WHERE id=?", (run["id"],)).fetchone():
            ingest(db, download(run), run["id"])
        rows = pending(db)
        stage = folder/"pending.tmp"
        stage.write_text("\n\n".join(map(report, rows)) or "Нет новых релизов.", encoding="utf-8-sig")
        stage.replace(folder/"pending.txt")
        age = datetime.now(timezone.utc) - datetime.fromisoformat(run["created_at"].replace("Z","+00:00"))
        if age.total_seconds() > 86400:
            raise RuntimeError("Last successful run is older than 24h")
        return {"run":run["id"], "pending":len(rows), "last_success":run["created_at"]}
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    folder = parser.parse_args().folder
    folder.mkdir(exist_ok=True, parents=True)
    result = {"checked":datetime.now(timezone.utc).isoformat()}
    try:
        result.update(sync(folder))
    except Exception as exc:
        result["error"] = type(exc).__name__
        raise
    finally:
        (folder/"status.json").write_text(json.dumps(result), encoding="utf8")
