#!/usr/bin/env python3
"""netpol_check.py — сверка сетевого периметра агентов (`her`, `dsh`) с каталогом MCP и пробами.

Что проверяет (references/agent-network-policy.md §5, §6, §8 п.4):

1. Набор объектов в `her`/`dsh`: `agent-default-deny`, `agent-egress-l4`, `agent-egress-l7`,
   `agent-ingress`/`dsh-ingress` (+ `dsh-auth-*`), `acme-solver-allow`.
2. Инвариант «одна цель — один объект»: ни одна пара (namespace, port) не описана и в L4-правиле агента,
   и в L7-CNP — иначе L7-путь обнуляется (политики складываются как ИЛИ).
3. Инвариант каталога: каждый `mcp_servers.*.url` из конфигов обоих агентов имеет правило в CNP,
   а правило без записи в конфиге — WARN (агент не должен видеть неопубликованное).
4. Пробы «обязано открыться / обязано упасть» из пода агента (`--no-probes` — пропустить: exec медленный).

Выход: 0 — всё зелёное, 2 — WARN, 1 — FAIL. Зависимости: только stdlib + kubectl.

Примеры:
    python3 scripts/netpol_check.py
    python3 scripts/netpol_check.py --brief --no-probes
    python3 scripts/netpol_check.py --json
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys

OK, WARN, FAIL, SKIP = "PASS", "WARN", "FAIL", "SKIP"
SEVERITY = {OK: 0, SKIP: 0, WARN: 1, FAIL: 2}
COLORS = {OK: "\033[32m", WARN: "\033[33m", FAIL: "\033[31m", SKIP: "\033[90m"}
RESET = "\033[0m"
ICONS = {OK: "✔", WARN: "▲", FAIL: "✘", SKIP: "·"}

NS_LABEL = "k8s:io.kubernetes.pod.namespace"

# Ожидаемые объекты по namespace (имена — как в gitops/apps/<ns>/50-networkpolicy.yaml).
EXPECTED = {
    "her": ["agent-default-deny", "agent-egress-l4", "agent-egress-l7", "agent-ingress", "acme-solver-allow"],
    "dsh": ["agent-default-deny", "agent-egress-l4", "agent-egress-l7", "dsh-ingress", "dsh-auth-ingress",
            "dsh-auth-egress", "acme-solver-allow"],
}

# `app.kubernetes.io/name` пода агента — по нему выбираются объекты политики.
AGENT_LABEL = {"her": "hermes", "dsh": "dsh"}

# Цели, которых нет в `mcp_servers` (DNS, шлюз, инференс, каталог моделей, внутренние порты dsh):
# правило для них законно и не считается «лишним».
INFRA_TARGETS = {
    "her": {("kube-system", 53), ("higress-system", 443), ("gpustack", 30080), ("llm", 80)},
    "dsh": {("kube-system", 53), ("higress-system", 443), ("gpustack", 30080),
            ("dsh", 3080), ("dsh", 4181)},
}

# Пробы: (ns, deployment, container|None, host, port, должно_быть_открыто, зачем)
PROBES = [
    ("her", "deploy/hermes", None, "docling.doc.svc.cluster.local", 8000, True, "MCP docling — в каталоге"),
    ("her", "deploy/hermes", None, "postgres.keycloak.svc.cluster.local", 5432, False, "чужая БД"),
    ("her", "deploy/hermes", None, "docling.doc.svc.cluster.local", 5001, False, "соседний порт docling"),
    ("her", "deploy/hermes", None, "10.99.0.1", 443, False, "apiserver (serviceSubnet)"),
    ("dsh", "deploy/dsh", "dsh", "docling.doc.svc.cluster.local", 8000, True, "MCP docling — в каталоге"),
    ("dsh", "deploy/dsh", "dsh", "postgres.keycloak.svc.cluster.local", 5432, False, "чужая БД"),
]


def paint(text: str, status: str, color: bool) -> str:
    return f"{COLORS[status]}{text}{RESET}" if color else text


class Checker:
    def __init__(self, kubeconfig: str, context: str, timeout: int, color: bool, stream: bool,
                 brief: bool) -> None:
        self.kubeconfig = os.path.expanduser(kubeconfig)
        self.context = context
        self.timeout = timeout
        self.color = color
        self.stream = stream
        self.brief = brief
        self.rows: list[dict] = []

    # ------------------------------------------------------------ kubectl
    def base(self) -> list[str]:
        cmd = ["kubectl", f"--kubeconfig={self.kubeconfig}"]
        if self.context:
            cmd.append(f"--context={self.context}")
        return cmd

    def kubectl(self, *args: str, timeout: int | None = None) -> tuple[int, str]:
        try:
            proc = subprocess.run(self.base() + list(args), capture_output=True, text=True,
                                  timeout=timeout or self.timeout)
        except subprocess.TimeoutExpired:
            return 124, "timeout"
        except FileNotFoundError:
            return 127, "kubectl не найден в PATH"
        return proc.returncode, (proc.stdout if proc.returncode == 0 else (proc.stderr or proc.stdout)).strip()

    def kjson(self, *args: str):
        rc, out = self.kubectl(*args, "-o", "json")
        if rc != 0:
            return None, out
        try:
            return json.loads(out), ""
        except json.JSONDecodeError as e:  # noqa: BLE001
            return None, f"bad json: {e}"

    def add(self, title: str, status: str, detail: str = "") -> None:
        self.rows.append({"title": title, "status": status, "detail": detail})
        if self.stream and not (self.brief and status == OK):
            line = f"  {ICONS[status]} {title}"
            if detail:
                line += f" — {detail}"
            print(paint(line, status, self.color), flush=True)

    # ------------------------------------------------------------ данные
    def load(self) -> dict:
        data: dict = {"np": {}, "cnp": {}, "services": {}, "her_urls": set(), "dsh_urls": set()}
        obj, err = self.kjson("get", "networkpolicy", "-A")
        for item in (obj or {}).get("items", []):
            ns = item["metadata"]["namespace"]
            data["np"].setdefault(ns, {})[item["metadata"]["name"]] = item.get("spec", {})
        obj, err = self.kjson("get", "ciliumnetworkpolicy", "-A")
        for item in (obj or {}).get("items", []):
            ns = item["metadata"]["namespace"]
            data["cnp"].setdefault(ns, {})[item["metadata"]["name"]] = item.get("spec", {})
        obj, _ = self.kjson("get", "services", "-A")
        for svc in (obj or {}).get("items", []):
            ns, name = svc["metadata"]["namespace"], svc["metadata"]["name"]
            ports = {p.get("port") for p in svc.get("spec", {}).get("ports") or []}
            data["services"][f"{name}.{ns}.svc"] = (ns, ports)
        # конфиги агентов: только строки url — значения ключей в вывод не попадают
        rc, out = self.kubectl("exec", "-n", "her", "deploy/hermes", "--", "hermes", "config", "get", "mcp_servers")
        if rc == 0:
            data["her_urls"] = set(re.findall(r"url:\s*(\S+)", out))
        obj, _ = self.kjson("get", "configmap", "dsh-config", "-n", "dsh")
        if obj:
            overlay = (obj.get("data") or {}).get("overlay.yml") or ""
            data["dsh_urls"] = set(re.findall(r"url:\s*(\S+)", overlay))
        return data

    @staticmethod
    def selector_name(spec: dict) -> str | None:
        """`app.kubernetes.io/name` из endpointSelector (CNP) или podSelector (NP)."""
        sel = spec.get("endpointSelector") or spec.get("podSelector") or {}
        return (sel.get("matchLabels") or {}).get("app.kubernetes.io/name")

    @classmethod
    def l7_targets(cls, cnp_specs: dict, agent: str) -> dict:
        """(namespace, port) -> набор путей из egress-CNP, применяемых к поду агента."""
        out: dict = {}
        for spec in cnp_specs.values():
            if cls.selector_name(spec) not in (agent, None):
                continue
            for rule in spec.get("egress") or []:
                nss = {ep.get("matchLabels", {}).get(NS_LABEL) for ep in rule.get("toEndpoints") or []}
                nss.discard(None)
                for tp in rule.get("toPorts") or []:
                    paths = [h.get("path", "*") for h in (tp.get("rules") or {}).get("http") or []]
                    for port in {int(p["port"]) for p in tp.get("ports") or [] if "port" in p}:
                        for ns in nss:
                            out.setdefault((ns, port), set()).update(paths or ["*"])
        return out

    @classmethod
    def l4_targets(cls, np_specs: dict, agent: str) -> set:
        """(namespace, port) из egress-правил обычной NetworkPolicy, применяемых к поду агента."""
        out = set()
        for spec in np_specs.values():
            if cls.selector_name(spec) not in (agent, None):
                continue
            for rule in spec.get("egress") or []:
                nss = {t.get("namespaceSelector", {}).get("matchLabels", {}).get("kubernetes.io/metadata.name")
                       for t in rule.get("to") or []}
                nss.discard(None)
                for port in {int(p["port"]) for p in rule.get("ports") or [] if "port" in p}:
                    for ns in nss:
                        out.add((ns, port))
        return out

    @staticmethod
    def url_targets(urls: set, services: dict, default_port: int = 80) -> dict:
        """url -> (ns, port) | None. Имена вида `<svc>.<ns>.svc[.cluster.local]`."""
        out = {}
        for url in sorted(urls):
            m = re.match(r"https?://([^/:]+)(?::(\d+))?", url)
            if not m:
                continue
            host, port = m.group(1), m.group(2)
            port = int(port) if port else (443 if url.startswith("https") else default_port)
            name = host[:-len(".cluster.local")] if host.endswith(".cluster.local") else host
            hit = services.get(name) or services.get(name + ".svc")
            if hit:
                out[url] = (hit[0], port)
            elif ".svc" in name:
                out[url] = None
        return out

    # ------------------------------------------------------------ проверки
    def run(self, no_probes: bool) -> dict:
        data = self.load()
        summary: dict = {"checks": self.rows}
        present_l7: dict = {}
        for ns, names in EXPECTED.items():
            have_np = set(data["np"].get(ns, {}))
            have_cnp = set(data["cnp"].get(ns, {}))
            missing = [n for n in names if n not in have_np and n not in have_cnp]
            if missing:
                self.add(f"{ns}: объекты политики", FAIL, f"нет {', '.join(missing)}")
            else:
                self.add(f"{ns}: объекты политики", OK, f"{len(names)} объектов")
            # «одна цель — один объект»
            l7 = self.l7_targets(data["cnp"].get(ns, {}), AGENT_LABEL[ns])
            l4 = self.l4_targets(data["np"].get(ns, {}), AGENT_LABEL[ns])
            both = sorted(set(l7) & l4)
            if both:
                self.add(f"{ns}: L7 против L4", FAIL,
                         "цели описаны и в L4, и в L7 (путь не действует): "
                         + ", ".join(f"{n}:{p}" for n, p in both))
            else:
                self.add(f"{ns}: L7 против L4", OK, "пересечений нет")
            present_l7[ns] = l7

        # инвариант каталога: конфиг -> правило
        for ns, urls in (("her", data["her_urls"]), ("dsh", data["dsh_urls"])):
            if not urls:
                self.add(f"{ns}: конфиг агента", WARN, "не прочитать mcp_servers (нет правила сверить)")
                continue
            targets = self.url_targets(urls, data["services"])
            bad = []
            for url, tgt in targets.items():
                if tgt is None:
                    bad.append(f"{url} (сервис не найден)")
                elif tgt not in present_l7.get(ns, {}):
                    bad.append(f"{url} -> {tgt[0]}:{tgt[1]} без правила")
            if bad:
                self.add(f"{ns}: каталог = правило", FAIL, "; ".join(bad))
            else:
                self.add(f"{ns}: каталог = правило", OK, f"{len(targets)} записей покрыты")
            infra = INFRA_TARGETS[ns]
            extra = sorted(t for t in present_l7.get(ns, {})
                           if t not in set(targets.values()) and t not in infra)
            if extra:
                self.add(f"{ns}: лишние правила", WARN,
                         "правило без записи в конфиге: " + ", ".join(f"{n}:{p}" for n, p in extra))
            else:
                self.add(f"{ns}: лишние правила", OK, "все правила соответствуют конфигу")

        if no_probes:
            self.add("пробы из подов", SKIP, "--no-probes")
        else:
            for ns, dep, container, host, port, want_open, why in PROBES:
                self.probe(ns, dep, container, host, port, want_open, why)

        worst = OK
        for row in self.rows:
            if SEVERITY[row["status"]] > SEVERITY[worst]:
                worst = row["status"]
        counts = {s: sum(1 for r in self.rows if r["status"] == s) for s in (OK, WARN, FAIL, SKIP)}
        summary.update({"worst": worst, "counts": counts})
        return summary

    def probe(self, ns: str, dep: str, container: str | None, host: str, port: int, want_open: bool,
              why: str) -> None:
        """Проба порта из пода. `her` — python3, `dsh` — curl (в образе node:24-slim python3 нет)."""
        py = ("import socket,sys;s=socket.socket();s.settimeout(3);"
              "sys.exit(s.connect_ex((sys.argv[1],int(sys.argv[2]))))")
        if ns == "her":
            cmd = ["exec", "-n", ns, dep, "--", "python3", "-c", py, host, str(port)]
        else:
            cmd = ["exec", "-n", ns, dep]
            if container:
                cmd += ["-c", container]
            cmd += ["--", "sh", "-c", f"curl -sS -m3 -o /dev/null http://{host}:{port}/; echo rc=$?"]
        rc, out = self.kubectl(*cmd, timeout=self.timeout + 5)
        if ns == "her":
            is_open = rc == 0
        else:
            is_open = "rc=0" in out and rc == 0
        ok = is_open == want_open
        detail = f"{host}:{port} {'открыт' if is_open else 'закрыт'} ({why})"
        self.add(f"{ns}: проба {host}:{port}", OK if ok else FAIL,
                 detail if ok else detail + f" — ожидалось {'открыт' if want_open else 'закрыт'}")


def main() -> int:
    ap = argparse.ArgumentParser(description="Сетевой периметр агентов: политика против каталога и пробы")
    ap.add_argument("--kubeconfig", default=os.environ.get("KUBECONFIG", "~/.kube/demo-ai-lab.conf"))
    ap.add_argument("--context", default=os.environ.get("K8S_HEALTH_CONTEXT", "demo-ai-lab"))
    ap.add_argument("--timeout", type=int, default=20, help="таймаут kubectl, с (по умолчанию 20)")
    ap.add_argument("--no-probes", action="store_true", help="без exec-проб (быстро)")
    ap.add_argument("--brief", action="store_true", help="только WARN/FAIL")
    ap.add_argument("--json", action="store_true", dest="json_out", help="машинный вывод")
    ap.add_argument("--no-color", action="store_true", help="без ANSI-цвета")
    args = ap.parse_args()

    color = (sys.stdout.isatty() or os.environ.get("FORCE_COLOR") == "1") and not args.no_color
    chk = Checker(args.kubeconfig, args.context, args.timeout, color,
                  stream=not args.json_out, brief=args.brief)
    if chk.kubectl("version", "--client=true", timeout=10)[0] == 127:
        print("kubectl не найден в PATH", file=sys.stderr)
        return 1
    summary = chk.run(args.no_probes)

    if args.json_out:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        c = summary["counts"]
        worst = summary["worst"]
        print("\n" + paint(f"ИТОГО: {c[OK]} PASS · {c[WARN]} WARN · {c[FAIL]} FAIL · {c[SKIP]} SKIP → "
                           f"{'OK' if worst == OK else worst}", worst, color))
    return 0 if summary["worst"] == OK else (1 if summary["worst"] == FAIL else 2)


if __name__ == "__main__":
    sys.exit(main())
