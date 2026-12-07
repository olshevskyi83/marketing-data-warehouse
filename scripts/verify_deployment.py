import json
import os
import sys
import httpx

BASE_URL = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:3005"
ADMIN_USER = os.getenv("ADMIN_USERNAME", "")
ADMIN_PASS = os.getenv("ADMIN_PASSWORD", "")
AUTH = (ADMIN_USER, ADMIN_PASS) if ADMIN_USER and ADMIN_PASS else None

report = {"base_url": BASE_URL, "checks": {}}
with httpx.Client(timeout=10.0, auth=AUTH) as client:
    h = client.get(f"{BASE_URL}/health")
    report["checks"]["health"] = {"status_code": h.status_code, "body": h.json()}

    ui = client.get(f"{BASE_URL}/")
    report["checks"]["admin_ui"] = {"status_code": ui.status_code, "has_title": "Marketing Data Warehouse" in ui.text}

    attr = client.get(f"{BASE_URL}/api/attribution/summary")
    attr_json = attr.json()
    report["checks"]["attribution_summary"] = {
        "status_code": attr.status_code,
        "clients": len(attr_json.get("clients", [])),
        "campaigns": len(attr_json.get("campaigns", [])),
    }

    hist = client.get(f"{BASE_URL}/api/etl/history")
    hist_json = hist.json()
    report["checks"]["etl_history"] = {
        "status_code": hist.status_code,
        "executions": len(hist_json.get("executions", [])),
    }

all_ok = (
    report["checks"]["health"]["status_code"] == 200
    and report["checks"]["admin_ui"]["status_code"] == 200
    and report["checks"]["attribution_summary"]["clients"] >= 3
)
report["overall"] = "PASS" if all_ok else "FAIL"
print(json.dumps(report, indent=2))
sys.exit(0 if all_ok else 1)
