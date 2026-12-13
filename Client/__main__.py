import argparse

from Client import __version__


def main() -> int:

    parser = argparse.ArgumentParser(
        prog="VCCChat Client",
        description="VCCChat Python reference client"
    )

    parser.add_argument(
        "--version",
        action="version",
        version=f"VCCChat Client {__version__}"
    )

    parser.parse_args()

    parser.print_help()

    return 0


if __name__ == "__main__":

    raise SystemExit(main())
