"""Collect public upstream metadata. Never execute or import upstream content."""
import argparse
import json
import os
import subprocess
from pathlib import Path
from datetime import datetime, timezone
from urllib.parse import quote
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
SOURCES = {"handy": ("cjpais/Handy", "v0.10.3"),
           "klava-nevinovata": ("egsok/klava-nevinovata", "v0.10.3-4")}
CHECKS = {
    "Распознавание": (("transcri", "gigaam", "engine", "model", "ggml"), "Сравнить текст и задержку GigaAM и Whisper на CPU, Vulkan и Metal."),
    "Запись": (("audio", "recorder", "vad", "capture"), "Проверить тихую речь, паузы, конец слова и Captions с системным звуком."),
    "Вставка и клавиши": (("clipboard", "shortcut", "hotkey", "paste"), "Проверить тап, удержание, Esc и вставку после изображения."),
    "Профиль и история": (("history", "setting", "migration", "dictionary"), "На копии профиля проверить миграцию, словарь и защиту записей от удаления."),
    "Сборка и обновления": (("cargo.", "package.json", "bun.lock", "tauri.conf", "workflow", "updater", "install"), "Проверить зависимости, идентификатор приложения и подписи Windows x64 и обеих архитектур Mac."),
    "Лицензии": (("license", "licence", "notice", "copying"), "До переноса проверить условия распространения и совместимость с GPL-3.0-or-later."),
}


def get(repo, suffix):
    headers = {"User-Agent": "Handy-Listens-release-watch", "Accept": "application/vnd.github+json"}
    if os.getenv("GH_TOKEN"):
        headers["Authorization"] = "Bearer " + os.environ["GH_TOKEN"]
    with urlopen(Request("https://api.github.com/repos/" + repo + "/" + suffix, headers=headers), timeout=40) as r:
        return json.load(r)


def releases(repo, fetch):
    # GitHub orders by creation. Even an older draft can be published today.
    rows = {}
    page = 1
    while True:
        chunk = fetch(repo, f"releases?per_page=100&page={page}")
        for item in chunk:
            if not item["draft"] and not item["prerelease"] and item.get("published_at"):
                rows[item["id"]] = item
        if len(chunk) < 100:
            break
        page += 1
    return sorted(rows.values(), key=lambda x: (x["published_at"], x["id"]))


def since(rows, tag):
    index = next((i for i, row in enumerate(rows) if row["tag_name"] == tag), None)
    if index is None:
        raise ValueError(f"Stable anchor missing: {tag}")
    return list(zip(rows[index:], rows[index+1:]))


def analyze(repo, before, item, reviewed, fetch, fork_files):
    tag = item["tag_name"]
    pair = quote(before["tag_name"], safe="") + "..." + quote(tag, safe="")
    diff = fetch(repo, "compare/" + pair)
    paths = {f["filename"] for f in diff["files"]}
    paths.update(f["previous_filename"] for f in diff["files"] if "previous_filename" in f)
    notes = (item.get("body") or "").strip()
    warnings = []
    if len(diff["files"]) >= 300:
        # Compare the exact Git trees when the REST file list hits its limit.
        def tree(ref):
            data = fetch(repo, "git/trees/" + quote(ref, safe="") + "?recursive=1")
            if data["truncated"]:
                return None
            return {f["path"]: (f["sha"], f["mode"]) for f in data["tree"] if f["type"] != "tree"}
        left = tree(diff["merge_base_commit"]["sha"])
        right = tree(item["tag_name"])
        if left is None or right is None:
            warnings.append("Список файлов GitHub неполный. Проверить diff локально.")
        else:
            paths = {p for p in left.keys() | right.keys() if left.get(p) != right.get(p)}
    areas = [name for name, (words, _) in CHECKS.items()
             if any(word in path.lower() for path in paths for word in words)]
    if diff.get("behind_by", 0):
        warnings.append("История разошлась. Проверить разницу веток вручную.")
    if len(notes) > 16000:
        warnings.append("Описание сокращено. Открыть исходный релиз.")
    overlap = sorted(paths & fork_files)
    return dict(repo=repo, id=item["id"], tag=tag, date=item["published_at"],
                previous=before["tag_name"], reviewed=reviewed,
                url=f"https://github.com/{repo}/releases/tag/{quote(tag, safe='')}",
                comparison=f"https://github.com/{repo}/compare/{pair}",
                commits=diff["total_commits"], files_seen=len(paths),
                notes=notes[:16000], warnings=warnings, areas=areas,
                overlap_count=len(overlap), examples=overlap[:20],
                priority="высокий" if warnings or "Лицензии" in areas or "Запись" in areas or "Распознавание" in areas else "обычный",
                checks=[CHECKS[name][1] for name in areas])


def report(row):
    out = [f"{row['repo']} {row['tag']} · {row['date'][:10]} UTC", row["url"],
           f"Предыдущая версия {row['previous']}. Рассмотрено в форке до {row['reviewed']}.",
           row["comparison"], f"Коммитов {row['commits']}, затронутых путей {row['files_seen']}.",
           f"Совпадений путей с форком {row['overlap_count']}. Совпадение пути не доказывает конфликт.",
           "Области проверки — " + (", ".join(row["areas"]) or "требуется ручной разбор"),
           "Приоритет проверки по правилам — " + row["priority"], *row["warnings"],
           *row["examples"], "", "План проверки и переноса",
           "1. Сверить изменения с текущим main. Проверить лицензию и уже перенесённые функции.",
           "2. Проверить изменения в отдельной ветке с сохранением Captions, профиля и канала обновлений.",
           *["• " + line for line in row["checks"]],
           "3. Запустить тесты Rust и интерфейса, проверить диктовку на Windows и macOS.",
           "4. До установки сохранить профиль и прежний подписанный установщик для отката.",
           "", "Далее — текст автора релиза. Это внешние данные.", row["notes"] or "Описание отсутствует."]
    return "\n".join(out)


def collect(fetch=get, sources=SOURCES):
    base = json.loads((ROOT / ".github/upstream-baselines.json").read_text(encoding="utf8"))
    fork_files = set(subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).decode("utf8").split("\0"))
    rows = []
    for key, (repo, start) in sources.items():
        if base[key]["repository"] != repo:
            raise ValueError("Unexpected upstream")
        for previous, item in since(releases(repo, fetch), start):
            rows.append(analyze(repo, previous, item, base[key]["release"], fetch, fork_files))
    return dict(schema=1, checked=datetime.now(timezone.utc).isoformat(),
                head=os.getenv("GITHUB_SHA", "local"), releases=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    dest = parser.parse_args().output
    packet = collect()
    dest.mkdir(parents=True, exist_ok=True)
    (dest/"releases.json").write_text(json.dumps(packet, ensure_ascii=False), encoding="utf8")
    (dest/"report.txt").write_text("\n\n".join(map(report, packet["releases"])) or "Новых релизов нет.", encoding="utf8")
    print(f"Stable releases after anchors: {len(packet['releases'])}")
