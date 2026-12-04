import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol


class SlotUnavailableError(ValueError):
    """Raised when a requested configured appointment slot is unavailable."""


class Storage(Protocol):
    def save_enquiry(self, enquiry: dict) -> str: ...

    def get_available_slots(self) -> list[dict]: ...

    def reserve_booking(self, booking: dict) -> str: ...

    def save_complaint(self, complaint: dict) -> str: ...


class SQLiteStorage:
    def __init__(
        self,
        database_path: Path | str | None = None,
        slots_path: Path | str | None = None,
    ):
        project_root = Path(__file__).resolve().parent
        project_data = project_root / "data"
        project_config = project_root / "config"
        self.database_path = Path(database_path or project_data / "voltcare.sqlite3")
        self.slots_path = Path(slots_path or project_config / "appointment_slots.json")
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self):
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    @contextmanager
    def _connection(self):
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def _initialize(self):
        with self._connection() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS configured_slots (
                    slot_id TEXT PRIMARY KEY,
                    starts_at TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('available', 'booked')),
                    is_sample INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS enquiries (
                    enquiry_id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    customer_name TEXT NOT NULL,
                    contact_number TEXT NOT NULL,
                    vehicle_category TEXT NOT NULL,
                    fuel_type TEXT,
                    make TEXT NOT NULL,
                    model TEXT NOT NULL,
                    service_id TEXT NOT NULL,
                    status TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS bookings (
                    booking_id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    slot_id TEXT NOT NULL UNIQUE REFERENCES configured_slots(slot_id),
                    customer_name TEXT NOT NULL,
                    contact_number TEXT NOT NULL,
                    vehicle_category TEXT NOT NULL,
                    fuel_type TEXT,
                    make TEXT NOT NULL,
                    model TEXT NOT NULL,
                    service_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    UNIQUE (contact_number, slot_id)
                );
                CREATE TABLE IF NOT EXISTS complaints (
                    complaint_id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    customer_name TEXT NOT NULL,
                    contact_number TEXT NOT NULL,
                    vehicle_category TEXT NOT NULL,
                    fuel_type TEXT,
                    make TEXT NOT NULL,
                    model TEXT NOT NULL,
                    complaint_description TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('OPEN', 'ESCALATED'))
                );
                """
            )
            sample_config = json.loads(self.slots_path.read_text(encoding="utf-8"))
            for slot in sample_config["slots"]:
                connection.execute(
                    """
                    INSERT OR IGNORE INTO configured_slots
                        (slot_id, starts_at, status, is_sample)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        slot["slot_id"],
                        slot["starts_at"],
                        slot["status"],
                        int(slot.get("is_sample", False)),
                    ),
                )

    @staticmethod
    def _timestamp() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _vehicle_columns(record: dict) -> tuple:
        return (
            record["customer_name"],
            record["contact_number"],
            record["vehicle_category"],
            record.get("fuel_type"),
            record["make"],
            record["model"],
        )

    def save_enquiry(self, enquiry: dict) -> str:
        enquiry_id = str(uuid.uuid4())
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO enquiries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    enquiry_id,
                    self._timestamp(),
                    *self._vehicle_columns(enquiry),
                    enquiry["service_id"],
                    "SUBMITTED",
                ),
            )
        return enquiry_id

    def get_available_slots(self) -> list[dict]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT slot_id, starts_at, is_sample
                FROM configured_slots
                WHERE status = 'available'
                ORDER BY starts_at
                """
            ).fetchall()
        now = datetime.now(timezone.utc)
        available = []
        for row in rows:
            slot = dict(row)
            starts_at = datetime.fromisoformat(slot["starts_at"])
            if starts_at.tzinfo is None:
                raise ValueError("Configured appointment slots require a timezone.")
            if starts_at > now:
                available.append(slot)
        return available

    def reserve_booking(self, booking: dict) -> str:
        booking_id = str(uuid.uuid4())
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            slot = connection.execute(
                """
                SELECT status, starts_at
                FROM configured_slots WHERE slot_id = ?
                """,
                (booking["slot_id"],),
            ).fetchone()
            if slot is None or slot["status"] != "available":
                raise SlotUnavailableError(
                    "That configured appointment slot is unavailable."
                )
            starts_at = datetime.fromisoformat(slot["starts_at"])
            if starts_at.tzinfo is None:
                raise ValueError("Configured appointment slots require a timezone.")
            if starts_at <= datetime.now(timezone.utc):
                raise SlotUnavailableError(
                    "That configured appointment slot has expired."
                )

            connection.execute(
                """
                INSERT INTO bookings VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    booking_id,
                    self._timestamp(),
                    booking["slot_id"],
                    *self._vehicle_columns(booking),
                    booking["service_id"],
                    "BOOKED",
                ),
            )
            changed = connection.execute(
                """
                UPDATE configured_slots SET status = 'booked'
                WHERE slot_id = ? AND status = 'available'
                """,
                (booking["slot_id"],),
            ).rowcount
            if changed != 1:
                raise SlotUnavailableError(
                    "That configured appointment slot was taken."
                )
        return booking_id

    def save_complaint(self, complaint: dict) -> str:
        complaint_id = str(uuid.uuid4())
        status = (
            "ESCALATED"
            if complaint.get("escalate_to_manager")
            else "OPEN"
        )
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO complaints VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    complaint_id,
                    self._timestamp(),
                    *self._vehicle_columns(complaint),
                    complaint["complaint_description"],
                    status,
                ),
            )
        return complaint_id
