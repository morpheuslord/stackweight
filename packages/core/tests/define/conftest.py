"""Systems to ask about."""

import shutil
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent.parent / "fixtures"

FEED = """\
apiVersion: apps/v1
kind: Deployment
metadata: {name: feed, namespace: shop}
spec:
  replicas: 3
  selector: {matchLabels: {app: feed}}
  template:
    metadata: {labels: {app: feed}}
    spec:
      containers:
        - name: feed
          image: registry.example.com/shop/feed:1.4
          env:
            - name: QUEUE_URL
              value: "https://sqs.ap-south-1.amazonaws.com/123456789012/shop-events"
            - {name: DB_HOST, value: "shop-primary.c9akciq32rmr.ap-south-1.rds.amazonaws.com"}
          resources: {requests: {cpu: 500m, memory: 512Mi}, limits: {memory: 512Mi}}
"""
"""A service on Kubernetes that reads the photo shop's queue and writes to its database."""


@pytest.fixture
def photo_shop(tmp_path: Path) -> Path:
    """The photo shop, to change at will; ``load.yaml`` is its load file."""
    return Path(shutil.copytree(FIXTURES / "systems" / "photo_shop", tmp_path / "photo_shop"))


@pytest.fixture
def with_feed(photo_shop: Path) -> Path:
    """The photo shop with a feed service that its load file does not know."""
    (photo_shop / "k8s" / "feed").mkdir(parents=True)
    (photo_shop / "k8s" / "feed" / "feed.yaml").write_text(FEED)
    return photo_shop
