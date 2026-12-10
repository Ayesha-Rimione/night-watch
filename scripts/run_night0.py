from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.main import create_app


def compare_json_strict(expected: Any, actual: Any, path: str = "$") -> list[tuple[str, Any, Any]]:
    """Compare two JSON structures ignoring object key order, preserving types and array order."""
    mismatches: list[tuple[str, Any, Any]] = []
    if type(expected) is not type(actual):
        mismatches.append((path, expected, actual))
        return mismatches

    if isinstance(expected, dict):
        exp_keys = set(expected.keys())
        act_keys = set(actual.keys())
        for k in sorted(exp_keys - act_keys):
            mismatches.append((f"{path}.{k}", expected[k], "<MISSING>"))
        for k in sorted(act_keys - exp_keys):
            mismatches.append((f"{path}.{k}", "<ABSENT>", actual[k]))
        for k in sorted(exp_keys & act_keys):
            mismatches.extend(compare_json_strict(expected[k], actual[k], f"{path}.{k}"))
        return mismatches

    if isinstance(expected, list):
        if len(expected) != len(actual):
            mismatches.append((f"{path}.length", len(expected), len(actual)))
            return mismatches
        for idx, (e_item, a_item) in enumerate(zip(expected, actual)):
            mismatches.extend(compare_json_strict(e_item, a_item, f"{path}[{idx}]"))
        return mismatches

    if expected != actual:
        mismatches.append((path, expected, actual))
    return mismatches


async def run_night0() -> int:
    night_path = ROOT / "problem_set" / "Night_Watch_Night_0.json"
    data = json.loads(night_path.read_text(encoding="utf-8"))
    deliveries = data["deliveries"]
    waves = data.get("waves", [])

    app = create_app()
    transport = httpx.ASGITransport(app=app)

    total = len(deliveries)
    matched = 0
    all_mismatches: list[str] = []

    t_start = time.perf_counter()
    async with httpx.AsyncClient(transport=transport, base_url="http://night0") as client:
        health = await client.get("/health")
        assert health.status_code == 200 and health.json() == {"status": "ok"}

        i = 0
        ooo_wave_idx = 0
        while i < len(deliveries):
            d = deliveries[i]
            if d.get("wave") == "ooo":
                block_id = d.get("block", 0)
                block_deliveries: list[tuple[int, dict[str, Any]]] = []
                while i < len(deliveries) and deliveries[i].get("wave") == "ooo" and deliveries[i].get("block", 0) == block_id:
                    block_deliveries.append((i + 1, deliveries[i]))
                    i += 1

                # Order deliveries according to waves[ooo_wave_idx]["order"]
                by_seq = {item["event"]["seq"]: (dnum, item) for dnum, item in block_deliveries}
                order = waves[ooo_wave_idx]["order"]
                ooo_wave_idx += 1

                ordered_tasks: list[tuple[int, dict[str, Any], asyncio.Task[httpx.Response]]] = []
                for pos, seq in enumerate(order):
                    dnum, item = by_seq[seq]
                    if pos > 0:
                        await asyncio.sleep(0.03)  # <= 100ms OOO stagger per spec §6.2
                    task = asyncio.create_task(client.post("/decide", json=item["event"]))
                    ordered_tasks.append((dnum, item, task))

                responses = await asyncio.gather(*(t for _, _, t in ordered_tasks))
                for (dnum, item, _), resp in zip(ordered_tasks, responses):
                    seq = item["event"]["seq"]
                    exp_status = item["status"]
                    exp_body = item["body"]
                    act_status = resp.status_code
                    act_body = resp.json()

                    ok = True
                    if act_status != exp_status:
                        ok = False
                        all_mismatches.append(
                            f"Delivery #{dnum} (seq {seq}) $.status: expected={exp_status}, actual={act_status}"
                        )
                    diffs = compare_json_strict(exp_body, act_body)
                    if diffs:
                        ok = False
                        for path, ev, av in diffs:
                            all_mismatches.append(
                                f"Delivery #{dnum} (seq {seq}) {path}: expected={ev!r}, actual={av!r}"
                            )
                    if ok:
                        matched += 1
            else:
                dnum = i + 1
                i += 1
                seq = d["event"]["seq"]
                resp = await client.post("/decide", json=d["event"])
                exp_status = d["status"]
                exp_body = d["body"]
                act_status = resp.status_code
                act_body = resp.json()

                ok = True
                if act_status != exp_status:
                    ok = False
                    all_mismatches.append(
                        f"Delivery #{dnum} (seq {seq}) $.status: expected={exp_status}, actual={act_status}"
                    )
                diffs = compare_json_strict(exp_body, act_body)
                if diffs:
                    ok = False
                    for path, ev, av in diffs:
                        all_mismatches.append(
                            f"Delivery #{dnum} (seq {seq}) {path}: expected={ev!r}, actual={av!r}"
                        )
                if ok:
                    matched += 1

    elapsed_ms = (time.perf_counter() - t_start) * 1000.0
    pct = (matched / total) * 100.0 if total else 100.0
    print(f"Night 0 ({data['night']}): {matched}/{total} deliveries matched ({pct:.1f}%) in {elapsed_ms:.1f} ms")
    if all_mismatches:
        for msg in all_mismatches:
            print("MISMATCH:", msg)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run_night0()))
