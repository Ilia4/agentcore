#!/usr/bin/env python3
import argparse
from ipaddress import IPv4Address
from pathlib import Path

PUBLIC_RULES = """proxy_set_header Authorization "";

    location ~ ^/(health|api/v1/(agents|events|connector/releases|ai/(bridges|jobs)))(/|$) {
        return 404;
    }"""


def main() -> None:
    parser = argparse.ArgumentParser(description="Render the temporary AgentCore proxy.")
    parser.add_argument("operator_ip", nargs="?", type=IPv4Address)
    parser.add_argument("output", type=Path)
    parser.add_argument("--public", action="store_true", help="Use browser sessions from any IP.")
    args = parser.parse_args()
    if args.public == (args.operator_ip is not None):
        parser.error("Choose either an operator IPv4 or --public.")
    rules = PUBLIC_RULES if args.public else f"allow {args.operator_ip};\n    deny all;"
    template = Path(__file__).resolve().parents[1] / "infra" / "nginx-ip-pilot.conf.template"
    args.output.write_text(
        template.read_text(encoding="utf-8").replace("@WEB_ACCESS_RULES@", rules),
        encoding="utf-8",
        newline="\n",
    )


if __name__ == "__main__":
    main()
