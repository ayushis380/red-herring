"""List models on Hugging Face Inference Providers, and which providers support tool calling.

  python -m rh.hf_models qwen          # models whose id contains "qwen"
"""

import json
import os
import sys
import urllib.request

from rh.run import load_dotenv


def main():
    load_dotenv()
    needle = (sys.argv[1] if len(sys.argv) > 1 else "").lower()
    req = urllib.request.Request("https://router.huggingface.co/v1/models")
    if os.environ.get("HF_TOKEN"):
        req.add_header("Authorization", f"Bearer {os.environ['HF_TOKEN']}")
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.load(r).get("data", [])
    rows = []
    for m in data:
        if needle not in m.get("id", "").lower():
            continue
        providers = m.get("providers") or []
        with_tools = [p.get("provider", "?") for p in providers if p.get("supports_tools")]
        others = [p.get("provider", "?") for p in providers if not p.get("supports_tools")]
        rows.append((m["id"], with_tools, others))
    for mid, with_tools, others in sorted(rows):
        mark = "tools OK " if with_tools else "no tools "
        print(f"{mark} {mid:55s} tool-capable providers: {', '.join(with_tools) or '-'}"
              + (f"  (others: {', '.join(others)})" if others else ""))
    print(f"\n{len(rows)} models. Use one marked 'tools OK'. To pin a provider, add it to the "
          "model name, e.g. Qwen/Qwen3.6-35B-A3B:deepinfra")


if __name__ == "__main__":
    main()
