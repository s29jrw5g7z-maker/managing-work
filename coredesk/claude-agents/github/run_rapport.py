"""Start the chef's report from GitHub Actions and print it.

Runs the deployment that `ant apply` created (its ID is in
claude-lock.json), waits until the session is done, prints the chef's
messages and saves rapport.md. Needs ANTHROPIC_API_KEY (a GitHub
secret). The agents only advise: they cannot trade and get no keys.
"""
import json
import os
import pathlib
import sys
import time

import anthropic

LOCK = pathlib.Path("claude-lock.json")
DEADLINE_S = 25 * 60


def deployment_id() -> str:
    if not LOCK.exists():
        sys.exit("claude-lock.json ontbreekt: draai eerst de actie 'toepassen'.")
    resources = json.loads(LOCK.read_text())["resources"]
    for path, res in resources.items():
        if path.endswith("deployment-uurrapport.yaml"):
            return res["id"]
    sys.exit("Geen deployment-uurrapport in claude-lock.json: draai eerst 'toepassen'.")


def main() -> None:
    client = anthropic.Anthropic()
    run = client.beta.deployments.run(deployment_id())
    if not run.session_id:
        sys.exit(f"Sessie niet gestart: {run.error}")
    sid = run.session_id
    print(f"sessie {sid} gestart", flush=True)

    texts: list[str] = []
    seen: set[str] = set()
    start = time.monotonic()
    done = None
    while done is None and time.monotonic() - start < DEADLINE_S:
        time.sleep(15)
        for event in client.beta.sessions.events.list(session_id=sid):
            if event.id in seen:
                continue
            seen.add(event.id)
            if event.type == "agent.message":
                for block in event.content:
                    if block.type == "text":
                        texts.append(block.text)
            elif event.type == "agent.tool_use":
                print(f"[tool: {event.name}]", flush=True)
            elif event.type == "session.status_terminated":
                done = "beëindigd"
            elif event.type == "session.status_idle":
                reason = event.stop_reason.type
                done = None if reason == "requires_action" else reason
                if reason == "requires_action":
                    print("sessie wacht op een goedkeuring; zie de Console", flush=True)
    if done is None:
        print(f"na {DEADLINE_S // 60} min nog bezig; bekijk sessie {sid} in de Console")

    report = "\n\n".join(texts) or "(geen tekst van de chef)"
    for _ in range(3):  # output files show up a few seconds after idle
        try:
            files = client.beta.files.list(scope_id=sid, betas=["managed-agents-2026-04-01"])
            for f in files.data:
                if f.filename.endswith("rapport.md"):
                    report = client.beta.files.download(f.id).text()
            break
        except anthropic.APIError as exc:
            print(f"rapportbestand niet opgehaald: {type(exc).__name__}")
            time.sleep(3)

    pathlib.Path("rapport.md").write_text(report)
    print(report)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as fh:
            fh.write(report + "\n")


if __name__ == "__main__":
    main()
