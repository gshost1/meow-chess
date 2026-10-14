#!/usr/bin/env python3
"""Meow Chess quiz-model comparison evaluator (no secrets, no app-code changes).

Compares two models on Meow Chess's "What was your idea?" quiz task using the
player's own reviewed games (julius201, testdata/game0-4.pgn, engine facts from
`chess-coach review ... --json`):

  - `typesafe-ai/jev` (TypeSafe's decision model) via the decisions API
  - a low-cost chat model (default `openai/gpt-4.1-mini`) via chat completions

Pipeline
--------
1. Request a scoped Keysrs grant for vault key `jev-ass` (one Touch ID prompt).
   The grant JSON (token + gateway base URL) is captured with subprocess pipes,
   kept in memory only, never printed, never written to disk.
2. Readiness: GET /models through the grant gateway to confirm model IDs.
3. Canary: replay Meow Chess's exact `classifyIntent` request (AIService.swift)
   to check whether the app's current wire format works against the gateway.
4. Wait for the frozen, human-designed dataset `cases.json` next to this file
   plus an explicit operator go-signal (/tmp/jev_go.txt), so no scored call ever
   runs before the dataset is frozen.
5. Scored run: each case once per model, identical inputs, sequential, latency
   measured per call. An optional /tmp/jev_stage2.py module (written by the
   operator, no secrets) can replace the built-in readiness/canary/scoring if
   the gateway's real interface differs from the assumptions below; it gets the
   in-memory gateway handle and returns a sanitized dict.
6. Write sanitized aggregate + per-case results to `results.json`.

Everything printed or written passes through `scrub()`, which removes the grant
token, the gateway base URL, and any credential-shaped string. Request budget is
capped at 40 calls total.
"""

import importlib.util
import json
import os
import re
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
CASES_PATH = os.path.join(HERE, "cases.json")
RESULTS_PATH = os.path.join(HERE, "results.json")
STAGE2_PATH = "/tmp/jev_stage2.py"
GO_PATH = "/tmp/jev_go.txt"

KEYS_BIN = "/Applications/Keysrs.app/Contents/MacOS/keys"
KEY_NAME = "jev-ass"
GRANT_TASK = "Compare Jev and a chat LLM for Meow Chess quizzes using game positions"
GRANT_MINUTES = "600"
GRANT_METHODS = "GET,POST"
GRANT_MAX_REQUESTS = "40"
GRANT_MAX_USD = "1"
GRANT_CMD_TIMEOUT = 300  # seconds; includes the user's Touch ID approval window
WAIT_TIMEOUT = 25 * 60    # seconds to wait for the frozen dataset + go signal

JEV_MODEL = "typesafe-ai/jev"            # Vercel AI Gateway model id
APP_DEFAULT_JEV_MODEL = "typesafe/jev-1.13"  # OpenRouter id the app ships with
BASELINE_MODEL = "openai/gpt-4.1-mini"
BASELINE_FALLBACKS = ["openai/gpt-4o-mini", "openai/gpt-4.1-nano", "openai/gpt-oss-120b"]
MAX_REQUESTS = 40

# Category set and criteria descriptions exactly as Meow Chess sends them
# (Models.swift IdeaCategory.label/verb, AIService.swift classifyIntent).
CATEGORIES = ["attack", "kingAttack", "winMaterial", "trade", "defend",
              "develop", "castle", "center", "pawnPush", "improve"]
CRITERIA = {
    "attack": "The player wanted to attack a piece",
    "kingAttack": "The player wanted to go after the king",
    "winMaterial": "The player wanted to win material",
    "trade": "The player wanted to trade pieces",
    "defend": "The player wanted to defend",
    "develop": "The player wanted to develop a piece",
    "castle": "The player wanted to keep your king safe",
    "center": "The player wanted to control the center",
    "pawnPush": "The player wanted to push a pawn",
    "improve": "The player wanted to improve a piece",
}

INTENT_INSTRUCTIONS = ("In `player_said`, a chess player explains what they were trying "
                       "to do with `move`. Which goal did they describe?")
ACHIEVES_INSTRUCTIONS = ("According to `what_the_move_does`, does the move actually "
                         "accomplish the goal described in `player_said`?")


# ---------------------------------------------------------------- secrets ----

class Secrets:
    def __init__(self):
        self.values = []

    def add(self, s):
        if s and isinstance(s, str) and len(s) >= 8:
            self.values.append(s)

    def scrub(self, text):
        if not isinstance(text, str):
            if isinstance(text, (dict, list)):
                return json.loads(self.scrub(json.dumps(text)))
            return text
        for v in self.values:
            if v and v in text:
                text = text.replace(v, "[redacted]")
        # Belt and suspenders: mask any remaining credential-shaped run.
        text = re.sub(r"[A-Za-z0-9_\-.=]{32,}", "[redacted]", text)
        return text


SECRETS = Secrets()


def emit(line):
    print(SECRETS.scrub(str(line)), flush=True)


def scrub(obj):
    return SECRETS.scrub(obj)


# ----------------------------------------------------------------- grant ----

def describe(obj, depth=0):
    """Structure of the grant JSON with values erased (names, types, lengths)."""
    if depth > 5:
        return "..."
    if isinstance(obj, dict):
        return "{" + ", ".join(f"{k}: {describe(v, depth + 1)}" for k, v in obj.items()) + "}"
    if isinstance(obj, list):
        inner = describe(obj[0], depth + 1) if obj else ""
        return f"[list len={len(obj)} of {inner}]"
    if isinstance(obj, str):
        return f"str(len={len(obj)})"
    if obj is None:
        return "null"
    if isinstance(obj, bool):
        return "bool"
    return type(obj).__name__


def safe_grant_metadata(g):
    """Whitelist scalar, nonsecret grant fields for the report."""
    flat = {}

    def walk(o, path):
        if isinstance(o, dict):
            for k, v in o.items():
                walk(v, path + [str(k)])
        elif isinstance(o, list):
            for i, v in enumerate(o[:3]):
                walk(v, path + [str(i)])
        else:
            flat[".".join(path).lower()] = o

    walk(g, [])
    out = {}
    for k, v in flat.items():
        if any(t in k for t in ("token", "key", "secret", "url", "id")):
            continue
        if isinstance(v, (int, float, bool)) or (isinstance(v, str) and len(v) < 200):
            out[k] = v
    return out


def extract_gateway(g):
    """Find the gateway base URL and the grant token in the grant JSON."""
    url_fields, key_fields, opaque = [], [], []

    def walk(o, path):
        if isinstance(o, dict):
            for k, v in o.items():
                walk(v, path + [str(k)])
        elif isinstance(o, list):
            for v in o:
                walk(v, path)
        elif isinstance(o, str):
            lk = ".".join(path).lower()
            if o.startswith(("http://", "https://")):
                url_fields.append((lk, o))
            elif any(t in lk for t in ("token", "apikey", "api_key", "secret")) and len(o) >= 8:
                key_fields.append((lk, o))
            elif "key" in lk and len(o) >= 8:
                key_fields.append((lk, o))
            elif len(o) >= 24 and re.fullmatch(r"[A-Za-z0-9_\-.=]+", o):
                opaque.append((lk, o))

    walk(g, [])
    base = None
    for lk, v in url_fields:
        if "base" in lk or "gateway" in lk:
            base = v
            break
    if base is None and url_fields:
        base = url_fields[0][1]
    token = None
    for lk, v in key_fields:
        if "token" in lk:
            token = v
            break
    if token is None and key_fields:
        token = max(key_fields, key=lambda kv: len(kv[1]))[1]
    if token is None and opaque:
        token = max(opaque, key=lambda kv: len(kv[1]))[1]
    return base, token


def request_grant():
    """One grant attempt. Returns (parsed_json_or_None, sanitized_error_or_None)."""
    cmd = [KEYS_BIN, "grant", KEY_NAME,
           "--task", GRANT_TASK,
           "--minutes", GRANT_MINUTES,
           "--methods", GRANT_METHODS,
           "--max-requests", GRANT_MAX_REQUESTS,
           "--max-usd", GRANT_MAX_USD,
           "--json"]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=GRANT_CMD_TIMEOUT)
    except subprocess.TimeoutExpired:
        return None, "grant command timed out (Touch ID approval window elapsed)"
    except OSError as e:
        return None, f"could not run keys binary: {type(e).__name__}"
    if p.returncode != 0:
        err = (p.stderr or "").strip().splitlines()
        hint = " | ".join(err[-3:]) if err else "no stderr"
        hint = re.sub(r"[A-Za-z0-9_\-.=]{20,}", "[redacted]", hint)
        return None, f"keys grant exited {p.returncode}: {hint[:300]}"
    try:
        return json.loads(p.stdout), None
    except ValueError:
        return None, "grant stdout was not valid JSON (not printed)"


# --------------------------------------------------------------- gateway ----

class Gateway:
    """In-memory handle for the scoped grant gateway. Never logs credentials."""

    def __init__(self, base, token):
        self.base = (base or "").rstrip("/")
        self.token = token or ""
        self.count = 0
        self.calls = []

    def request(self, method, path, body=None, timeout=90):
        """Returns (http_status, parsed_body_or_text, latency_ms, safe_headers)."""
        if self.count >= MAX_REQUESTS:
            return 0, {"error": "local request budget exhausted"}, 0.0, {}
        self.count += 1
        url = self.base + path
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        req.add_header("Content-Type", "application/json")
        req.add_header("User-Agent", "meow-chess-eval/1.0")
        t0 = time.time()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read().decode("utf-8", "replace")
                ms = (time.time() - t0) * 1000.0
                self.calls.append((method, path, r.status, round(ms)))
                return r.status, _parse(raw), ms, _safe_headers(r.headers)
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            ms = (time.time() - t0) * 1000.0
            self.calls.append((method, path, e.code, round(ms)))
            return e.code, _parse(raw), ms, _safe_headers(e.headers)
        except Exception as e:
            ms = (time.time() - t0) * 1000.0
            self.calls.append((method, path, 0, round(ms)))
            return 0, {"error": type(e).__name__}, ms, {}


def _parse(raw):
    try:
        return json.loads(raw)
    except ValueError:
        return {"_text": raw[:400]}


def _safe_headers(headers):
    out = {}
    try:
        for name in ("x-ai-gateway-cost", "x-vercel-ai-gateway-usage",
                     "x-keyspend-cost-usd", "x-cost-usd"):
            v = headers.get(name)
            if v is not None and len(str(v)) < 48 and re.fullmatch(r"[\d.,eE+\-]+", str(v)):
                out[name] = float(v) if "." in str(v) else int(v)
    except Exception:
        pass
    return out


# ------------------------------------------------------------- task bodies ---

def jev_body(state, model=JEV_MODEL):
    """Exact request body Meow Chess's classifyIntent builds (AIService.swift)."""
    return {
        "model": model,
        "state": {
            "player_said": state["player_said"],
            "move": state["move"],
            "what_the_move_does": state["what_the_move_does"],
        },
        "questions": {
            "intent": {
                "type": "choice",
                "instructions": INTENT_INSTRUCTIONS,
                "criteria": dict(CRITERIA),
            },
            "achieves": {
                "type": "noul",
                "instructions": ACHIEVES_INSTRUCTIONS,
            },
        },
    }


BASELINE_SYSTEM = (
    "You help a beginner chess app understand what a player was trying to do with "
    "one move. Classify the goal the player describes into exactly one category, "
    "and decide whether the move accomplished that stated goal. "
    "'category' is the player's stated intent, even if the move really did something else. "
    "'achieves' is true only if the move facts show the move accomplished that stated goal. "
    "Answer with JSON only, no other text."
)


def baseline_messages(state):
    crit = "\n".join(f"- {c}: {CRITERIA[c]}" for c in CATEGORIES)
    user = (
        f"The player said: \"{state['player_said']}\"\n"
        f"The move: {state['move']}\n"
        f"What the move does (engine analysis): \"{state['what_the_move_does']}\"\n\n"
        f"Categories (pick exactly one):\n{crit}\n\n"
        "Reply with JSON only: {\"category\": \"<one of the categories above>\", "
        "\"achieves\": true|false}"
    )
    return [{"role": "system", "content": BASELINE_SYSTEM},
            {"role": "user", "content": user}]


# ------------------------------------------------------------- built-in run --

# Verified against Vercel AI Gateway docs (Oct 2026). The app's classifyIntent
# body is the TypeSafe-compatible shape, served at POST /typesafe/v1/systemone.
DECISION_PATHS = ["/typesafe/v1/systemone", "/v1/evaluate", "/v1/decisions", "/decisions"]
MODELS_PATHS = ["/typesafe/v1/models", "/v1/models", "/models"]
CHAT_PATHS = ["/v1/chat/completions", "/chat/completions"]


def check_jev_answers(body):
    """Did the response match what the app expects from classifyIntent?"""
    notes = []
    ans = body.get("answers") if isinstance(body, dict) else None
    if not isinstance(ans, dict):
        return False, "response has no 'answers' object"
    intent = ans.get("intent")
    if not isinstance(intent, dict) or not isinstance(intent.get("choice"), str):
        return False, "answers.intent.choice missing"
    if intent["choice"] not in CATEGORIES:
        notes.append(f"choice '{intent['choice']}' is not a known category")
    if not isinstance(intent.get("probabilities"), dict):
        notes.append("answers.intent.probabilities missing")
    if not isinstance(intent.get("confidence"), (int, float)):
        notes.append("answers.intent.confidence missing")
    ach = ans.get("achieves")
    if not isinstance(ach, dict) or not isinstance(ach.get("noul"), (int, float)):
        notes.append("answers.achieves.noul missing")
    return (len(notes) == 0), ("; ".join(notes) if notes else "app-expected shape present")


def parse_jev(body):
    ans = body.get("answers", {})
    intent = ans.get("intent", {}) or {}
    noul = (ans.get("achieves") or {}).get("noul")
    return {
        "category": intent.get("choice"),
        "probabilities": intent.get("probabilities"),
        "confidence": intent.get("confidence"),
        "achievesProb": noul,
        "achieves": (noul >= 0.5) if isinstance(noul, (int, float)) else None,
    }


def parse_baseline(body):
    content = body["choices"][0]["message"]["content"]
    m = re.search(r"\{.*\}", content, re.S)
    if not m:
        return None, "no JSON object in reply"
    try:
        obj = json.loads(m.group(0))
    except ValueError:
        return None, "reply JSON did not parse"
    cat = obj.get("category")
    ach = obj.get("achieves")
    if isinstance(ach, str):
        ach = ach.strip().lower() in ("true", "yes")
    if cat not in CATEGORIES or not isinstance(ach, bool):
        return None, f"reply missing valid category/achieves (category={cat!r})"
    return {"category": cat, "achieves": ach, "confidence": None}, None


def run_builtin(gw, cases, results, log):
    """Readiness + canary + scored run against the grant gateway."""
    limitations = results["limitations"]
    integration = results["integration"]

    # ---- readiness: model list
    models_ids, models_path = None, None
    for p in MODELS_PATHS:
        st, body, ms, hdrs = gw.request("GET", p)
        if st == 200:
            models_path = p
            data = body.get("data") if isinstance(body, dict) else body
            if isinstance(data, list):
                models_ids = []
                for m in data:
                    if isinstance(m, dict) and isinstance(m.get("id"), str):
                        models_ids.append(m["id"])
                    elif isinstance(m, str):
                        models_ids.append(m)
            break
    readiness = {"modelsPath": models_path, "modelsListed": len(models_ids) if models_ids is not None else None}
    if models_ids is not None:
        readiness["jevListed"] = JEV_MODEL in models_ids
        readiness["preferredBaselineListed"] = BASELINE_MODEL in models_ids
        log.append(f"readiness: {len(models_ids)} models listed; "
                   f"jev={'yes' if readiness['jevListed'] else 'no'}; "
                   f"gpt-4.1-mini={'yes' if readiness['preferredBaselineListed'] else 'no'}")
        if BASELINE_MODEL not in models_ids:
            for cand in BASELINE_FALLBACKS:
                if cand in models_ids:
                    results["models"][1] = cand
                    log.append(f"baseline fallback selected: {cand}")
                    break
    else:
        log.append(f"readiness: GET model list failed (last status recorded in calls)")
    baseline_model = results["models"][1]
    results["readiness"] = readiness

    # ---- canary: exact app wire format, with the gateway's Jev id
    sample = cases[0]["state"] if cases else {
        "player_said": "I wanted to stop their knight coming to g4",
        "move": "h3",
        "what_the_move_does": "h3 stops enemy pieces from using the g4 square.",
    }
    dec_path, canary = None, None
    for p in DECISION_PATHS:
        st, body, ms, hdrs = gw.request("POST", p, jev_body(sample))
        if st in (200, 201):
            dec_path = p
            ok, note = check_jev_answers(body)
            canary = (p, st, ok, note, body)
            break
        elif st not in (404, 405):
            integration["notes"].append(
                f"decisions probe {p} -> HTTP {st}: {json.dumps(body)[:160]}")
    if dec_path is None:
        integration["exactAppProtocol"] = "failed"
        integration["notes"].append("no decisions endpoint answered the app's exact request body")
        log.append("canary: no decisions path accepted the app body")
    else:
        integration["exactAppProtocol"] = "passed" if canary[2] else "failed"
        integration["notes"].append(
            f"app body accepted at {dec_path} (model {JEV_MODEL}); app-expected response shape: "
            + ("present" if canary[2] else "NOT present: " + canary[3]))
        log.append(f"canary: app body accepted at {dec_path}; shape ok={canary[2]}; {canary[3]}")
        # One extra canary with the app's shipped OpenRouter model id to document
        # whether the current app defaults work against this provider as-is.
        st2, body2, ms2, _ = gw.request("POST", dec_path, jev_body(sample, APP_DEFAULT_JEV_MODEL))
        note2 = f"app default model id '{APP_DEFAULT_JEV_MODEL}' -> HTTP {st2}"
        if st2 == 200:
            ok2, note = check_jev_answers(body2)
            note2 += f", shape ok={ok2}"
        integration["notes"].append(note2)
        log.append("canary: " + note2)
        parsed = parse_jev(canary[4])
        log.append(f"canary answers: category={parsed['category']} "
                   f"confidence={parsed['confidence']} achieves(noul)={parsed['achievesProb']}")
    results["decisionsPath"] = dec_path

    # ---- chat path for the baseline
    chat_path = None
    for p in CHAT_PATHS:
        if p == CHAT_PATHS[1] and chat_path:
            break
        st, body, ms, hdrs = gw.request("POST", p, {
            "model": baseline_model,
            "messages": [{"role": "user", "content": "Reply with the single word: ready"}],
            "max_tokens": 5,
            "temperature": 0,
        })
        if st in (200, 201):
            chat_path = p
            break
        elif st not in (404, 405):
            integration["notes"].append(f"chat probe {p} -> HTTP {st}: {json.dumps(body)[:160]}")
    results["chatPath"] = chat_path
    if chat_path is None:
        integration["notes"].append("no chat completions endpoint answered")
        log.append("baseline chat endpoint not found; baseline will be attempted anyway")
    else:
        log.append(f"baseline chat endpoint: {chat_path}")

    if dec_path is None and chat_path is None:
        results["status"] = "blocked"
        limitations.append("gateway exposed neither a decisions nor a chat completions endpoint")
        return

    # ---- scored run: one request per case per model, sequential
    out = []
    for case in cases:
        state = case["state"]
        expected = case["expected"]
        # Jev
        if dec_path is not None:
            st, body, ms, hdrs = gw.request("POST", dec_path, jev_body(state))
            parsed, err = (parse_jev(body), None) if st in (200, 201) else (None, json.dumps(body)[:200])
            if parsed is not None and parsed["category"] not in CATEGORIES:
                err = f"invalid category in reply: {parsed['category']!r}"
                parsed = None
            out.append(make_result(case, JEV_MODEL, st, ms, parsed, expected, err, hdrs))
        # Baseline
        if chat_path is not None:
            payload = {"model": baseline_model,
                       "messages": baseline_messages(state),
                       "temperature": 0,
                       "max_tokens": 90}
            st, body, ms, hdrs = gw.request("POST", chat_path, payload)
            parsed, err = (None, json.dumps(body)[:200])
            if st in (200, 201):
                parsed, err = parse_baseline(body)
            out.append(make_result(case, baseline_model, st, ms, parsed, expected, err, hdrs))
    results["results"] = out
    results["status"] = "completed" if len(out) == 2 * len(cases) else "partial"
    aggregate(results)


def make_result(case, model, status, ms, parsed, expected, err, hdrs):
    cat = parsed.get("category") if parsed else None
    ach = parsed.get("achieves") if parsed else None
    correct = cat in expected.get("acceptedCategories", []) if cat else None
    ach_correct = None
    if not expected.get("ambiguous") and ach is not None:
        ach_correct = bool(ach) == bool(expected.get("achieves"))
    usage = {}
    if isinstance(parsed, dict):
        extras = {k: v for k, v in parsed.items() if k not in ("category", "achieves")}
        usage["parsed"] = extras
    return {
        "caseId": case["id"],
        "model": model,
        "httpStatus": status,
        "latencyMs": round(ms),
        "category": cat,
        "achieves": ach,
        "categoryCorrect": correct,
        "achievementCorrect": ach_correct,
        "usage": usage,
        "error": scrub(err) if err else None,
    }


def aggregate(results):
    agg = {}
    for model in results["models"]:
        rs = [r for r in results["results"] if r["model"] == model]
        lat = [r["latencyMs"] for r in rs if r["httpStatus"] == 200]
        cats = [r for r in rs if r["categoryCorrect"] is not None]
        achs = [r for r in rs if r["achievementCorrect"] is not None]
        agg[model] = {
            "requests": len(rs),
            "httpOk": sum(1 for r in rs if r["httpStatus"] == 200),
            "categoryScored": len(cats),
            "categoryCorrect": sum(1 for r in cats if r["categoryCorrect"]),
            "achievementScored": len(achs),
            "achievementCorrect": sum(1 for r in achs if r["achievementCorrect"]),
            "latencyMeanMs": round(statistics.mean(lat)) if lat else None,
            "latencyMedianMs": round(statistics.median(lat)) if lat else None,
            "failures": sum(1 for r in rs if r["error"]),
        }
    results["aggregates"] = agg


# ------------------------------------------------------------------- main ---

def write_results(results):
    with open(RESULTS_PATH, "w") as f:
        json.dump(scrub(results), f, indent=2)


def main():
    emit("evaluator start")
    results = {
        "status": "blocked",
        "models": [JEV_MODEL, BASELINE_MODEL],
        "grant": {"requestedMinutes": 600, "maxRequests": 40, "maxUsd": 1, "status": "requested"},
        "integration": {"exactAppProtocol": "unrun", "notes": []},
        "results": [],
        "limitations": [],
    }
    write_results(results)

    grant_struct, err = request_grant()
    if grant_struct is None:
        results["grant"]["status"] = "blocked"
        results["limitations"].append(f"grant request failed: {scrub(err)}")
        emit(f"GRANT BLOCKED: {scrub(err)}")
        write_results(results)
        return 1
    results["grant"]["status"] = "active"
    results["grant"].update(safe_grant_metadata(grant_struct))
    emit("grant active; safe metadata: " + json.dumps(results["grant"]))
    emit("grant structure (names/types only): " + describe(grant_struct))
    write_results(results)

    base, token = extract_gateway(grant_struct)
    if not base or not token:
        emit("gateway auto-extract incomplete (base/token); stage2 module may use grant_struct directly")
    else:
        SECRETS.add(base)
        SECRETS.add(token)
    gw = Gateway(base, token)

    # Wait for the frozen dataset and the operator's go signal.
    emit("waiting for frozen cases.json + go signal")
    deadline = time.time() + WAIT_TIMEOUT
    while time.time() < deadline:
        if os.path.exists(CASES_PATH) and os.path.exists(GO_PATH):
            break
        time.sleep(5)
    if not (os.path.exists(CASES_PATH) and os.path.exists(GO_PATH)):
        results["limitations"].append(
            "timed out waiting for the frozen dataset; no scored calls were made")
        emit("TIMEOUT waiting for dataset; exiting without scored calls")
        write_results(results)
        return 1
    with open(CASES_PATH) as f:
        cases_doc = json.load(f)
    cases = cases_doc["cases"]
    emit(f"loaded {len(cases)} frozen cases; player={cases_doc.get('player')}")

    if os.path.exists(STAGE2_PATH):
        emit("loading operator stage2 module (no secrets inside)")
        spec = importlib.util.spec_from_file_location("jev_stage2", STAGE2_PATH)
        stage2 = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(stage2)
        try:
            stage2_out = stage2.run(gw, grant_struct, cases_doc, results)
        except Exception as e:
            results["status"] = "partial"
            results["limitations"].append(f"stage2 failed: {type(e).__name__}: {scrub(str(e))[:200]}")
            emit(f"stage2 raised {type(e).__name__}; falling back to built-in scoring")
            run_builtin(gw, cases, results, _log := [])
            for line in _log:
                emit(line)
        else:
            if isinstance(stage2_out, dict):
                for line in stage2_out.pop("log", []) or []:
                    emit("[stage2] " + str(line))
                for k, v in stage2_out.items():
                    results[k] = scrub(v)
            emit("stage2 finished")
    else:
        emit("no stage2 module; using built-in scoring")
        run_builtin(gw, cases, results, _log := [])
        for line in _log:
            emit(line)

    results["gatewayCalls"] = scrub(gw.calls)
    write_results(results)
    emit("done; status=" + str(results.get("status")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
