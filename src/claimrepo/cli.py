import argparse
import json
import subprocess
import sys
import tempfile
import webbrowser
from pathlib import Path

from .core import ClaimRepoError, build, validate_pack
from .mcp_server import ClaimRepoMCP
from .suggestions import waiting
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


def _clean(text: str) -> str:
    """Suggestions are untrusted: keep them from moving the cursor or hiding text in the terminal."""
    return "".join(c if c.isprintable() or c == "\n" else f"\\u{ord(c):04x}" for c in text)


def _show(value) -> str:
    if value is None: return "(nothing)"
    text = value if isinstance(value, str) else ", ".join(value) if isinstance(value, list) and all(isinstance(v, str) for v in value) else json.dumps(value, ensure_ascii=False)
    # Indented, so text with line breaks cannot pass for part of the review itself.
    return _clean(text).replace("\n", "\n             ")


def _print_suggestion(item: dict, position: str) -> None:
    by = item["by"]
    print(f"\n{position}  {_clean(item['id'])}\n  from       {_show(' / '.join(str(by[key]) for key in ('id', 'name', 'model') if key in by))} ({by['kind']}), {item['suggested']}")
    print(f"  reason     {_show(item['reason'])}")
    if item["public"]: print(f"  PUBLIC     anyone may see the result: {_show(item['public'])}")
    for record in item["add"]:
        print(f"  add        {_show(record.get('id'))}")
        for key, value in record.items():
            if key != "id": print(f"    {_clean(key)}: {_show(value)}")
    if item.get("record"): print(f"  change     {_show(item['record'])}")
    for change in item["changes"]: print(f"    {_clean(change['field'])}\n      now    {_show(change['now'])}\n      new    {_show(change['new'])}")


def _review(args) -> None:
    items = waiting(args.pack, validate_pack(args.pack))
    if not items: return print("nothing is waiting for review")
    if not sys.stdin.isatty():
        for number, item in enumerate(items, 1): _print_suggestion(item, f"{number} of {len(items)}")
        return print(f"\nUse claimrepo accept {args.pack} ID or claimrepo reject {args.pack} ID.")
    person, writer = _person(args), PackWriter(args.pack, "confidential", allow_public=True, suggesting=True)
    for number, item in enumerate(items, 1):
        _print_suggestion(item, f"{number} of {len(items)}")
        answer = ""
        while answer not in ("a", "r", "s", "q"):
            try: answer = input("\n[a]ccept, [r]eject, [s]kip or [q]uit? ").strip().lower()[:1]
            except EOFError: answer = "q"
        if answer == "q": break
        try:
            if answer == "a": print("accepted: " + ", ".join(writer.accept(item["id"], person, item)))
            elif answer == "r":
                writer.reject(item["id"])
                print("rejected")
        except ClaimRepoError as exc: print(f"error: {exc}")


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
    mcp.add_argument("--allow-suggest", action="store_true", help="let agents suggest changes that wait for a person to accept")
    for name, text in (("review", "go through the changes agents suggested"), ("accept", "accept one suggested change"), ("reject", "delete one suggested change")):
        decide = sub.add_parser(name, help=text)
        decide.add_argument("pack", type=Path)
        if name != "review": decide.add_argument("id")
        if name != "reject":
            decide.add_argument("--author", help="your name (default: git user.name)")
            decide.add_argument("--author-email")
            decide.add_argument("--author-id")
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
            count = len(waiting(args.pack, objects))
            if count: print(f"{count} suggested change{'s' if count > 1 else ''} waiting: claimrepo review {args.pack}")
        elif args.command == "review": _review(args)
        elif args.command == "accept":
            print("accepted: " + ", ".join(PackWriter(args.pack, "confidential", allow_public=True, suggesting=True).accept(args.id, _person(args))))
        elif args.command == "reject":
            PackWriter(args.pack, "confidential", allow_public=True, suggesting=True).reject(args.id)
            print("rejected")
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
                         agent_id=args.agent_id, agent_model=args.agent_model, allow_suggest=args.allow_suggest).serve()
    except ClaimRepoError as exc:
        parser.exit(1, f"error: {exc}\n")


if __name__ == "__main__": main()
