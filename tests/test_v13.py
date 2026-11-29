"""v1.3.0 harness adapters: one table per CLI, plus OpenCode, GitHub Copilot CLI, Cursor CLI and a generic provider."""
import contextlib
import io
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agentorg import cli, config, providers, runtime, skills
from test_v03 import Fixture


def add_profile(*args):
    with patch("agentorg.cli.which", return_value="/mock/cli"), contextlib.redirect_stdout(io.StringIO()):
        cli.main(["profile", "add", *args])


class AdapterTableTest(Fixture):
    def test_existing_providers_keep_their_argv(self):
        f = providers.flags
        self.assertEqual(providers.launch_argv("claude", "claude", f("claude", True), "P", "S1"),
                         ["claude", "--dangerously-skip-permissions", "--session-id", "S1", "P"])
        self.assertEqual(providers.launch_argv("antigravity", "agy", f("antigravity", False), "P"), ["agy", "-i", "P"])
        self.assertEqual(providers.resume_argv("codex", "codex", ["-x"], "ID", "W"), ["codex", "resume", "-x", "ID", "W"])
        self.assertEqual(providers.resume_argv("codex", "codex", [], "last"), ["codex", "resume", "--last"])
        self.assertEqual(providers.resume_argv("claude", "claude", [], "ID"), ["claude", "--resume", "ID"])
        self.assertEqual(providers.resume_argv("antigravity", "agy", [], "ID", "W"), ["agy", "--conversation", "ID", "-i", "W"])

    def test_opencode_copilot_generic_argv(self):
        f = providers.flags
        self.assertEqual(providers.launch_argv("opencode", "opencode", f("opencode", True, "opencode/m", "high"), "P", "S"),
                         ["opencode", "--auto", "--model", "opencode/m", "--prompt", "P"])  # no effort flag, no session flag
        self.assertEqual(providers.resume_argv("opencode", "opencode", [], "ses_1", "W"), ["opencode", "--session", "ses_1", "--prompt", "W"])
        self.assertEqual(providers.launch_argv("copilot", "copilot", f("copilot", True, "gpt-x", "low"), "P", "S"),
                         ["copilot", "--no-auto-update", "--yolo", "--model", "gpt-x", "--reasoning-effort", "low", "--session-id", "S", "-i", "P"])
        self.assertEqual(providers.resume_argv("copilot", "copilot", [], "last"), ["copilot", "--continue"])
        self.assertEqual(providers.launch_argv("generic", "mytool", f("generic", True, "m", "e"), "P", "S"), ["mytool", "P"])
        self.assertFalse(providers.can_resume("generic"))

    def test_cursor_opens_the_chat_it_created(self):
        f = providers.flags
        self.assertEqual(providers.launch_argv("cursor", "agent", f("cursor", True, "m", "high"), "P", "C1"),
                         ["agent", "--trust", "--force", "--model", "m", "--resume", "C1", "P"])
        self.assertEqual(providers.launch_argv("cursor", "agent", [], "P"), ["agent", "P"])
        ok = SimpleNamespace(returncode=0, stdout="f990a001-520e-48ef-b34b-5aefa782a635" + chr(10), stderr="")
        profile = {"provider": "cursor", "command": "agent"}
        with patch("agentorg.runtime.run_process", return_value=ok) as run:
            self.assertEqual(runtime.create_session(profile), "f990a001-520e-48ef-b34b-5aefa782a635")
        self.assertEqual(run.call_args[0][0][1:], ["create-chat"])
        with patch("agentorg.runtime.run_process", return_value=SimpleNamespace(returncode=0, stdout="Not logged in; run agent login", stderr="")):
            self.assertIsNone(runtime.create_session(profile))

    def test_copilot_account_dir_drops_overriding_tokens(self):
        env = providers.account_env("copilot", {"GH_TOKEN": "x", "GITHUB_TOKEN": "y", "PATH": "p"}, "/acct")
        self.assertEqual(env, {"COPILOT_HOME": "/acct", "PATH": "p"})
        self.assertNotIn("COPILOT_HOME", providers.account_env("copilot", {"COPILOT_HOME": "/old"}, None))

    def test_detect_pm(self):
        self.assertEqual(providers.detect_pm({"OPENCODE": "1"}), "opencode")
        self.assertEqual(providers.detect_pm({"CLAUDECODE": "1", "CODEX_HOME": "x"}), "claude")
        self.assertIsNone(providers.detect_pm({}))


class ProfileTest(Fixture):
    def test_profile_rules_follow_the_table(self):
        self.init()
        add_profile("oc", "--provider", "opencode", "--model", "opencode/m")
        add_profile("cp", "--provider", "copilot", "--config-dir", str(self.root))
        add_profile("gen", "--provider", "generic", "--command", "mytool")
        profiles = config.load_profiles()
        self.assertEqual(profiles["oc"]["command"], "opencode")
        self.assertEqual(profiles["cp"]["config_dir"], str(self.root.resolve()))
        # build_profile(provider, executable, config_dir, native_profile, model, effort)
        for args, msg in ((("opencode", None, None, None, None, "high"), "--effort is not supported for opencode"),
                          (("opencode", None, str(self.root), None, None, None), "--config-dir is not supported"),
                          (("generic", None, None, None, None, None), "--command is required for generic"),
                          (("copilot", None, None, "w", None, None), "--native-profile is not supported")):
            with patch("agentorg.cli.which", return_value="/mock/cli"), self.assertRaisesRegex(config.OrgError, msg):
                cli.build_profile(*args)

    def test_opencode_worker_launch(self):
        self.init(autonomy="full")
        self.make_profiles()
        add_profile("implementer", "--provider", "opencode", "--replace")
        role = next(r for r in config.load_project(self.project)["roles"] if r["profile"] == "implementer")
        with patch("agentorg.runtime._run_provider", return_value=0) as run:
            runtime.launch_agent_process(self.project, role["id"], session=None)
        argv = run.call_args[0][0]
        self.assertEqual(argv[:2], ["opencode", "--auto"])
        self.assertEqual(argv[-2], "--prompt")
        self.assertNotIn("--effort", argv)  # the role's effort is skipped, not passed to a CLI that rejects it


class SessionTest(Fixture):
    def test_opencode_sessions_match_cwd_and_pick_earliest(self):
        cwd = self.project
        rows = [{"id": "ses_b", "created": 3000_000, "directory": str(cwd)},
                {"id": "ses_a", "created": 2000_000, "directory": str(cwd)},
                {"id": "ses_x", "created": 2500_000, "directory": str(self.root)}]
        out = SimpleNamespace(returncode=0, stdout=json.dumps(rows), stderr="")
        with patch("agentorg.runtime.run_process", return_value=out):
            self.assertEqual(runtime.find_session("opencode", cwd, None, 1000, set()), "ses_a")
            self.assertEqual(runtime.find_session("opencode", cwd, None, 1000, {"ses_a"}), "ses_b")
        with patch("agentorg.runtime.run_process", return_value=SimpleNamespace(returncode=1, stdout="", stderr="")):
            self.assertIsNone(runtime.find_session("opencode", cwd, None, 0, set()))

    def test_discover_fills_opencode_but_not_copilot(self):
        rt = {"terminals": {"w": {"provider": "opencode", "cwd": str(self.project), "launched_at": 0},
                            "c": {"provider": "copilot", "cwd": str(self.project), "launched_at": 0}}}
        with patch("agentorg.runtime.find_session", return_value="ses_1") as find:
            self.assertTrue(runtime.discover_sessions(rt))
        self.assertEqual(find.call_count, 1)  # copilot got its id from --session-id at launch
        self.assertEqual(rt["terminals"]["w"]["session_id"], "ses_1")

    def test_generic_pm_is_refused(self):
        self.init()
        with self.assertRaisesRegex(config.OrgError, "cannot reopen"):
            runtime.register_pm(self.project, provider="generic")


class SkillsTest(Fixture):
    def test_opencode_and_copilot_read_shared_skill_dirs(self):
        home = self.root / "home"
        for d in (".agents/skills/shared", ".copilot/skills/cop", ".config/opencode/skills/oc"):
            (home / d).mkdir(parents=True)
            (home / d / "SKILL.md").write_text(f"---\nname: {Path(d).name}\ndescription: d\n---\n", encoding="utf-8")
        names = lambda p: sorted(s["name"] for s in skills.discover_skills(p, home=home))
        self.assertEqual(names("copilot"), ["cop", "shared"])
        self.assertEqual(names("opencode"), ["oc", "shared"])
        self.assertEqual(skills.discover_skills("generic", home=home), [])
