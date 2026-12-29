"""Charges whose name in Azure's price list nobody could check: never $0 when it is wrong."""

from __future__ import annotations

from decimal import Decimal

import pytest
from support import realism

from stackweight.estimate.model import UnpricedReason

PLANS = "azurerm_security_center_subscription_pricing"


@pytest.mark.parametrize(
    ("address", "attrs", "usage", "charge"),
    [
        (
            f"{PLANS}.vaults",
            {"tier": "Standard", "resource_type": "KeyVaults"},
            {"protected_key_vaults": 3},
            "key_vaults",
        ),
        (
            f"{PLANS}.machines",
            {"tier": "Standard", "resource_type": "VirtualMachines", "subplan": "P2"},
            {"protected_machines": 4},
            "servers",
        ),
        ("azurerm_active_directory_domain_service.corp", {"sku": "Standard"}, {}, "domain_hours"),
    ],
)
def test_a_name_that_the_list_lacks_is_not_priced(address, attrs, usage, charge):
    estimate = realism.estimate({address: attrs}, {address: usage}, region="eastus")
    line = next(i for i in estimate.line_items if i.component_id == charge)
    assert line.quantity > Decimal(0)
    assert line.monthly_usd is None
    assert not line.priced
    assert (line.reason or "").startswith(UnpricedReason.PRICE_NOT_FOUND)
