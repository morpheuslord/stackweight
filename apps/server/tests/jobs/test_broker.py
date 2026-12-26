from dramatiq.brokers.stub import StubBroker
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy.exc import OperationalError

from stackweight_server.jobs.actors import register_actors
from stackweight_server.jobs.broker import (
    DEFAULT_QUEUE,
    PRICING_QUEUE,
    JobQueue,
    is_transient,
    job_middleware,
    retry_when,
)
from stackweight_server.settings import Settings


def test_only_transient_errors_retry() -> None:
    assert is_transient(RedisConnectionError("down"))
    assert is_transient(OperationalError("SELECT 1", {}, Exception("gone")))
    assert not is_transient(ValueError("bad input"))
    assert retry_when(1, TimeoutError()) and retry_when(2, TimeoutError())
    assert not retry_when(3, TimeoutError())
    assert not retry_when(0, KeyError("x"))


def test_middleware_has_limits_and_retries() -> None:
    names = {type(m).__name__ for m in job_middleware()}
    assert {"AgeLimit", "TimeLimit", "Retries"} <= names


def test_job_queue_routes_messages_to_queues() -> None:
    broker = StubBroker()
    queue = JobQueue(broker)
    queue.refresh_prices("aws", force=True)
    queue.import_prices("prices.jsonl.gz")
    assert broker.queues[PRICING_QUEUE].qsize() == 2
    assert broker.queues[DEFAULT_QUEUE].qsize() == 0


def test_register_actors_declares_every_background_job(settings: Settings) -> None:
    broker = StubBroker()
    actors = register_actors(broker, settings, evaluator=object())  # type: ignore[arg-type]
    assert set(actors) == {
        "parse_upload",
        "evaluate_scenario",
        "reprice_baselines",
        "compare_scan",
        "compute_change",
        "refresh_project",
        "refresh_history",
        "check_alerts",
    }
    assert actors["reprice_baselines"].queue_name == DEFAULT_QUEUE
    assert actors["parse_upload"].queue_name == DEFAULT_QUEUE
    assert broker.get_actor("evaluate_scenario") is actors["evaluate_scenario"]
