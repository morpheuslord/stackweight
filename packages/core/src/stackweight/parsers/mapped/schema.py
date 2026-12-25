"""The format of the mapping files for template formats (CloudFormation, ARM, Bicep).

One file per service maps source types to canonical (Terraform) resource types::

    format: cloudformation
    provider: aws
    docs: https://docs.aws.amazon.com/...
    types:
      AWS::EC2::Instance:
        docs: https://docs.aws.amazon.com/...
        type: aws_instance
        name_from: [Tags.Name]

Attributes:
          instance_type: InstanceType                  # a property path
          ami: [ImageId, LaunchTemplate.ImageId]       # the first path that is set
          tenancy: {value: default}                    # a constant, shown as a default
          storage_type: {from: Class, values: {STANDARD: standard}, otherwise: as_is}
          allocated_storage: {from: Size, as: number}  # "20" to 20; also bool, text, list, json
          tags: {tags: Tags}                           # [{Key, Value}] to a map
          root_block_device: {hook: root_volume, reads: [BlockDeviceMappings]}  # a function
          credit_specification: {object: {cpu_credits: CreditSpecification.CPUCredits}}
          ebs_block_device: {each: BlockDeviceMappings, object: {volume_size: Ebs.VolumeSize}}
        references:
          - {path: SubnetId, type: aws_subnet, attribute: subnet_id}
        placement: {zone: [AvailabilityZone], subnet: [SubnetId]}
        children:
          - {type: aws_lb_target_group_attachment, each: Targets, link: target_group_arn}

        rest: true                    # keep every other property, its name in snake case

A path is written ``A.B.0.C``. ``*`` takes every item of a list. Paths are relative to the
resource's properties, or to the item inside ``each``. ``.`` is the item itself, and a path
that starts with ``^`` is read from the resource's own properties again.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from stackweight.models.resource import ProviderName
from stackweight.models.values import JSONValue

type Path = str


class _Spec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)


class Constant(_Spec):
    """A fixed value, recorded as a default."""

    value: JSONValue


class Lookup(_Spec):
    """A value translated through a table.

    ``otherwise`` says what an unlisted value becomes: itself (``as_is``), nothing (``drop``)
    or an unknown value with a reason (``unknown``).
    """

    source: Path | list[Path] = Field(alias="from")
    values: dict[str, JSONValue]
    otherwise: Literal["as_is", "drop", "unknown"] = "as_is"


class Cast(_Spec):
    """A value read as one kind, for formats that also write numbers and flags as text.

    ``text`` writes a number or flag as text, ``list`` makes a single value a list of one, and
    ``json`` writes a document as JSON text, as Terraform keeps policies. Text that is not of
    the kind is an unknown value with a reason. ``default`` is the provider's documented value
    for a property that is not set, for the formats whose default is not Terraform's.
    """

    source: Path | list[Path] = Field(alias="from")
    kind: Literal["number", "bool", "text", "list", "json"] = Field(alias="as")
    default: JSONValue = None


class Tags(_Spec):
    """A list of key and value pairs turned into a map; a map stays as it is."""

    tags: Path
    key: str = "Key"
    value: str = "Value"


class Hook(_Spec):
    """A named Python function for a shape that the other forms cannot express.

    ``reads`` lists the paths the function reads: the first says which parameter the value
    came from, and all of them are checked against the provider's property names.
    """

    hook: str
    reads: list[Path] = Field(default_factory=list)


class Nested(_Spec):
    """One nested block, or with ``each`` one block per item of a list.

    Blocks are lists of objects, as the Terraform parser writes them. An object with no
    attribute set is left out.
    """

    attributes: dict[str, AttrSpec] = Field(alias="object")
    each: Path | None = None


type AttrSpec = Annotated[
    str | list[str] | Constant | Lookup | Cast | Tags | Hook | Nested,
    Field(union_mode="left_to_right"),
]


class Reference(_Spec):
    """A property whose text names another resource of ``type`` by its cloud name."""

    path: Path
    type: str
    attribute: str


class PlacementSpec(_Spec):
    """Paths holding the region, zone, network and subnet, tried in order."""

    region: list[Path] = Field(default_factory=list)
    zone: list[Path] = Field(default_factory=list)
    network: list[Path] = Field(default_factory=list)
    subnet: list[Path] = Field(default_factory=list)


class TypeChoice(_Spec):
    """Another canonical type for some values of a property, or whenever it is ``present``."""

    path: Path
    values: dict[str, str] = Field(default_factory=dict)
    present: str | None = None


class ChildSpec(_Spec):
    """One extra resource, or one per item of ``each``, made from a property."""

    type: str
    each: Path | None = None
    when: Path | None = None
    link: str | None = None
    attributes: dict[str, AttrSpec] = Field(default_factory=dict)
    references: list[Reference] = Field(default_factory=list)


class TypeSpec(_Spec):
    """How one source type becomes a canonical resource."""

    docs: str
    type: str
    mode: Literal["managed", "data"] = "managed"
    type_choice: TypeChoice | None = None
    name_from: list[Path] = Field(default_factory=list)
    attributes: dict[str, AttrSpec] = Field(default_factory=dict)
    references: list[Reference] = Field(default_factory=list)
    placement: PlacementSpec = Field(default_factory=PlacementSpec)
    children: list[ChildSpec] = Field(default_factory=list)
    count: Path | None = None
    """A property that repeats the resource, such as a pool's fixed node count."""
    rest: bool = False
    """Keep the top-level properties no attribute reads, under their names in snake case.

    For types without a cost model, whose settings are still worth showing and linking.
    Properties that may hold a secret are left out.
    """


class MappingFile(_Spec):
    """Every mapped type of one service or provider in one format."""

    format: str
    provider: ProviderName
    docs: str
    types: dict[str, TypeSpec]
    rest: bool = False
    """Set :attr:`TypeSpec.rest` for every type of the file."""
    free: list[str] = Field(default_factory=list)
    """Source types that carry no charge and have no canonical type worth keeping."""


Nested.model_rebuild()
ChildSpec.model_rebuild()
TypeSpec.model_rebuild()
MappingFile.model_rebuild()
