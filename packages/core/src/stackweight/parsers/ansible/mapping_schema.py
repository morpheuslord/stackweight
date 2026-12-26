"""The format of the Ansible module mapping files in ``catalog/data/ansible``.

One file per collection maps module names to canonical (Terraform) resource types::

    collection: amazon.aws
    provider: aws
    modules:
      amazon.aws.ec2_instance:
        docs: https://docs.ansible.com/...
        type: aws_instance
        name_from: name
        attributes:
          instance_type: instance_type           # an argument path
          ami: [image_id, image.id]              # the first path that is set
          tags: "{{ args.tags | default({}) }}"  # a template over args and item
          load_balancer_type: {value: application}
        count_from: [exact_count, count]
        skip_when: {state: [absent, terminated]}
        placement: {region: [region, aws_region], zone: availability_zone}

References:
          - {arg: security_groups, type: aws_security_group, attribute: vpc_security_group_ids}
        children:
          - {type: aws_lb_listener, each: listeners, link: load_balancer_arn, attributes: {...}}

Paths in ``children`` attributes are read from each item of the ``each`` list.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from stackweight.models.resource import ProviderName
from stackweight.models.values import JSONValue


class Constant(BaseModel):
    """A fixed attribute value."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    value: JSONValue


class Shape(BaseModel):
    """A nested argument, or all of them (``.``), rewritten by a function of :mod:`.shapes`."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    shape: str
    arg: str


type AttrSpec = str | list[str] | Constant | Shape
"""An argument path, a template, a list of paths tried in order, a constant or a shape."""


class Reference(BaseModel):
    """An argument whose value names another resource of ``type``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    arg: str
    type: str
    attribute: str | None = None


class Placement(BaseModel):
    """Arguments holding the region, zone, network and subnet."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    region: list[str] = Field(default_factory=list)
    zone: list[str] = Field(default_factory=list)
    network: list[str] = Field(default_factory=list)
    subnet: list[str] = Field(default_factory=list)
    region_from_zone: bool = False
    region_via: str | None = None


class TypeChoice(BaseModel):
    """Pick another canonical type from an argument's value."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    arg: str
    values: dict[str, str]


class Child(BaseModel):
    """One extra resource for each item of a list argument, or one when there is no ``each``.

    ``each`` is a path, or a template or shape that gives the list. ``when`` is a template over
    the task's ``args`` and the ``item``: a public address that a module makes unless it is given
    one. A child takes its parent's placement unless ``inherit_placement`` is false; it then takes
    only the parent's region.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    type: str
    each: AttrSpec | None = None
    when: str | None = None
    link: str | None = None
    inherit_placement: bool = True
    attributes: dict[str, AttrSpec] = Field(default_factory=dict)
    placement: Placement = Field(default_factory=Placement)
    references: list[Reference] = Field(default_factory=list)


class ModuleMapping(BaseModel):
    """How one module's arguments become canonical resources.

    ``aliases`` gives the other names a module takes for its arguments, by the name used here.
    ``numbers`` and ``flags`` are the arguments that a module turns into a number or a truth value
    when they are written as text (``multi_az=yes``), and ``texts`` those it keeps as text when
    they are written as a number (``version: 1.35``); ``*`` stands for every item of a list.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    docs: str
    type: str
    mode: Literal["managed", "data"] = "managed"
    type_choice: TypeChoice | None = None
    aliases: dict[str, list[str]] = Field(default_factory=dict)
    numbers: list[str] = Field(default_factory=list)
    flags: list[str] = Field(default_factory=list)
    texts: list[str] = Field(default_factory=list)
    name_from: list[str] = Field(default_factory=list)
    attributes: dict[str, AttrSpec] = Field(default_factory=dict)
    count_from: list[str] = Field(default_factory=list)
    skip_when: dict[str, list[str]] = Field(default_factory=dict)
    placement: Placement = Field(default_factory=Placement)
    references: list[Reference] = Field(default_factory=list)
    children: list[Child] = Field(default_factory=list)


class CollectionMapping(BaseModel):
    """A mapping file: every mapped module of one collection.

    ``free`` names modules without a mapping that make nothing with a price of its own, such as a
    key pair, by their short names. Any other one may, so it is told as missing from the total.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    collection: str
    provider: ProviderName
    docs: str
    module_defaults_groups: list[str] = Field(default_factory=list)
    free: frozenset[str] = frozenset()
    modules: dict[str, ModuleMapping]
