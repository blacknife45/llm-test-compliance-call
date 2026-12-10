"""Load the rulebook and split rules by who checks them (LLM vs code)."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RULEBOOK = ROOT / "rulebook.yaml"


@dataclass
class Rule:
    id: str
    name: str
    severity: str
    method: str              # llm | deterministic | hybrid
    layer: str               # LAW | CLIENT
    body: dict = field(default_factory=dict)

    @property
    def needs_llm(self) -> bool:
        return self.method in ("llm", "hybrid")

    def prompt_block(self) -> str:
        lines = [f"### {self.id} - {self.name}  (severity: {self.severity})"]
        for key in ("applies_when", "pass_if", "fail_if", "warn_if", "evidence"):
            val = self.body.get(key)
            if not val:
                continue
            label = key.replace("_", " ").upper()
            if isinstance(val, list):
                lines.append(f"{label}:")
                lines += [f"  - {v}" for v in val]
            else:
                lines.append(f"{label}: {val}")
        return "\n".join(lines)


@dataclass
class Rulebook:
    rules: list[Rule]
    quote_required_on_pass: set[str]
    client_name: str
    escalation: dict = field(default_factory=dict)

    def by_id(self, rule_id: str) -> Rule | None:
        return next((r for r in self.rules if r.id == rule_id), None)

    @property
    def llm_rules(self) -> list[Rule]:
        return [r for r in self.rules if r.needs_llm]


def load_rulebook(client_id: str = "HARBORVIEW", path: Path | str = DEFAULT_RULEBOOK) -> Rulebook:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    rules: list[Rule] = []
    for r in data["law_rules"]:
        rules.append(Rule(r["id"], r["name"], r["severity"], r["method"], "LAW", r))
    client = data["client_protocols"][client_id]
    for r in client["rules"]:
        rules.append(Rule(r["id"], r["name"], r["severity"], r["method"], "CLIENT", r))
    escalation = {"threat_rules": ["LAW-04", "LAW-05", "LAW-06"], "manager_threshold": 3,
                  "follow_up_rules": ["LAW-08", "LAW-10"], **(data.get("qa_escalation") or {})}
    return Rulebook(rules, set(data.get("quote_required_on_pass", [])), client["client_name"], escalation)
