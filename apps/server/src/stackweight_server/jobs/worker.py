"""Worker entry point: ``dramatiq stackweight_server.jobs.worker --queues default``.

Importing this module reads the settings, connects the Redis broker and declares every
actor. Run the parse and evaluation workers with ``--queues default`` and the pricing worker
(the only one with internet access) with ``--queues pricing``.
"""

from __future__ import annotations

import dramatiq

from stackweight.collector import collect_rarely
from stackweight_server.jobs.actors import register_actors
from stackweight_server.jobs.broker import create_broker
from stackweight_server.jobs.pricing_job import register_pricing_actors
from stackweight_server.logging import configure_logging
from stackweight_server.settings import Settings

settings = Settings()
configure_logging(settings)
broker = create_broker(settings)
dramatiq.set_broker(broker)
actors = {**register_actors(broker, settings), **register_pricing_actors(broker, settings)}
collect_rarely()
