# Auto-deploy — push to `main`, server pulls & restarts itself

No more RDP → `git pull` → restart. A supervisor on the VPS watches GitHub, and on
a new push it pulls, restarts the fleet, and puts each instance back exactly where
it was (running stays running, stopped stays stopped) — with a **health check +
automatic rollback** if the new code fails to come up.

## Pieces
| File | What it does |
|------|--------------|
| `supervisor.py` | Boot launcher + watcher. Launches `run_instances.py` (the fleet) and keeps it alive; polls git; on a new commit does the state-preserving redeploy, health-checks it, and rolls back on failure. Runs as a Scheduled Task. |
| `setup_autodeploy.ps1` | **Run once** on the VPS (elevated). Registers the supervisor as an *at-log-on* Scheduled Task (restart-on-failure). |
| `deploy_config.example.json` | Reference for `data/deploy_config.json` (per-server, gitignored). |

The **controls live in the Fleet Overview** (port 4999 — already open), under an
**Auto-Deploy** section: toggle auto-deploy / auto-resume, set the poll interval,
see each instance's running/paused snapshot, tail the deploy log, and **Deploy now**.
No extra port is opened.

## One-time server setup
```powershell
cd C:\path\to\t-bot
git pull                       # last manual pull — to receive these deploy/ files
.\deploy\setup_autodeploy.ps1  # self-elevates
```
Then confirm these **manual prerequisites** (cannot be scripted):
1. **VPS auto-logs-in** your user on boot (else the at-log-on task never fires after an unattended reboot).
2. Each account's **MT5 terminal auto-starts and is logged in** on log on (shortcut in `shell:startup`). The bot only *attaches* to running terminals.

After this: `git push` → within `poll_seconds` (default 60s) the server is on the new code, instances restored to their prior state.

## Health check + rollback
After a deploy relaunches the fleet, every instance must answer `/api/status`
within ~90s (that call imports `config` + the strategy, so a broken deploy fails
here). If any instance doesn't come up, the supervisor **rolls back to the previous
commit**, resumes, and then **holds** — it will not re-deploy that same bad commit;
it waits for a newer push (your fix). The failure is shown in the Overview's
Auto-Deploy section and in `deploy/deploy.log`.

## Day-to-day (Overview → Auto-Deploy)
- **Pause auto-deploy** (mid-work on a risky change): Auto-deploy → OFF.
- **Deploy without pushing** / force a restart: **Deploy now** (also overrides a held bad commit).
- **Don't auto-resume trading after a deploy**: Auto-resume → OFF; instances come back flat, press START yourself.
- **Logs**: `deploy/deploy.log` or the tail in the Overview section.

## Safety notes
- The supervisor **never trades**; it only (re)starts processes and calls the local dashboard API (`/api/status`, `/api/start`, `/api/pause`).
- `git pull` is `--ff-only` and **stash-wrapped**, so hand-edits to a tracked file on the server (e.g. `config.py`) survive; a stash-pop conflict is logged, not silently overwritten. Rollback is the same.
- `data/settings.json` (your live per-strategy knobs) and `instances.json` are gitignored, so a pull never touches them.
- A deploy hard-restarts the processes: during the ~10–30s restart any open positions sit **unmanaged** in MT5. Deploy when flat, or flip Auto-deploy OFF during a risky window. Demo only.
- Remove it all with: `Unregister-ScheduledTask -TaskName 'XAUBotSupervisor' -Confirm:$false`.

<!-- deploy-test 2026-12-11: first end-to-end auto-deploy + state-preserving resume verification (acc5 paused) -->

