#!/usr/bin/env python3
"""Watches the school's website from outside the school, every five minutes (CPS, D-081, D-088).

It reads the website as a visitor does, checks that the list of files was signed by the school (school.json holds
the school's public key: nothing secret), and that every page, script and style is exactly what the school put
there. A few data files are checked at random each time, so all of them are checked over a few hours. It also holds
the school's payment account and payments number: the signed list and the payment page must carry exactly those,
and every number the website may send families to: a page that links to any other number stops the website.

If a file was changed, removed or added, the signature is wrong, or the account differs, it puts the school's own
signed stop folder (stop/) on the website at once, when the website's owner gave it a key for that (GitHub secrets
SITE_REPO and SITE_DEPLOY_KEY), and ends with an error: GitHub e-mails the person who set it up. If the website is
only out of reach, or was not updated for days, it ends with an error without stopping anything.

Each run writes state.json, which the workflow publishes for the safety door (docs/): «ok», «bad», «stopped» or
«unknown», with the time of the check.

    python watch.py                # check the website once
    python watch.py --test-alert   # end with an error on purpose, to see that the alert e-mail arrives
    python watch.py --all          # check every file (slower)
    python watch.py --no-stop      # check, but never put the stop folder on the website
"""
import base64
import hashlib
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
EVERY_TIME = (".html", ".js", ".css", ".png", ".jpg", ".jpeg")
SAMPLE = 12
TRIES = 3
PAY_PAGE = "pay/index.html"


class Missing(RuntimeError):
    """The website answered that the file is not there (someone removed it): a change, not a network problem."""


def fetch(url: str) -> bytes:
    last = None
    for attempt in range(TRIES):
        sep = "&" if "?" in url else "?"
        req = urllib.request.Request(f"{url}{sep}watch={int(time.time())}{attempt}",
                                     headers={"User-Agent": "school-site-watch/1", "Cache-Control": "no-cache"})
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            if exc.code in (404, 410):
                raise Missing(f"{url}: {exc.code}") from None
            last = exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last = exc
        time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"cannot read {url}: {last}")


def signature_ok(public_b64: str, signature: bytes, data: bytes) -> bool:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    try:
        Ed25519PublicKey.from_public_bytes(base64.b64decode(public_b64)).verify(base64.b64decode(signature.strip()),
                                                                              data)
        return True
    except (InvalidSignature, ValueError):
        return False


def address(site: str, path: str) -> str:
    """A page is checked at the address visitors open (verify/ rather than verify/index.html)."""
    if path == "index.html":
        return f"{site}/"
    if path.endswith("/index.html"):
        return f"{site}/{path[:-len('index.html')]}"
    return f"{site}/{path}"


def pay_problems(conf: dict, body: dict, page: bytes | None) -> list[str]:
    """The account and number the watcher holds against the signed list and the payment page (D-088). A website
    with no payment page is fine (payment by transfer is off); one with another account is not."""
    pinned, signed = conf.get("pay"), body.get("pay")
    if signed is None:
        return ["صفحة الدفع موجودة دون حساب موقّع / a payment page without a signed account"] if page else []
    if pinned is None:
        return ["الموقع يعرض حساب دفع لا يعرفه المراقب: ضع ملف school.json الجديد / an account the watcher does not hold"]
    if signed != pinned:
        return ["حساب الدفع أو رقم موظف الدفعات في الموقع غير المثبَّت في المراقب / the account differs from the pinned one"]
    if page is None:
        return []
    text = page.decode("utf-8", "replace")
    if pinned["account"] not in text or f"wa.me/{pinned['phone']}" not in text or pinned["beneficiary"] not in text:
        return ["صفحة الدفع لا تعرض الحساب المثبَّت / the payment page does not show the pinned account"]
    return []


# a number to call or write to, as a page can link to it (D-088): WhatsApp, a call, a text message, or the
# family page's own list of the school's ways
LINKED = re.compile(r"(?:wa\.me/|api\.whatsapp\.com/send/?\?phone=|whatsapp://send/?\?phone=|tel:|sms:|"
                    r"data-(?:wa|tel)=[\"'])\+?([0-9][0-9 ().-]{5,20}[0-9])", re.IGNORECASE)


def number_problems(conf: dict, body: dict, pages: dict) -> list[str]:
    """Every number the website links to must be one the watcher holds (D-088): a page that sends families to
    another number stops the website, even when it is signed (a stolen key)."""
    pinned, signed = conf.get("numbers"), body.get("numbers")
    if pinned is None:
        return []  # a kit made before the numbers were pinned
    if signed is None or sorted(signed) != sorted(pinned):
        return ["أرقام التواصل في الموقع غير المثبَّتة في المراقب / the website's numbers differ from the pinned ones"]
    allowed, bad = set(pinned), []
    for path, data in pages.items():
        for raw in LINKED.findall(data.decode("utf-8", "replace")):
            digits = "".join(c for c in raw if c.isdigit())
            if digits not in allowed:
                bad.append(f"رقم غير مثبَّت في {path} / a number the watcher does not hold in {path}: ...{digits[-4:]}")
    return sorted(set(bad))


def check(conf: dict, everything=False) -> tuple[str, list[str]]:
    """(state, problems): state is "ok", "stopped" (the school's stop folder is up), "bad" (something was changed:
    the stop folder must go up) or "unknown" (the website is out of reach, or old)."""
    site = conf["site"].rstrip("/")
    try:
        manifest, signature = fetch(f"{site}/guard/manifest.json"), fetch(f"{site}/guard/manifest.sig")
    except Missing as exc:
        return "bad", [f"قائمة الملفات الموقّعة محذوفة / the signed list was removed: {exc}"]
    except RuntimeError as exc:
        return "unknown", [f"لا يمكن قراءة قائمة الملفات الموقّعة / the signed list cannot be read: {exc}"]
    if not signature_ok(conf["public_key"], signature, manifest):
        return "bad", ["قائمة الملفات ليست موقّعة بمفتاح المدرسة: قد يكون الموقع غُيّر / the list is not signed by the school"]
    body = json.loads(manifest)
    changed, unreadable = [], []
    if body.get("gen") != conf.get("gen"):
        changed.append("الموقع موقّع بمفاتيح قديمة أو أخرى / signed with another key generation")
    files = body["files"]
    always = [p for p in files if p.endswith(EVERY_TIME)]
    rest = [p for p in files if p not in always]
    chosen = always + (rest if everything else random.sample(rest, min(SAMPLE, len(rest))))
    pay_page, pages = None, {}
    for path in chosen:
        try:
            data = fetch(address(site, path))
        except Missing as exc:
            changed.append(f"ملف محذوف / removed: {path}: {exc}")
            continue
        except RuntimeError as exc:
            unreadable.append(f"ملف لا يُقرأ / cannot read {path}: {exc}")
            continue
        if hashlib.sha256(data).hexdigest() != files[path]:
            changed.append(f"ملف تغيّر / changed: {path}")
        else:
            if path == PAY_PAGE:
                pay_page = data
            if path.endswith((".html", ".js")):
                pages[path] = data
    if not body.get("stopped"):
        changed += pay_problems(conf, body, pay_page)
        changed += number_problems(conf, body, pages)
    state = "متوقف (صفحة الإيقاف) / stopped" if body.get("stopped") else "يعمل / running"
    print(f"{conf.get('school', '')}: {state}; made {body['made_at']}; checked {len(chosen)} of {len(files)} files")
    if changed:
        return "bad", changed + unreadable
    if body.get("stopped"):
        return "stopped", unreadable  # the school's own stop folder: it may stay up for days
    made = datetime.fromisoformat(body["made_at"])
    hours = (datetime.now(timezone.utc) - made).total_seconds() / 3600
    if hours > conf.get("max_age_hours", 100):
        return "unknown", [f"لم يُحدَّث الموقع منذ {hours:.0f} ساعة، أو أُعيدت إليه نسخة قديمة / not updated for {hours:.0f} h"]
    return ("unknown", unreadable) if unreadable else ("ok", [])


def stop_files() -> dict:
    """The school's signed stop folder, as it came in the kit; refused if anything in it differs."""
    root = HERE / "stop"
    files = {str(p.relative_to(root)).replace("\\", "/"): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    manifest, signature = files.get("guard/manifest.json"), files.get("guard/manifest.sig")
    conf = json.loads((HERE / "school.json").read_text(encoding="utf-8"))
    if manifest is None or signature is None or not signature_ok(conf["public_key"], signature, manifest):
        raise RuntimeError("the stop folder in this kit is not signed by the school")
    body = json.loads(manifest)
    if not body.get("stopped"):
        raise RuntimeError("the folder in stop/ is not the school's stop folder")
    for path, digest in body["files"].items():
        if hashlib.sha256(files.get(path, b"")).hexdigest() != digest:
            raise RuntimeError(f"the stop folder was changed: {path}")
    return files


def auto_stop() -> str:
    """Puts the stop folder on the website (a git repository) with the key its owner gave the watcher. Returns what
    happened, in words for the log."""
    repo, key = os.environ.get("SITE_REPO", "").strip(), os.environ.get("SITE_DEPLOY_KEY", "")
    if not repo or not key.strip():
        return "لم يُوقَف الموقع تلقائيًا: لا يوجد مفتاح رفع (SITE_REPO و SITE_DEPLOY_KEY). أوقفه بيدك الآن. / no upload key"
    from upload import mirror

    files = stop_files()
    with tempfile.TemporaryDirectory() as tmp:
        key_file = Path(tmp) / "key"
        key_file.write_text(key.strip() + "\n", encoding="utf-8")
        key_file.chmod(0o600)
        env = {**os.environ, "GIT_SSH_COMMAND": f"ssh -i {key_file} -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new",
               "GIT_TERMINAL_PROMPT": "0"}
        site = Path(tmp) / "site"
        run = lambda *a: subprocess.run(["git", *a], check=True, env=env, capture_output=True, timeout=120)  # noqa: E731
        run("clone", "-q", "--depth", "1", repo, str(site))
        mirror(files, site)
        run("-C", str(site), "add", "-A")
        if subprocess.run(["git", "-C", str(site), "diff", "--cached", "--quiet"], env=env).returncode == 0:
            return "صفحة الإيقاف موجودة أصلًا في مستودع الموقع / the stop folder is already there"
        run("-C", str(site), "-c", "user.name=school-site-watch", "-c", "user.email=watch@invalid", "commit", "-q",
            "-m", "STOPPED by the school's watcher: the website differed from what the school signed")
        run("-C", str(site), "push", "-q")
    return "أُوقف الموقع تلقائيًا: وُضعت صفحة الإيقاف الموقّعة مكانه. / the stop folder is on the website now"


def write_state(conf: dict, state: str):
    out = {"v": 1, "state": state, "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "gen": conf.get("gen"), "site": conf.get("site")}
    (HERE / "state.json").write_text(json.dumps(out) + "\n", encoding="utf-8")


def main(argv) -> int:
    conf = json.loads((HERE / "school.json").read_text(encoding="utf-8"))
    print(f"public key fingerprint: {conf.get('fingerprint', '')}")
    if "--test-alert" in argv:
        print("تنبيه تجريبي: إذا وصلك بريد من GitHub بفشل هذا التشغيل فالتنبيه يعمل. / test alert")
        return 1
    state, problems = check(conf, everything="--all" in argv)
    for p in problems:
        print("ALERT:", p)
    if state == "bad" and "--no-stop" not in argv:
        try:
            print(auto_stop())
        except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
            print("لم يُوقَف الموقع تلقائيًا / the automatic stop failed:", exc)
    write_state(conf, state)
    if state == "stopped":
        print("الموقع متوقف بصفحة الإيقاف الموقّعة من المدرسة. / the school's stop folder is up")
        return 0
    if problems:
        print("اتبع خطة الطوارئ في README.md. / follow the emergency plan in README.md")
        return 1
    print("OK: كل الملفات كما وضعتها المدرسة / every file is as the school put it")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
