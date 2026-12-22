"""Small git helpers that create commits with controlled authors and dates."""

import os
import subprocess


def git(repo, *args, author=("Dana Lee", "dana@example.com"), date=None, check=True):
    env = dict(os.environ)
    env.update(
        {
            "GIT_AUTHOR_NAME": author[0],
            "GIT_AUTHOR_EMAIL": author[1],
            "GIT_COMMITTER_NAME": author[0],
            "GIT_COMMITTER_EMAIL": author[1],
            "GIT_CONFIG_GLOBAL": os.devnull,  # ignore the user's global git config
            "GIT_CONFIG_NOSYSTEM": "1",
        }
    )
    if date:
        if not date.endswith(("Z", "+0000")) and "+" not in date[10:]:
            date += "+0000"  # pin to UTC so commit hashes are the same on every machine
        env["GIT_AUTHOR_DATE"] = date
        env["GIT_COMMITTER_DATE"] = date
    result = subprocess.run(
        ["git", *args], cwd=repo, env=env, capture_output=True, text=True
    )
    if check and result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {result.stderr}")
    return result.stdout.strip()


def init(repo):
    git(repo, "init", "-q", "-b", "main")


def commit_all(repo, message, author, date):
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message, author=author, date=date)
    return git(repo, "rev-parse", "HEAD")
