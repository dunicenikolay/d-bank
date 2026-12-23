import json
import logging
import os
import time
from functools import lru_cache

from confluent_kafka import (
    Consumer,
    KafkaError,
    KafkaException,
    Producer,
    TopicPartition,
)
from pymongo import UpdateOne
from pymongo.errors import PyMongoError

from bank.common import FULL, audit, changed, db, now
from bank.integrations import TRANSFER_FIELDS, mongo_history, store_pg_history

TOPIC = "dbank.transfers"
BATCH = 50
SEED_BATCH = 250
LOG = logging.getLogger(__name__)
NOTIFICATION_MESSAGES = {
    "COMPLETED": "Перевод выполнен",
    "FAILED": "Перевод не выполнен",
    "CANCELLED": "Перевод отменён",
    "EXPIRED": "Время подтверждения перевода истекло",
    "REJECTED": "Перевод отклонён",
}


@lru_cache(maxsize=1)
def _producer():
    return Producer(
        {
            "bootstrap.servers": os.getenv("KAFKA_BOOTSTRAP", "kafka:9092"),
            "enable.idempotence": True,
            "message.timeout.ms": 2_500,
        }
    )


@lru_cache(maxsize=1)
def _consumer():
    consumer = Consumer(
        {
            "bootstrap.servers": os.getenv("KAFKA_BOOTSTRAP", "kafka:9092"),
            "group.id": "dbank-worker",
            "auto.offset.reset": "earliest",
            "enable.auto.commit": False,
        }
    )
    consumer.subscribe([TOPIC])
    return consumer


def _pending(publish=False):
    if publish:
        condition = "NOT published"
    else:
        condition = """NOT d.history_only AND d.received AND
            (NOT d.history_done AND NOT l.history_paused OR NOT d.notifications_done)
            AND d.retry_at <= CURRENT_TIMESTAMP"""
    with db() as c:
        return c.execute(
            f"""SELECT d.id, d.lab_id FROM integration_deliveries AS d
                JOIN labs AS l ON l.id = d.lab_id AND l.generation = d.generation
                WHERE {condition} ORDER BY d.retry_at, d.id LIMIT %s""",
            (BATCH,),
        ).fetchall()


def _lock_lab(c, lab):
    return c.execute("SELECT * FROM labs WHERE id = %s FOR UPDATE", (lab,)).fetchone()


def _get_delivery(c, config, delivery_id):
    return c.execute(
        """SELECT *, retry_at <= clock_timestamp() AS ready FROM integration_deliveries
           WHERE id = %s AND generation = %s AND lab_id = %s""",
        (delivery_id, config["generation"], config["id"]),
    ).fetchone()


def _publish():
    for candidate in _pending(publish=True):
        lab = candidate["lab_id"]
        with db() as c:
            config = _lock_lab(c, lab)
            row = _get_delivery(c, config, candidate["id"]) if config else None
            if row is None or row["published"]:
                continue
            snapshot = row["snapshot"]
            event = {
                "event_id": row["event_id"],
                "delivery_id": row["id"],
                "lab_id": lab,
                "generation": row["generation"],
                "transfer_id": row["transfer_id"],
                **{field: snapshot[field] for field in TRANSFER_FIELDS if field != "id"},
            }
            errors = []

            def report(error, message, errors=errors):
                errors.append(error)

            producer = _producer()
            try:
                producer.produce(TOPIC, key=row["transfer_id"], value=json.dumps(event), on_delivery=report)
                if producer.flush(3) or errors != [None]:
                    LOG.warning("Kafka did not acknowledge delivery %s", row["id"])
                    return
            except (BufferError, KafkaException):
                LOG.warning("Kafka publish failed for delivery %s", row["id"], exc_info=True)
                return
            c.execute("UPDATE integration_deliveries SET published = true WHERE id = %s", (row["id"],))
            audit(
                c,
                lab,
                snapshot["trace_id"],
                "event.published",
                {
                    "event_id": row["event_id"],
                    "delivery_id": row["id"],
                    "topic": TOPIC,
                },
            )


def _receive():
    consumer = _consumer()
    for _ in range(BATCH):
        message = consumer.poll(0)
        if message is None:
            return
        if message.error():
            if message.error().code() != KafkaError.UNKNOWN_TOPIC_OR_PART:
                LOG.warning("Kafka consumer: %s", message.error())
            return
        try:
            event = json.loads(message.value())
            if not isinstance(event, dict):
                raise TypeError("Invalid event")
            keys = ("delivery_id", "lab_id", "generation", "event_id", "transfer_id")
            if any(not isinstance(event.get(key), str) for key in keys):
                raise ValueError("Invalid event attributes")
        except (ValueError, TypeError):
            LOG.warning("Skipping malformed message at offset %s", message.offset())
            consumer.commit(message=message, asynchronous=False)
            continue
        try:
            with db() as c:
                config = _lock_lab(c, event["lab_id"])
                if config and config["generation"] == event["generation"]:
                    received = c.execute(
                        """UPDATE integration_deliveries SET received = true
                           WHERE id = %(delivery_id)s AND lab_id = %(lab_id)s
                             AND generation = %(generation)s AND event_id = %(event_id)s
                             AND transfer_id = %(transfer_id)s AND NOT received
                           RETURNING snapshot->>'trace_id' AS trace_id""",
                        event,
                    ).fetchone()
                    if received:
                        audit(
                            c,
                            event["lab_id"],
                            received["trace_id"],
                            "event.received",
                            {
                                "event_id": event["event_id"],
                                "delivery_id": event["delivery_id"],
                            },
                        )
        except Exception:
            try:
                consumer.seek(TopicPartition(message.topic(), message.partition(), message.offset()))
            except KafkaException:
                consumer.close()
                _consumer.cache_clear()
            raise
        consumer.commit(message=message, asynchronous=False)


def _mongo_upsert(lab, row):
    key = f"{lab}:{row['generation']}:{row['transfer_id']}"
    return (
        {"_id": key},
        {"$setOnInsert": {**row["snapshot"], "lab_id": lab, "generation": row["generation"]}},
    )


def _write_history(c, lab, row, version):
    snapshot = row["snapshot"]
    if version == "events" and snapshot["sender_owner"] == snapshot["recipient_owner"]:
        row = {**row, "snapshot": {**snapshot, "amount": snapshot["amount"] + 100}}
    if FULL:
        mongo_history().update_one(*_mongo_upsert(lab, row), upsert=True)
    else:
        store_pg_history(c, lab, row["snapshot"])


def _project_seed():
    with db() as c:
        candidates = c.execute(
            """SELECT d.id, d.lab_id FROM integration_deliveries AS d
               JOIN labs AS l ON l.id = d.lab_id AND l.generation = d.generation
               WHERE d.history_only AND d.received AND NOT d.history_done AND NOT l.history_paused
                 AND d.retry_at <= CURRENT_TIMESTAMP
               ORDER BY d.retry_at, d.id LIMIT %s""",
            (SEED_BATCH,),
        ).fetchall()
    by_lab = {}
    for candidate in candidates:
        by_lab.setdefault(candidate["lab_id"], []).append(candidate["id"])
    for lab, ids in by_lab.items():
        with db() as c:
            config = _lock_lab(c, lab)
            if not config or config["history_paused"]:
                continue
            rows = c.execute(
                """SELECT id, generation, transfer_id, snapshot FROM integration_deliveries
                   WHERE lab_id = %s AND generation = %s AND id = ANY(%s)
                     AND NOT history_done AND retry_at <= clock_timestamp()""",
                (lab, config["generation"], ids),
            ).fetchall()
            if not rows:
                continue
            picked = [row["id"] for row in rows]
            operations = [UpdateOne(*_mongo_upsert(lab, row), upsert=True) for row in rows]
            try:
                mongo_history().bulk_write(operations, ordered=False)
            except PyMongoError:
                LOG.warning("Seed history projection failed for lab %s", lab)
                c.execute(
                    """UPDATE integration_deliveries SET retry_at = clock_timestamp() + INTERVAL '1 second'
                       WHERE id = ANY(%s)""",
                    (picked,),
                )
                continue
            c.execute("UPDATE integration_deliveries SET history_done = true WHERE id = ANY(%s)", (picked,))
        changed(lab)


def _write_notifications(c, lab, row, version):
    snapshot = row["snapshot"]
    owners = {snapshot["sender_owner"]}
    if snapshot["status"] == "COMPLETED":
        owners.add(snapshot["recipient_owner"])
    owners.discard(None)
    customers = c.execute(
        """SELECT login, channels FROM users WHERE lab_id = %s AND login = ANY(%s)
           ORDER BY login""",
        (lab, list(owners)),
    ).fetchall()
    created_at = now(c, lab)
    delivery_key = row["id"] if version in ("rc3", "rc5") else row["event_id"]
    count = 0
    for customer in customers:
        channels = customer["channels"]
        if (
            version == "events"
            and snapshot["status"] == "COMPLETED"
            and snapshot["sender_owner"] != snapshot["recipient_owner"]
        ):
            channels = channels[:1]
        for channel in channels:
            key = f"{delivery_key}:{customer['login']}:{channel}"
            result = c.execute(
                """INSERT INTO integration_notifications
                   (lab_id, id, owner, transfer_id, channel, message, created_at)
                   VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (lab_id, id) DO NOTHING""",
                (
                    lab,
                    key,
                    customer["login"],
                    row["transfer_id"],
                    channel,
                    NOTIFICATION_MESSAGES[snapshot["status"]],
                    created_at,
                ),
            )
            count += result.rowcount
    return count


def _process(candidate):
    lab = candidate["lab_id"]
    updated = False
    with db() as c:
        config = _lock_lab(c, lab)
        row = _get_delivery(c, config, candidate["id"]) if config else None
        if row is None or not row["received"] or not row["ready"]:
            return
        history_done = row["history_done"]
        notifications_done = row["notifications_done"]
        attempts = row["attempts"]
        trace = row["snapshot"]["trace_id"]
        identifiers = {"event_id": row["event_id"], "delivery_id": row["id"]}
        if not history_done and not config["history_paused"]:
            try:
                _write_history(c, lab, row, config["version"])
                history_done = updated = True
                audit(c, lab, trace, "history.projected", identifiers)
            except PyMongoError:
                LOG.warning("History projection failed for delivery %s", row["id"])
        if not notifications_done:
            attempts += 1
            mode = config["notify_mode"]
            repeated = (
                config["version"] not in ("rc3", "rc5")
                and c.execute(
                    """SELECT 1 FROM integration_deliveries
                   WHERE lab_id = %s AND transfer_id = %s AND event_id = %s
                     AND notifications_done AND NOT history_only LIMIT 1""",
                    (lab, row["transfer_id"], row["event_id"]),
                ).fetchone()
            )
            if repeated:
                notifications_done = True
                audit(
                    c,
                    lab,
                    trace,
                    "notification.processed",
                    {
                        **identifiers,
                        "attempt": attempts,
                        "created": 0,
                    },
                )
            elif mode == "down" or (mode == "retry" and attempts == 1):
                if mode != "down" or attempts == 1:
                    audit(
                        c,
                        lab,
                        trace,
                        "notification.retry",
                        {**identifiers, "attempt": attempts, "mode": mode},
                    )
            else:
                count = _write_notifications(c, lab, row, config["version"])
                notifications_done = True
                updated = updated or count > 0
                audit(
                    c,
                    lab,
                    trace,
                    "notification.processed",
                    {
                        **identifiers,
                        "attempt": attempts,
                        "created": count,
                    },
                )
        c.execute(
            """UPDATE integration_deliveries SET history_done = %s, notifications_done = %s,
               attempts = %s, retry_at = clock_timestamp() + INTERVAL '1 second' WHERE id = %s""",
            (history_done, notifications_done, attempts, row["id"]),
        )
    if updated:
        changed(lab)


def _prune_history():
    collection = mongo_history()
    generations = collection.aggregate(
        [
            {"$group": {"_id": {"lab_id": "$lab_id", "generation": "$generation"}}},
        ]
    )
    for match in generations:
        scope = match["_id"]
        with db() as c:
            lab = _lock_lab(c, scope["lab_id"])
            if not lab or lab["generation"] != scope["generation"]:
                collection.delete_many(scope)


def tick():
    if FULL:
        _publish()
        _receive()
    for candidate in _pending():
        _process(candidate)
    if FULL:
        _project_seed()


def main():
    logging.basicConfig(level=logging.INFO)
    next_cleanup = 0.0
    try:
        while True:
            try:
                tick()
                if FULL and time.monotonic() >= next_cleanup:
                    next_cleanup = time.monotonic() + 10
                    _prune_history()
            except Exception:
                LOG.exception("Integration worker tick failed")
            time.sleep(1)
    finally:
        if FULL and _consumer.cache_info().currsize:
            _consumer().close()


if __name__ == "__main__":
    main()
