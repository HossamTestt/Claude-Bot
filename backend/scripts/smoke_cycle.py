"""One real paper-mode pipeline cycle against live market APIs (no signing, no broadcast)."""
import asyncio, json, sys
sys.path.insert(0, ".")
from app.config import get_settings
from app.logging_setup import configure_logging
from app.services import build_services
from app.agents.supervisor import Supervisor

async def main():
    st = get_settings(); configure_logging("INFO", False)
    svc = build_services(st); sup = Supervisor(svc)
    await sup.start(run_loops=False)
    print("SCAN:", json.dumps(await sup.scan_cycle()))
    print("MONITOR:", json.dumps(await sup.monitor_cycle()))
    await sup.housekeeping()
    print("STATUS:", json.dumps(sup.status(), default=str))
    for h in svc.health.items.values(): print("HEALTH", h.name, h.status, h.success_count, h.error_count, (h.last_error or "")[:100])
    await sup.stop(); await svc.aclose(); await svc.db.dispose()
asyncio.run(main())
