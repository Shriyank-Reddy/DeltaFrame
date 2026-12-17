"""Build a disposable two-commit repository from two revisions of DeltaFrame's own core.

    python benchmarks/usefulness/make_refactor_repo.py OUT_DIR [OLD_REV] [NEW_REV]

Each commit contains `dfcore/` (src/deltaframe at that revision, with its imports renamed so
it cannot collide with the installed recorder), the legacy example traces from OLD_REV and
probe.py. Then run, for example:

    deltaframe compare-revisions HEAD~1 HEAD --repo OUT_DIR --script probe.py --repeat 3 --warmup 1
"""

import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def git(*args, cwd=REPO, text=True):
    proc = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)
    return proc.stdout.decode("utf-8") if text else proc.stdout


def main(argv):
    out = Path(argv[0])
    old = argv[1] if len(argv) > 1 else "7227201"
    new = argv[2] if len(argv) > 2 else "99f67d5"
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"{out} must be new or empty")
    out.mkdir(parents=True, exist_ok=True)
    git("init", "-q", "-b", "main", cwd=out)
    for scenario in ("orders", "pricing", "inventory"):
        for side in ("baseline", "modified"):
            dest = out / "artifacts" / scenario / f"{side}.trace-v1.json"
            dest.parent.mkdir(parents=True, exist_ok=True)
            data = git(
                "show", f"{old}:examples/artifacts/{scenario}/{side}.trace-v1.json", text=False
            )
            dest.write_bytes(data)
    (out / "probe.py").write_bytes((Path(__file__).with_name("probe.py")).read_bytes())
    for rev in (old, new):
        core = out / "dfcore"
        for f in core.glob("*.py") if core.exists() else []:
            f.unlink()
        core.mkdir(exist_ok=True)
        names = git("ls-tree", "--name-only", f"{rev}:src/deltaframe").split()
        for name in names:
            if name.endswith(".py"):
                text = git("show", f"{rev}:src/deltaframe/{name}")
                text = text.replace("from deltaframe", "from dfcore").replace(
                    "import deltaframe", "import dfcore"
                )
                (core / name).write_text(text, encoding="utf-8", newline="\n")
        git("add", "-A", cwd=out)
        git(
            "-c",
            "user.name=usefulness",
            "-c",
            "user.email=usefulness@example.invalid",
            "commit",
            "-q",
            "-m",
            f"dfcore at {rev}",
            cwd=out,
        )
    print(f"created {out} with commits for {old} and {new}")


if __name__ == "__main__":
    main(sys.argv[1:])
