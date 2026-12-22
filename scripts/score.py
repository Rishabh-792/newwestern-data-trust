"""python scripts/score.py --provider gemini --seeds 1 2 3  (writes scorecard_runs; DATABASE_URL_UNPOOLED/DATABASE_URL)"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import get_pool, init_db  # noqa: E402
from app.evalrun import run_and_save  # noqa: E402


def main(argv=None) -> int:
    a = argparse.ArgumentParser()
    a.add_argument("--provider", required=True)  # "none" = rules only, no AI calls
    a.add_argument("--seeds", type=int, nargs="+", required=True)
    args = a.parse_args(argv)
    pool = get_pool()
    try:
        init_db(pool)
        for s in args.seeds:
            run_and_save(pool, args.provider, s)
            print(f"{args.provider} seed {s}: saved protected + unprotected")
    finally:
        pool.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
