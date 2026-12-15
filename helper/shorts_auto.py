"""Shorts automation helper, called by the n8n workflow. Every command prints ONE line of JSON (and exits 0).

  shorts_auto.py next                     pick the next idea, return the Gemini prompt     (status todo -> writing)
  shorts_auto.py save <base64 json>       check Gemini's script; save it or ask for a rewrite (writing -> review)
  shorts_auto.py plan <id>                picture sheet + everything the review email needs
  shorts_auto.py act <action> <id> <token>   approve / skip / posted (from the email buttons)
  shorts_auto.py build <id>               build the finished Short with make_short.py      (approved -> built)
  shorts_auto.py status                   show the queue

Files: shorts/queue.json (ideas + status), shorts/shorts-auto.json (the written Shorts, make_short.py format),
shorts/automation/prompt.md (writing rules), shorts/automation/videos.json (long-video links), automation/log/.
"""
import base64
import datetime as dt
import json
import re
import secrets
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent                      # your channel folder
SHORTS = ROOT / "shorts"
QUEUE = SHORTS / "queue.json"
BATCH = "shorts-auto.json"
PY = sys.executable
MAKE_SHORT = ROOT / "tools" / "make_short.py"
LOG = HERE / "log"
MAX_ATTEMPTS = 3
DEFAULT_AVOID = ["snow", "winter", "cartoon", "animation", "illustration", "3d", "bali", "indonesia", "taiwan",
                 "vietnam", "maldives", "mexico", "hawaii", "florida", "japan", "fuji", "alps", "switzerland",
                 "china", "hong kong", "thailand"]
BANNED = [(r"\bpesos?\b|₱|\bPHP\s?\d", "money must be in US dollars, not pesos"),
          (r"\bbaht\b|฿|\bTHB\s?\d", "money must be in US dollars, not baht"),
          (r"\bwindel\b", "no presenter greeting (no 'Windel')"),
          (r"\bsubscribe\b", "don't write 'subscribe' (it's added automatically)")]


def out(**kw):
    print(json.dumps(kw, ensure_ascii=False))
    return 0


def load(path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def save_json(path, data):
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")


def queue():
    return load(QUEUE, [])


def find(q, **kw):
    return next((i for i in q if all(i.get(k) == v for k, v in kw.items())), None)


def next_number():
    """Next free sNN across every shorts-*.json and the queue."""
    nums = [int(m) for f in SHORTS.glob("shorts-*.json")
            for m in re.findall(r'"id":\s*"s(\d+)-', f.read_text(encoding="utf-8"))]
    nums += [int(i["id"][1:3]) for i in queue() if i.get("id")]
    return max(nums + [10]) + 1


def slug(title):
    words = re.sub(r"[^a-z0-9 ]", "", title.lower().replace("#shorts", "")).split()
    return "-".join(words[:5])


def example_short():
    batch = load(SHORTS / "shorts-02.json", [])
    ex = next((s for s in batch if s["id"] == "s10-christmas-september"), None)
    if not ex:
        return "{}"
    keep = {k: ex[k] for k in ("title", "hook_text") if k in ex}
    keep["beats"] = [{k: b[k] for k in ("text", "rank_text", "local", "video") if k in b} for b in ex["beats"][:3]]
    return json.dumps(keep, ensure_ascii=False, indent=1)


def prompt_for(item):
    p = (HERE / "prompt.md").read_text(encoding="utf-8")
    return (p.replace("{{TITLE}}", item["title"]).replace("{{HOOK}}", item["hook"])
             .replace("{{LINKS_TO}}", videos().get(item["links_to"], {}).get("title", item["links_to"]))
             .replace("{{EXAMPLE}}", example_short()))


def videos():
    return load(HERE / "videos.json", {})


# ---------------------------------------------------------------- commands
def cmd_next():
    q = queue()
    waiting = [i for i in q if i["status"] == "review"]
    if waiting:
        i = waiting[0]
        return out(action="remind", id=i["id"], title=i["short_title"],
                   message=f"A Short is still waiting for your review: {i['short_title']}. "
                           "No new Short was written today. Approve or skip it from the review email.")
    stuck = find(q, status="writing")                      # a run that died half-way: write it again
    item = stuck or find(q, status="todo")
    if not item:
        return out(action="empty", message="The Shorts queue is empty. Add new ideas to shorts/queue.json "
                                           "(or ask Claude to suggest the next 7 from SHORTS-PLAN.md).")
    if not item.get("id"):
        item["id"] = f"s{next_number():02d}-{slug(item['title'])}"
    item.update(status="writing", attempts=0, started=dt.datetime.now().isoformat(timespec="minutes"))
    save_json(QUEUE, q)
    base = prompt_for(item)
    (LOG / f"{item['id']}.prompt.txt").write_text(base, encoding="utf-8")
    return out(action="write", id=item["id"], title=item["title"], prompt=base)


def check(short, item):
    """Returns (fixed short, list of problems). Fixes small things itself, reports the rest for a rewrite."""
    errs = []
    beats = short.get("beats") or []
    if not isinstance(beats, list) or not (4 <= len(beats) <= 8):
        errs.append(f"use 5 to 7 beats (got {len(beats) if isinstance(beats, list) else 0})")
        beats = beats if isinstance(beats, list) else []
    clean = []
    for k, b in enumerate(beats):
        if not isinstance(b, dict) or not str(b.get("text", "")).strip():
            errs.append(f"beat {k + 1} has no text")
            continue
        b = {"text": re.sub(r"\s+", " ", b["text"]).strip(), "rank_text": str(b.get("rank_text", "")).strip(),
             "local": [str(x) for x in (b.get("local") or [])][:2], "video": [str(x) for x in (b.get("video") or [])][:2]}
        if not b["local"] and not b["video"]:
            errs.append(f"beat {k + 1} needs picture searches (local and/or video)")
        clean.append(b)
    text = " ".join(b["text"] for b in clean)
    words = len(text.split())
    if not 60 <= words <= 115:
        errs.append(f"the script must be 65-105 words in total (it has {words})")
    for pat, why in BANNED:
        if re.search(pat, text, re.I):
            errs.append(why)
    if not re.search(r"twist", text, re.I):
        errs.append("include one twist starting with \"But here's the twist\"")
    if clean and "?" not in clean[-1]["text"]:
        errs.append("end the last beat with a question for the comments")
    title = re.sub(r"\s*#shorts\s*$", "", str(short.get("title", "")).strip(), flags=re.I)
    if not title:
        errs.append("missing title")
    hook = str(short.get("hook_text", "")).strip()
    if not hook or len(hook.split()) > 7:
        errs.append("hook_text must be 1-6 words")
    facts = [f for f in (short.get("facts_to_check") or []) if isinstance(f, dict) and f.get("claim")]
    if re.search(r"\d", text) and not facts:
        errs.append("list every number/fact in facts_to_check with an official source")
    low = text.lower()
    avoid = sorted({a.lower() for a in (short.get("avoid") or []) + DEFAULT_AVOID if a.lower() not in low})
    tags = [t if t.startswith("#") else "#" + t for t in (short.get("hashtags") or [])]
    if "#shorts" not in tags:
        tags = ["#shorts"] + tags
    fixed = {"id": item["id"], "title": (title + " #shorts")[:100], "hook_text": hook, "beats": clean,
             "avoid": avoid, "hashtags": tags[:7],
             "disclaimer": str(short.get("disclaimer") or "Prices and rules change often, so always check official "
                                                          "sources before you decide."),
             "facts_to_check": facts, "links_to": item["links_to"]}
    v = videos().get(item["links_to"], {})
    if v.get("url"):
        fixed.update(related_title=v["title"], related_url=v["url"])
    return fixed, errs


def cmd_save(b64):
    q = queue()
    item = find(q, status="writing")
    if not item:
        return out(ok=False, retry=False, message="Nothing is being written right now.")
    item["attempts"] = item.get("attempts", 0) + 1
    raw = base64.b64decode(b64).decode("utf-8", "replace")
    (LOG / f"{item['id']}.gemini-{item['attempts']}.txt").write_text(raw, encoding="utf-8")
    try:
        m = re.search(r"\{.*\}", raw, re.S)
        short = json.loads(m.group(0) if m else raw)
        fixed, errs = check(short, item)
    except (ValueError, AttributeError) as e:
        fixed, errs = None, [f"return valid JSON only ({e.__class__.__name__})"]
    if not errs:
        batch = [s for s in load(SHORTS / BATCH, []) if s["id"] != item["id"]] + [fixed]
        save_json(SHORTS / BATCH, batch)
        item.update(status="review", token=secrets.token_hex(8), short_title=fixed["title"],
                    written=dt.datetime.now().isoformat(timespec="minutes"))
        save_json(QUEUE, q)
        return out(ok=True, id=item["id"], attempts=item["attempts"])
    if item["attempts"] < MAX_ATTEMPTS:
        save_json(QUEUE, q)
        fix = ("\n\nYOUR PREVIOUS ANSWER HAD THESE PROBLEMS. Rewrite the whole JSON and fix them:\n- "
               + "\n- ".join(errs) + "\n\nYour previous answer was:\n" + raw[:4000])
        base = (LOG / f"{item['id']}.prompt.txt").read_text(encoding="utf-8")
        return out(ok=False, retry=True, id=item["id"], errors=errs, prompt=base + fix)
    item.update(status="failed", errors=errs)
    save_json(QUEUE, q)
    return out(ok=False, retry=False, id=item["id"], errors=errs,
               message=f"Gemini couldn't write a Short that passes the checks for \"{item['title']}\" after "
                       f"{MAX_ATTEMPTS} tries. Problems: " + "; ".join(errs) +
                       ". The idea is marked 'failed' in shorts/queue.json; set it back to 'todo' to try again.")


def run_make_short(args, logname):
    LOG.mkdir(exist_ok=True)
    with open(LOG / logname, "w", encoding="utf-8") as f:
        p = subprocess.run([PY, str(MAKE_SHORT), BATCH, *args], stdout=f, stderr=subprocess.STDOUT,
                           cwd=str(ROOT), text=True, encoding="utf-8", errors="replace")
    return p.returncode, (LOG / logname).read_text(encoding="utf-8", errors="replace")


def cmd_plan(sid):
    q = queue()
    item = find(q, id=sid)
    short = next((s for s in load(SHORTS / BATCH, []) if s["id"] == sid), None)
    if not item or not short:
        return out(ok=False, message=f"{sid} not found")
    code, log = run_make_short([sid, "--plan", "--no-open"], f"{sid}.plan.log")
    png = ROOT / "output" / "shorts" / f"{sid}-plan.png"
    sheet_b64, holds = "", None
    m = re.search(r"(\d+) with nothing found", log)
    if m:
        holds = int(m.group(1))
    if png.exists():
        from PIL import Image                          # a smaller JPEG for the email attachment
        im = Image.open(png).convert("RGB")
        im.thumbnail((1400, 4000))
        jpg = png.with_suffix(".email.jpg")
        im.save(jpg, quality=80)
        sheet_b64 = base64.b64encode(jpg.read_bytes()).decode()
    return out(ok=code == 0 and bool(sheet_b64), id=sid, token=item["token"], title=short["title"],
               hook_text=short["hook_text"], beats=[b["text"] for b in short["beats"]],
               words=len(" ".join(b["text"] for b in short["beats"]).split()),
               facts=short.get("facts_to_check", []), links_to=item["links_to"],
               related=videos().get(item["links_to"], {}), holds=holds, sheet_b64=sheet_b64,
               sheet_path=str(png), log_tail=log[-600:] if code else "")


def cmd_act(action, sid, token):
    q = queue()
    item = find(q, id=sid)
    if not item or not token or item.get("token") != token:
        return out(ok=False, build=False, message="This link is not valid (wrong or old Short).")
    title = item.get("short_title", item["title"])
    if action == "approve":
        if item["status"] != "review":
            return out(ok=False, build=False, message=f"\"{title}\" is already {item['status']}.")
        item["status"] = "approved"
        save_json(QUEUE, q)
        return out(ok=True, build=True, id=sid,
                   message=f"Approved: \"{title}\". Building it now (about 5-15 minutes). "
                           "You'll get an email when it's ready to upload.")
    if action == "skip":
        if item["status"] not in ("review", "failed"):
            return out(ok=False, build=False, message=f"\"{title}\" is already {item['status']}.")
        item["status"] = "skipped"
        save_json(QUEUE, q)
        return out(ok=True, build=False, message=f"Skipped: \"{title}\". Tomorrow's run writes the next idea.")
    if action == "posted":
        item.update(status="posted", posted=dt.datetime.now().isoformat(timespec="minutes"))
        save_json(QUEUE, q)
        left = sum(i["status"] == "todo" for i in q)
        return out(ok=True, build=False, message=f"Marked as posted: \"{title}\". {left} ideas left in the queue.")
    return out(ok=False, build=False, message="Unknown action.")


def cmd_build(sid):
    q = queue()
    item = find(q, id=sid)
    if not item or item["status"] != "approved":
        return out(ok=False, message=f"{sid} is not approved, so it was not built.")
    item["status"] = "building"
    save_json(QUEUE, q)
    code, log = run_make_short([sid, "--no-clipboard"], f"{sid}.build.log")
    q = queue()
    item = find(q, id=sid)
    m = re.search(r"DONE \S+: ([\d.]+)s in (\d+)s", log)
    up = re.search(r"upload:\s+(.+?\.mp4) \(([\d.]+) MB\)", log)
    desc = ROOT / f"description-{sid}.txt"
    if code or not m:
        item["status"] = "approved"                      # so the approve link / a rerun can try again
        save_json(QUEUE, q)
        return out(ok=False, id=sid, message=f"The build of {sid} failed. Last lines of the log:\n{log[-900:]}")
    item.update(status="built", built=dt.datetime.now().isoformat(timespec="minutes"))
    save_json(QUEUE, q)
    rel = videos().get(item["links_to"], {})
    return out(ok=True, id=sid, token=item["token"], title=item["short_title"], seconds=float(m.group(1)),
               build_seconds=int(m.group(2)), upload=up.group(1) if up else "", upload_mb=up.group(2) if up else "",
               description=desc.read_text(encoding="utf-8") if desc.exists() else "",
               links_to=item["links_to"], related=rel)


def cmd_status():
    q = queue()
    return out(queue=[{k: i.get(k) for k in ("n", "id", "status", "title")} for i in q])


def main():
    sys.stdout.reconfigure(encoding="utf-8")       # n8n reads stdout as UTF-8 (°, $, quotes)
    LOG.mkdir(exist_ok=True)
    a = sys.argv[1:]
    try:
        if a[:1] == ["next"]:
            return cmd_next()
        if a[:1] == ["save"] and len(a) == 2:
            return cmd_save(a[1])
        if a[:1] == ["plan"] and len(a) == 2:
            return cmd_plan(a[1])
        if a[:1] == ["act"] and len(a) == 4:
            return cmd_act(*a[1:])
        if a[:1] == ["build"] and len(a) == 2:
            return cmd_build(a[1])
        if a[:1] == ["status"]:
            return cmd_status()
        return out(ok=False, message="usage: next | save <b64> | plan <id> | act <action> <id> <token> | build <id>")
    except Exception as e:  # always answer n8n with JSON
        return out(ok=False, retry=False, message=f"{e.__class__.__name__}: {e}")


if __name__ == "__main__":
    sys.exit(main())
