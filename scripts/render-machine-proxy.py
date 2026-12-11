#!/usr/bin/env python3
import argparse
from ipaddress import IPv4Network
from pathlib import Path


def source(value: str) -> IPv4Network:
    try:
        network = IPv4Network(value, strict=True)
    except ValueError as error:
        raise argparse.ArgumentTypeError("Use an IPv4 CIDR or exact source IP.") from error
    if network.prefixlen == 0:
        raise argparse.ArgumentTypeError("Use a bounded source network or exact IP.")
    return network


def main() -> None:
    parser = argparse.ArgumentParser(description="Render the separate AgentCore machine ingress.")
    parser.add_argument("output", type=Path)
    parser.add_argument("--source", type=source, action="append", required=True)
    args = parser.parse_args()
    template = Path(__file__).resolve().parents[1] / "infra" / "nginx-machine.conf.template"
    rules = "\n    ".join(f"allow {net};" for net in sorted(set(args.source)))
    args.output.write_text(
        template.read_text(encoding="utf-8").replace("@ALLOW_DIRECTIVES@", rules),
        encoding="utf-8",
        newline="\n",
    )


if __name__ == "__main__":
    main()
