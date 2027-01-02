"""The shell installer under an isolated home with no external clients or downloads."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

from core import __version__, data, files, tools
from tests import corekit

INSTALL = corekit.ROOT / "install.sh"


@pytest.fixture
def install(tmp_path):
    home = tmp_path / "test home"
    bin_dir = home / "bin"
    bin_dir.mkdir(parents=True)
    plugin = home / "plugin"
    (plugin / "scripts").mkdir(parents=True)
    launcher = plugin / "scripts/run-mcp.sh"
    launcher.touch()
    config = str(home / "plugin data")
    codex = [{"name": "oc-mcp", "enabled": True, "transport": {
        "command": "bash", "args": [str(launcher)], "env": {
            "PLUGIN_ROOT": str(plugin), "PLUGIN_DATA": config, "OPENCLIPS_PLUGIN_DATA": config}}}]
    claude = [{"id": "openclips@openclips", "enabled": True, "installPath": str(plugin),
               "mcpServers": {"oc-mcp": {"command": "bash", "args": ["${CLAUDE_PLUGIN_ROOT}/scripts/run-mcp.sh"]}}}]
    client = r"""
test -f "$HOME/runtime-ready" || exit 15
test -z "${API_KEY:-}${OPENCLIPS_API_KEY:-}" || exit 16
if read -r line; then exit 17; fi
echo "$*" >> "$HOME/${0##*/}.log"
case "$*" in
  'plugin list') exit 0 ;;
  'plugin list --json') echo "$CLAUDE_LIST" ;;
  'plugin install --marketplace '*)
    touch "$HOME/started-claude"
    other=codex ;;
  'plugin marketplace add --help') echo '--json' ;;
  'plugin marketplace add '*)
    touch "$HOME/started-codex"
    printf '{"marketplaceName":"openclips","alreadyAdded":%s}\n' "$REPEAT"
    other=claude ;;
  'plugin marketplace upgrade openclips') test "$FAIL" != upgrade ;;
  'plugin add openclips@openclips') test "$FAIL" != codex ;;
  'mcp list --json') echo "$CODEX_LIST" ;;
  'auth status --json'|'login status')
    echo "private-stderr@example.invalid" >&2
    if test "$1" = auth; then mode="$CLAUDE_AUTH"; else mode="$CODEX_AUTH"; fi
    case "$mode" in
      timeout) exec sleep 20 ;;
      unavailable) exit 127 ;;
      error) echo 'personal-canary'; exit 1 ;;
      malformed)
        echo '{"loggedIn":"false","token":"personal-canary"}' ;;
      signed-in)
        if test "$1" = auth; then
          echo '{"loggedIn":true,"email":"private@example.invalid","token":"personal-canary"}'
        else
          echo 'Logged in using an API key - personal-canary' >&2
        fi ;;
      signed-out)
        if test "$1" = auth; then
          echo '{"loggedIn":false,"email":"private@example.invalid"}'
        else
          echo 'Not logged in' >&2
        fi
        exit 1 ;;
    esac ;;
  *) exit 18 ;;
esac
if test -n "${other:-}" && test "$TARGET" = all; then
    # A serial installer cannot pass this barrier. No wall-time benchmark needed.
    count=0
    while ! test -f "$HOME/started-$other"; do
        count=$((count + 1))
        test "$count" -lt 150 || exit 19
        sleep .02
    done
fi
"""
    scripts = {
        "uv": 'if [ "$1" = venv ]; then mkdir -p "$5/bin"; ln -sf "$HOME/bin/python-stub" "$5/bin/python"; '
              'printf \'#!/bin/sh\\necho "ran: $*"\\n\' > "$5/bin/openclips"; chmod +x "$5/bin/openclips"; fi',
        "python-stub": r"""
case "$*" in
  *"demos/first-video.json"*) exit 0 ;;
  "-I - $HOME/.local/share/openclips")
    test -z "${API_KEY:-}${OPENCLIPS_API_KEY:-}" || exit 23
    touch "$HOME/demo-ran" ;;
  *"print(core.__version__)"*)
    test "$FAIL" != runtime
    touch "$HOME/runtime-ready"
    echo "$OC_TEST_VERSION" ;;
  *) exec "$TEST_PYTHON" "$@" ;;
esac
""",
        "npx": 'echo "$*" >> "$HOME/npx.calls"; case "$*" in *"browser ensure") test "$FAIL" != browser ;; esac', "ffmpeg": "exit 0", "ffprobe": "exit 0",
        "codex": client, "claude": client,
    }
    for name, body in scripts.items():
        path = bin_dir / name
        path.write_text("#!/bin/sh\nset -eu\n" + body + "\n")
        path.chmod(0o700)

    def run(*args, fail="", existing=False, target="all", auth="signed-out", codex_auth=None):
        env = {"HOME": str(home), "PATH": f"{bin_dir}:/usr/bin:/bin",
               "TEST_PYTHON": sys.executable, "OC_TEST_VERSION": __version__, "FAIL": fail, "REPEAT": json.dumps(existing),
               "CLAUDE_AUTH": auth, "CODEX_AUTH": codex_auth or auth, "TARGET": target,
               "OPENCLIPS_NONINTERACTIVE": "1", "OPENCLIPS_NO_PATH_AUGMENT": "1",
               "OPENCLIPS_API_KEY": "dummy-inherited",
               "CLAUDE_LIST": json.dumps([{**claude[0], "enabled": False}] if fail == "claude" else claude),
               "CODEX_LIST": json.dumps([] if fail == "server" else codex)}
        return subprocess.run(["bash", str(INSTALL), "--client", target, *args], env=env,
                              input="piped installer data\n", text=True, capture_output=True, timeout=12)

    return home, run


def test_fresh_parallel_registration_and_explicit_repair(install):
    home, run = install
    fresh = run()
    assert fresh.returncode == 0, fresh.stderr
    assert "dummy-inherited" not in fresh.stdout + fresh.stderr
    assert "oc-mcp registered" in fresh.stdout and "Sign-in" in fresh.stdout
    assert "Verified demo MP4" not in fresh.stdout
    assert not (home / ".local/share/openclips/demos").exists()
    assert "login status" not in (home / "codex.log").read_text()
    assert "auth status" not in (home / "claude.log").read_text()
    log = home / "codex.log"
    assert "marketplace upgrade" not in log.read_text()
    assert run(existing=True).returncode == 0
    assert log.read_text().count("marketplace upgrade openclips") == 1
    assert run("--source", str(home / "plugin"), existing=True).returncode == 0
    assert log.read_text().count("marketplace upgrade openclips") == 1


@pytest.mark.parametrize("failure", ["runtime", "codex", "claude", "server", "upgrade"])
def test_failed_setup_never_reports_combined_success(install, failure):
    home, run = install
    result = run(fail=failure, existing=failure == "upgrade")
    assert result.returncode != 0 and "OpenClips runtime installed." not in result.stdout
    if failure == "runtime":
        assert not any(home.glob("*.log"))
    else:
        successful = "codex" if failure == "claude" else "claude"
        assert "plugin setup failed" in result.stderr
        assert "list --json" in (home / f"{successful}.log").read_text()


def command_in(output: str) -> str:
    return next(line.strip() for line in output.splitlines() if "/openclips " in line and not line.lstrip().startswith(("MCP", "Runtime")))


@pytest.mark.parametrize("target", ["none", "claude"])
def test_the_last_lines_hold_one_command_that_works_as_it_is_pasted(install, target):
    home, run = install
    command = command_in(run(target=target).stdout)
    done = subprocess.run(["bash", "-c", command], env={"HOME": str(home), "PATH": "/usr/bin:/bin"}, text=True, capture_output=True, timeout=10)
    assert command.startswith("~/.local/bin/openclips ") and done.stdout == "ran: --help\n", done.stderr
    assert "~/.local/bin/openclips edit-video-file" in (corekit.ROOT / "README.md").read_text().split("## Quick start")[1], "the README names the same place"


def test_a_command_of_another_installation_is_left_alone(install):
    home, run = install
    other = home / ".local/bin/openclips"
    other.parent.mkdir(parents=True)
    other.write_text("#!/bin/sh\necho mine\n")
    command = command_in(run(target="none").stdout)
    assert other.read_text() == "#!/bin/sh\necho mine\n" and "openclips/venv/bin/openclips" in command
    done = subprocess.run(["bash", "-c", command], env={"HOME": str(home), "PATH": "/usr/bin:/bin"}, text=True, capture_output=True, timeout=10)
    assert done.stdout == "ran: --help\n", done.stderr


def test_the_browser_that_draws_films_is_fetched_and_a_closed_network_fails_nothing(install):
    home, run = install
    fine = run(target="none")
    assert fine.returncode == 0 and "[OK] Browser" in fine.stdout and "browser ensure" in (home / "npx.calls").read_text()
    closed = run(target="none", fail="browser")
    assert closed.returncode == 0 and "[WARN]" in closed.stdout and "browser ensure`" in closed.stdout and "OpenClips runtime installed." in closed.stdout


def test_demo_is_explicit_and_dry_run_has_no_side_effects(install):
    home, run = install
    result = run("--demo", "--dry-run")
    assert result.returncode == 0 and "demo MP4 for $0.00" in result.stdout
    assert not (home / ".local").exists() and not any(home.glob("*.log"))


@pytest.mark.parametrize("auth", ["signed-in", "signed-out", "malformed", "unavailable", "error", "timeout"])
def test_demo_reports_only_local_sign_in_and_never_requires_it(install, auth):
    home, run = install
    result = run("--demo", auth=auth)
    assert result.returncode == 0 and (home / "demo-ran").is_file()
    assert (home / "codex.log").read_text().splitlines()[-2:] == ["mcp list --json", "login status"]
    assert (home / "claude.log").read_text().splitlines()[-2:] == ["plugin list --json", "auth status --json"]
    output = result.stdout + result.stderr
    assert not any(secret in output for secret in ("example.invalid", "personal-canary", "loggedIn", "dummy-inherited"))
    assert "does not verify a live connection" in output and "OpenClips context" in output
    assert "optional and unused" in output and "Paid access is unverified" in output
    if auth == "signed-in":
        assert output.count("reports signed in.") == 2
    elif auth == "signed-out":
        assert output.count("reports signed out.") == 2
        assert "run `claude auth login`" in output and "run `codex login`" in output
    else:
        assert output.count("sign-in unknown") == 2 and "reports signed" not in output


def test_demo_keeps_the_two_client_states_separate(install):
    _, run = install
    result = run("--demo", auth="signed-in", codex_auth="signed-out")
    assert result.returncode == 0 and "Claude Code reports signed in." in result.stdout
    assert "Codex CLI reports signed out." in result.stdout and "run `codex login`" in result.stdout
    assert "claude auth login" not in result.stdout
    assert "media key is configured" in result.stdout


@pytest.mark.parametrize("target", ["none", "claude", "codex"])
def test_demo_contacts_only_registered_clients(install, target):
    home, run = install
    result = run("--demo", target=target)
    assert result.returncode == 0 and (home / "demo-ran").is_file()
    assert "optional and unused" in result.stdout
    for client in ("claude", "codex"):
        assert (home / f"{client}.log").exists() is (client == target)
    assert result.stdout.count("reports signed out.") == int(target != "none")


def test_installer_demo_is_a_local_story_with_no_paid_rows_or_uploads(tmp_path, only_keys):
    only_keys({})
    demo = json.loads((data.packs_dir() / "demos/first-video.json").read_text())
    ws = corekit.stage(tmp_path / "demo")
    ctx = tools.call(ws, "context", {"include_catalog": False, "include_memory": False})
    assert ctx["ok"] and not any(p["configured_keys"] for p in ctx["providers"].values())
    account = tools.call(ws, "account", {"action": "create", "name": "First video", "language": "en"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": account, "pack": demo["pack"]})["board"]["id"]
    plan = {**demo["plan"], "board": board}
    out = tools.call(ws, "plan", {"action": "check", "account": account, "plan": plan, "dry_run": True})
    assert out["ok"], out["errors"]
    assert not any(out["estimate"][key] for key in ("rows", "leaves", "total_usd", "to_pay_usd"))
    assert not files.run_ids(ws.for_account(account)) and not ws.host.waiting
    opening, proof, close = plan["edit"]["beats"]
    assert opening["start"] == 0 and opening["end"] == proof["start"]
    assert proof["end"] == close["start"] and close["end"] == 9
    assert proof["widget_vars"]["before_value"] == opening["widget_vars"]["words"][0]["text"]
    assert proof["widget_vars"]["after_value"] != proof["widget_vars"]["before_value"]
    assert close["widget_vars"]["subline"] == "github.com/openclips/skills"
