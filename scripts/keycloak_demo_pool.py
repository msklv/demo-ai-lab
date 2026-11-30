#!/usr/bin/env python3
"""Пул демо-учёток realm `dev`: создать N логинов, удалить старые, пароли — в приватный файл.

Admin API закрыт от интернета (админ-пути не маршрутизируются, keycloak-spec §4.5),
поэтому сначала port-forward, потом скрипт:

    kubectl --context demo-ai-lab -n keycloak port-forward svc/keycloak 18080:8080 &
    ./scripts/keycloak_demo_pool.py --base http://127.0.0.1:18080 \\
        --delete-prefix devrel --prefix hlpp --count 40

Что делает (идемпотентно, повторный прогон = ротация паролей):
  1. удаляет пользователей, чей логин совпадает с `--delete-prefix` + номер;
  2. создаёт `--prefix-NN` (NN от --start), пароль 20 символов, `temporary=false`, роль `--role`;
  3. перезаписывает секцию «Пул демо-учёток» в `keycloak-users.local.md` (0600, вне git).

Пароли не печатаются: в stdout — только сводка и логины.
"""

import argparse
import json
import re
import secrets
import string
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

SECTION = "## Пул демо-учёток (HighLoad++ 2026)"
UPPER, LOWER, DIGITS = string.ascii_uppercase, string.ascii_lowercase, string.digits
SYMBOLS = "!@^=+-_"  # без кавычек/обратных слэшей — значения попадают в markdown-таблицу
ALPHABET = UPPER + LOWER + DIGITS + SYMBOLS


def parse_secret_file(path):
    out = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        m = re.match(r"^([A-Za-z0-9_.-]+): (.+)$", line)
        if m:
            out[m.group(1)] = m.group(2).rstrip()
    return out


def gen_password(n=20):
    while True:
        pw = "".join(secrets.choice(ALPHABET) for _ in range(n))
        if (any(c in LOWER for c in pw) and any(c in UPPER for c in pw)
                and any(c in DIGITS for c in pw) and any(c in SYMBOLS for c in pw)):
            return pw


class Keycloak:
    def __init__(self, base, realm, user, password):
        self.base, self.realm = base.rstrip("/"), realm
        self.user, self.password = user, password
        self.token = self._token()

    def _token(self):
        data = urllib.parse.urlencode({
            "grant_type": "password", "client_id": "admin-cli",
            "username": self.user, "password": self.password,
        }).encode()
        req = urllib.request.Request(
            f"{self.base}/realms/master/protocol/openid-connect/token",
            data=data, method="POST")
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)["access_token"]

    def req(self, method, path, body=None, retry=True):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Authorization": f"Bearer {self.token}",
                                              "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read()
                return r.status, (json.loads(raw) if raw else None)
        except urllib.error.HTTPError as e:
            if e.code == 401 and retry:
                self.token = self._token()
                return self.req(method, path, body, retry=False)
            detail = e.read().decode("utf-8", "replace")[:400]
            raise SystemExit(f"{method} {path} → HTTP {e.code}: {detail}")

    def users(self, search):
        _, data = self.req("GET", f"/admin/realms/{self.realm}/users"
                                  f"?search={urllib.parse.quote(search)}&max=200")
        return data or []

    def role(self, name):
        st, data = self.req("GET", f"/admin/realms/{self.realm}/roles/{name}")
        if st != 200 or not data:
            raise SystemExit(f"роль {name} в realm {self.realm} не найдена")
        return data


def pool_logins(prefix, start, count):
    return [f"{prefix}-{i:02d}" for i in range(start, start + count)]


def delete_pool(kc, prefix, dry_run):
    """Удаляет всех пользователей, чей логин — `prefix` + номер (`devrel01`, `hlpp-40`)."""
    pattern = re.compile(rf"^{re.escape(prefix)}-?\d+$")
    doomed = [u for u in kc.users(prefix) if pattern.match(u["username"])]
    for u in doomed:
        if not dry_run:
            kc.req("DELETE", f"/admin/realms/{kc.realm}/users/{u['id']}")
    return [u["username"] for u in doomed]


def create_pool(kc, logins, role, attrs, dry_run):
    rows = []
    for idx, login in enumerate(logins, 1):
        # firstName/lastName обязательны профилем реалма: без них Keycloak отвергает вход
        # с «Account is not fully set up» — проверено 2026-11-30.
        profile = {"firstName": "HighLoad", "lastName": f"Guest {idx:02d}"}
        existing = [u for u in kc.users(login) if u["username"] == login]
        if existing:
            uid = existing[0]["id"]
        else:
            if dry_run:
                rows.append((idx, login, "DRY-RUN"))
                continue
            st, _ = kc.req("POST", f"/admin/realms/{kc.realm}/users", {
                "username": login,
                "email": f"{login}@demo-ai-lab.ru",
                "enabled": True,
                "emailVerified": False,
                "attributes": attrs,
                **profile,
            })
            existing = [u for u in kc.users(login) if u["username"] == login]
            if not existing:
                raise SystemExit(f"{login}: POST вернул {st}, пользователь не появился")
            uid = existing[0]["id"]
        pw = gen_password()
        if not dry_run:
            kc.req("PUT", f"/admin/realms/{kc.realm}/users/{uid}", profile)
            kc.req("PUT", f"/admin/realms/{kc.realm}/users/{uid}/reset-password",
                   {"type": "password", "value": pw, "temporary": False})
            kc.req("POST", f"/admin/realms/{kc.realm}/users/{uid}/role-mappings/realm",
                   [{"id": role["id"], "name": role["name"]}])
        rows.append((idx, login, pw))
    return rows


def update_users_file(path, rows, deleted, date_str):
    text = Path(path).read_text(encoding="utf-8")
    start = text.index(SECTION)
    tail = re.search(r"^Вход:.*$", text[start:], re.M)
    end = start + tail.start() if tail else len(text)

    head = [
        SECTION, "",
        f"Пул заменён {date_str}: старые логины удалены из realm, новые созданы тем же "
        f"скриптом (`scripts/keycloak_demo_pool.py`). Realm `dev`, роль `app-user`, политика "
        f"пароля realm `length(16) and notUsername and notEmail` — пароли по 20 символов, уникальные.",
        "Аккаунты — на зал: квоты `ai-token-ratelimit` и access-лог различают гостей по `x-consumer`.",
        "**Значения приватные: не публиковать, не пересылать в чат.**", "",
        "| # | Логин | Пароль | Роль |", "|---|---|---|---|",
    ]
    body = [f"| {i} | `{login}` | `{pw}` | `app-user` |" for i, login, pw in rows]
    if deleted:
        note = ["", f"Удалены {date_str}: " + ", ".join(f"`{u}`" for u in deleted) + ".", ""]
    else:
        note = [""]
    Path(path).write_text(text[:start] + "\n".join(head + body + note) + text[end:],
                          encoding="utf-8")
    Path(path).chmod(0o600)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", default="http://127.0.0.1:18080",
                    help="admin API базовый URL (port-forward; по умолчанию %(default)s)")
    ap.add_argument("--realm", default="dev")
    ap.add_argument("--prefix", default="hlpp")
    ap.add_argument("--start", type=int, default=1, help="первый номер пула")
    ap.add_argument("--count", type=int, default=40)
    ap.add_argument("--role", default="app-user")
    ap.add_argument("--attribute", action="append", default=[],
                    metavar="KEY=VALUE", help="атрибут пользователя (можно повторять)")
    ap.add_argument("--delete-prefix", action="append", default=[],
                    help="удалить всех пользователей с таким префиксом логина")
    ap.add_argument("--admin-file", default="keycloak-admin.local.md")
    ap.add_argument("--users-file", default="keycloak-users.local.md")
    ap.add_argument("--date", default=None, help="дата для секции файла (YYYY-MM-DD)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    admin = parse_secret_file(args.admin_file)
    kc = Keycloak(args.base, args.realm,
                  admin["bootstrap-admin-username"], admin["bootstrap-admin-password"])
    role = kc.role(args.role)
    attrs = {}
    for item in args.attribute:
        k, _, v = item.partition("=")
        attrs[k] = [v]

    deleted = []
    for pref in args.delete_prefix:
        gone = delete_pool(kc, pref, args.dry_run)
        deleted += gone
        print(f"deleted [{pref}]: {len(gone)}", *gone, sep="\n  " if gone else "")

    logins = pool_logins(args.prefix, args.start, args.count)
    rows = create_pool(kc, logins, role, attrs, args.dry_run)
    print(f"created/updated [{args.prefix}]: {len(rows)}  ({logins[0]} … {logins[-1]})")

    if not args.dry_run:
        date_str = args.date or __import__("datetime").date.today().isoformat()
        update_users_file(args.users_file, rows, deleted, date_str)
        print(f"passwords → {args.users_file} (0600, вне git)")


if __name__ == "__main__":
    sys.exit(main())
