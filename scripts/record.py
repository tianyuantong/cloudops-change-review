"""Capture local responses for all prompts. Never give the model a reference label."""

import argparse
import hashlib
import json
import platform
from pathlib import Path

from cloudops_agent.catalog import DATA
from cloudops_agent.evaluation import cases
from cloudops_agent.parsers import local_model, prompt_key


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--runtime", required=True, help="Engine, build, device and launch options")
    parser.add_argument(
        "--weights", required=True, type=Path, help="Local model file to fingerprint"
    )
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    with args.weights.open("rb") as weights:
        fingerprint = hashlib.file_digest(weights, "sha256").hexdigest()
    predict = local_model(args.url, args.model)
    manifest = {
        "model": args.model,
        "weights_sha256": fingerprint,
        "cases_sha256": hashlib.sha256((DATA / "cases.json").read_bytes()).hexdigest(),
        "runtime": args.runtime,
        "python": platform.python_version(),
        "host": f"{platform.system()} {platform.machine()}",
        "temperature": 0,
        "thinking": False,
        "max_tokens": 80,
    }
    responses = {}
    tickets = [case.ticket for case in cases()]
    for index, ticket in enumerate(tickets, start=1):
        responses[prompt_key(ticket)] = predict(ticket)
        print(f"Recorded {index}/{len(tickets)}", flush=True)
    payload = {"manifest": manifest, "responses": responses}
    with args.output.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
