#!/usr/bin/env python3
import argparse
import csv
import json
import os
import platform
import smtplib
import ssl
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple


DEFAULT_CONFIG = {
    "poll_interval_seconds": 300,
    "ping_timeout_ms": 1000,
    "state_file": "state.json",
    "state_write_on_change": False,
    "output": {
        "color": True,
        "show_timestamps": True,
        "show_headers": True,
    },
    "logging": {
        "enabled": False,
        "directory": "",
    },
    "email": {
        "enabled": False,
        "alerts_enabled": True,
        "status_enabled": False,
        "status_interval_minutes": 60,
        "smtp_host": "",
        "smtp_port": 587,
        "smtp_username": "",
        "smtp_password": "",
        "smtp_password_env": "",
        "use_tls": True,
        "use_ssl": False,
        "from_address": "",
        "to_addresses": [],
        "subject_prefix": "[Switch Monitor]",
    },
}


ANSI = {
    "red": "\x1b[31m",
    "green": "\x1b[32m",
    "yellow": "\x1b[33m",
    "gray": "\x1b[90m",
    "reset": "\x1b[0m",
    "bold": "\x1b[1m",
}

TIME_WIDTH = len("YYYY-MM-DD HH:MM:SS")

@dataclass
class SwitchConfig:
    name: str
    ip: str


@dataclass
class SwitchState:
    last_status: Optional[bool] = None
    last_change: Optional[datetime] = None
    last_checked: Optional[datetime] = None
    down_since: Optional[datetime] = None
    history: List[str] = field(default_factory=list)


def enable_ansi_on_windows() -> None:
    if platform.system().lower() != "windows":
        return
    try:
        import ctypes  # pylint: disable=import-outside-toplevel

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)
        mode = ctypes.c_ulong()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)) != 0:
            mode.value |= 0x0004
            kernel32.SetConsoleMode(handle, mode)
    except Exception:
        pass


def supports_color(enabled: bool) -> bool:
    if not enabled:
        return False
    if os.getenv("NO_COLOR"):
        return False
    if sys.stdout is None or not sys.stdout.isatty():
        return False
    return True


def colorize(text: str, color: str, use_color: bool) -> str:
    if not use_color:
        return text
    return f"{ANSI[color]}{text}{ANSI['reset']}"


def merge_dicts(defaults: dict, override: dict) -> dict:
    merged = {}
    for key, value in defaults.items():
        if key in override:
            if isinstance(value, dict) and isinstance(override[key], dict):
                merged[key] = merge_dicts(value, override[key])
            else:
                merged[key] = override[key]
        else:
            merged[key] = value
    for key, value in override.items():
        if key not in merged:
            merged[key] = value
    return merged


def load_config(path: str) -> Tuple[dict, str]:
    with open(path, "r", encoding="utf-8") as handle:
        raw = json.load(handle)
    config = merge_dicts(DEFAULT_CONFIG, raw)
    validate_config(config)
    config_dir = os.path.dirname(os.path.abspath(path))
    return config, config_dir


def validate_config(config: dict) -> None:
    switches_file = config.get("switches_file", "")
    if switches_file not in ("", None) and not isinstance(switches_file, str):
        raise ValueError("'switches_file' must be a string.")
    switches_file = (switches_file or "").strip()
    if "switches" in config and not isinstance(config["switches"], list):
        raise ValueError("'switches' must be a list if provided.")
    if not switches_file and "switches" not in config:
        raise ValueError("Config must include 'switches' or 'switches_file'.")
    state_file = config.get("state_file", "")
    if state_file not in ("", None) and not isinstance(state_file, str):
        raise ValueError("'state_file' must be a string.")
    state_write_on_change = config.get("state_write_on_change", False)
    if not isinstance(state_write_on_change, bool):
        raise ValueError("'state_write_on_change' must be a boolean.")
    logging_cfg = config.get("logging", {})
    if not isinstance(logging_cfg, dict):
        raise ValueError("'logging' must be a dict if provided.")
    if "enabled" in logging_cfg and not isinstance(logging_cfg.get("enabled"), bool):
        raise ValueError("'logging.enabled' must be a boolean.")
    if "directory" in logging_cfg and not isinstance(logging_cfg.get("directory"), str):
        raise ValueError("'logging.directory' must be a string.")
    if config["poll_interval_seconds"] <= 0:
        raise ValueError("'poll_interval_seconds' must be > 0.")
    if config["ping_timeout_ms"] <= 0:
        raise ValueError("'ping_timeout_ms' must be > 0.")
    if not isinstance(config.get("output", {}), dict):
        raise ValueError("'output' must be a dict if provided.")
    output_cfg = config.get("output", {})
    if "show_headers" in output_cfg and not isinstance(
        output_cfg.get("show_headers"), bool
    ):
        raise ValueError("'output.show_headers' must be a boolean.")

    email = config.get("email", {})
    if not isinstance(email, dict):
        raise ValueError("'email' must be a dict if provided.")
    if not isinstance(email.get("to_addresses", []), list):
        raise ValueError("'email.to_addresses' must be a list.")


def read_switches_csv(path: str) -> List[SwitchConfig]:
    with open(path, "r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError("Switches CSV must have headers.")
        normalized = {name.lower(): name for name in reader.fieldnames}
        name_key = normalized.get("name")
        ip_key = normalized.get("ip")
        if not name_key or not ip_key:
            raise ValueError("Switches CSV must include 'name' and 'ip' headers.")

        switches: List[SwitchConfig] = []
        for row in reader:
            name = (row.get(name_key) or "").strip()
            ip = (row.get(ip_key) or "").strip()
            if not name and not ip:
                continue
            if not name or not ip:
                raise ValueError("Each CSV row must include both name and ip.")
            switches.append(SwitchConfig(name=name, ip=ip))
    if not switches:
        raise ValueError("No switches found in switches CSV.")
    return switches


def parse_switches(config: dict, config_dir: str) -> List[SwitchConfig]:
    switches_file = (config.get("switches_file") or "").strip()
    if switches_file:
        path = switches_file
        if not os.path.isabs(path):
            path = os.path.join(config_dir, path)
        return read_switches_csv(path)

    switches = []
    for entry in config["switches"]:
        if "name" not in entry or "ip" not in entry:
            raise ValueError("Each switch must include 'name' and 'ip'.")
        switches.append(SwitchConfig(name=entry["name"], ip=entry["ip"]))
    if not switches:
        raise ValueError("No switches found in config.")
    return switches


def parse_dt(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def load_state(path: str) -> Dict[str, SwitchState]:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            raw = json.load(handle)
    except FileNotFoundError:
        return {}
    if not isinstance(raw, dict):
        return {}

    states: Dict[str, SwitchState] = {}
    for name, entry in raw.items():
        if not isinstance(entry, dict):
            continue
        state = SwitchState(
            last_status=entry.get("last_status"),
            last_change=parse_dt(entry.get("last_change")),
            last_checked=parse_dt(entry.get("last_checked")),
            down_since=parse_dt(entry.get("down_since")),
        )
        states[name] = state
    return states


def save_state(path: str, states: Dict[str, SwitchState]) -> None:
    payload = {}
    for name, state in states.items():
        payload[name] = {
            "last_status": state.last_status,
            "last_change": state.last_change.isoformat() if state.last_change else None,
            "last_checked": state.last_checked.isoformat()
            if state.last_checked
            else None,
            "down_since": state.down_since.isoformat() if state.down_since else None,
        }
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)


def ping_host(ip: str, timeout_ms: int) -> bool:
    system = platform.system().lower()
    if system == "windows":
        cmd = ["ping", "-n", "1", "-w", str(timeout_ms), ip]
    else:
        timeout_s = max(1, int(timeout_ms / 1000))
        cmd = ["ping", "-c", "1", "-W", str(timeout_s), ip]
    result = subprocess.run(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    return result.returncode == 0


def format_timestamp(ts: Optional[datetime]) -> str:
    if not ts:
        return "n/a"
    return ts.strftime("%Y-%m-%d %H:%M:%S")


def format_time_only(ts: Optional[datetime]) -> str:
    if not ts:
        return "n/a"
    return ts.strftime("%H:%M:%S")


def format_next_poll_line(next_poll_at: datetime, use_color: bool) -> str:
    line = f"Next poll at {format_time_only(next_poll_at)}"
    return colorize(line, "gray", use_color)


def format_status_line(
    switch: SwitchConfig,
    is_up: bool,
    state: SwitchState,
    widths: Tuple[int, int],
    use_color: bool,
    show_timestamps: bool,
) -> str:
    name_ip = f"{switch.name} ({switch.ip})"
    name_col = name_ip.ljust(widths[0])
    status_text = "UP" if is_up else "DOWN"
    status_padded = status_text.ljust(widths[1])
    color = "green" if is_up else "red"
    status_col = colorize(status_padded, color, use_color)
    parts = [name_col, status_col]
    if show_timestamps:
        parts.append(format_timestamp(state.last_checked).ljust(TIME_WIDTH))
        if state.last_change:
            parts.append(format_timestamp(state.last_change).ljust(TIME_WIDTH))
        else:
            parts.append("n/a".ljust(TIME_WIDTH))
    return " | ".join(parts)


def compute_column_widths(switches: List[SwitchConfig]) -> Tuple[int, int]:
    if not switches:
        return 0, 0
    name_width = max(
        len("Name (IP)"),
        max(len(f"{switch.name} ({switch.ip})") for switch in switches),
    )
    status_width = max(len("Status"), len("DOWN"))
    return name_width, status_width


def format_header_line(
    widths: Tuple[int, int],
    show_timestamps: bool,
) -> str:
    name_col = "Name (IP)".ljust(widths[0])
    status_col = "Status".ljust(widths[1])
    parts = [name_col, status_col]
    if show_timestamps:
        parts.extend(
            ["Checked".ljust(TIME_WIDTH), "Last Change".ljust(TIME_WIDTH)]
        )
    return " | ".join(parts)


def summarize(results: List[bool]) -> str:
    up_count = sum(1 for status in results if status)
    down_count = len(results) - up_count
    return f"{up_count} up, {down_count} down"


def build_status_report(
    switches: List[SwitchConfig],
    states: Dict[str, SwitchState],
) -> str:
    lines = [f"Status report at {format_timestamp(datetime.now())}"]
    for switch in switches:
        state = states.get(switch.name)
        if not state:
            status_text = "UNKNOWN"
        else:
            status_text = "UP" if state.last_status else "DOWN"
        change = format_timestamp(state.last_change) if state else "n/a"
        lines.append(f"- {switch.name} ({switch.ip}): {status_text} (last change: {change})")
    return "\n".join(lines)


def load_dotenv(path: str) -> Dict[str, str]:
    values: Dict[str, str] = {}
    try:
        with open(path, "r", encoding="utf-8") as handle:
            for raw_line in handle:
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key = key.strip()
                value = value.strip()
                if (
                    len(value) >= 2
                    and value[0] == value[-1]
                    and value[0] in ("'", '"')
                ):
                    value = value[1:-1]
                if key:
                    values[key] = value
    except FileNotFoundError:
        return values
    return values


def resolve_email_password(email_cfg: dict, config_dir: str) -> str:
    password_env = email_cfg.get("smtp_password_env", "").strip()
    if password_env:
        env_value = os.getenv(password_env)
        if env_value:
            return env_value
        env_path = os.path.join(config_dir, ".env")
        env_values = load_dotenv(env_path)
        if password_env in env_values:
            return env_values[password_env]
    return email_cfg.get("smtp_password", "")


def send_email(subject: str, body: str, email_cfg: dict, config_dir: str) -> None:
    if not email_cfg.get("enabled", False):
        return
    smtp_host = email_cfg.get("smtp_host", "")
    smtp_port = email_cfg.get("smtp_port", 587)
    from_address = email_cfg.get("from_address", "")
    to_addresses = email_cfg.get("to_addresses", [])
    if not smtp_host or not from_address or not to_addresses:
        return

    use_ssl = email_cfg.get("use_ssl", False)
    use_tls = email_cfg.get("use_tls", True)
    username = email_cfg.get("smtp_username", "")
    password = resolve_email_password(email_cfg, config_dir)
    if username and not password:
        if not email_cfg.get("_auth_warning_shown"):
            print(
                "Email config: smtp_username set but no SMTP password found "
                "(env or smtp_password). Emails will be skipped.",
                file=sys.stderr,
            )
            email_cfg["_auth_warning_shown"] = True
        return

    message = [
        f"From: {from_address}",
        f"To: {', '.join(to_addresses)}",
        f"Subject: {subject}",
        "",
        body,
    ]
    raw_message = "\n".join(message)

    if use_ssl:
        context = ssl.create_default_context()
        with smtplib.SMTP_SSL(smtp_host, smtp_port, context=context) as server:
            if username:
                server.login(username, password)
            server.sendmail(from_address, to_addresses, raw_message)
        return

    with smtplib.SMTP(smtp_host, smtp_port) as server:
        if use_tls:
            context = ssl.create_default_context()
            server.starttls(context=context)
        if username:
            server.login(username, password)
        server.sendmail(from_address, to_addresses, raw_message)


def setup_logging(config: dict, config_dir: str) -> Tuple[Optional[object], str]:
    logging_cfg = config.get("logging", {})
    if not logging_cfg.get("enabled", False):
        return None, ""
    directory = logging_cfg.get("directory", "")
    if not directory:
        directory = config_dir
    if not os.path.isabs(directory):
        directory = os.path.join(config_dir, directory)
    os.makedirs(directory, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"{timestamp}_switch_monitor.log"
    path = os.path.join(directory, filename)
    handle = open(path, "w", encoding="utf-8")
    return handle, path


def write_log(handle: Optional[object], lines: List[str]) -> None:
    if handle is None:
        return
    for line in lines:
        handle.write(line + "\n")
    handle.flush()


def run_monitor(config: dict, config_dir: str, run_once: bool, disable_color: bool) -> None:
    switches = parse_switches(config, config_dir)
    poll_interval = config["poll_interval_seconds"]
    ping_timeout = config["ping_timeout_ms"]
    state_file = (config.get("state_file") or "").strip()
    state_write_on_change = config.get("state_write_on_change", False)
    state_path = ""
    if state_file:
        state_path = state_file
        if not os.path.isabs(state_path):
            state_path = os.path.join(config_dir, state_path)

    output_cfg = config.get("output", {})
    show_timestamps = output_cfg.get("show_timestamps", True)
    show_headers = output_cfg.get("show_headers", True)
    enable_ansi_on_windows()
    use_color = supports_color(output_cfg.get("color", True) and not disable_color)

    email_cfg = config.get("email", {})
    status_email_interval = timedelta(
        minutes=max(0, int(email_cfg.get("status_interval_minutes", 0)))
    )
    last_status_email_at: Optional[datetime] = None

    states: Dict[str, SwitchState] = load_state(state_path) if state_path else {}
    state_warning_shown = False
    log_handle = None
    log_path = ""
    log_warning_shown = False
    widths = compute_column_widths(switches)

    try:
        try:
            log_handle, log_path = setup_logging(config, config_dir)
        except OSError:
            log_warning_shown = True
            print("Warning: unable to create log file.", file=sys.stderr)

        while True:
            now = datetime.now()
            results: List[bool] = []
            alerts: List[str] = []
            state_changed = False

            for switch in switches:
                is_up = ping_host(switch.ip, ping_timeout)
                results.append(is_up)
                state = states.get(switch.name)
                if not state:
                    state = SwitchState()
                    states[switch.name] = state
                    state_changed = True

                previous = state.last_status
                state.last_status = is_up
                state.last_checked = now

                if previous is None or previous != is_up:
                    state.last_change = now
                    if not is_up:
                        state.down_since = now
                    else:
                        state.down_since = None
                    state_changed = True

                    if previous is True and not is_up and email_cfg.get(
                        "alerts_enabled", True
                    ):
                        alerts.append(f"{switch.name} ({switch.ip}) is DOWN")

            header = format_timestamp(now) if show_timestamps else "Status"
            print(f"\n{header} | {summarize(results)}")
            log_lines = [f"{header} | {summarize(results)}"]
            if show_headers:
                header_line = format_header_line(widths, show_timestamps)
                print(header_line)
                log_lines.append(header_line)
            for switch in switches:
                state = states[switch.name]
                line = format_status_line(
                    switch,
                    state.last_status is True,
                    state,
                    widths,
                    use_color,
                    show_timestamps,
                )
                print(line)
                log_lines.append(
                    format_status_line(
                        switch,
                        state.last_status is True,
                        state,
                        widths,
                        False,
                        show_timestamps,
                    )
                )
            write_log(log_handle, log_lines)

            if email_cfg.get("enabled", False) and email_cfg.get(
                "alerts_enabled", True
            ):
                for alert in alerts:
                    subject = (
                        f"{email_cfg.get('subject_prefix', '[Switch Monitor]')} ALERT"
                    )
                    send_email(subject, alert, email_cfg, config_dir)

            if email_cfg.get("enabled", False) and email_cfg.get(
                "status_enabled", False
            ):
                email_now = datetime.now()
                should_send = False
                if last_status_email_at is None:
                    should_send = True
                elif status_email_interval.total_seconds() <= 0:
                    should_send = True
                elif email_now - last_status_email_at >= status_email_interval:
                    should_send = True

                if should_send:
                    subject = (
                        f"{email_cfg.get('subject_prefix', '[Switch Monitor]')} Status"
                    )
                    report = build_status_report(switches, states)
                    send_email(subject, report, email_cfg, config_dir)
                    last_status_email_at = email_now

            next_poll_at = None
            if not run_once:
                next_poll_at = now + timedelta(seconds=poll_interval)

            if state_path and (not state_write_on_change or state_changed):
                try:
                    save_state(state_path, states)
                except OSError:
                    if not state_warning_shown:
                        print(
                            f"Warning: unable to write state file at {state_path}",
                            file=sys.stderr,
                        )
                        state_warning_shown = True

            if run_once:
                break

            print(format_next_poll_line(next_poll_at, use_color))
            time.sleep(poll_interval)
    except KeyboardInterrupt:
        print("\nStopping monitor.")
        write_log(log_handle, [f"{format_timestamp(datetime.now())} | Shutdown"])
    finally:
        if log_handle is not None:
            try:
                log_handle.close()
            except OSError:
                if not log_warning_shown:
                    print(
                        f"Warning: unable to close log file at {log_path}",
                        file=sys.stderr,
                    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Monitor switches via ICMP ping.")
    parser.add_argument(
        "-c",
        "--config",
        default="config.json",
        help="Path to config JSON file",
    )
    parser.add_argument("--once", action="store_true", help="Run a single poll and exit")
    parser.add_argument(
        "--no-color", action="store_true", help="Disable colored output"
    )
    args = parser.parse_args()

    try:
        config, config_dir = load_config(args.config)
    except FileNotFoundError:
        print(f"Config not found: {args.config}")
        return 1
    except (ValueError, json.JSONDecodeError) as exc:
        print(f"Config error: {exc}")
        return 1

    run_monitor(config, config_dir, args.once, args.no_color)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
