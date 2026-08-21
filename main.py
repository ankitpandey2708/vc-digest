# CLI entry point. Subcommands are generated from sections.toml: adding a
# report type there adds a command here.

import argparse
import asyncio
import logging
import re
from time import perf_counter

from pipeline import REPORT_TYPES, generate_report


def main():
    parser = argparse.ArgumentParser(
        prog="vc-digest",
        description="Generate VC-style company profiles and macro industry reports.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("-o", "--output", help="Output markdown file path")
    common.add_argument("-q", "--quiet", action="store_true", help="Suppress info logging")
    common.add_argument("--fresh", action="store_true",
                        help="Ignore cached search/scrape results and redo research")

    for type_key, spec in REPORT_TYPES.items():
        sub = subparsers.add_parser(type_key, parents=[common],
                                    help=f"Generate a {spec['title'].lower()}")
        sub.add_argument("name", help=f"Subject of the {spec['title'].lower()}")

    args = parser.parse_args()

    logging.basicConfig(
        level=logging.WARNING if args.quiet else logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s",
    )

    slug = re.sub(r"[^a-z0-9]+", "_", args.name.lower()).strip("_")
    start = perf_counter()
    report = asyncio.run(generate_report(args.command, args.name, slug, fresh=args.fresh))

    output_path = args.output or f"{args.command}_report_{slug}.md"
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(report)
    print(f"\nDone in {perf_counter() - start:.1f}s. Report saved to {output_path}")


if __name__ == "__main__":
    main()
