"""Run the mobile Web app locally or through an accountless Cloudflare tunnel."""
import argparse
import hashlib
import json
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.request import urlopen
from zoneinfo import ZoneInfo

REPO = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument("--cloudflared", default=shutil.which("cloudflared"), help="Path to official cloudflared binary")
    parser.add_argument("--port", type=int, default=8767)
    parser.add_argument("--local-only", action="store_true", help="Desktop/mobile viewport debugging without a tunnel")
    parser.add_argument("--workspace-root", type=Path, default=REPO / "data/human_workspaces/public_mobile")
    parser.add_argument("--operator", choices=["human_browser", "developer_automation"], default="human_browser")
    parser.add_argument("--model", default="gpt-6-luna")
    parser.add_argument("--key-file", type=Path, default=REPO / "credentials/.api_key_openai.txt")
    parser.add_argument('--finance-config', type=Path, help='Financial environment configuration passed to the workspace server')
    parser.add_argument('--finance-defaults', type=Path, default=REPO / 'environments/finance/workspace_defaults.json',
                        help='Default financial configurations for real and simulated time')
    parser.add_argument('--memory-mode', choices=['markdown', 'legacy'], default='markdown')
    args = parser.parse_args()
    root = REPO / args.workspace_root
    command = [sys.executable, str(REPO / "experiments/RQ2/run_human_workspace.py"),
               "--port", str(args.port), "--workspace-root", str(root),
               "--model", args.model, "--key-file", str(args.key_file), "--operator", args.operator,
               '--memory-mode', args.memory_mode, '--finance-defaults', str(args.finance_defaults.resolve())]
    if args.finance_config:
        command.extend(['--finance-config', str(args.finance_config.resolve())])
    if args.local_only:
        # Run the same app and data root, without requiring cloudflared.
        from os import execv
        execv(sys.executable, command)
    if not args.cloudflared:
        parser.error("Install cloudflared, or provide --cloudflared /path/to/cloudflared")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", args.port))
    binary = Path(args.cloudflared).resolve()
    stamp = datetime.now(ZoneInfo("America/Los_Angeles")).strftime("%Y_%m_%d_%H_%M_%S")
    runtime = root / "runtime" / stamp
    runtime.mkdir(parents=True, exist_ok=False)
    config = {"started_at": stamp, "timezone": "America/Los_Angeles", "access": "public_without_login",
              "workspace_root": str(root), "port": args.port, "model": args.model,
              "cloudflared_version": subprocess.check_output([str(binary), "--version"], text=True).strip(),
              "cloudflared_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(), "status": "starting"}

    def save():
        (runtime / "connection.json").write_text(json.dumps(config, indent=2) + "\n")

    save()
    children = []
    try:
        with (runtime / "tunnel.log").open("w") as tunnel_log, (runtime / "server.log").open("w") as server_log:
            tunnel = subprocess.Popen([str(binary), "tunnel", "--url", f"http://127.0.0.1:{args.port}",
                                       "--no-autoupdate", "--metrics", "127.0.0.1:0"],
                                      stdout=tunnel_log, stderr=subprocess.STDOUT)
            children.append(tunnel)
            config["tunnel_pid"] = tunnel.pid
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                if tunnel.poll() is not None:
                    raise RuntimeError(f"Tunnel exited; see {runtime / 'tunnel.log'}")
                match = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", (runtime / "tunnel.log").read_text())
                if match:
                    break
                time.sleep(.2)
            else:
                raise RuntimeError(f"Tunnel did not provide a URL; see {runtime / 'tunnel.log'}")
            config["public_url"] = match.group()
            command.extend(["--public-origin", match.group()])
            server = subprocess.Popen(command, stdout=server_log, stderr=subprocess.STDOUT)
            children.append(server)
            config["server_pid"] = server.pid
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                if server.poll() is not None:
                    raise RuntimeError(f"Server exited; see {runtime / 'server.log'}")
                try:
                    with urlopen(f"http://127.0.0.1:{args.port}/", timeout=1) as response:
                        if response.status == 200:
                            break
                except OSError:
                    time.sleep(.2)
            else:
                raise RuntimeError(f"Server did not become ready; see {runtime / 'server.log'}")
            config["status"] = "running"
            save()
            print(f"Public mobile workspace: {match.group()}", flush=True)
            print(f"Desktop debugging: http://127.0.0.1:{args.port}/", flush=True)
            print(f"Local runtime logs: {runtime}", flush=True)
            print("Access: public, no login. Keep this process and the computer running. Ctrl-C stops both services.", flush=True)
            while tunnel.poll() is None and server.poll() is None:
                time.sleep(1)
            raise RuntimeError(f"A service exited; see {runtime}")
    except KeyboardInterrupt:
        config["status"] = "stopped"
    except Exception as exc:
        config.update(status="failed", error=str(exc))
        raise
    finally:
        for child in reversed(children):
            if child.poll() is None:
                child.send_signal(signal.SIGINT)
                try:
                    child.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
        config["ended_at"] = datetime.now(ZoneInfo("America/Los_Angeles")).isoformat()
        save()


if __name__ == "__main__":
    main()
