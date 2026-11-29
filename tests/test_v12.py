"""v1.2.0 review fixes: role edits keep agents reachable, trust gate for full autonomy, RUNTIME.json merges, short prompts."""
import contextlib
import io
import json
from types import SimpleNamespace
from unittest.mock import patch

from agentorg import cli, config, providers, runtime
from test_v03 import Fixture
from test_v10 import TaskMixin


def hc_get(name, labels):
    return SimpleNamespace(returncode=0, stdout=json.dumps({"terminal": {"name": name, "state": "live", "labels": labels}}), stderr="")


class RoleEditTest(Fixture):
    def test_team_down_and_status_still_reach_a_role_after_its_skills_change(self):
        self.init()
        self.make_profiles()
        role = config.resolve_role(config.load_project(self.project), "technical-reviewer")
        old = runtime.role_labels(self.project, role)
        with contextlib.redirect_stdout(io.StringIO()):
            cli.main(["role", "set", "technical-reviewer", "--path", str(self.project), "--skills", "code-review"])
        calls = []

        def hc(argv, **kw):
            calls.append(argv)
            if argv[:2] == ["hc", "get"]:
                return hc_get(argv[2], old) if argv[2] == runtime.terminal_name(self.project, "technical-reviewer") else SimpleNamespace(returncode=1, stdout=json.dumps({"error": {"kind": "not_found"}}), stderr="")
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        with patch("agentorg.runtime.run_process", side_effect=hc):
            items = {i["role"]: i for i in runtime.stop_team(self.project, apply=True)}
        self.assertEqual(items["technical-reviewer"]["action"], "stopped")
        self.assertIn(["hc", "kill", runtime.terminal_name(self.project, "technical-reviewer")], calls)
        # start_team still refuses to reuse it, with the way out in the message
        with patch("agentorg.runtime.run_process", side_effect=hc), self.assertRaisesRegex(config.OrgError, "team down --apply"):
            runtime.existing_terminal(runtime.terminal_name(self.project, "technical-reviewer"), runtime.role_labels(self.project, role | {"skills": ["code-review"]}))
        doc = config.load_project(self.project)
        record = json.loads(hc_get("x", old).stdout)
        self.assertTrue(runtime.config_changed(self.project, config.resolve_role(doc, "technical-reviewer"), record))
        self.assertFalse(runtime.config_changed(self.project, role, record))


class TrustTest(Fixture):
    def test_full_autonomy_needs_trust_on_this_machine(self):
        self.init(autonomy="supervised")
        f = config.project_file(self.project)
        f.write_text(f.read_text(encoding="utf-8").replace('"autonomy": "supervised"', '"autonomy": "full"'), encoding="utf-8")
        doc = config.load_project(self.project)
        self.assertEqual(config.autonomy(doc, self.project), "supervised")  # a cloned repo's TEAM.json alone is not enough
        self.assertIn("agentorg trust", config.untrusted_full(doc, self.project))
        config.register_project(self.project)  # team up / status registration never trusts
        self.assertEqual(config.autonomy(doc, self.project), "supervised")
        with patch("sys.stdin.isatty", return_value=False), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            cli.main(["trust", "--path", str(self.project)])  # an agent's tool call has no terminal
        self.assertEqual(config.autonomy(doc, self.project), "supervised")
        with patch("sys.stdin.isatty", return_value=True), contextlib.redirect_stdout(io.StringIO()):
            cli.main(["trust", "--path", str(self.project)])
        self.assertEqual(config.autonomy(doc, self.project), "full")
        self.assertIsNone(config.untrusted_full(doc, self.project))
        with patch("sys.stdin.isatty", return_value=False), contextlib.redirect_stdout(io.StringIO()):
            cli.main(["trust", "--path", str(self.project), "--revoke"])  # revoking needs no terminal
        self.assertEqual(config.autonomy(doc, self.project), "supervised")
        self.assertIn(str(self.project.resolve()), config.known_projects())  # revoking keeps the resume registration

    def test_projects_registered_before_the_trust_list_stay_trusted(self):
        self.init(autonomy="full")
        config.write_json(config.org_home() / "projects.json", {"schema_version": 1, "projects": [str(self.project.resolve())]})
        self.assertTrue(config.is_trusted(self.project))
        other = self.root / "cloned"
        other.mkdir()
        config.register_project(other)
        self.assertFalse(config.is_trusted(other))


class RuntimeMergeTest(Fixture):
    def test_update_runtime_keeps_keys_written_meanwhile(self):
        self.init()
        runtime.update_runtime(self.project, lambda r: r["terminals"].update(w={"session_id": "abc"}))
        stale = runtime.read_runtime(self.project)  # a watcher read this long ago
        runtime.update_runtime(self.project, lambda r: r["terminals"]["w"].update(session_id="found-later"))
        runtime.update_runtime(self.project, lambda r: r.update(announced=[*stale.get("announced", []), "x"]))
        data = runtime.read_runtime(self.project)
        self.assertEqual((data["terminals"]["w"]["session_id"], data["announced"]), ("found-later", ["x"]))


class PromptAndFlagsTest(Fixture):
    def test_agents_get_their_hc_commands_not_the_whole_skill(self):
        self.init(autonomy="full")
        doc = config.load_project(self.project)
        worker = runtime.make_agent_prompt(self.project, config.resolve_role(doc, "backend-worker"), "t7")
        reviewer = runtime.make_agent_prompt(self.project, config.resolve_role(doc, "technical-reviewer"), "t7")
        self.assertNotIn("hc --skill", worker + reviewer)
        self.assertIn(f"hc send {runtime.terminal_name(self.project, 'technical-reviewer')} 'TEXT'", worker)
        self.assertNotIn("hc keys", worker.split("Autonomy is full")[0])
        for cmd in ("hc send TERMINAL", "hc read TERMINAL", "hc get TERMINAL --json", "hc keys TERMINAL enter"):
            self.assertIn(cmd, reviewer)

    def test_provider_flags_are_one_place(self):
        self.assertEqual(runtime._provider_flags("claude", True, "haiku", "low"),
                         ["--dangerously-skip-permissions", "--model", "haiku", "--effort", "low"])
        self.assertEqual(runtime._provider_flags("codex", False, "m", "high", "work"),
                         providers.ADAPTERS["codex"]["flags"] + ["--profile", "work", "-m", "m", "-c", "model_reasoning_effort=high"])

    def test_removed_modes_are_rejected(self):
        self.init()
        doc = config.load_project(self.project)
        doc["roles"][0]["mode"] = "observer"
        with self.assertRaisesRegex(config.OrgError, "mode"):
            config.validate_project(doc)


class BusyWarningTest(TaskMixin, Fixture):
    def test_sending_t10_still_warns_about_active_t1(self):
        self.init()
        self.make_profiles()
        self.task("T-1", worker="backend-worker")
        err = io.StringIO()
        ns = SimpleNamespace(path=str(self.project), op="send", role="backend-worker", message=r"read C:\p\.ai\tasks\T-10\packet.md", wait=False)
        with patch("agentorg.cli.hc_ready"), patch("agentorg.cli.existing_terminal", return_value={"name": "x"}), \
             patch("agentorg.cli.run_process", return_value=SimpleNamespace(returncode=0, stdout="ok", stderr="")), \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            cli.team_cmd(ns)
        self.assertIn("already has active task(s) T-1", err.getvalue())
