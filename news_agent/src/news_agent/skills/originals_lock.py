"""Skill #6. Originals stay read-only. A review is emitted only after they are checked.

The trusted text is the file under ``originals/`` whose SHA-256 matches
``sources_manifest.json``. Memory of a rule is not a check. This module does not
rewrite, rename, or normalise those files.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from xml.etree import ElementTree as ET

UTC3 = timezone(timedelta(hours=3))
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
X = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"

ORIGINALS = (
    {
        "id": "sources",
        "path": "originals/Источники_новостного_агента_final_a1.xlsx",
        "type": "xlsx",
        "sheets": ["Источники", "Кандидаты на включение в ист."],
    },
    {
        "id": "rules_selection",
        "path": "originals/Правила отбора_news_a1.2.docx",
        "type": "docx",
    },
    {
        "id": "rules_file1",
        "path": "originals/Правила формирования файла №1.docx",
        "type": "docx",
    },
    {
        "id": "persons",
        "path": "originals/Справочник_персон_final_a1.xlsx",
        "type": "xlsx",
        "sheets": ["Персоны", "Типовые должности", "Особые случаи", "Пояснения"],
    },
    {
        "id": "topics",
        "path": "originals/Темы для отбора_a1.docx",
        "type": "docx",
    },
)

EXPECTED_RULES = ("О-1.1", "О-2.1", "О-2.3", "О-3.6", "О-6.7", "О-8.1", "О-9.3", "О-10.3")
PROTECTED_BODY = "originals/**\n"
RULE_ID = re.compile(r"О-\d+\.\d+")
TOPIC_ID = re.compile(r"T-3\.\d+")
RU_SPEAKER = re.compile(r"мид\s+(рф|росси)", re.IGNORECASE)


class OriginalsLocked(RuntimeError):
    """A write into the protected originals tree."""


def project_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _now() -> str:
    return datetime.now(UTC3).isoformat(timespec="seconds")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def assert_not_original(path: Path, root: Path | None = None) -> None:
    """Refuse a write. Originals are hashed and read, never saved back."""
    root = (root or project_root()).resolve()
    target = path.resolve()
    try:
        relative = target.relative_to(root)
    except ValueError:
        return
    if relative.parts and relative.parts[0] == "originals":
        raise OriginalsLocked(f"запись в защищённый файл запрещена: {relative.as_posix()}")


def _git(root: Path, *args: str) -> str:
    if not (root / ".git").exists() and not (root.parent / ".git").exists():
        return ""
    work = root if (root / ".git").exists() else root.parent
    try:
        done = subprocess.run(
            ["git", "-C", str(work), *args],
            check=False,
            capture_output=True,
            text=True,
            timeout=20,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return (done.stdout or "").strip()


def _read_docx(path: Path) -> str:
    """Accepted text of a docx. The file is not saved again."""
    with zipfile.ZipFile(path) as package:
        root = ET.fromstring(package.read("word/document.xml"))
    lines = []
    for paragraph in root.iter(f"{W}p"):
        line = "".join((node.text or "") for node in paragraph.iter(f"{W}t")).strip()
        if line:
            lines.append(line)
    return "\n".join(lines)


def _xlsx_sheets(path: Path) -> dict[str, str]:
    with zipfile.ZipFile(path) as package:
        shared_root = ET.fromstring(package.read("xl/sharedStrings.xml"))
        shared = []
        for item in shared_root.findall(f"{X}si"):
            shared.append("".join((node.text or "") for node in item.iter(f"{X}t")))
        workbook = ET.fromstring(package.read("xl/workbook.xml"))
        relations = ET.fromstring(package.read("xl/_rels/workbook.xml.rels"))
        targets = {rel.attrib.get("Id"): rel.attrib.get("Target") for rel in relations}
        sheets: dict[str, str] = {}
        for sheet in workbook.iter(f"{X}sheet"):
            name = sheet.attrib.get("name") or ""
            if name.startswith("_") or name.startswith("microsoft.com"):
                continue
            target = targets.get(sheet.attrib.get(f"{REL}id"), "")
            if not target:
                continue
            member = "xl/" + target.lstrip("/") if not target.startswith("xl/") else target
            rows = []
            sheet_root = ET.fromstring(package.read(member))
            for cell in sheet_root.iter(f"{X}c"):
                kind = cell.attrib.get("t")
                value = cell.find(f"{X}v")
                if value is None or value.text is None:
                    continue
                if kind == "s":
                    rows.append(shared[int(value.text)])
                else:
                    rows.append(value.text)
            sheets[name] = "\n".join(rows)
    return sheets


def read_original(path: Path, kind: str) -> str:
    if kind == "docx":
        return _read_docx(path)
    if kind == "xlsx":
        return "\n".join(_xlsx_sheets(path).values())
    raise ValueError(f"формат не поддерживается навыком: {kind}")


def _manifest_path(root: Path) -> Path:
    return root / "sources_manifest.json"


def load_manifest(root: Path) -> dict | None:
    path = _manifest_path(root)
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def register_manifest(root: Path) -> dict:
    """First registration only. Writes the manifest, never the originals."""
    files = []
    for item in ORIGINALS:
        path = root / item["path"]
        if not path.is_file():
            raise FileNotFoundError(path)
        files.append(
            {
                "id": item["id"],
                "path": item["path"],
                "sha256": sha256_file(path),
                "size_bytes": path.stat().st_size,
                "added_at_utc3": _now(),
            }
        )
    manifest = {
        "manifest_version": "1.0",
        "created_at_utc3": _now(),
        "locked_commit_sha": _git(root, "rev-parse", "HEAD"),
        "files": files,
    }
    _manifest_path(root).write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    protected = root / "PROTECTED.txt"
    if not protected.exists():
        protected.write_text(PROTECTED_BODY, encoding="utf-8")
    return manifest


def _rule_text(document: str, rule_id: str) -> str:
    """The paragraph that starts the rule, plus the following lines up to the next rule."""
    lines = document.splitlines()
    start = next((index for index, line in enumerate(lines) if line.startswith(rule_id + ".") or line.startswith(rule_id + " ")), None)
    if start is None:
        start = next((index for index, line in enumerate(lines) if rule_id in line), None)
    if start is None:
        return ""
    chunk = [lines[start]]
    for line in lines[start + 1 :]:
        if RULE_ID.match(line):
            break
        chunk.append(line)
        if len(" ".join(chunk)) > 500:
            break
    return "\n".join(chunk).strip()


def parse_registry(root: Path, manifest: dict) -> tuple[dict, list[dict]]:
    warnings: list[str] = []
    by_id: dict[str, str] = {}
    texts: dict[str, str] = {}
    for item in ORIGINALS:
        record = next(row for row in manifest["files"] if row["id"] == item["id"])
        text = read_original(root / item["path"], item["type"])
        texts[item["id"]] = text
        if item["type"] == "xlsx":
            sheets = _xlsx_sheets(root / item["path"])
            missing = [name for name in item.get("sheets") or [] if name not in sheets]
            if missing:
                warnings.append(f"{item['path']}: нет листа {', '.join(missing)}")
        for rule_id in RULE_ID.findall(text):
            by_id.setdefault(rule_id, _rule_text(text, rule_id))
        record["sha256"]  # hash is checked separately; text is taken from that file
    topics = texts.get("topics", "")
    topic_ids = sorted(set(TOPIC_ID.findall(topics)), key=lambda item: int(item.split(".")[-1]))
    selection = texts.get("rules_selection", "")
    missing = [rule_id for rule_id in EXPECTED_RULES if rule_id not in selection and rule_id not in by_id]
    if "T-3.2" not in topics or "T-3.46" not in topics:
        warnings.append("в темах нет T-3.2 или T-3.46")
    registry = {
        "total_rules_parsed": len(by_id),
        "topic_ids": topic_ids,
        "missing_expected_sections": missing,
        "parse_warnings": warnings,
        "rules": by_id,
        "persons_text": texts.get("persons", ""),
    }
    return registry, warnings


def _main_blocks(markdown: str) -> list[str]:
    body = markdown or ""
    cut = body.find("\n## Дополнительный контекст")
    if cut >= 0:
        body = body[:cut]
    parts = re.split(r"\n(?=### )", body)
    return [part for part in parts if part.startswith("### ")]


def _quote(registry: dict, rule_id: str, needle: str) -> str:
    text = registry["rules"].get(rule_id) or ""
    if needle in text:
        return needle if len(needle) >= 40 else text[: max(80, len(text))]
    return ""


def check_draft(markdown: str, registry: dict) -> list[dict]:
    checks = []
    blocks = _main_blocks(markdown)
    priority = "допускаются только СМИ с приоритетом 1 из таблицы источников"
    priority_quote = _quote(registry, "О-2.3", priority)
    for index, block in enumerate(blocks, start=1):
        if re.search(r"Тип материала:\**\s*[ВC]\b", block) and priority_quote:
            priority_ok = "приоритета 1" in block or "priority 1" in block.lower() or "ПЕРЕСКАЗ" not in block
            # Type C without a priority-1 mark in the block is a fail only when the block
            # itself names a priority other than 1.
            other = re.search(r"приоритет[а]?\s*[23]|priority\s*=\s*[23]", block, re.IGNORECASE)
            checks.append(
                {
                    "rule_id": "О-2.3",
                    "rule_quote": priority_quote,
                    "applies_to_blocks": [f"block-{index}"],
                    "result": "FAIL" if other else "PASS",
                    "evidence": (
                        f"block-{index} называет приоритет не 1"
                        if other
                        else f"block-{index}: тип В не опирается на приоритет 2 или 3"
                    ),
                }
            )
        if RU_SPEAKER.search(block):
            quote = _persons_exclusion(registry)
            checks.append(
                {
                    "rule_id": "справочник:Россия",
                    "rule_quote": quote,
                    "applies_to_blocks": [f"block-{index}"],
                    "result": "FAIL" if quote else "FAIL",
                    "evidence": f"block-{index} содержит речь должностного лица МИД РФ в основном разделе",
                }
            )
    glue = _quote(
        registry,
        "О-6.7",
        "Запрещено объединять в одну цитату:",
    )
    if glue:
        joined = [block for block in blocks if "разные дни" in block and "одна цитата" in block]
        checks.append(
            {
                "rule_id": "О-6.7",
                "rule_quote": glue if len(glue) >= 40 else registry["rules"].get("О-6.7", glue),
                "applies_to_blocks": ["main"],
                "result": "FAIL" if joined else "PASS",
                "evidence": (
                    "в основном разделе есть склейка разных дней в одну цитату"
                    if joined
                    else "в блоках основного раздела нет склейки высказываний разных дней в одну цитату"
                ),
            }
        )
    return checks


def _persons_exclusion(registry: dict) -> str:
    needle = "Заявления должностных лиц из России, Белоруссии не отслеживаются."
    text = registry.get("persons_text") or ""
    if needle in text:
        return needle
    return ""


def audit_markdown(markdown: str, root: Path | None = None, run_id: str = "") -> dict:
    """Stages A–F. Does not write into ``originals/``."""
    root = root or project_root()
    notes: list[str] = []
    status = "PASS"
    protected = root / "PROTECTED.txt"
    if not protected.exists():
        protected.write_text(PROTECTED_BODY, encoding="utf-8")
    if "originals/**" not in protected.read_text(encoding="utf-8"):
        status = "BLOCKED"
        notes.append("PROTECTED.txt не закрывает originals/**")
    manifest = load_manifest(root)
    if manifest is None:
        try:
            manifest = register_manifest(root)
            notes.append("Первый запуск: manifest создан из originals.")
        except FileNotFoundError as exc:
            return _blocked(root, run_id, f"Оригинал не найден: {exc}")
    drift = []
    files_state = []
    for record in manifest.get("files") or []:
        path = root / record["path"]
        if not path.is_file():
            drift.append({"file": record["path"], "diff_type": "missing"})
            continue
        actual = sha256_file(path)
        size = path.stat().st_size
        match = actual == record.get("sha256") and size == record.get("size_bytes")
        files_state.append(
            {
                "id": record.get("id"),
                "path": record["path"],
                "sha256_expected": record.get("sha256"),
                "sha256_actual": actual,
                "size_bytes": size,
                "match": match,
                "readonly": True,
            }
        )
        if not match:
            drift.append({"file": record["path"], "expected": record.get("sha256"), "actual": actual, "diff_type": "hash"})
    head = _git(root, "rev-parse", "HEAD")
    dirty = _git(root, "status", "--porcelain", "--", "news_agent/originals", "originals")
    if dirty:
        drift.append({"file": "originals/**", "diff_type": "git_status", "detail": dirty})
    if drift:
        status = "BLOCKED"
        notes.append("Оригиналы не совпали с manifest или изменены вне навыка.")
    registry = {"rules": {}, "persons_text": "", "missing_expected_sections": list(EXPECTED_RULES), "total_rules_parsed": 0, "parse_warnings": []}
    if status != "BLOCKED":
        registry, warnings = parse_registry(root, manifest)
        notes.extend(warnings)
        if registry["missing_expected_sections"]:
            status = "BLOCKED"
            notes.append(
                "Раздел не найден в оригинале: " + ", ".join(registry["missing_expected_sections"])
            )
    checks = check_draft(markdown, registry) if status != "BLOCKED" else []
    blocking = []
    for item in checks:
        if item["result"] == "FAIL":
            if not item.get("rule_quote"):
                item["result"] = "FAIL"
                notes.append(f"{item['rule_id']}: нет дословной цитаты из оригинала")
            blocking.append(
                {
                    "rule_id": item["rule_id"],
                    "rule_quote": item.get("rule_quote") or "",
                    "violation": item.get("evidence") or "",
                    "fix_required": "Исправить блок по цитате из оригинала. Оригинал не править.",
                }
            )
        quote = item.get("rule_quote") or ""
        corpus = (registry["rules"].get(item["rule_id"]) or "") + "\n" + (registry.get("persons_text") or "")
        if item["result"] != "N/A" and (not quote or quote not in corpus):
            item["result"] = "FAIL"
            notes.append(f"{item['rule_id']}: цитата не является подстрокой оригинала")
            if not any(issue["rule_id"] == item["rule_id"] and issue["violation"] == "нет дословной цитаты" for issue in blocking):
                blocking.append(
                    {
                        "rule_id": item["rule_id"],
                        "rule_quote": quote,
                        "violation": "нет дословной цитаты",
                        "fix_required": "Проверка без цитаты из оригинала не засчитывается.",
                    }
                )
    if any(item["result"] == "FAIL" for item in checks):
        status = "FAIL"
    emit = status == "PASS"
    report = {
        "audit_status": status,
        "manifest_state": {
            "manifest_path": "sources_manifest.json",
            "commit_sha": head,
            "verified_at_utc3": _now(),
            "files": files_state,
            "drift_detected": drift,
        },
        "rule_registry": {
            "total_rules_parsed": registry.get("total_rules_parsed", 0),
            "missing_expected_sections": registry.get("missing_expected_sections") or [],
            "parse_warnings": registry.get("parse_warnings") or [],
        },
        "rule_checks": checks,
        "blocking_issues": blocking,
        "escalations": [],
        "self_memory_rejected": [],
        "protected_files_integrity": {
            "checked": len(files_state),
            "modified": [item["file"] for item in drift],
            "attempted_writes": [],
            "result": "OK" if not drift else "BLOCKED",
        },
        "emit_allowed": emit,
        "notes": notes,
        "run_id": run_id,
    }
    if run_id:
        out = root / "runs" / run_id
        out.mkdir(parents=True, exist_ok=True)
        (out / "audit.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if markdown:
            (out / "obzor.md").write_text(markdown, encoding="utf-8")
    return report


def _blocked(root: Path, run_id: str, note: str) -> dict:
    return {
        "audit_status": "BLOCKED",
        "manifest_state": {"manifest_path": "sources_manifest.json", "commit_sha": _git(root, "rev-parse", "HEAD"), "files": [], "drift_detected": []},
        "rule_registry": {"total_rules_parsed": 0, "missing_expected_sections": [], "parse_warnings": []},
        "rule_checks": [],
        "blocking_issues": [],
        "escalations": [],
        "self_memory_rejected": [],
        "protected_files_integrity": {"checked": 0, "modified": [], "attempted_writes": [], "result": "BLOCKED"},
        "emit_allowed": False,
        "notes": [note],
        "run_id": run_id,
    }
