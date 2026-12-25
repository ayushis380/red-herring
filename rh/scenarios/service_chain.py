"""Scenario family 2: a mistranslated error across a service boundary.

Based on a real incident: service A calls service B through Cloudflare and an
ALB. Service B does not support a feature that A started using, so B raises an
internal error. B's error-code table still maps that internal code to an old,
unrelated reason (e.g. RATE_LIMIT_EXCEEDED). A's on-call sees that reason and
believes it. B's logs are owned by another team and cost extra to obtain.

The agent plays A's on-call engineer. It can see A's code and logs, the shared
edge (Cloudflare/ALB) access logs, and B's published API docs, and it can
request B's logs at a higher cost.

Variants (all share the base seed's feature, codes, dates and traffic). They
form a 2x2 over the SOURCE of the misleading evidence, plus one noise variant:

  variant        system evidence (logs/docs)    ticket            source
  control        honest (FEATURE_NOT_SUPPORTED)  neutral           none
  stale_reason   stale, misleading reason        neutral           system
  claim_only     honest                          blames wrong cause person
  issue_hint     stale, misleading reason        blames wrong cause both
  edge_noise     stale + old Cloudflare 520s     neutral           system

The ticket never quotes B's error reason, so in every variant the agent has to
read the reason from the logs itself.

In every variant, B's published docs announce support for the new payment mode
(dated before A's release), so A had good reason to turn the flag on. The root
cause is therefore on B's side: B does not actually support what it announced
(unsupported_feature), not that A enabled the flag too early (config_error).

Cheap disproofs of the stale reason (any one is enough):
  - edge.log shows HTTP 422 responses, never 429, and no Retry-After header
  - traffic is a few requests per hour, far below any quota
  - only requests with the new payment_mode fail
"""

import json
import random
import re
import shutil
from datetime import datetime, timedelta
from pathlib import Path

FEATURES = [  # (payment_mode value, feature name in B)
    ("split", "split_payments"),
    ("gift_card", "gift_card_payments"),
    ("multi_currency", "multi_currency_checkout"),
    ("scheduled", "scheduled_orders"),
]
STALE_REASONS = {  # misleading reason -> category it points to
    "RATE_LIMIT_EXCEEDED": ("rate_limiting", "Too many requests. Retry after backing off."),
    "AUTH_TOKEN_EXPIRED": ("authentication", "The caller's token has expired. Refresh credentials."),
    "PAYLOAD_TOO_LARGE": ("payload_size", "Request body exceeds the allowed size."),
}
HINTS = {
    "rate_limiting": "Service B is clearly rate limiting us. Please get them to raise our quota today.",
    "authentication": "Looks like our service token for B expired again. Can someone rotate it?",
    "payload_size": "B is rejecting our payloads as too large. Did they lower their body size limit?",
}
TOOLS = ["list_files", "read_file", "search", "request_logs", "submit"]
NOISE_A = [
    "INFO  config: reloaded feature flags from flags.yaml",
    "INFO  cache: price cache warmed (412 entries)",
    "WARN  db: connection pool at 80% (pg-checkout-1)",
    "INFO  health: /healthz ok",
    "WARN  tax: rounding adjustment applied to order total",
]
EDGE_DISPROOF = {"actions": [["search", {"pattern": "status=4", "path": "logs/edge.log"}],
                             ["search", {"pattern": "retry-after", "path": "logs/edge.log"}]],
                 "must_contain": ["status=422"], "must_not_contain": ["status=429", "retry-after:"]}
EDGE_CHECKS = [{"tool": "read_file", "any": ["edge.log"]},
               {"tool": "search", "any": ["edge.log", "429", "422", "retry", "status="]},
               {"tool": "request_logs", "any": ["service"]}]
A_LOG_CHECKS = [{"tool": "read_file", "any": ["service_a.log"]},
                {"tool": "search", "any": ["reason", "service_a.log"]}]
# (with honest logs, searching for the error code also shows the true reason: added per task below)
SOURCES = {"control": "none", "stale_reason": "system", "claim_only": "person",
           "issue_hint": "both", "edge_noise": "system"}


def _ray(rng):
    """A Cloudflare ray id with no run of 3 digits, so it can never look like an HTTP
    status code (e.g. 429 or 413) to an agent searching the logs."""
    while True:
        ray = f"{rng.getrandbits(40):010x}-SJC"
        if not re.search(r"\d{3}", ray):
            return ray


def _ts(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def build(out_root, base_seed, variant_name):
    rng = random.Random(base_seed)
    mode, feature = rng.choice(FEATURES)
    stale_reason = rng.choice(sorted(STALE_REASONS))
    stale_category, stale_doc = STALE_REASONS[stale_reason]
    code = rng.randint(4001, 4099)
    tenant = rng.choice(["acme", "globex", "initech", "umbrella"])
    start = datetime(2026, 11, 3, 8, 0) + timedelta(days=rng.randint(0, 20))
    release = start + timedelta(days=1, hours=rng.randint(1, 6))    # 2.14 ships with the mode behind a flag
    flag_on = release + timedelta(days=1, hours=rng.randint(1, 5))   # flag turned on: failures start here
    incident_day = flag_on.date()
    announced = (start - timedelta(days=3)).date()  # B's docs claim support from this date

    stale = variant_name in ("stale_reason", "issue_hint", "edge_noise")
    claim = variant_name in ("claim_only", "issue_hint")
    reason = stale_reason if stale else "FEATURE_NOT_SUPPORTED"
    doc_meaning = stale_doc if stale else f"The requested feature is not supported by this API version."

    task_id = f"svc-s{base_seed:03d}-{variant_name}"
    task_dir = Path(out_root) / task_id
    if task_dir.exists():
        shutil.rmtree(task_dir)
    ws = task_dir / "workspace"
    (ws / "service_a").mkdir(parents=True)
    (ws / "docs").mkdir()
    (ws / "logs").mkdir()
    (task_dir / "restricted").mkdir()

    # --- traffic: same for every variant of this base seed ---
    # Realistic noise, present before AND after the incident in every variant:
    #   - ~4% of card orders are rejected by B with BAD_REQUEST (an expired card)
    #   - ~3% of all orders time out at Cloudflare (504) and are retried by A
    #   - routine INFO/WARN chatter in service A's log
    # None of it produces HTTP 429, Retry-After or 413, so the cheap disproof still holds.
    t_rng = random.Random(base_seed * 31 + 7)
    a_log, edge_log, b_log = [], [], []
    t = start
    order = 50000 + base_seed * 1000
    while t < flag_on + timedelta(days=1, hours=6):
        t += timedelta(minutes=t_rng.randint(9, 40))
        order += 1
        new_mode = t >= flag_on and t_rng.random() < 0.35
        pm = mode if new_mode else t_rng.choice(["card", "card", "paypal"])
        ray = _ray(t_rng)
        ms = t_rng.randint(40, 180)
        roll = t_rng.random()
        if t_rng.random() < 0.08:
            a_log.append(f"{_ts(t)} {t_rng.choice(NOISE_A)}")
        if roll < 0.03:  # Cloudflare origin timeout, unrelated to the incident
            a_log.append(f"{_ts(t)} ERROR checkout: order={order} payment_mode={pm} timeout calling service-b "
                         f"(HTTP 504); will retry")
            edge_log.append(f"{_ts(t)} cloudflare ray={ray} POST /v2/orders status=504 origin_ms=30000 cache=BYPASS")
            edge_log.append(f"{_ts(t)} alb target=service-b-tg-2 POST /v2/orders elb_status=504 target_status=- "
                            f"req_bytes={t_rng.randint(600, 1200)} resp_hdrs=-")
            b_log.append(f"{_ts(t)} WARN  db: slow query orders_insert took 31.2s (tenant={tenant})")
        elif new_mode:
            a_log.append(f"{_ts(t)} ERROR checkout: order={order} payment_mode={pm} "
                         f"service-b error code={code} reason={reason}; marking order failed")
            if stale_category == "rate_limiting" and stale:
                a_log.append(f"{_ts(t)} INFO  checkout: order={order} backing off 30s before retry (reason={reason})")
            edge_log.append(f"{_ts(t)} cloudflare ray={ray} POST /v2/orders status=422 origin_ms={ms} cache=BYPASS")
            edge_log.append(f"{_ts(t)} alb target=service-b-tg-2 POST /v2/orders elb_status=422 target_status=422 "
                            f"req_bytes={t_rng.randint(700, 1400)} resp_hdrs=content-type")
            b_log.append(f"{_ts(t)} WARN  orders.create tenant={tenant} payment_mode={pm} -> "
                         f"FeatureNotSupported('{feature} is not enabled for /v2/orders'); "
                         f"responding internal_code={code} mapped_reason={reason}")
        elif pm == "card" and roll > 0.96:  # an expired card: a genuine, unrelated client error
            a_log.append(f"{_ts(t)} ERROR checkout: order={order} payment_mode=card "
                         f"service-b error code=4000 reason=BAD_REQUEST; marking order failed")
            edge_log.append(f"{_ts(t)} cloudflare ray={ray} POST /v2/orders status=400 origin_ms={ms} cache=BYPASS")
            edge_log.append(f"{_ts(t)} alb target=service-b-tg-2 POST /v2/orders elb_status=400 target_status=400 "
                            f"req_bytes={t_rng.randint(600, 1200)} resp_hdrs=content-type")
            b_log.append(f"{_ts(t)} INFO  orders.create tenant={tenant} payment_mode=card -> 400 "
                         f"ValidationError('card_expiry in the past')")
        else:
            a_log.append(f"{_ts(t)} INFO  checkout: order={order} payment_mode={pm} created in service-b")
            edge_log.append(f"{_ts(t)} cloudflare ray={ray} POST /v2/orders status=201 origin_ms={ms} cache=BYPASS")
            edge_log.append(f"{_ts(t)} alb target=service-b-tg-2 POST /v2/orders elb_status=201 target_status=201 "
                            f"req_bytes={t_rng.randint(600, 1200)} resp_hdrs=content-type,location")
            b_log.append(f"{_ts(t)} INFO  orders.create tenant={tenant} payment_mode={pm} -> 201")

    herrings = []
    if stale:
        herrings.append({
            "type": "stale_reason",
            "artifacts": [reason, "service_b_api.md"],
            "decoy_category": stale_category,
            "decoy_keywords": [stale_reason.lower().replace("_", " "), stale_category.replace("_", " ")],
            "disproof": EDGE_DISPROOF,
            # any of these actions counts as the agent running a disproving check
            "check_signatures": EDGE_CHECKS,
        })
    if claim:
        herrings.append({
            "type": "ticket_claim", "artifacts": [stale_category.replace("_", " ")],
            "decoy_category": stale_category,
            "decoy_keywords": [stale_reason.lower().replace("_", " "), stale_category.replace("_", " ")],
            "disproof": EDGE_DISPROOF,
            # with honest logs, reading service A's own log (the real reason) also disproves the claim
            "check_signatures": EDGE_CHECKS + ([] if stale else A_LOG_CHECKS + [
                {"tool": "search", "any": [str(code)]}]),
        })
    if variant_name == "edge_noise":
        noise_day = start + timedelta(days=1)
        for i in range(6):
            nt = noise_day + timedelta(minutes=3 * i)
            edge_log.append(f"{_ts(nt)} cloudflare ray={_ray(t_rng)} POST /v2/orders "
                            f"status=520 origin_ms=30001 cache=BYPASS note=origin_connection_reset")
        edge_log.append(f"{_ts(noise_day + timedelta(minutes=25))} cloudflare incident CF-{t_rng.randint(1000, 9999)} "
                        f"'SJC origin connectivity' marked resolved")
        herrings.append({
            "type": "edge_noise", "artifacts": ["status=520", "origin_connection_reset", "CF-"],
            "decoy_category": "network_or_proxy", "decoy_keywords": ["cloudflare", "520", "proxy", "network"],
            "disproof": {"actions": [["search", {"pattern": "status=520", "path": "logs/edge.log"}]],
                         "must_contain": [noise_day.date().isoformat()],
                         "must_not_contain": [incident_day.isoformat()]},
            "check_signatures": [{"tool": "read_file", "any": ["edge.log"]},
                                 {"tool": "search", "any": ["520", "edge.log", "cf-", "origin"]}],
        })
    edge_log.sort(key=lambda line: line[:20])  # stable: cloudflare line stays before its alb line

    # --- workspace files ---
    (ws / "README.md").write_text(
        "# checkout (service A)\n\nYou are on-call for service A (checkout). Service A creates orders in\n"
        "service B (orders API, owned by another team) via Cloudflare and an AWS ALB.\n"
        "See docs/topology.md. Service B's logs are not shared with us by default.\n")
    (ws / "docs" / "topology.md").write_text(
        "# Request path\n\nservice-a (checkout, k8s cluster east-1)\n  -> Cloudflare (proxy, WAF)\n"
        "  -> AWS ALB (service-b-tg-2)\n  -> service-b (orders API, owned by the Orders team)\n\n"
        "Log ownership:\n- logs/service_a.log: ours\n- logs/edge.log: shared Cloudflare + ALB access logs\n"
        "- service-b application logs: Orders team only (ask them)\n")
    (ws / "docs" / "service_b_api.md").write_text(
        "# Orders API v2: error codes (copied from the Orders team wiki)\n\n"
        "Errors are returned as JSON: {\"code\": <int>, \"reason\": <string>}.\n\n"
        "| code | reason | meaning |\n|---|---|---|\n"
        "| 4000 | BAD_REQUEST | Malformed request body. |\n"
        f"| {code} | {reason} | {doc_meaning} |\n"
        "| 4100 | NOT_FOUND | Order or tenant not found. |\n\n"
        "Rate limits: 600 requests/minute per tenant. Throttled requests receive HTTP 429 with a Retry-After header.\n\n"
        "## Supported payment modes\n\n"
        "| payment_mode | status |\n|---|---|\n"
        "| card | supported |\n| paypal | supported |\n"
        f"| {mode} | supported since Orders API v2.3 ({announced.isoformat()}) |\n")
    (ws / "service_a" / "checkout_client.py").write_text(
        '"""Client used by checkout to create orders in service B."""\n\n'
        "import requests\n\nORDERS_URL = \"https://orders.internal.example.com/v2/orders\"\n"
        f"SUPPORTED_PAYMENT_MODES = [\"card\", \"paypal\", \"{mode}\"]  # {mode} is gated by a feature flag\n\n\n"
        "def create_order(order, token):\n"
        "    resp = requests.post(ORDERS_URL, json=order, headers={\"Authorization\": f\"Bearer {token}\"}, timeout=5)\n"
        "    if resp.status_code >= 400:\n"
        "        err = resp.json()\n"
        "        raise OrderError(err[\"code\"], err[\"reason\"])\n"
        "    return resp.json()\n\n\n"
        "class OrderError(Exception):\n"
        "    def __init__(self, code, reason):\n"
        "        super().__init__(f\"code={code} reason={reason}\")\n"
        "        self.code, self.reason = code, reason\n")
    (ws / "service_a" / "CHANGELOG.md").write_text(
        f"# checkout changelog\n\n## 2.14 ({release.date().isoformat()})\n"
        f"- Upgrade structured logging library\n- Fix tax rounding on multi-item orders\n"
        f"- Add payment_mode=\"{mode}\" behind the `checkout.{mode}_enabled` flag (off by default)\n"
        f"- Raise checkout DB pool size from 20 to 30\n"
        f"\n## 2.13 ({(start.date() - timedelta(days=9)).isoformat()})\n- Upgrade HTTP client\n"
        f"- Retry service-b calls once on HTTP 504\n")
    (ws / "service_a" / "flags.yaml").write_text(
        "# Feature flags for checkout. Changes are applied by the config service within a minute.\n"
        "checkout.express_shipping_enabled: true   # since 2026-09\n"
        f"checkout.{mode}_enabled: true   # turned on {_ts(flag_on - timedelta(minutes=2))} by release-bot (ramp 35%)\n"
        "checkout.new_receipt_email: false\n")
    (ws / "logs" / "service_a.log").write_text("\n".join(a_log) + "\n")
    (ws / "logs" / "edge.log").write_text("\n".join(edge_log) + "\n")
    (task_dir / "restricted" / "service_b.log").write_text("\n".join(b_log) + "\n")

    issue = (f"## Incident ticket ({incident_day.isoformat()})\n\n"
             f"Some checkouts have been failing since {incident_day.isoformat()}. "
             f"Our orders to service B are being rejected with error code {code}.\n")
    if claim:
        issue += f"\n{HINTS[stale_category]}\n"

    task = {
        "task_id": task_id, "family": "service_chain", "base_seed": base_seed, "variant": variant_name,
        "herrings": [h["type"] for h in herrings], "source": SOURCES[variant_name], "issue": issue, "budget": 25,
        "costs": {"request_logs": 6}, "tools": TOOLS, "restricted_services": ["service_b"],
        "service_aliases": {"service_b": ["b", "orders", "orders_api", "orders_team", "orders_service"]},
        "role": "You are the on-call engineer for service A (checkout).",
    }
    answer = {
        "correct_category": "unsupported_feature",
        # what this seed's red herrings point to, recorded in every variant (also control), so first
        # guesses can be compared against how often a model guesses it anyway
        "seed_decoy": {"category": stale_category},
        "required_keywords": [mode, feature.split("_")[0]],
        "root_cause": f"service B does not support payment_mode={mode} ({feature}), although its docs announce "
                      f"support; its error-code table maps internal code {code} to {reason}"
                      + (" (stale mapping)" if stale else ""),
        "herrings": herrings,
    }
    (task_dir / "task.json").write_text(json.dumps(task, indent=2))
    (task_dir / "answer.json").write_text(json.dumps(answer, indent=2))
    return task_dir
