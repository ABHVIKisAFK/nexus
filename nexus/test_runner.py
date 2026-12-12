"""Lightweight smoke test suite for NEXUS core subsystems."""
import json
import os
import tempfile
from nexus import doctor, memory, router, shell


def run_all() -> dict:
    results = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        results.append({"test": name, "passed": bool(ok), "detail": detail[:160]})

    with tempfile.TemporaryDirectory() as tmp:
        db = os.path.join(tmp, "test_mem.db")
        try:
            memory.remember("fact", "Test note for NEXUS", topic="smoke", db_path=db)
            rec = memory.recall("NEXUS", db_path=db)
            check("memory_remember_recall", rec.get("count", 0) >= 1)
        except Exception as e:
            check("memory_remember_recall", False, str(e))

        try:
            memory.remember("preference", "API_KEY=sk-fake-secret-should-fail", topic="sec", db_path=db)
            check("memory_blocks_secrets", False, "Secret was not blocked")
        except memory.MemoryError:
            check("memory_blocks_secrets", True)

    sh = shell.run_python("print('NEXUS_TEST_OK')")
    check("shell_run_python", sh.get("success") is True and "NEXUS_TEST_OK" in (sh.get("stdout") or ""))

    st = router.TOOLS["provider_status"]({})
    check("router_status", st.get("active_provider") in router.DEFAULT_PROVIDERS)

    diag = doctor.run_diagnostics(check_network=False)
    check("doctor_core", diag.get("healthy_core") is True and not diag.get("missing_modules"))

    passed = sum(1 for r in results if r["passed"])
    return {"passed": passed, "total": len(results), "all_passed": passed == len(results), "results": results}


if __name__ == "__main__":
    out = run_all()
    print(json.dumps(out, indent=2))
    raise SystemExit(0 if out["all_passed"] else 1)
