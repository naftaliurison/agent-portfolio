"""Run the ticket agent:  python -m ticket_agent  [--fake] [--approve ask|yes|no]"""
from __future__ import annotations

import argparse
from pathlib import Path

from core.loop import Limits
from core.model import choose_model

from .agent import ALL_TOOLS, HERE, SAMPLE_REPO, Workspace, solve, write_summary
from .script import SCRIPT


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ticket_agent", description=__doc__)
    parser.add_argument("--issue", default=str(HERE / "issues" / "ISSUE-142.md"))
    parser.add_argument("--repo", default=str(SAMPLE_REPO))
    parser.add_argument("--out", default=str(HERE / "out"), help="where the patch and summary are written")
    parser.add_argument("--approve", choices=["ask", "yes", "no"], default="ask",
                        help="who decides whether the patch is applied (default: ask at the keyboard)")
    parser.add_argument("--allow", default=",".join(ALL_TOOLS), help="comma-separated tools the agent may use")
    parser.add_argument("--fake", action="store_true", help="use the recorded script even if an API key is set")
    parser.add_argument("--max-turns", type=int, default=12)
    parser.add_argument("--budget", type=float, default=0.50, help="dollar cap for the run")
    args = parser.parse_args(argv)

    issue_path = Path(args.issue)
    issue_id, issue_text = issue_path.stem, issue_path.read_text(encoding="utf-8")
    title = issue_text.splitlines()[0].lstrip("# ").split(": ", 1)[-1]
    allowed = [name for name in args.allow.split(",") if name]
    limits = Limits(args.max_turns, args.budget)
    model = choose_model(SCRIPT, force_fake=args.fake)

    print("Ticket-to-pull-request agent - Meridian Labs (invented company, invented data)")
    print(f"Issue: {issue_id} - {title}")
    print(f"Model: {model.label}")
    print(f"Limits: {limits.max_turns} turns, ${limits.budget_usd:.2f}, tools: {', '.join(allowed)}")
    print("Working in a temporary copy of the repo. The real repo is not touched during the run.")

    workspace = Workspace(Path(args.repo))
    try:
        print("\nRun")
        result = solve(model, issue_text, workspace, limits, allowed)
        print(result.line(limits))

        print("\nCheck by the harness (it does not take the model's word for it)")
        passed, report = workspace.run_tests()
        print("  " + report.replace("\n", "\n  "))

        patch = workspace.patch()
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        (out / f"{issue_id}.patch").write_text(patch, encoding="utf-8", newline="\n")
        (out / f"{issue_id}.summary.md").write_text(
            write_summary(issue_id, title, workspace, result, limits, allowed, model.label, passed, report),
            encoding="utf-8", newline="\n")
        print(f"\nWrote {issue_id}.patch and {issue_id}.summary.md to the output folder.")
        print("\nPatch")
        print(patch.rstrip() or "(no changes)")

        print("\nApproval")
        if not patch:
            print("  Nothing to apply.")
        elif not passed:
            print("  Tests fail, so the patch is not offered for applying. It is kept for inspection.")
        else:
            if args.approve == "ask":
                approved = input("  Apply this patch to the repo? [y/N] ").strip().lower() in ("y", "yes")
            else:
                approved = args.approve == "yes"
                print(f"  Apply this patch to the repo? -> {args.approve}")
            if approved:
                print(f"  Applied to the repo: {', '.join(workspace.apply_to())}")
            else:
                print("  Not applied. The repo is unchanged; the patch stays in the output folder.")
        return 0 if passed and patch else 1
    finally:
        workspace.close()


if __name__ == "__main__":
    raise SystemExit(main())
