"""Structured-output contracts the real model must satisfy: strict JSON schemas, prompt coverage of every field,
and the validators that turn a reply into an action. No provider calls."""

from datetime import date
import json
import unittest
from unittest.mock import patch

from me4_voice import agent, openrouter, research, site_task, tables, task_status

STRICT_KEYWORDS = {"type", "properties", "required", "additionalProperties", "items", "enum", "description"}


def strict_problems(schema, where="$"):
    """OpenAI/OpenRouter strict mode: every object closed with every property required; supported keywords only."""
    problems = [f"{where}: unsupported keyword {k}" for k in set(schema) - STRICT_KEYWORDS]
    if schema.get("type") == "object":
        if schema.get("additionalProperties") is not False:
            problems.append(f"{where}: additionalProperties must be false")
        if set(schema.get("required", [])) != set(schema.get("properties", {})):
            problems.append(f"{where}: required must list every property")
        for name, child in schema.get("properties", {}).items():
            problems += strict_problems(child, f"{where}.{name}")
    if schema.get("type") == "array":
        problems += strict_problems(schema["items"], f"{where}[]")
    if "enum" in schema:
        kind = {"string": str, "integer": int, "boolean": bool}[schema["type"]]
        if not schema["enum"] or not all(type(v) is kind for v in schema["enum"]):
            problems.append(f"{where}: enum values must be {schema['type']}")
    return problems


def routed(**fields):
    value = {"route": "direct", "answer": "", "document_query": "", "web_clause": 0, "task_goal": "",
             "task_publish": False, "task_edit": False, "action": "", "action_value": "", "task_op": "",
             "task_ref": "", "task_repository": ""} | fields
    return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(value)}}]}


class ContractTests(unittest.TestCase):
    def test_every_structured_output_schema_is_strict(self):
        for name, schema in {"route": agent.ROUTE_SCHEMA, "quotes": openrouter.SCHEMA, "visual": openrouter.VISUAL_SCHEMA,
                             "site": site_task.GENERATE_SCHEMA, "plan": tables.PLAN_SCHEMA}.items():
            with self.subTest(name):
                self.assertEqual(strict_problems(schema), [])

    def test_router_schema_prompt_and_validator_agree(self):
        properties = agent.ROUTE_SCHEMA["properties"]
        self.assertEqual(set(properties), set(agent.ROUTE_FIELDS))
        self.assertEqual(properties["route"]["enum"], list(agent.ROUTES))
        self.assertEqual(properties["task_op"]["enum"], ["", *task_status.OPS])
        for field in agent.ROUTE_FIELDS:
            self.assertIn(field, agent.ROUTE_PROMPT, field)
        for route in agent.ROUTES:
            self.assertIn(route, agent.ROUTE_PROMPT, route)
        for op in task_status.OPS:
            self.assertIn(op, agent.ROUTE_PROMPT, op)

    def test_validator_accepts_each_route_and_rejects_cross_field_misuse(self):
        clauses = {1: "Who won?", 2: "Who won the race"}
        good = [routed(answer="Hello."), routed(route="documents", document_query="pump pressure"),
                routed(route="web", web_clause=2), routed(route="combined", document_query="memo", web_clause=2),
                routed(route="data", document_query="average yield"), routed(route="task", task_goal="A page"),
                routed(route="task", task_goal="Add a footer", task_publish=True, task_repository="me/notes-site"),
                routed(route="task_status", task_op="status", task_ref="tide clock"),
                routed(route="action", action="light_on")]
        for completion in good:
            with self.subTest(json.loads(completion["choices"][0]["message"]["content"])["route"]):
                self.assertIsNotNone(agent.decision(completion, clauses))
        planned = agent.decision(routed(route="agent", document_query="python release", web_clause=2,
                                        task_goal="Build a page"), clauses)
        self.assertEqual(planned[0::2], ("agent", "", None), "the loop plans from the user's words only")
        needs_facts = agent.decision(routed(route="task", task_goal="A checklist page from the manual",
                                            document_query="pump manual steps"), clauses)
        self.assertEqual(needs_facts[0], "agent", "a build that needs document facts goes to the loop first")
        unused = agent.decision(routed(route="web", web_clause=2, document_query="memo"), clauses)
        self.assertEqual(unused[2:4], ("", clauses[2]), "the web search uses only the user's clause")
        stray = agent.decision(routed(route="task_status", task_op="cancel", answer="I've stopped the task."), clauses)
        self.assertEqual(stray[1], "", "a task reply is worded from the registry, never from the model's text")
        bad = {"repository on a non-task route": routed(answer="Hi", task_repository="notes-site"),
               "repository that is a path": routed(route="task", task_goal="x", task_repository="../etc/passwd"),
               "task op on a non-status route": routed(answer="Hi", task_op="cancel"),
               "status route without an op": routed(route="task_status"),
               "unknown op": routed(route="task_status", task_op="delete"),
               "combined with the whole question": routed(route="combined", document_query="m", web_clause=1),
               "string where boolean": routed(route="task", task_goal="x", task_publish="yes"),
               "extra field": {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(
                   json.loads(routed()["choices"][0]["message"]["content"]) | {"answer": "Hi", "tool": "x"})}}]},
               "truncated": {"choices": [{"finish_reason": "length", "message": {"content": "{"}}]}}
        for name, completion in bad.items():
            with self.subTest(name):
                self.assertIsNone(agent.decision(completion, clauses))

    def test_research_prompt_carries_today_and_each_source_date_and_only_usable_ids(self):
        seen = {}

        def complete(question, evidence):
            seen["question"], seen["ids"] = question, [row["id"] for row in evidence]
            return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(
                {"abstain": True, "quotes": []})}}]}, 1.0

        evidence = research.retain_sources([
            {"url": "https://a.example/1", "published_date": "2026-11-20", "raw_content": "Fresh text."},
            {"url": "https://b.example/2", "published_date": "2026-01-01", "raw_content": "Old text."},
            {"url": "https://c.example/3", "raw_content": "Undated text."}])
        with patch.object(research, "complete", side_effect=complete):
            research.select("What happened this week?", evidence, date(2026, 11, 24))
        self.assertIn("Today's UTC date: 2026-11-24", seen["question"])
        self.assertIn('"W1": "published 2026-11-20"', seen["question"])
        self.assertEqual(seen["ids"], ["W1"], "the old page and the undated page without a dated mention are dropped")
        self.assertIn("quote the newest event", seen["question"])
