# Switch Monitor

Lightweight Python monitor for local switches using ICMP ping. It prints a colored status table, tracks previous status in memory, and can send optional SMTP alerts or status emails.

## Quick start

1. Copy the sample config:

```powershell
Copy-Item config.sample.json config.json
Copy-Item switches.sample.csv switches.csv
Copy-Item .env.sample .env
```

2. Edit `switches.csv` with your switch names and IPs.
3. Run:

```powershell
python monitor.py
```

## Behavior

- Each poll pings all configured switches and prints `UP` or `DOWN`.
- Alerts are only sent when a switch changes from `UP` to `DOWN`.
- If a switch starts in a down state, no alert is sent until it comes up and then goes down again.
- Status emails (all switches) are optional and can be sent every N minutes.

## Configuration notes

- `poll_interval_seconds`: how often to poll (default 300).
- `ping_timeout_ms`: per-host ping timeout.
- `switches_file`: path to the CSV file that lists switches.
- `state_file`: path to a JSON file used to persist last-known switch states across restarts. Set to empty to disable.
- `state_write_on_change`: when true, only write the state file if a switch status changes or a new switch is seen.
- If `switches_file` is set, the JSON `switches` list is ignored. If it is not set, you can provide a `switches` list in `config.json`.
- `output.color`: enable/disable colored output.
- `output.show_headers`: print header row for the status table.
- `logging.enabled`: write a log file per run.
- `logging.directory`: directory for logs. A new file is created each start named `YYYYmmdd_HHMMSS_switch_monitor.log`.
- `email.enabled`: master toggle for SMTP.
- `email.alerts_enabled`: send alert emails on transitions to down.
- `email.status_enabled`: send periodic status email for all switches.
- `email.status_interval_minutes`: interval for status emails. Use `0` to send on every poll.
- `email.smtp_password_env`: if set, reads the SMTP password from this environment variable; if not found, reads from `.env` next to `config.json`, then falls back to `email.smtp_password`.

## CLI options

```text
--once       Run a single poll and exit
--no-color   Disable colored output
-c, --config Path to config JSON file
```

## Desktop GUI (PySide6)

The desktop UI runs in a single process and does not start a web server.

1. Install the dependency:

```powershell
pip install PySide6
```

2. Launch the GUI:

```powershell
python gui.py -c config.json
```

The GUI uses the same `config.json`, switch list, and state file as the CLI.
The CLI remains available via `python monitor.py`.
The GUI includes a Switches tab to edit the CSV list in a table view.

## Next steps (GUI)

Once the core monitoring is stable, the desktop UI can be extended with filters, grouping, and alert history.
