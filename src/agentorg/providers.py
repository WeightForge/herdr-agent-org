"""Everything that differs between agent CLIs (harnesses), in one table.

Adding a harness is one entry here plus a test; check every value against the CLI's own --help and a live run.
Keys (None or missing = the CLI has no such feature):
  command      default executable
  home         default account dir under ~; account_env points the CLI at another one (a profile's config_dir)
  secret_env   variables removed when a profile names its own account dir, since they would override it
  flags        always passed; full: flags for full autonomy; model / effort / native_profile: argv with {v} for the value
  prompt       flags before the launch prompt ([] = positional)
  new_session  flag that sets the id of a new conversation (agentorg picks a uuid, so no discovery is needed)
  create_session  subcommand that prints a new conversation id; the launch then opens it with `resume`
  resume_sub   subcommand that comes first on a resume; resume: argv to reopen id {id}; resume_last: reopen the cwd's latest
  trust        (text of its folder-trust prompt, keys that accept it, text of its ready composer)
  pm_env       variables that show agentorg runs inside this CLI; pm_session_env holds the conversation id
  skills       user skill dirs; "@" is the account dir, "~" the user's home
  discover     True: the session id is found on disk/CLI after launch (see runtime.find_session)
  serial_ready text that shows a launched agent is up; team up waits for it before launching the next agent
"""
from __future__ import annotations

ADAPTERS = {
    "claude": {
        "command": "claude", "home": ".claude", "account_env": "CLAUDE_CONFIG_DIR",
        "secret_env": ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_OAUTH_TOKEN"),
        "flags": [], "full": ["--dangerously-skip-permissions"], "model": ["--model", "{v}"], "effort": ["--effort", "{v}"],
        "prompt": [], "new_session": "--session-id", "resume": ["--resume", "{id}"], "resume_last": ["--continue"],
        "trust": ("Yes, I trust this folder", ["down", "enter"], "bypass permissions"),  # "No, exit" is preselected
        "pm_env": ("CLAUDECODE", "CLAUDE_CODE_SESSION_ID"), "pm_session_env": "CLAUDE_CODE_SESSION_ID",
        "skills": ("@/skills",),
    },
    "codex": {
        "command": "codex", "home": ".codex", "account_env": "CODEX_HOME", "secret_env": ("OPENAI_API_KEY", "CODEX_ACCESS_TOKEN"),
        # --no-daemon: hc --skill, else commands run outside hc. No update check: on resume it is a menu that stalls an
        # unattended agent (live). No paste burst: hc send types fast, Codex took it for a paste and kept Enter as a
        # newline, so a dispatch sat unsent (live).
        "flags": ["--no-daemon", "-c", "check_for_update_on_startup=false", "-c", "disable_paste_burst=true"],
        "full": ["--dangerously-bypass-approvals-and-sandbox"], "model": ["-m", "{v}"], "effort": ["-c", "model_reasoning_effort={v}"],
        "native_profile": ["--profile", "{v}"],
        "prompt": [], "resume_sub": "resume", "resume": ["{id}"], "resume_last": ["--last"],
        "trust": ("Trust this folder?", ["enter"], "Ask Codex to do anything"),  # 1. Trust and continue is preselected
        "pm_env": ("CODEX_THREAD_ID", "CODEX_HOME"), "pm_session_env": "CODEX_THREAD_ID",
        "skills": ("@/skills", "~/.agents/skills"), "discover": True,
    },
    "antigravity": {
        "command": "agy", "full": ["--dangerously-skip-permissions"], "model": ["--model", "{v}"], "effort": ["--effort", "{v}"],
        "prompt": ["-i"],  # agy rejects a positional prompt; -i starts an interactive session with it
        "resume": ["--conversation", "{id}"], "resume_last": ["--continue"],
        "trust": ("Do you trust the contents of this project?", ["enter"], "? for shortcuts"),  # Yes is preselected
        "skills": ("~/.gemini/config/skills",), "discover": True,
    },
    "opencode": {
        # opencode 1.19 --help. No effort: the TUI has no --variant (only `opencode run` does).
        "command": "opencode", "full": ["--auto"], "model": ["--model", "{v}"], "prompt": ["--prompt"],
        "resume": ["--session", "{id}"], "resume_last": ["--continue"],
        "pm_env": ("OPENCODE",), "skills": ("~/.config/opencode/skills", "~/.claude/skills", "~/.agents/skills"),
        "discover": True,
        # All OpenCode sessions share one SQLite db: a second agent started while the first was starting exited with
        # "database is locked" (live), so team up waits for this footer text before the next launch.
        "serial_ready": "OpenCode",
    },
    "copilot": {
        # GitHub Copilot CLI 1.0 --help. Its own updater is off: an unattended agent must not change version mid-run.
        "command": "copilot", "home": ".copilot", "account_env": "COPILOT_HOME",
        "secret_env": ("COPILOT_GITHUB_TOKEN", "GH_TOKEN", "GITHUB_TOKEN"),
        "flags": ["--no-auto-update"], "full": ["--yolo"], "model": ["--model", "{v}"], "effort": ["--reasoning-effort", "{v}"],
        "prompt": ["-i"], "new_session": "--session-id", "resume": ["--resume", "{id}"], "resume_last": ["--continue"],
        "skills": ("@/skills", "~/.agents/skills"),
    },
    "cursor": {
        # Cursor CLI 2026.11 --help. Not verified live yet (needs a Cursor login). --trust skips its workspace-trust prompt.
        # `agent create-chat` prints a new chat id offline, so the role's id is known before launch, like --session-id.
        "command": "agent", "flags": ["--trust"], "full": ["--force"], "model": ["--model", "{v}"],
        "prompt": [], "create_session": ["create-chat"], "resume": ["--resume", "{id}"], "resume_last": ["--continue"],
        "skills": ("~/.cursor/skills", "~/.agents/skills"),
    },
    # Any other CLI: agentorg runs `COMMAND PROMPT` and nothing else (no autonomy, model, resume or trust handling).
    # Wrap a CLI that takes its prompt differently in a small script.
    "generic": {"prompt": []},
}

PROVIDERS = set(ADAPTERS)


def adapter(provider: str) -> dict:
    return ADAPTERS.get(provider) or ADAPTERS["generic"]


def default_command(provider: str) -> str | None:
    return adapter(provider).get("command")


def flags(provider: str, full: bool, model=None, effort=None, native_profile=None) -> list[str]:
    """CLI flags for a launch and for a resume: one place, so a vendor flag change cannot miss one path (it did once)."""
    a = adapter(provider)
    out = list(a.get("flags", []))
    if full:
        out += a.get("full", [])
    for key, value in (("native_profile", native_profile), ("model", model), ("effort", effort)):
        if value and a.get(key):
            out += [x.replace("{v}", value) for x in a[key]]
    return out


def launch_argv(provider: str, command: str, flag_list: list, prompt: str, session: str | None = None) -> list[str]:
    a = adapter(provider)
    new = [a["new_session"], session] if session and a.get("new_session") else []
    if session and a.get("create_session"):
        new = [x.replace("{id}", session) for x in a["resume"]]
    return [command, *flag_list, *new, *a.get("prompt", []), prompt]


def can_resume(provider: str) -> bool:
    return bool(adapter(provider).get("resume"))


def resume_argv(provider: str, command: str, flag_list: list, session: str, prompt: str | None = None) -> list[str]:
    """Reopen a conversation: an id, or "last" (most recent in the cwd) when none was recorded."""
    a = adapter(provider)
    tail = a["resume_last"] if session == "last" else [x.replace("{id}", session) for x in a["resume"]]
    sub = [a["resume_sub"]] if a.get("resume_sub") else []
    return [command, *sub, *flag_list, *tail, *((a.get("prompt", []) + [prompt]) if prompt else [])]


def account_env(provider: str, env: dict, config_dir: str | None) -> dict:
    """The environment for one profile: its own account dir, and no variable that would override it."""
    a, env = adapter(provider), dict(env)
    key = a.get("account_env")
    if not key:
        return env
    if config_dir:
        for secret in a.get("secret_env", ()):
            env.pop(secret, None)
        env[key] = config_dir
    else:
        env.pop(key, None)
    return env


def detect_pm(env) -> str | None:
    """The CLI this process runs inside, from variables only that CLI sets."""
    return next((p for p, a in ADAPTERS.items() if any(env.get(k) for k in a.get("pm_env", ()))), None)
