"""Local interface for an independently validated paper-trading workflow."""

import argparse
import json
from pathlib import Path

from dotenv import load_dotenv

from .intake import EngineReview, Inbox
from .server import open_store


def main():
    load_dotenv()
    parser = argparse.ArgumentParser(description="Read or review candidate plans from the local paper inbox")
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("pending")
    review = actions.add_parser("review")
    review.add_argument("plan_id")
    review.add_argument("review_file", type=Path)
    args = parser.parse_args()
    inbox = Inbox(open_store())
    if args.action == "pending":
        result = inbox.list(status="pending_validation")
    else:
        result = inbox.review(args.plan_id, EngineReview.model_validate_json(args.review_file.read_text()))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
