import argparse
import json
import subprocess
import sys
import tempfile
import webbrowser
from pathlib import Path

from .core import ClaimRepoError, build, validate_pack
from .mcp_server import ClaimRepoMCP
from .view import render
from .writer import PackWriter, convert


def _person(args) -> dict:
    author = {"name": args.author, "email": args.author_email, "id": args.author_id}
    if not any(author.values()):
        # The email stays out unless it is given, because packs get shared.
        try: author["name"] = subprocess.run(["git", "-C", str(args.pack), "config", "user.name"], capture_output=True, text=True, check=False).stdout.strip()
        except OSError: pass
    if not any(author.values()): raise ClaimRepoError("say who you are with --author, --author-email or --author-id")
    return {"kind": "human", **{key: value for key, value in author.items() if value}}


def _write(args) -> dict:
    try: data = json.loads(sys.stdin.read() if args.json == "-" else args.json)
    except json.JSONDecodeError as exc: raise ClaimRepoError(f"not valid JSON: {exc}") from exc
    writer = PackWriter(args.pack, "confidential", allow_public=True, human=True)
    return writer.add(data, _person(args)) if args.command == "add" else writer.update(args.id, data, _person(args))


def _view(args) -> None:
    page = render(args.pack, args.audience)
    if args.output: args.output.write_text(page, encoding="utf-8")
    else:
        # mkstemp keeps the file readable by this user only.
        fd, name = tempfile.mkstemp(prefix="claimrepo-", suffix=".html")
        with open(fd, "w", encoding="utf-8") as handle: handle.write(page)
        webbrowser.open(Path(name).as_uri())
    print(f"wrote {args.output or name} ({args.audience} view)")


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
    mcp.add_argument("--agent-id", help="name recorded on this agent's changes (default: what the client calls itself)")
    mcp.add_argument("--agent-model", help="model recorded on this agent's changes (default: what the agent reports)")
    for name, text in (("add", "add a record as a person"), ("update", "change a record as a person")):
        write = sub.add_parser(name, help=text)
        write.add_argument("pack", type=Path)
        if name == "update": write.add_argument("id")
        write.add_argument("json", help="record or changes as JSON, or - to read standard input")
        write.add_argument("--author", help="your name (default: git user.name)")
        write.add_argument("--author-email")
        write.add_argument("--author-id")
    view = sub.add_parser("view", help="look through a pack in your browser")
    view.add_argument("pack", type=Path)
    view.add_argument("--audience", choices=["public", "private", "confidential"], default="private")
    view.add_argument("--output", type=Path, help="write the page here instead of opening it")
    sub.add_parser("convert", help="turn a JSON pack into Markdown files").add_argument("pack", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "validate":
            objects = validate_pack(args.pack)
            print(f"valid: {len(objects)} objects")
        elif args.command == "build":
            print(json.dumps(build(args.pack, args.output, args.audience), sort_keys=True))
        elif args.command == "view": _view(args)
        elif args.command == "convert":
            print(f"converted {convert(args.pack)} records to Markdown; review with git diff, then commit")
        elif args.command in {"add", "update"}:
            print(json.dumps(_write(args), indent=2, ensure_ascii=False))
        else:
            ClaimRepoMCP(args.pack, args.locations, args.default_audience, args.max_audience, tuple(args.allow_runner),
                         allow_write=args.allow_write or args.allow_public_write, allow_public_write=args.allow_public_write,
                         agent_id=args.agent_id, agent_model=args.agent_model).serve()
    except ClaimRepoError as exc:
        parser.exit(1, f"error: {exc}\n")


if __name__ == "__main__": main()
