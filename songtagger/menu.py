"""Interactive menu for song-tagger (the `song-tagger` command).

Run without arguments for a menu, or pass normal song-tagger arguments for
command-line mode:

    song-tagger
    song-tagger scan ~/Music
"""

import os
import sys

import time

from . import backup, config
from .cli import main as cli_main


def ask(prompt, default=""):
    suffix = f" [{default}]" if default else ""
    answer = input(f"{prompt}{suffix}: ").strip()
    return answer or default


def ask_path(prompt, default=""):
    """A path; quotes added by dragging a file into the terminal are removed."""
    value = ask(prompt, default)
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        value = value[1:-1]
    return value


def ask_yes(prompt, default=False):
    default_text = "Y/n" if default else "y/N"
    answer = input(f"{prompt} ({default_text}): ").strip().lower()
    if not answer:
        return default
    return answer in ("y", "yes")


def root_prompt():
    return ask_path("Music folder", os.path.expanduser("~/Music"))


def exclude_prompt():
    value = ask("Folders to exclude, separated by commas", "")
    return [item.strip() for item in value.split(",") if item.strip()]


def add_excludes(args, excludes):
    for folder in excludes:
        args.extend(("-x", folder))


def menu_scan():
    args = ["scan", root_prompt()]
    add_excludes(args, exclude_prompt())
    cli_main(args)


def menu_plan():
    args = ["plan", root_prompt()]
    add_excludes(args, exclude_prompt())

    out = ask_path("Review CSV path", "plan.csv")
    threshold = ask("Auto-confidence threshold", "0.8")
    country = ask("iTunes store country (two letters)", config.default_country())
    args.extend(("-o", out, "--threshold", threshold, "--country", country))

    if not os.environ.get("ACOUSTID_API_KEY"):
        key = ask("AcoustID API key (leave blank to skip)", "")
        if key:
            args.extend(("--acoustid-key", key))
    if ask_yes("Skip cover art", False):
        args.append("--no-cover")
    if ask_yes("Keep existing junk tags", False):
        args.append("--keep-junk")

    only = ask("Only include paths containing", "")
    if only:
        args.extend(("--only", only))

    cli_main(args)


def menu_apply():
    plan = ask_path("Plan CSV path", "plan.csv")
    if not ask_yes("Preview first, without writing anything", True):
        cli_main(["apply", plan])
        return
    would_change = cli_main(["apply", plan, "--dry-run"])
    if would_change and ask_yes(f"\nWrite these changes to {would_change} files now", False):
        cli_main(["apply", plan])


def menu_dupes():
    args = ["dupes", root_prompt()]
    add_excludes(args, exclude_prompt())

    move_to = ask_path("Move extra copies to (leave blank to list only)", "")
    if move_to:
        args.extend(("--move-to", move_to))

    cli_main(args)


def menu_rename():
    args = ["rename", root_prompt()]
    add_excludes(args, exclude_prompt())

    fmt = ask("Filename format", "{artist} - {title}")
    args.extend(("--format", fmt))

    plan = ask_path("Rename only rows approved in a plan (leave blank)", "")
    if plan:
        args.extend(("--from-plan", plan))
    count = cli_main(args)  # preview
    if count and ask_yes(f"\nRename these {count} files now", False):
        cli_main(args + ["--apply"])


def describe_backup(path):
    name = os.path.basename(path)
    kind = "renames" if name.startswith("renames") else "tag changes"
    try:
        n = len(backup.load(path))
    except (OSError, ValueError):
        n = "?"
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(path)))
    return f"{when}  {kind}, {n} files"


def menu_undo():
    recent = backup.recent(config.backup_dir())
    if recent:
        print("Recent changes (newest first):")
        for i, path in enumerate(recent, 1):
            print(f"  {i}. {describe_backup(path)}")
    choice = ask_path("Number to undo, or the path of a backup or moved.json", "")
    if not choice:
        return
    if choice.isdigit() and 1 <= int(choice) <= len(recent):
        choice = recent[int(choice) - 1]
    cli_main(["undo", choice])


def show_menu():
    print("\nSong Tagger")
    print("1. Scan missing tags")
    print("2. Plan metadata updates")
    print("3. Apply an approved plan")
    print("4. Find duplicate songs")
    print("5. Rename songs")
    print("6. Undo changes")
    print("0. Exit")


def interactive_menu():
    actions = {
        "1": (menu_scan, "Scanning files"),
        "2": (menu_plan, "Creating plan"),
        "3": (menu_apply, "Applying plan"),
        "4": (menu_dupes, "Finding duplicates"),
        "5": (menu_rename, "Renaming songs"),
        "6": (menu_undo, "Undoing changes"),
    }

    while True:
        show_menu()
        try:
            choice = input("Choose an option: ").strip()
        except (KeyboardInterrupt, EOFError):
            print("\nGoodbye!")
            return
        if choice == "0":
            print("Goodbye!")
            return
        if choice not in actions:
            print("Please choose an option from the menu.")
            continue

        action, message = actions[choice]
        print(f"\n{message}...")
        try:
            action()
        except (KeyboardInterrupt, EOFError):
            print("\nCancelled.")
        except SystemExit as exc:
            # argparse exits on a bad answer (e.g. threshold "abc"): stay in the menu
            if exc.code not in (0, None):
                print("That didn't work; please try again.")
        except Exception as exc:
            print(f"Error: {exc}")


def main(argv=None):
    config.safe_console()
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv:
        cli_main(argv)
    else:
        interactive_menu()


if __name__ == "__main__":
    main()
