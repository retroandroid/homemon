import argparse
import json
import logging
import os
from pathlib import Path

import httpx

from homemon.agent.runner import run, validate_url


def main() -> None:
    parser = argparse.ArgumentParser(description="HomeMon read-only monitoring")
    parser.add_argument(
        "command",
        choices=[
            "dashboard",
            "web",
            "demo",
            "agent",
            "enroll-device",
            "revoke",
            "rotate",
            "alert",
            "collect",
            "smoke-test",
        ],
    )
    parser.add_argument(
        "--url", default=os.getenv("HOMEMON_URL", "http://localhost:8000")
    )
    parser.add_argument(
        "--token",
        default=os.getenv("HOMEMON_ADMIN_TOKEN", ""),
        help="Prefer environment variable to avoid process-list exposure",
    )
    parser.add_argument("--device-id", default=os.getenv("HOMEMON_DEVICE_ID", ""))
    parser.add_argument("--name", default="Linux host")
    parser.add_argument(
        "--interval", type=float, default=float(os.getenv("HOMEMON_INTERVAL", "10"))
    )
    parser.add_argument(
        "--capacity",
        type=int,
        default=int(os.getenv("HOMEMON_BUFFER_CAPACITY", "1440")),
    )
    parser.add_argument(
        "--state",
        type=Path,
        default=Path(os.getenv("HOMEMON_STATE", "agent-buffer.db")),
    )
    parser.add_argument("--metric", default="cpu.utilization")
    parser.add_argument("--threshold", type=float, default=90)
    parser.add_argument("--stale-after", type=int, default=120)
    parser.add_argument("--bind", choices=["127.0.0.1", "0.0.0.0"], default="127.0.0.1")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if args.command in {"dashboard", "demo"}:
        from homemon.tui.app import Dashboard

        logging.getLogger("httpx").setLevel(logging.WARNING)
        Dashboard(args.url, args.token, args.command == "demo").run()
    elif args.command == "web":
        import uvicorn

        from homemon.web.app import create_app

        uvicorn.run(
            create_app(args.url, args.token),
            host=args.bind,
            port=8170,
            access_log=False,
        )
    elif args.command == "agent":
        token = os.environ.get("HOMEMON_DEVICE_TOKEN", "")
        if not token or not args.device_id:
            parser.error("HOMEMON_DEVICE_TOKEN and HOMEMON_DEVICE_ID are required")
        run(args.url, args.device_id, token, args.state, args.interval, args.capacity)
    elif args.command == "collect":
        from homemon.agent.collectors import LinuxCollector

        print(LinuxCollector().collect().model_dump_json(indent=2))
    else:
        validate_url(args.url)
        with httpx.Client(
            base_url=args.url,
            headers={"Authorization": f"Bearer {args.token}"},
            timeout=10,
        ) as client:
            if args.command == "enroll-device":
                response = client.post("/v1/devices", json={"name": args.name})
            elif args.command == "rotate":
                response = client.post(f"/v1/devices/{args.device_id}/rotate")
            elif args.command == "revoke":
                response = client.delete(f"/v1/devices/{args.device_id}")
            elif args.command == "alert":
                response = client.put(
                    f"/v1/devices/{args.device_id}/alert",
                    json={
                        "metric": args.metric,
                        "threshold": args.threshold,
                        "stale_after_s": args.stale_after,
                    },
                )
            else:
                response = client.get("/health/ready")
                response.raise_for_status()
                response = client.get("/v1/devices")
            response.raise_for_status()
            print(json.dumps(response.json(), indent=2))
