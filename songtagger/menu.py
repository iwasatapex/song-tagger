"""Interactive menu for song-tagger (the `song-tagger` command).

Run without arguments for a menu, or pass normal song-tagger arguments for
command-line mode:

    song-tagger
    song-tagger scan ~/Music
"""

import os
import sys

from . import config
from .cli import main as cli_main


def ask(prompt, default=""):
    suffix = f" [{default}]" if default else ""
    answer = input(f"{prompt}{suffix}: ").strip()
    return answer or default


def ask_yes(prompt, default=False):
    default_text = "Y/n" if default else "y/N"
    answer = input(f"{prompt} ({default_text}): ").strip().lower()
    if not answer:
        return default
    return answer in ("y", "yes")


def root_prompt():
    return ask("Music folder", os.path.expanduser("~/Music"))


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

    out = ask("Review CSV path", "plan.csv")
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
    plan = ask("Plan CSV path", "plan.csv")
    args = ["apply", plan]
    if ask_yes("Preview without writing changes", True):
        args.append("--dry-run")
    cli_main(args)


def menu_dupes():
    args = ["dupes", root_prompt()]
    add_excludes(args, exclude_prompt())

    move_to = ask("Move extra copies to (leave blank to list only)", "")
    if move_to:
        args.extend(("--move-to", move_to))

    cli_main(args)


def menu_rename():
    args = ["rename", root_prompt()]
    add_excludes(args, exclude_prompt())

    fmt = ask("Filename format", "{artist} - {title}")
    args.extend(("--format", fmt))

    plan = ask("Rename only rows approved in a plan (leave blank)", "")
    if plan:
        args.extend(("--from-plan", plan))
    if ask_yes("Apply renames instead of previewing", False):
        args.append("--apply")

    cli_main(args)


def menu_undo():
    backup = ask("Backup JSON path", "")
    if backup:
        cli_main(["undo", backup])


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
