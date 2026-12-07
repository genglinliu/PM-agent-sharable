"""Serve the persistent human-operated ARE workspace on loopback."""
import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / "src"), str(REPO)]

def main():
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--public-origin", help="Explicit public HTTPS tunnel origin; allows public access without login")
    parser.add_argument("--workspace-root", type=Path, help="Separate persistent workspace directory")
    parser.add_argument("--model", default="gpt-6-luna")
    parser.add_argument("--harness", choices=["prospective", "periodic"], default="prospective",
                        help="Task-driven execution (default), or the retained periodic baseline")
    parser.add_argument("--key-file", type=Path, default=REPO / "credentials/.api_key_openai.txt")
    parser.add_argument("--operator", choices=["human_browser", "developer_automation"], default="human_browser",
                        help="Label automated UI diagnostics distinctly from actual human use")
    parser.add_argument("--discovery-config", type=Path, help="Optional JSON overrides for the bounded follow-up policy")
    parser.add_argument("--resource-config", type=Path, help="Optional JSON workspace lifetime model/query/token limits")
    parser.add_argument('--finance-config', type=Path, help='Enable simulated financial accounts and the configured market feed')
    parser.add_argument('--finance-defaults', type=Path, help='JSON mapping time modes to default financial configuration paths; saved workspaces retain their configuration')
    parser.add_argument('--memory-mode', choices=['markdown', 'legacy'], help='Default: markdown for prospective; legacy for periodic')
    args = parser.parse_args()
    from prospective_control.human_workspace.server import WorkspaceManager, serve
    policy = json.loads(args.discovery_config.read_text()) if args.discovery_config else None
    resources = json.loads(args.resource_config.read_text()) if args.resource_config else None
    finance = json.loads(args.finance_config.read_text()) if args.finance_config else None
    finance_defaults = None
    if args.finance_defaults:
        paths = json.loads(args.finance_defaults.read_text())
        finance_defaults = {mode: json.loads((REPO / path).read_text()) for mode, path in paths.items()}
    memory_mode = args.memory_mode or ('markdown' if args.harness == 'prospective' else 'legacy')
    root = REPO / args.workspace_root if args.workspace_root is not None else None
    serve(WorkspaceManager(REPO, args.key_file, args.model, args.operator, args.harness, policy, resources,
                           workspace_root=root, finance_config=finance, memory_mode=memory_mode,
                           finance_defaults=finance_defaults), args.port, public_origin=args.public_origin)

if __name__ == "__main__":
    main()
