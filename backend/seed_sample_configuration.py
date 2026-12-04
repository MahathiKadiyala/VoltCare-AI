from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from persistence.postgres_storage import PostgresStorage
from persistence.session import build_engine_from_environment, build_session_factory

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    catalogue = json.loads(
        (PROJECT_ROOT / "config" / "service_catalogue.json").read_text(
            encoding="utf-8"
        )
    )
    appointment_config = json.loads(
        (PROJECT_ROOT / "config" / "appointment_slots.json").read_text(
            encoding="utf-8"
        )
    )
    services = [
        {
            "service_code": item["service_id"],
            "name": item["service_name"],
            "vehicle_category": item["vehicle_category"],
            "description": item["description"],
            "estimated_price_minor": round(item["estimated_price"] * 100),
            "currency": "INR",
            "is_active": item["availability_status"] == "available",
        }
        for item in catalogue["services"]
        if item.get("is_sample") is True
    ]
    sample_slots = [
        item
        for item in appointment_config["slots"]
        if item.get("is_sample") is True
    ]
    slots = []
    skipped_slots = 0
    for item in sample_slots:
        if "ends_at" not in item:
            skipped_slots += 1
            continue
        slots.append(
            {
                "slot_code": item["slot_id"],
                "starts_at": datetime.fromisoformat(item["starts_at"]),
                "ends_at": datetime.fromisoformat(item["ends_at"]),
                "is_enabled": item["status"] == "available",
            }
        )

    engine = build_engine_from_environment()
    try:
        storage = PostgresStorage(build_session_factory(engine))
        added_services, added_slots = storage.seed_sample_configuration(services, slots)
    finally:
        engine.dispose()
    print(
        f"Added {added_services} sample services and {added_slots} sample slots; "
        f"skipped {skipped_slots} sample slots without configured end times."
    )


if __name__ == "__main__":
    main()
