"""SigNoz API client: auth, trace retrieval, span search, and provisioning.

Uses the SigNoz HTTP API directly (same API the SigNoz UI uses). Endpoints were
verified against SigNoz v0.134 as deployed by Foundry. Where multiple API versions
exist, the client probes newest-first and remembers what worked.
"""

import json
import logging
import time
from typing import Any

import httpx

from trace2test.config import SIGNOZ_EMAIL, SIGNOZ_PASSWORD, SIGNOZ_URL

log = logging.getLogger("signoz-client")


class SigNozError(RuntimeError):
    pass


def _find_key(obj: Any, key: str) -> Any:
    """Depth-first search for a key in nested dicts (API response shapes vary)."""
    if isinstance(obj, dict):
        if key in obj:
            return obj[key]
        for v in obj.values():
            found = _find_key(v, key)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = _find_key(item, key)
            if found is not None:
                return found
    return None


class SigNozClient:
    def __init__(
        self,
        base_url: str = SIGNOZ_URL,
        email: str = SIGNOZ_EMAIL,
        password: str = SIGNOZ_PASSWORD,
    ):
        self.base_url = base_url.rstrip("/")
        self.email = email
        self.password = password
        self._token: str | None = None
        self._query_range_version: str | None = None

    # ---- auth ----------------------------------------------------------------

    def register_if_needed(self) -> bool:
        """Create the first admin account. Returns True if created, False if it existed."""
        r = httpx.post(
            f"{self.base_url}/api/v1/register",
            json={
                "name": "Trace2Test Admin",
                "orgName": "trace2test",
                "email": self.email,
                "password": self.password,
            },
            timeout=30,
        )
        return r.status_code < 300

    def login(self) -> str:
        ctx = httpx.get(
            f"{self.base_url}/api/v2/sessions/context",
            params={"email": self.email},
            timeout=30,
        )
        ctx.raise_for_status()
        orgs = _find_key(ctx.json(), "orgs") or []
        if not orgs:
            raise SigNozError(f"no org found for {self.email} — run provisioning first")
        r = httpx.post(
            f"{self.base_url}/api/v2/sessions/email_password",
            json={"email": self.email, "password": self.password, "orgID": orgs[0]["id"]},
            timeout=30,
        )
        r.raise_for_status()
        body = r.json()
        token = (
            _find_key(body, "accessJwt")
            or _find_key(body, "accessToken")
            or _find_key(body, "jwt")
            or _find_key(body, "token")
        )
        if not token:
            raise SigNozError(f"could not locate access token in login response: {str(body)[:300]}")
        self._token = token
        return token

    def _request(self, method: str, path: str, retry: bool = True, **kw) -> httpx.Response:
        if not self._token:
            self.login()
        headers = kw.pop("headers", {})
        headers["Authorization"] = f"Bearer {self._token}"
        r = httpx.request(method, f"{self.base_url}{path}", headers=headers, timeout=60, **kw)
        if r.status_code == 401 and retry:
            self._token = None
            return self._request(method, path, retry=False, **kw)
        return r

    # ---- traces ----------------------------------------------------------------

    def get_trace_spans(self, trace_id: str) -> list[dict]:
        """Return normalized spans for a trace.

        SigNoz's trace endpoint returns a columnar payload:
        [{"columns": [...], "events": [[row values...], ...]}]. Each row is zipped
        against `columns` and normalized into a dict with an `attributes` map.
        """
        r = self._request("GET", f"/api/v1/traces/{trace_id}")
        if r.status_code != 200 or r.text.lstrip().startswith("<!"):
            raise SigNozError(f"could not fetch trace {trace_id}: HTTP {r.status_code}")
        body = r.json()
        segment = body[0] if isinstance(body, list) and body else body
        columns = segment.get("columns") or []
        rows = segment.get("events") or []
        spans = [self._normalize_span(dict(zip(columns, row))) for row in rows]
        if not spans:
            raise SigNozError(f"trace {trace_id} has no spans (not ingested yet?)")
        return spans

    @staticmethod
    def _normalize_span(raw: dict) -> dict:
        attrs = dict(zip(raw.get("TagsKeys") or [], raw.get("TagsValues") or []))
        parent = None
        for ref in raw.get("References") or []:
            if "CHILD_OF" in ref:
                for part in ref.strip("{}").split(","):
                    k, _, v = part.strip().partition("=")
                    if k == "SpanId":
                        parent = v
        return {
            "span_id": raw.get("SpanId"),
            "trace_id": raw.get("TraceId"),
            "parent_span_id": parent,
            "service": raw.get("ServiceName"),
            "name": raw.get("Name"),
            "kind": raw.get("SpanKind"),
            "start_ms": raw.get("__time"),
            "duration_ns": int(raw.get("DurationNano") or 0),
            "attributes": attrs,
            "events": raw.get("Events") or [],
            "has_error": bool(raw.get("HasError")),
        }

    def wait_for_trace(self, trace_id: str, timeout_s: float = 90, min_spans: int = 1) -> list[dict]:
        """Poll until the trace is ingested (OTLP + ClickHouse flush lag)."""
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            try:
                spans = self.get_trace_spans(trace_id)
                if len(spans) >= min_spans:
                    return spans
            except SigNozError:
                pass
            time.sleep(3)
        raise SigNozError(f"trace {trace_id} not ingested within {timeout_s}s")

    def search_failing_eval_traces(self, lookback_minutes: int = 15, limit: int = 20) -> list[str]:
        """Trace IDs with a failing eval.outcome span in the lookback window."""
        end_ms = int(time.time() * 1000)
        start_ms = end_ms - lookback_minutes * 60_000
        payload = {
            "start": start_ms,
            "end": end_ms,
            "step": 60,
            "compositeQuery": {
                "queryType": "builder",
                "panelType": "list",
                "builderQueries": {
                    "A": {
                        "queryName": "A",
                        "dataSource": "traces",
                        "expression": "A",
                        "aggregateOperator": "noop",
                        "disabled": False,
                        "pageSize": limit,
                        "limit": limit,
                        "offset": 0,
                        "orderBy": [{"columnName": "timestamp", "order": "desc"}],
                        "filters": {
                            "op": "AND",
                            "items": [
                                {
                                    "key": {
                                        "key": "name",
                                        "dataType": "string",
                                        "type": "",
                                        "isColumn": True,
                                    },
                                    "op": "=",
                                    "value": "eval.outcome",
                                },
                                {
                                    "key": {
                                        "key": "agent.outcome",
                                        "dataType": "string",
                                        "type": "tag",
                                        "isColumn": False,
                                    },
                                    "op": "=",
                                    "value": "semantic_failure",
                                },
                                {
                                    # replays intentionally reproduce failures; they are
                                    # not new incidents
                                    "key": {
                                        "key": "trace2test.mode",
                                        "dataType": "string",
                                        "type": "tag",
                                        "isColumn": False,
                                    },
                                    "op": "nexists",
                                    "value": "",
                                },
                            ],
                        },
                        "selectColumns": [
                            {"key": "traceID", "dataType": "string", "type": "", "isColumn": True}
                        ],
                    }
                },
            },
        }
        body = self.query_range(payload)
        trace_ids: list[str] = []
        rows = _find_key(body, "list") or []
        for row in rows:
            tid = _find_key(row, "traceID") or _find_key(row, "trace_id")
            if tid and tid not in trace_ids:
                trace_ids.append(tid)
        return trace_ids

    def query_range(self, payload: dict) -> dict:
        versions = (
            [self._query_range_version]
            if self._query_range_version
            else ["v4", "v3", "v1"]
        )
        last = ""
        for v in versions:
            r = self._request("POST", f"/api/{v}/query_range", json=payload)
            if r.status_code == 200:
                self._query_range_version = v
                return r.json()
            last = f"{v}: HTTP {r.status_code} {r.text[:200]}"
        raise SigNozError(f"query_range failed: {last}")

    # ---- provisioning ------------------------------------------------------------

    def list_channels(self) -> list[dict]:
        r = self._request("GET", "/api/v1/channels")
        r.raise_for_status()
        return _find_key(r.json(), "data") or []

    def create_webhook_channel(self, name: str, url: str) -> dict:
        existing = [c for c in self.list_channels() if c.get("name") == name]
        if existing:
            return existing[0]
        r = self._request(
            "POST",
            "/api/v1/channels",
            json={
                "name": name,
                "webhook_configs": [{"send_resolved": False, "url": url}],
            },
        )
        if r.status_code >= 300:
            raise SigNozError(f"channel create failed: HTTP {r.status_code} {r.text[:300]}")
        return r.json()

    def list_rules(self) -> list[dict]:
        r = self._request("GET", "/api/v1/rules")
        r.raise_for_status()
        data = _find_key(r.json(), "rules")
        return data if isinstance(data, list) else []

    def create_rule(self, rule: dict) -> dict:
        existing = [
            x for x in self.list_rules() if x.get("alert") == rule.get("alert")
        ]
        if existing:
            rule_id = existing[0].get("id")
            r = self._request("PUT", f"/api/v1/rules/{rule_id}", json=rule)
            if r.status_code >= 300:
                raise SigNozError(
                    f"rule update failed: HTTP {r.status_code} {r.text[:300]}"
                )
            return r.json()
        r = self._request("POST", "/api/v1/rules", json=rule)
        if r.status_code >= 300:
            raise SigNozError(f"rule create failed: HTTP {r.status_code} {r.text[:300]}")
        return r.json()

    def list_dashboards(self) -> list[dict]:
        r = self._request("GET", "/api/v1/dashboards")
        r.raise_for_status()
        return _find_key(r.json(), "data") or []

    def create_dashboard(self, dashboard: dict) -> dict:
        title = dashboard.get("title")
        for d in self.list_dashboards():
            existing_title = _find_key(d, "title")
            if existing_title == title:
                return d
        r = self._request("POST", "/api/v1/dashboards", json=dashboard)
        if r.status_code >= 300:
            raise SigNozError(f"dashboard create failed: HTTP {r.status_code} {r.text[:300]}")
        return r.json()

    # ---- deep links ---------------------------------------------------------------

    def trace_url(self, trace_id: str) -> str:
        return f"{self.base_url}/trace/{trace_id}"


if __name__ == "__main__":
    import sys

    logging.basicConfig(level=logging.INFO)
    client = SigNozClient()
    cmd = sys.argv[1] if len(sys.argv) > 1 else "login"
    if cmd == "login":
        client.login()
        print("login ok, token head:", client._token[:24], "...")
    elif cmd == "trace":
        spans = client.get_trace_spans(sys.argv[2])
        print(f"{len(spans)} spans")
        print(json.dumps(spans[0], indent=2)[:2000])
    elif cmd == "failing":
        print(client.search_failing_eval_traces(int(sys.argv[2]) if len(sys.argv) > 2 else 15))
