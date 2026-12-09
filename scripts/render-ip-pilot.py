#!/usr/bin/env python3
import argparse
from ipaddress import IPv4Address
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description="Render the temporary AgentCore proxy.")
    parser.add_argument("operator_ip", type=IPv4Address)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    template = Path(__file__).resolve().parents[1] / "infra" / "nginx-ip-pilot.conf.template"
    args.output.write_text(
        template.read_text(encoding="utf-8").replace("@OPERATOR_IP@", str(args.operator_ip)),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
