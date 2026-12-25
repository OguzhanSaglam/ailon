"""Server messages: every English source text has a Turkish counterpart with the same placeholders, and nothing Turkish is left in the code."""
import ast
import re
from pathlib import Path

import pytest
from ailon.core import i18n
from ailon.core.messages_tr import TR
from ailon.modules.organization import DEFAULT_ALERTS
from ailon.modules.templates import TEMPLATES
from ailon.runtime.agent import GUARD, WAITING_TEXT
from ailon.runtime.builtin_tools import CORE_TOOLS
from ailon.workers.scheduler import UNITS

ROOT = Path(i18n.__file__).resolve().parents[1]
SAME = {"Agent", "Deployment", "Evaluation", "Run", "Secret", "Trace", "Webhook", "Workflow", "Workflow run", "Tool", "Model"}  # iki dilde aynı
SKIP = {"messages_tr.py", "text.py", "seed.py", "demo_tools.py"}  # çeviri dosyası, dil işleme ve Türkçe demo verisi


def sources() -> set[str]:
    out = {GUARD, WAITING_TEXT, *(a[0] for a in DEFAULT_ALERTS), *(d["description"] for d in CORE_TOOLS), *UNITS.values(), "Name", "Instructions"}
    for v in TEMPLATES.values():
        out |= {v["summary"], v["definition"]["description"], v["definition"]["instructions"]}
    for f in ROOT.rglob("*.py"):
        for n in ast.walk(ast.parse(f.read_text())):
            if not isinstance(n, ast.Call):
                continue
            name = getattr(n.func, "id", getattr(n.func, "attr", ""))
            texts = [a.value for a in n.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
            if name == "_t":
                out |= set(texts[:1])
            elif name == "not_found":
                out |= set(texts[:1])
            elif name == "owned":
                out |= {x for x in texts[-1:] if not x.isupper()} | {x for x in texts[-2:-1] if texts[-1].isupper()}
    return out - SAME


def test_catalog_is_complete():
    assert sources() == set(TR)
    for en, tr in TR.items():
        assert sorted(re.findall(r"\{[^{}]*\}", en)) == sorted(re.findall(r"\{[^{}]*\}", tr)), en


def test_no_turkish_left_in_code():
    left = []
    for f in ROOT.rglob("*.py"):
        if f.name in SKIP:
            continue
        tree = ast.parse(f.read_text())
        docs = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, ast.Module | ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) and n.body and isinstance(n.body[0], ast.Expr)}
        left += [f"{f.name}:{n.lineno} {n.value[:60]}" for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs
                 and re.search(r"[çğışöüÇĞİŞÖÜ]", n.value) and "şifre" not in n.value]
    assert not left


@pytest.mark.parametrize("header,want", [("tr", "tr"), ("tr-TR,tr;q=0.9,en;q=0.8", "tr"), ("en-US,en;q=0.9,tr;q=0.5", "en"), ("de-DE,de;q=0.9,tr;q=0.4", "tr"),
                                         ("de", None), ("*", None), ("", None), (None, None), ("tr;q=0", None), ("tr;q=..", None)])
def test_accept_language(header, want):
    assert i18n.from_header(header) == want


def test_t():
    i18n.use("tr")
    assert i18n.t("{} not found.", i18n.t("Channel")) == "Kanal bulunamadı."
    i18n.use(None)
    assert i18n.t("{} not found.", "Channel") == "Channel not found."
    assert i18n.t("Unknown name in condition: {}", "{x}") == "Unknown name in condition: {x}"
