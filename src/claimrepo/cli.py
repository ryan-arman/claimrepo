import argparse
import json
from pathlib import Path

from .core import ClaimRepoError, build, validate_pack
from .mcp_server import ClaimRepoMCP


def main(argv=None):
    parser = argparse.ArgumentParser(prog="claimrepo")
    sub = parser.add_subparsers(dest="command", required=True)
    validate = sub.add_parser("validate")
    validate.add_argument("pack", type=Path)
    compile_cmd = sub.add_parser("build")
    compile_cmd.add_argument("pack", type=Path)
    compile_cmd.add_argument("--output", type=Path, required=True)
    compile_cmd.add_argument("--audience", choices=["public", "private", "confidential"], default="private")
    mcp = sub.add_parser("serve-mcp")
    mcp.add_argument("pack", type=Path)
    mcp.add_argument("--locations", type=Path)
    mcp.add_argument("--default-audience", choices=["public", "private", "confidential"], default="private")
    mcp.add_argument("--max-audience", choices=["public", "private", "confidential"], default="private")
    mcp.add_argument("--allow-runner", action="append", default=[])
    mcp.add_argument("--allow-write", action="store_true", help="let agents add and change private and confidential records")
    mcp.add_argument("--allow-public-write", action="store_true", help="also let agents add and change public records")
    args = parser.parse_args(argv)
    try:
        if args.command == "validate":
            objects = validate_pack(args.pack)
            print(f"valid: {len(objects)} objects")
        elif args.command == "build":
            print(json.dumps(build(args.pack, args.output, args.audience), sort_keys=True))
        else:
            ClaimRepoMCP(args.pack, args.locations, args.default_audience, args.max_audience, tuple(args.allow_runner),
                         allow_write=args.allow_write or args.allow_public_write, allow_public_write=args.allow_public_write).serve()
    except ClaimRepoError as exc:
        parser.exit(1, f"error: {exc}\n")


if __name__ == "__main__": main()
