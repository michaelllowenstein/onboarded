"""derive_domain.py — one framework-faithful sample repo per stack (tests/stack_fixtures.py)."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Literal

import pytest

HERE = Path(__file__).resolve().parent
CORE = HERE.parent
sys.path[:0] = [str(HERE), str(CORE / "scripts")]

import derive_domain as dd  # noqa: E402
import domain_view  # noqa: E402
import stack_fixtures as sf  # noqa: E402

SCHEMA = json.loads((CORE / "data" / "tenant.schema.json").read_text())

EXPECT = {   # stack: (stack id, operation keys, status codes, stack-pack rule)
    "dotnet":  ("dotnet", {"order", "customer"}, {"0", "1", "2", "9"}, "conn_string_password"),
    "dotnet_minimal": ("dotnet", {"catalog", "order"}, {"1", "2", "3", "4", "5", "6"}, "conn_string_password"),
    "fastapi": ("python", {"item", "user"}, {"draft", "published", "archived"}, "py_print_debug"),
    "django":  ("python", {"poll", "account"}, {"open", "closed"}, "py_bare_except"),
    "express": ("js", {"product", "cart"}, set(), "js_debugger"),
    "nest":    ("ts", {"invoice"}, {"DRAFT", "SENT", "PAID"}, "js_eval"),
    "spring":  ("java", {"owner", "vet"}, {"0", "1", "2"}, "java_sysout"),
    "go":      ("go", {"order", "payment"}, {"0", "1", "2"}, "go_fmt_print"),
    "rails":   ("ruby", {"article", "comment"}, {"0", "1", "2"}, "rb_debugger"),
    "laravel": ("php", {"booking"}, set(), "php_dump"),
}


def derive(tmp_path, stack):
    root = sf.build(tmp_path, stack)
    dom = {"tenant": {"slug": "t", "brand_name": "T", "cli_name": "ob"},
           "config": {"repos": {stack: {"env": "T_REPO", "default": stack}}}}
    return dd.derive(dom, [dd.Repo(stack, root)], 40) # pyright: ignore[reportAttributeAccessIssue]


@pytest.mark.parametrize("stack", sorted(EXPECT))
def test_stack(tmp_path: Path, stack: str):
    sid, ops, codes, pack_rule = EXPECT[stack]
    out, rep = derive(tmp_path, stack)
    assert sid in rep["stacks"]
    assert set(out["operations"]) == ops
    assert set(out["statuses"]) == codes
    assert pack_rule in out["scan_rules"]
    every_ref = [r for o in out["operations"].values() for f in ("controllers", "services", "js") for r in o[f]]
    assert every_ref and all(r.startswith(f"{stack}:") for r in every_ref)
    assert not any(re.search(r"(^|/)(tests?|spec)/|Tests?\.|_test\.|\.spec\.", r) for r in every_ref), every_ref


@pytest.mark.parametrize("stack", sorted(EXPECT))
def test_draft_is_schema_valid_and_viewable(tmp_path: Path, stack: str):
    jsonschema = pytest.importorskip("jsonschema")
    out, _ = derive(tmp_path, stack)
    jsonschema.validate({k: v for k, v in out.items() if k != "$schema"}, SCHEMA)
    view = domain_view.to_view(out)
    assert view["tenant"]["terminology"]["statuses"] == "status codes"   # not the generic insurance wording


def test_services_and_components_attach_by_prefix(tmp_path: Path):
    out, _ = derive(tmp_path, "rails")
    assert out["operations"]["article"]["services"] == ["rails:app/services/article_publisher_service.rb"]
    out, _ = derive(tmp_path, "express")
    assert "express:client/src/components/ProductCard.jsx" in out["operations"]["product"]["js"]


def test_dotnet_only_rules_dropped_elsewhere(tmp_path: Path):
    out, _ = derive(tmp_path, "go")
    assert "missing_cancellation_token" not in out["scan_rules"]
    assert "*.go" in out["scan_rules"]["hardcoded_secret"]["scope"]


def test_max_ops_and_xrefs(tmp_path: Path):
    root = sf.build(tmp_path, "dotnet")
    out, rep = dd.derive({"tenant": {"slug": "t"}, "config": {"repos": {"r": {"env": "X", "default": "r"}}}}, # pyright: ignore[reportAttributeAccessIssue]
                         [dd.Repo("r", root)], 1) # pyright: ignore[reportAttributeAccessIssue]
    assert list(out["operations"]) == ["order"] and rep["dropped"] == ["customer"]
    assert out["glossary_xrefs"]["order"] == "Code path: OrdersController -> OrderService"


def _all_rules():
    out = {}
    for pack in dd.STACK_PACKS.values(): # pyright: ignore[reportAttributeAccessIssue]
        out.update({k: v["pattern"] for k, v in pack.items()})
    out.update({k: v[1] for k, v in dd.SECRETS_PACK.items()}) # pyright: ignore[reportAttributeAccessIssue]
    return out


@pytest.mark.parametrize("rid,pattern", sorted(_all_rules().items()))
def test_patterns_portable_python_and_grep(rid: tuple, pattern: tuple):
    """The API/CLI (Python re) and the zsh engine (grep -E) must agree on every pattern."""
    re.compile(pattern) # pyright: ignore[reportArgumentType, reportCallIssue]
    assert not pattern.startswith("-") # pyright: ignore[reportAttributeAccessIssue]
    if shutil.which("grep"):
        rc = subprocess.run(["grep", "-qE", "--", pattern], input="nothing to see", text=True).returncode # pyright: ignore[reportArgumentType, reportCallIssue]
        assert rc in (0, 1), f"grep -E rejects {rid}: {pattern}"


@pytest.mark.parametrize("rid,hit,miss", [
    ("conn_string_password", "Server=x;Password=hunter2secret;", "Password=;"),
    ("aws_access_key", "AKIAIOSFODNN7EXAMPLE", "AKIA123"),
    ("private_key_block", "-----BEGIN RSA PRIVATE KEY-----", "BEGIN PUBLIC KEY"),
])
def test_secrets_pack_agrees_in_both_engines(rid: Literal['conn_string_password'] | Literal['aws_access_key'] | Literal['private_key_block'], hit: Literal['Server=x;Password=hunter2secret;'] | Literal['AKIAIOSFODNN7EXAMPLE'] | Literal['-----BEGIN RSA PRIVATE KEY-----'], miss: Literal['Password=;'] | Literal['AKIA123'] | Literal['BEGIN PUBLIC KEY']):
    pat = dd.SECRETS_PACK[rid][1] # pyright: ignore[reportAttributeAccessIssue]
    assert re.search(pat, hit) and not re.search(pat, miss)
    if shutil.which("grep"):
        g = lambda t: subprocess.run(["grep", "-qE", "--", pat], input=t, text=True).returncode == 0  # noqa: E731
        assert g(hit) and not g(miss)


@pytest.mark.parametrize("stem,key", [
    ("OrdersController", "order"), ("IOrderService", "order"), ("order_items_service", "order_item"),
    ("invoices.controller", "invoice"), ("articles_controller", "article"), ("HealthController", ""),
    ("ApiController", ""), ("CategoriesController", "category"), ("AddressesController", "address"),
])
def test_feature_key(stem: Literal['OrdersController'] | Literal['IOrderService'] | Literal['order_items_service'] | Literal['invoices.controller'] | Literal['articles_controller'] | Literal['HealthController'] | Literal['ApiController'] | Literal['CategoriesController'] | Literal['AddressesController'], key: Literal['order'] | Literal['order_item'] | Literal['invoice'] | Literal['article'] | Literal[''] | Literal['category'] | Literal['address']):
    assert dd.feature_key(stem) == key # pyright: ignore[reportAttributeAccessIssue]
