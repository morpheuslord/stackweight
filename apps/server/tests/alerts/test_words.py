"""What an alert says in a mail."""

from __future__ import annotations

import uuid

import pytest

from stackweight_server.alerts.words import AlertMoment, Message, as_mail, as_slack


@pytest.mark.parametrize(
    ("moment", "subject"),
    [
        (AlertMoment.OPENED, "shop: Over the budget: $15 a month"),
        (AlertMoment.CLOSED, "shop: No longer: Over the budget: $15 a month"),
    ],
)
def test_the_subject_of_an_alert_that_ended_cannot_be_read_as_a_new_one(
    moment: AlertMoment, subject: str
) -> None:
    message = Message(
        delivery_id=uuid.uuid4(),
        moment=moment,
        project="shop",
        project_id=uuid.uuid4(),
        url="https://stackweight.example.com/a/p/shop",
        manage_url="https://stackweight.example.com/a/p/shop/alerts",
        title="Over the budget: $15 a month",
        ending="It is within the budget again.",
    )
    title, text = as_mail(message)
    assert title == subject
    assert ("This has ended" in text) is (moment is AlertMoment.CLOSED)
    assert subject.partition(": ")[2].encode() in as_slack(message)
